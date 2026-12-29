# Known issues

- Postgres: one very large value is sent to the server in full before it is cut.
- The time limit applies to each step on Postgres (open cursor, fetch rows), so the worst case is a little over the limit.
- Functions with a schema name are refused, even harmless ones.
- `REPEAT`, `LPAD`, `RPAD` and `SPACE` are refused, because they can build huge text.
- SQLite does not accept a `SELECT` in brackets as a whole query.
- A valid query is refused if sqlglot cannot parse it.
