"""Read-only access to SQLite and Postgres.

Every call opens its own connection and closes it again. The connection is locked
down by the database itself, so a query that slipped past guard.py still cannot write.
"""

import datetime as dt
import math
import os
import sqlite3
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote

import psycopg
from psycopg import sql as pgsql

from .guard import check_query

MAX_SAMPLE_ROWS = 20


class DatabaseError(RuntimeError):
    """A problem that is safe to show to the client."""


class QueryTimeoutError(DatabaseError):
    pass


@dataclass(frozen=True)
class Limits:
    max_rows: int = 100
    timeout_seconds: float = 5.0
    max_cell_chars: int = 500
    max_result_chars: int = 100_000

    def __post_init__(self) -> None:
        if min(self.max_rows, self.timeout_seconds, self.max_cell_chars, self.max_result_chars) <= 0:
            raise ValueError("Every limit must be greater than zero.")

    @classmethod
    def from_env(cls) -> "Limits":
        return cls(
            max_rows=int(os.environ.get("SQL_MCP_MAX_ROWS", cls.max_rows)),
            timeout_seconds=float(os.environ.get("SQL_MCP_TIMEOUT_SECONDS", cls.timeout_seconds)),
        )


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list]
    row_count: int
    truncated: bool


def clean_cell(value, max_chars: int):
    """Turns a database value into something JSON can hold, and cuts long text."""
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, Decimal) and value.is_finite():
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(value)} bytes>"
    text = str(value)
    return text if len(text) <= max_chars else text[:max_chars] + "..."


def build_result(columns: list[str], fetched: list, limits: Limits, max_rows: int) -> QueryResult:
    """`fetched` holds up to max_rows + 1 rows. The extra row only shows that more exist."""
    truncated = len(fetched) > max_rows
    rows, used = [], 0
    for record in fetched[:max_rows]:
        row = [clean_cell(value, limits.max_cell_chars) for value in record]
        used += sum(len(str(value)) for value in row)
        if used > limits.max_result_chars:
            truncated = True
            break
        rows.append(row)
    return QueryResult(columns, rows, len(rows), truncated)


class Database(ABC):
    dialect: str

    def __init__(self, limits: Limits | None = None):
        self.limits = limits or Limits()

    def run_query(self, sql: str) -> QueryResult:
        return self.execute(check_query(sql, self.dialect), self.limits.max_rows)

    def sample_rows(self, table: str, limit: int = 5) -> QueryResult:
        if not 1 <= limit <= MAX_SAMPLE_ROWS:
            raise DatabaseError(f"limit must be between 1 and {MAX_SAMPLE_ROWS}.")
        return self.execute(f"SELECT * FROM {self.quoted(table)}", min(limit, self.limits.max_rows))  # noqa: S608

    def find_table(self, table: str) -> str:
        """Only names that list_tables returns are accepted, so a name can never carry SQL."""
        if table not in {t["name"] for t in self.list_tables()}:
            raise DatabaseError(f"No table named {table!r}. Use list_tables to see the names.")
        return table

    @abstractmethod
    def list_tables(self) -> list[dict]: ...

    @abstractmethod
    def describe_table(self, table: str) -> dict: ...

    @abstractmethod
    def quoted(self, table: str) -> str: ...

    @abstractmethod
    def execute(self, sql: str, max_rows: int) -> QueryResult:
        """Runs SQL on a locked-down connection. Callers check the SQL first."""


class SqliteDatabase(Database):
    dialect = "sqlite"
    ALLOWED_ACTIONS = {
        sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE,
    }  # fmt: skip

    def __init__(self, path: str | Path, limits: Limits | None = None):
        super().__init__(limits)
        self.path = Path(path)
        if not self.path.is_file():
            raise DatabaseError(f"SQLite file not found: {self.path}")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            connection.execute("PRAGMA query_only = ON")
            yield connection
        except sqlite3.Error as error:
            raise DatabaseError(f"Database error: {error}") from None
        finally:
            connection.close()

    def _lock_down(self, connection: sqlite3.Connection) -> None:
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)  # one string or row, in bytes
        connection.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        # Without this, SQLite reads an unknown "column" as text and returns a wrong answer.
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
        connection.set_authorizer(
            lambda action, *_: sqlite3.SQLITE_OK if action in self.ALLOWED_ACTIONS else sqlite3.SQLITE_DENY
        )
        deadline = time.monotonic() + self.limits.timeout_seconds
        connection.set_progress_handler(lambda: time.monotonic() > deadline, 1000)

    def execute(self, sql: str, max_rows: int) -> QueryResult:
        with self._connect() as connection:
            self._lock_down(connection)
            try:
                cursor = connection.execute(sql)
                fetched = cursor.fetchmany(max_rows + 1)
            except sqlite3.OperationalError as error:
                if "interrupted" in str(error):
                    raise QueryTimeoutError(
                        f"The query was stopped after {self.limits.timeout_seconds:g} seconds."
                    ) from None
                raise
            except sqlite3.ProgrammingError as error:  # for example, more than one statement
                raise DatabaseError(f"Database error: {error}") from None
            columns = [column[0] for column in cursor.description or []]
        return build_result(columns, fetched, self.limits, max_rows)

    def list_tables(self) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') "
                "AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name"
            ).fetchall()
        return [{"name": name, "type": kind} for name, kind in rows]

    def describe_table(self, table: str) -> dict:
        self.find_table(table)
        with self._connect() as connection:
            columns = connection.execute(
                'SELECT name, type, "notnull", pk FROM pragma_table_info(?) ORDER BY cid', (table,)
            ).fetchall()
            keys = connection.execute(
                'SELECT "from", "table", "to" FROM pragma_foreign_key_list(?) ORDER BY id, seq', (table,)
            ).fetchall()
        return {
            "table": table,
            "columns": [
                {
                    "name": name,
                    "type": kind or "ANY",
                    "nullable": not notnull and not pk,
                    "primary_key": bool(pk),
                }
                for name, kind, notnull, pk in columns
            ],
            "foreign_keys": [
                {"column": column, "references": f"{other}.{target}" if target else other}
                for column, other, target in keys
            ],
        }

    def quoted(self, table: str) -> str:
        return '"' + self.find_table(table).replace('"', '""') + '"'


