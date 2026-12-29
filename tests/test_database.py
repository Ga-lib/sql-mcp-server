import pytest

from sql_mcp_server import sample
from sql_mcp_server.database import DatabaseError, Limits, PostgresDatabase, SqliteDatabase, open_database

SHOP = {"customers", "products", "orders", "order_items"}


def test_list_tables(database):
    names = {t["name"] for t in database.list_tables()}
    assert SHOP <= names
    assert not any(n.startswith(("pg_", "sqlite_")) for n in names)


def test_describe_table(database):
    info = database.describe_table("order_items")
    assert [c["name"] for c in info["columns"]] == ["order_id", "product_id", "quantity", "unit_price"]
    assert [c["primary_key"] for c in info["columns"]] == [True, True, False, False]
    assert not any(c["nullable"] for c in info["columns"])
    assert sorted(k["references"] for k in info["foreign_keys"]) == ["orders.id", "products.id"]


def test_sample_rows(database):
    result = database.sample_rows("products", 3)
    assert result.columns == ["id", "name", "category", "price"]
    assert result.row_count == 3 and result.truncated


@pytest.mark.parametrize("name", ["nope", "customers; DROP TABLE orders", 'customers" --', "sqlite_master"])
def test_unknown_table_names_are_refused(database, name):
    for call in (database.describe_table, database.sample_rows):
        with pytest.raises(DatabaseError, match="No table named"):
            call(name)


@pytest.mark.parametrize("limit", [0, -1, 21])
def test_sample_limit_is_checked(database, limit):
    with pytest.raises(DatabaseError, match="limit"):
        database.sample_rows("products", limit)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT count(*) FROM orders;",
        "SELECT count(*) FROM orders; -- done",
        "WITH o AS (SELECT * FROM orders) SELECT count(*) FROM o",
        "SELECT count(*) FROM (SELECT id FROM orders UNION SELECT id FROM orders) x",
        "SELECT count(*) AS n FROM orders WHERE status <> 'a;b' AND status NOT LIKE '%DROP TABLE%'",
        "SELECT max(r) FROM (SELECT row_number() OVER (ORDER BY id) AS r FROM orders) x",
    ],
)
def test_normal_queries_run(database, sql):
    assert database.run_query(sql).rows == [[400]]


def test_both_databases_give_the_expected_total(database):
    expected = sum(quantity * price for _, _, quantity, price in sample.build_rows()["order_items"])
    result = database.run_query("SELECT round(sum(quantity * unit_price), 2) AS total FROM order_items")
    assert result.columns == ["total"]
    assert result.rows[0][0] == pytest.approx(expected)


def test_postgres_other_schema_and_quoted_name(postgres_url):
    database = PostgresDatabase(postgres_url)
    assert "audit.Log Book" in {t["name"] for t in database.list_tables()}
    assert database.sample_rows("audit.Log Book").rows == [[1, "opened"]]
    assert database.describe_table("audit.Log Book")["columns"][0]["primary_key"]


def test_included_sample_file_matches_the_generator():
    path = "examples/shop.db"
    rows = sample.build_rows()
    database = SqliteDatabase(path, Limits(max_rows=1000))
    for table, records in rows.items():
        assert [tuple(r) for r in database.run_query(f"SELECT * FROM {table}").rows] == records


def test_urls(sqlite_path):
    assert open_database(f"sqlite:///{sqlite_path}").list_tables()
    for url in ("mysql://root:hunter2@host/db", "shop.db", "sqlite://shop.db", "sqlite:///missing.db"):
        with pytest.raises(DatabaseError) as error:
            open_database(url)
        assert "hunter2" not in str(error.value)


def test_a_failed_postgres_connection_never_shows_the_password():
    database = PostgresDatabase("postgresql://someone:hunter2@127.0.0.1:1/none")
    with pytest.raises(DatabaseError) as error:
        database.list_tables()
    assert "hunter2" not in str(error.value) and "someone" not in str(error.value)


def test_limits_must_be_positive(monkeypatch):
    monkeypatch.setenv("SQL_MCP_MAX_ROWS", "0")
    with pytest.raises(ValueError):
        Limits.from_env()
