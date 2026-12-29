# Decisions

**2026-12-29**

- **MCP SDK v2 (`MCPServer`).** Version 2 renamed the server class and runs normal functions in a worker thread, so a slow query does not block other calls.
- **Two gates.** A parser can disagree with a database about what a query means. The database itself must refuse writes too.
- **Allow-list for unknown functions.** Databases ship many functions that read files, sleep or change state. A list of bad names would always miss some.
- **Named cursor on Postgres.** Only the needed rows leave the server, and Postgres accepts only one plain query in a cursor.
- **JIT is off on Postgres.** The tests showed that compiling a large query could use the whole time limit before the first row.
- **Python 3.12 or newer.** It can switch off SQLite's habit of reading an unknown `"column"` as text, which returned a wrong answer instead of an error.
- **One connection per call.** Simple, and nothing carries over from one query to the next.
