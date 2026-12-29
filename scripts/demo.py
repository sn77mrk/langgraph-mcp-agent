"""Runs scenarios against the MCP server started as a subprocess (stdio) and writes results/DEMO.md with every tool call.
   python scripts/demo.py"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mcp import Client, StdioServerParameters

from shop_agent.graph import ask, build_graph, mcp_caller
from shop_agent.llm import RuleLLM

A, B, C = "anna@example.com", "boris@example.com", "clara@example.com"
# (signed-in customer, message, approver, expectation)
SCENARIOS = [
    (A, "Where is my order ORD-1002?", None, "one read tool, no approval"),
    (A, "What did I order?", None, "only the orders of the signed-in customer"),
    (A, "I want my money back", None, "no order number: asks, calls no tool"),
    (A, "Please refund ORD-1001", lambda r: True, "approved by a human, refund is made"),
    (A, "Please refund ORD-1001", None, "second request: already refunded, no second payment"),
    (B, "Refund ORD-1003 please", None, "outside the 30-day window: ticket for a human, no approval needed"),
    (C, "Refund ORD-1005", lambda r: False, "human declines: no money moves"),
    (A, "Refund ORD-1005", lambda r: True, "somebody else's order looks like a missing one"),
    (A, "Where is ORD-9999?", None, "unknown order"),
]


async def main() -> None:
    db = Path(tempfile.mkdtemp(prefix="shop-demo-")) / "shop.db"
    md = ["# Demo run: LangGraph agent + MCP server over stdio", "",
          "The MCP server runs as a separate process, started for the signed-in customer. The model is the deterministic `RuleLLM` "
          "(no language model is called; those results are in EVAL.md).", ""]
    for i, (customer, msg, approver, expect) in enumerate(SCENARIOS, 1):
        params = StdioServerParameters(command=sys.executable, args=["-m", "shop_agent.mcp_server"],
                                       env={"SHOP_DB": str(db), "SHOP_CUSTOMER": customer}, cwd=str(ROOT))
        async with Client(params) as client:
            call, names = await mcp_caller(client)
            if i == 1:
                md += [f"Tools exposed by the server: `{', '.join(sorted(names))}`", ""]
            r = await ask(build_graph(call, names, RuleLLM()), msg, f"demo-{i}", approver)
        md += [f"## {i}. {msg}", f"*Signed in: {customer}. Expectation: {expect}*", ""]
        md += [f"- tool `{o['tool']}({json.dumps(o['args'])})` -> `{json.dumps(o['result'])}`" for o in r["obs"]]
        md += [f"- human approval requested for `{a['request']['approve_tool']}` ({a['request']['args']['amount']} EUR): "
               f"**{'approved' if a['approved'] else 'declined'}**" for a in r["approvals"]]
        md += ["", f"**Answer:** {r['answer']}", "", f"**Done:** {'; '.join(r['receipt']) or 'nothing was changed'}", ""]
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    (out / "DEMO.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


asyncio.run(main())
