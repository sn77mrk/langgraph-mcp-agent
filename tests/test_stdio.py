"""Same agent, but the MCP server runs as a real subprocess and is reached over stdio."""
import sys

from mcp import Client, StdioServerParameters

from shop_agent.graph import ask, build_graph, mcp_caller
from shop_agent.llm import RuleLLM


async def test_agent_over_stdio_subprocess(tmp_path):
    params = StdioServerParameters(command=sys.executable, args=["-m", "shop_agent.mcp_server"], env={"SHOP_DB": str(tmp_path / "s.db")})
    async with Client(params) as client:
        call, names = await mcp_caller(client)
        g = build_graph(call, names, RuleLLM())
        r = await ask(g, "refund ORD-1001", "s1", approver=lambda req: True)
        assert "80.00 EUR refunded" in r["answer"]
        r = await ask(g, "refund ORD-1001", "s2")
        assert "already" in r["answer"]
