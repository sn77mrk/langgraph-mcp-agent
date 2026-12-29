"""The agent from the command line, with the approval as a separate step by another person, minutes or days later:

    python -m shop_agent ask --customer anna@example.com --thread t1 "Please refund ORD-1001"
    python -m shop_agent approve --customer anna@example.com --thread t1          (or: decline)

Both the shop and the paused conversation live in files (shop.db, conversations.db), so nothing has to keep running in between.
Uses the rules unless --model names a model behind an OpenAI-compatible endpoint."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from mcp import Client, StdioServerParameters

from .chat_llm import ChatLLM, tool_specs
from .graph import build_graph, mcp_caller, resume, start
from .llm import LLM, RuleLLM


async def run(a: argparse.Namespace) -> str:
    env = {"SHOP_DB": a.shop, "SHOP_CUSTOMER": a.customer}
    server = StdioServerParameters(command=sys.executable, args=["-m", "shop_agent.mcp_server"], env=env)
    async with Client(server) as client, AsyncSqliteSaver.from_conn_string(a.conversations) as saver:
        call, names = await mcp_caller(client)
        llm: LLM = RuleLLM()
        if a.model:
            llm = ChatLLM(a.base_url.rstrip("/") + "/", a.model, tool_specs((await client.list_tools()).tools), os.environ.get("LLM_API_KEY"))
        graph = build_graph(call, names, llm, checkpointer=saver)
        thread = f"{a.customer}:{a.thread}"             # a conversation belongs to one customer
        if a.command == "ask":
            out = await start(graph, a.message, thread)
        else:
            if not (await graph.aget_state({"configurable": {"thread_id": thread}})).interrupts:
                return "Nothing is waiting for approval in this conversation."
            out = await resume(graph, thread, a.command == "approve")
    if "waiting_for" in out:
        return f"Waiting for approval: {json.dumps(out['waiting_for'], ensure_ascii=False)}"
    return "\n".join([out["answer"], f"[done: {'; '.join(out['receipt']) or 'nothing was changed'}]"])


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m shop_agent")
    ap.add_argument("command", choices=["ask", "approve", "decline"])
    ap.add_argument("message", nargs="?", default="")
    ap.add_argument("--customer", required=True)
    ap.add_argument("--thread", required=True)
    ap.add_argument("--shop", default="shop.db")
    ap.add_argument("--conversations", default="conversations.db")
    ap.add_argument("--model")
    ap.add_argument("--base-url", default="http://localhost:11434/v1/")
    a = ap.parse_args()
    if a.command == "ask" and not a.message:
        ap.error("ask needs a message")
    print(asyncio.run(run(a)))


if __name__ == "__main__":
    main()
