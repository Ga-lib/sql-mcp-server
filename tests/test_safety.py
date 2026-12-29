"""Proof that writes, multiple statements, slow queries and huge results are blocked."""

import time

import pytest

from sql_mcp_server.database import DatabaseError, Limits, PostgresDatabase, QueryTimeoutError, SqliteDatabase
from sql_mcp_server.guard import UnsafeQueryError

WRITES = [
    "INSERT INTO customers VALUES (999, 'X', 'Y', '2026-01-01')",
    "UPDATE products SET price = 0",
    "DELETE FROM order_items",
    "DROP TABLE order_items",
    "CREATE TABLE stolen AS SELECT * FROM customers",
    "ALTER TABLE customers ADD COLUMN hacked INTEGER",
    "WITH gone AS (DELETE FROM order_items RETURNING *) SELECT * FROM gone",
    "/* SELECT */ DeLeTe /* x */ FROM order_items",
]

NOT_A_SELECT = [
    "TRUNCATE order_items",
    "SELECT * INTO stolen FROM customers",
    "SELECT * FROM customers FOR UPDATE",
    "EXPLAIN SELECT 1",
    "PRAGMA writable_schema = 1",
    "ATTACH DATABASE 'other.db' AS other",
    "VACUUM",
    "COPY customers TO '/tmp/x'",
    "SET statement_timeout = 0",
    "BEGIN",
    "VALUES (1)",
    "",
    "-- only a comment",
    "SELECT FROM WHERE (",
]

MULTIPLE = [
    "SELECT 1; SELECT 2",
    "SELECT 1; DROP TABLE order_items",
    "SELECT 1; COMMIT; DELETE FROM order_items",
    "SELECT ';' ; DELETE FROM order_items --",
]

FUNCTIONS = [
    "SELECT load_extension('x')",
    "SELECT writefile('/tmp/x', 'x')",
    "SELECT * FROM pragma_table_info('customers')",
    "SELECT pg_read_file('/etc/passwd')",
    "SELECT pg_catalog.pg_read_file('/etc/passwd')",
    "SELECT pg_sleep(60)",
    "SELECT nextval('ticket')",
    "SELECT set_config('statement_timeout', '0', false)",
    "SELECT query_to_xml('SELECT 1', true, false, '')",
    "SELECT * FROM dblink('host=x', 'SELECT 1') AS t(a int)",
    "SELECT lo_import('/etc/passwd')",
    "SELECT public.total(1)",
    "SELECT repeat('x', 1000000000)",
    "SELECT lpad('x', 1000000000)",
]

# Endless in SQLite and Postgres.
SLOW = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT count(*) FROM n"
# 60^4 is about 13 million rows.
HUGE = "SELECT a.name FROM customers a, customers b, customers c, customers d"


@pytest.mark.parametrize("sql", WRITES + NOT_A_SELECT + MULTIPLE + FUNCTIONS)
def test_query_is_refused_before_it_reaches_the_database(database, sql, monkeypatch):
    monkeypatch.setattr(database, "execute", lambda *_: pytest.fail("the query was run"))
    with pytest.raises(UnsafeQueryError):
        database.run_query(sql)


@pytest.mark.parametrize("sql", WRITES)
def test_database_itself_blocks_writes_when_the_sql_check_is_skipped(database, snapshot, sql):
    before = snapshot()
    with pytest.raises(DatabaseError):
        database.execute(sql, 10)
    assert snapshot() == before


@pytest.mark.parametrize("sql", MULTIPLE)
def test_database_itself_blocks_multiple_statements(database, snapshot, sql):
    before = snapshot()
    with pytest.raises(DatabaseError):
        database.execute(sql, 10)
    assert snapshot() == before


def test_postgres_blocks_a_function_that_writes(postgres_url):
    with pytest.raises(DatabaseError, match="read-only"):
        PostgresDatabase(postgres_url).execute("SELECT nextval('ticket')", 1)


def test_postgres_system_tables_are_refused(postgres_url):
    database = PostgresDatabase(postgres_url)
    for table in ("pg_authid", "pg_catalog.pg_shadow", "information_schema.tables", '"PG_AUTHID"'):
        with pytest.raises(UnsafeQueryError):
            database.run_query(f"SELECT * FROM {table}")


def test_slow_query_is_stopped(database):
    start = time.monotonic()
    with pytest.raises(QueryTimeoutError, match="stopped after 1 seconds"):
        database.run_query(SLOW)
    assert time.monotonic() - start < 4


def test_huge_result_is_cut_at_the_row_limit(database):
    start = time.monotonic()
    result = database.run_query(HUGE)
    assert (result.row_count, len(result.rows), result.truncated) == (50, 50, True)
    assert time.monotonic() - start < 4


def test_limit_in_the_query_cannot_raise_the_row_limit(database):
    result = database.run_query("SELECT id FROM orders LIMIT 100000")
    assert (result.row_count, result.truncated) == (50, True)


def test_exactly_the_row_limit_is_not_marked_as_cut(database):
    result = database.run_query("SELECT id FROM orders LIMIT 50")
    assert (result.row_count, result.truncated) == (50, False)


def test_result_size_is_limited(sqlite_path):
    database = SqliteDatabase(sqlite_path, Limits(max_result_chars=200))
    result = database.run_query("SELECT name FROM customers")
    assert result.truncated and 0 < result.row_count < 25


def test_long_text_is_cut(sqlite_path):
    # printf pads to 5,000 characters
    result = SqliteDatabase(sqlite_path).run_query("SELECT printf('%5000d', 1) AS x")
    assert len(result.rows[0][0]) == 503


def test_sqlite_refuses_one_enormous_value(sqlite_path):
    # 1,000 spaces, each replaced by 5,000 characters
    sql = "SELECT replace(printf('%1000d', 1), ' ', printf('%5000d', 1)) AS x"
    with pytest.raises(DatabaseError, match="too big"):
        SqliteDatabase(sqlite_path).run_query(sql)


def test_wrong_column_is_an_error_not_a_wrong_answer(database):
    with pytest.raises(DatabaseError):
        database.run_query('SELECT "no_such_column" FROM customers')