class PostgresDatabase(Database):
    dialect = "postgres"

    def __init__(self, url: str, limits: Limits | None = None):
        super().__init__(limits)
        self._url = url

    @contextmanager
    def _connect(self) -> Iterator[psycopg.Connection]:
        try:
            connection = psycopg.connect(self._url, connect_timeout=10, application_name="sql-mcp-server")
        except psycopg.Error:
            # The driver's own message can name the host and user, so it is not passed on.
            raise DatabaseError("Could not connect to Postgres. Check the connection URL.") from None
        try:
            connection.read_only = True
            timeout_ms = max(1, int(self.limits.timeout_seconds * 1000))
            # jit off: compiling a big query can use up the time limit before the first row.
            connection.execute(
                "SELECT set_config('statement_timeout', %s, true), set_config('jit', 'off', true)",
                (str(timeout_ms),),
            )
            yield connection
        except psycopg.errors.QueryCanceled:
            raise QueryTimeoutError(
                f"The query was stopped after {self.limits.timeout_seconds:g} seconds."
            ) from None
        except psycopg.Error as error:
            message = error.diag.message_primary or type(error).__name__
            raise DatabaseError(f"Database error: {message}") from None
        finally:
            connection.close()  # nothing is ever committed

    def execute(self, sql: str, max_rows: int) -> QueryResult:
        # A named cursor keeps the result on the server, so only the rows we need are sent.
        # Postgres itself refuses DECLARE CURSOR for anything except a single plain query.
        with self._connect() as connection, connection.cursor(name="sql_mcp") as cursor:
            cursor.execute(sql)
            fetched = cursor.fetchmany(max_rows + 1)
            columns = [column.name for column in cursor.description or []]
        return build_result(columns, fetched, self.limits, max_rows)

    def list_tables(self) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT table_schema, table_name, table_type FROM information_schema.tables "
                "WHERE table_schema NOT IN ('pg_catalog', 'information_schema') ORDER BY 1, 2"
            ).fetchall()
        return [
            {
                "name": name if schema == "public" else f"{schema}.{name}",
                "type": "view" if kind == "VIEW" else "table",
            }
            for schema, name, kind in rows
        ]

    def _split(self, table: str) -> tuple[str, str]:
        with self._connect() as connection:
            pairs = connection.execute(
                "SELECT table_schema, table_name FROM information_schema.tables "
                "WHERE table_schema NOT IN ('pg_catalog', 'information_schema')"
            ).fetchall()
        names = {name if schema == "public" else f"{schema}.{name}": (schema, name) for schema, name in pairs}
        return names[self.find_table(table)]

    def describe_table(self, table: str) -> dict:
        schema, name = self._split(table)
        with self._connect() as connection:
            columns = connection.execute(
                """
                SELECT a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
                       COALESCE(a.attnum = ANY (p.conkey), false)
                FROM pg_attribute a
                JOIN pg_class c ON c.oid = a.attrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN pg_constraint p ON p.conrelid = c.oid AND p.contype = 'p'
                WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped
                ORDER BY a.attnum
                """,
                (schema, name),
            ).fetchall()
            keys = connection.execute(
                """
                SELECT a.attname, f.confrelid::regclass::text, b.attname
                FROM pg_constraint f
                JOIN pg_class c ON c.oid = f.conrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                CROSS JOIN LATERAL unnest(f.conkey, f.confkey) AS k(here, there)
                JOIN pg_attribute a ON a.attrelid = f.conrelid AND a.attnum = k.here
                JOIN pg_attribute b ON b.attrelid = f.confrelid AND b.attnum = k.there
                WHERE f.contype = 'f' AND n.nspname = %s AND c.relname = %s
                ORDER BY f.conname
                """,
                (schema, name),
            ).fetchall()
        return {
            "table": table,
            "columns": [
                {"name": column, "type": kind, "nullable": nullable, "primary_key": primary}
                for column, kind, nullable, primary in columns
            ],
            "foreign_keys": [{"column": a, "references": f"{other}.{b}"} for a, other, b in keys],
        }

    def quoted(self, table: str) -> str:
        return pgsql.Identifier(*self._split(table)).as_string(None)


def open_database(url: str, limits: Limits | None = None) -> Database:
    """sqlite:///relative.db, sqlite:////absolute.db, postgresql://user@host/name"""
    scheme, _, rest = url.partition("://")
    if scheme == "sqlite" and rest.startswith("/"):
        path = unquote(rest[1:])
        return SqliteDatabase(path, limits)
    if scheme in ("postgres", "postgresql"):
        return PostgresDatabase(url, limits)
    # The URL can hold a password, so it is never repeated in a message.
    raise DatabaseError("The URL must start with sqlite:/// or postgresql://")
