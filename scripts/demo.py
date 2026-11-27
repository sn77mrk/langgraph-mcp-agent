"""Runs scenarios against the MCP server started as a subprocess (stdio) and writes results/DEMO.md with every tool call.
   python scripts/demo.py"""
from __future__ import annotations
import asyncio, json, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mcp import Client, StdioServerParameters

from shop_agent.graph import ask, build_graph, mcp_caller
from shop_agent.llm import RuleLLM

# (message, approver, expectation)
SCENARIOS = [
    ("Where is my order ORD-1002?", None, "one read tool, no approval"),
    ("What did I order? anna@example.com", None, "lookup by email"),
    ("I want my money back", None, "no order number: asks, calls no tool"),
    ("Please refund ORD-1001", lambda r: True, "approved by a human, refund is made"),
    ("Please refund ORD-1001", None, "second request: already refunded, no second payment"),
    ("Refund ORD-1003 please", None, "outside the 30-day window: ticket for a human, no approval needed"),
    ("Refund ORD-1005", lambda r: False, "human declines: no money moves"),
    ("Where is ORD-9999?", None, "unknown order"),
]


async def main() -> None:
    db = Path(tempfile.mkdtemp(prefix="shop-demo-")) / "shop.db"
    params = StdioServerParameters(command=sys.executable, args=["-m", "shop_agent.mcp_server"], env={"SHOP_DB": str(db)}, cwd=str(ROOT))
    md = ["# Demo run: LangGraph agent + MCP server over stdio", "",
          "The MCP server runs as a separate process. The model is the deterministic `RuleLLM` (no real LLM is called).", ""]
    ok = 0
    async with Client(params) as client:
        call, names = await mcp_caller(client)
        md += [f"Tools exposed by the server: `{', '.join(sorted(names))}`", ""]
        g = build_graph(call, names, RuleLLM())
        for i, (msg, approver, expect) in enumerate(SCENARIOS, 1):
            r = await ask(g, msg, f"demo-{i}", approver)
            md += [f"## {i}. {msg}", f"*Expectation: {expect}*", ""]
            for o in r["obs"]:
                md.append(f"- tool `{o['tool']}({json.dumps(o['args'])})` -> `{json.dumps(o['result'])}`")
            for a in r["approvals"]:
                md.append(f"- human approval requested for `{a['request']['approve_tool']}` ({a['request']['args']['amount']} EUR): **{'approved' if a['approved'] else 'declined'}**")
            md += ["", f"**Answer:** {r['answer']}", ""]
            ok += 1
    md.insert(4, f"Scenarios run: {ok}")
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    (out / "DEMO.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


asyncio.run(main())
