"""Same agent, but the MCP server runs as a real subprocess and is reached over stdio."""
import subprocess
import sys

from mcp import Client, StdioServerParameters

from shop_agent.graph import ask, build_graph, mcp_caller
from shop_agent.llm import RuleLLM


async def test_agent_over_stdio_subprocess(tmp_path):
    params = StdioServerParameters(command=sys.executable, args=["-m", "shop_agent.mcp_server"], env={"SHOP_DB": str(tmp_path / "s.db"), "SHOP_CUSTOMER": "anna@example.com"})
    async with Client(params) as client:
        call, names = await mcp_caller(client)
        g = build_graph(call, names, RuleLLM())
        r = await ask(g, "refund ORD-1001", "s1", approver=lambda req: True)
        assert "80.00 EUR refunded" in r["answer"]
        r = await ask(g, "refund ORD-1001", "s2")
        assert "already" in r["answer"]


def test_command_line_ask_now_and_approve_later(tmp_path):
    def cli(*args, customer="anna@example.com"):
        files = ["--shop", str(tmp_path / "s.db"), "--conversations", str(tmp_path / "c.db"), "--thread", "t1", "--customer", customer]
        return subprocess.run([sys.executable, "-m", "shop_agent", *args, *files], capture_output=True, text=True, check=True).stdout
    assert "Waiting for approval" in cli("ask", "Please refund ORD-1001")
    assert "Nothing is waiting" in cli("approve", customer="boris@example.com")
    assert "[done: Refunded 80.00 EUR for ORD-1001]" in cli("approve")
    assert "Nothing is waiting" in cli("approve")
