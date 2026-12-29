# sql-mcp-server

[![CI](https://github.com/Ga-lib/sql-mcp-server/actions/workflows/ci.yml/badge.svg)](https://github.com/Ga-lib/sql-mcp-server/actions/workflows/ci.yml)

An [MCP](https://modelcontextprotocol.io) server that lets an AI assistant look at a SQLite or Postgres database and answer questions from it, without being able to change anything.

| Tool | What it does |
|---|---|
| `list_tables` | Lists tables and views, and says which SQL dialect to use |
| `describe_table` | Shows columns, types, primary key and foreign keys |
| `sample_rows` | Shows 1 to 20 rows of a table |
| `run_query` | Runs one `SELECT` query |

Built with the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) (v2) and [sqlglot](https://github.com/tobymao/sqlglot).

## Setup

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Ga-lib/sql-mcp-server
cd sql-mcp-server
uv sync
uv run pytest
```

The repo includes `examples/shop.db`, a small made-up online shop: 60 customers, 12 products, 400 orders and 798 order lines. To load the same data into an empty Postgres database:

```bash
uv run python -m sql_mcp_server.sample postgresql://user@localhost/shop
```

## Connect an MCP client

The server speaks MCP over stdio, so the client starts it for you. Most clients use a JSON file with an `mcpServers` section. Use absolute paths, then restart the client.

```json
{
  "mcpServers": {
    "shop": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/sql-mcp-server", "sql-mcp-server"],
      "env": {
        "DATABASE_URL": "sqlite:////absolute/path/to/sql-mcp-server/examples/shop.db"
      }
    }
  }
}
```

On Windows a SQLite URL looks like `sqlite:///C:/data/shop.db`. For Postgres, use `postgresql://reader:password@host:5432/shop`.

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | none | The database to read |
| `SQL_MCP_MAX_ROWS` | 100 | Most rows one query can return |
| `SQL_MCP_TIMEOUT_SECONDS` | 5 | When a running query is stopped |

## A real example

Question: *"Which product category sells the most, not counting cancelled orders?"*

The assistant calls `list_tables` and `describe_table`, then `run_query`:

```sql
SELECT p.category, ROUND(SUM(i.quantity * i.unit_price), 2) AS sales
FROM order_items i
JOIN products p ON p.id = i.product_id
JOIN orders o ON o.id = i.order_id
WHERE o.status <> 'cancelled'
GROUP BY p.category
ORDER BY sales DESC
```

The server's real reply from `examples/shop.db`:

```json
{
  "columns": ["category", "sales"],
  "rows": [["Home", 9784.1], ["Accessories", 7013.0], ["Kitchen", 6405.75], ["Stationery", 3813.15]],
  "row_count": 4,
  "truncated": false
}
```

And when a query is not allowed:

| Query | Reply |
|---|---|
| `DELETE FROM orders` | Only SELECT queries are allowed. |
| `SELECT 1; DROP TABLE orders` | Send exactly one statement. Found 2. |

## Safety

A query has to pass two separate gates. The tests switch the first one off and check that the second still holds.

| Risk | Gate 1: the parsed SQL | Gate 2: the database |
|---|---|---|
| Writes | Only a `SELECT` tree is accepted, including inside `WITH` | SQLite: file opened read-only, plus an authorizer that allows reading only. Postgres: read-only transaction |
| Several statements | The parser must find exactly one | SQLite's driver refuses them. Postgres runs the query as a cursor, which takes one |
| Dangerous functions | Functions the parser does not know are refused unless listed | SQLite extensions are off |
| Slow queries | | Stopped after 5 seconds |
| Huge results | | Only the first 100 rows are fetched. Long text is cut at 500 characters and the whole result at 100,000 |

`truncated: true` tells the assistant that more rows exist.

### What it does not protect against

- **It does not hide data.** The assistant can read every table the database user can read. On Postgres, connect with a user that can only see what it should:

  ```sql
  CREATE ROLE reader LOGIN PASSWORD '...';
  GRANT USAGE ON SCHEMA public TO reader;
  GRANT SELECT ON customers, products, orders, order_items TO reader;
  ```

- **Text inside your tables reaches the assistant.** A row could contain instructions written by someone else.
- **One very large Postgres value.** SQLite refuses values over 1 MB. Postgres has no such setting, so a huge single cell is sent to the server before it is cut.
- **Load.** Each query is limited, but nothing limits how many are sent.

## Tests

`uv run pytest` runs the SQLite tests. Set `TEST_POSTGRES_URL` to a user that can create databases to run the Postgres ones too. GitHub Actions runs both, on Python 3.12 and 3.14 with Postgres 17, and fails if the Postgres tests would be skipped.

`tests/test_safety.py` holds the proof for writes, multiple statements, slow queries and huge results.

## License

MIT
