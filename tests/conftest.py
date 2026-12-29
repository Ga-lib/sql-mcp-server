import os
import uuid

import psycopg
import pytest
from psycopg import conninfo

from sql_mcp_server import sample
from sql_mcp_server.database import Limits, PostgresDatabase, SqliteDatabase

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")
LIMITS = Limits(max_rows=50, timeout_seconds=1)


@pytest.fixture(scope="session")
def sqlite_path(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "shop.db"
    sample.load(f"sqlite:///{path}")
    return path


@pytest.fixture(scope="session")
def postgres_url():
    if not POSTGRES_URL:
        # A skipped safety test looks like a passing one, so CI must never skip these.
        if os.environ.get("CI"):
            pytest.fail("TEST_POSTGRES_URL is not set in CI")
        pytest.skip("TEST_POSTGRES_URL is not set")
    name = f"shop_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(POSTGRES_URL, autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {name}")
    url = conninfo.make_conninfo(POSTGRES_URL, dbname=name)
    with psycopg.connect(url) as connection:
        connection.execute("CREATE SCHEMA audit")
        connection.execute('CREATE TABLE audit."Log Book" (id int PRIMARY KEY, note text)')
        connection.execute("""INSERT INTO audit."Log Book" VALUES (1, 'opened')""")
        connection.execute("CREATE SEQUENCE ticket")
    sample.load(url)
    yield url
    with psycopg.connect(POSTGRES_URL, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture(params=["sqlite", "postgres"])
def database(request):
    """Every test that uses this fixture runs once per database."""
    if request.param == "sqlite":
        return SqliteDatabase(request.getfixturevalue("sqlite_path"), LIMITS)
    return PostgresDatabase(request.getfixturevalue("postgres_url"), LIMITS)


@pytest.fixture
def snapshot(database):
    """All rows of all shop tables, read outside the code under test."""

    def read():
        import sqlite3

        tables = ["customers", "products", "orders", "order_items"]
        opened = (
            sqlite3.connect(database.path) if database.dialect == "sqlite" else psycopg.connect(database._url)
        )
        with opened as connection:
            return {t: connection.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall() for t in tables}

    return read
