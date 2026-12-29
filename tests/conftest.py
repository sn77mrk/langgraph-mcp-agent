from contextlib import asynccontextmanager

from mcp import Client

from shop_agent.graph import build_graph, mcp_caller
from shop_agent.llm import RuleLLM
from shop_agent.mcp_server import build_server


@asynccontextmanager
async def open_env(tmp_path, customer="anna@example.com"):
    """Fresh database + in-memory MCP client, opened and closed inside the test's own task."""
    server = build_server(str(tmp_path / "shop.db"), customer)
    async with Client(server) as client:
        call, names = await mcp_caller(client)
        yield {"client": client, "call": call, "names": names, "graph": build_graph(call, names, RuleLLM())}
