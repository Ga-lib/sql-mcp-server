"""The tools as an MCP client sees them."""

import os
import sys

import pytest
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from sql_mcp_server.server import build_server


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_four_read_only_tools(database):
    async with Client(build_server(database)) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == {"list_tables", "describe_table", "sample_rows", "run_query"}
    assert all(t.annotations.read_only_hint for t in tools)


@pytest.mark.anyio
async def test_tools_answer(database):
    async with Client(build_server(database)) as client:
        tables = (await client.call_tool("list_tables", {})).structured_content
        about = (await client.call_tool("describe_table", {"table": "orders"})).structured_content
        rows = (await client.call_tool("sample_rows", {"table": "orders", "limit": 2})).structured_content
        count = await client.call_tool("run_query", {"sql": "SELECT count(*) AS n FROM customers"})
    assert tables["dialect"] == database.dialect
    assert about["foreign_keys"] == [{"column": "customer_id", "references": "customers.id"}]
    assert rows["row_count"] == 2
    assert count.structured_content == {"columns": ["n"], "rows": [[60]], "row_count": 1, "truncated": False}


@pytest.mark.anyio
@pytest.mark.parametrize("sql", ["DELETE FROM orders", "SELECT 1; SELECT 2", "SELECT * FROM missing"])
async def test_refused_query_is_a_clear_tool_error(database, sql):
    async with Client(build_server(database)) as client:
        result = await client.call_tool("run_query", {"sql": sql})
    assert result.is_error
    assert result.content[0].text


@pytest.mark.anyio
async def test_real_process_over_stdio(sqlite_path):
    """Starts the server the way an MCP client does."""
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "sql_mcp_server.server"],
        env={**os.environ, "DATABASE_URL": f"sqlite:///{sqlite_path}"},
    )
    async with Client(stdio_client(server)) as client:
        result = await client.call_tool("run_query", {"sql": "SELECT count(*) AS n FROM products"})
    assert result.structured_content["rows"] == [[12]]
