"""LangGraph agent: plan -> (guard -> act)* -> end.

  plan   asks the model for the next step
  guard  allow-list check (the tool must exist on the MCP server) and a human-approval interrupt for money
  act    calls the tool through the MCP client and stores the result as an observation

Limits: max_steps tool calls per request, then the case is handed to a human. With a persistent checkpointer a refund that waits
for approval survives a restart of the process (see `start` and `resume`)."""
from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .llm import LLM, ModelError

APPROVAL_REQUIRED = {"issue_refund"}      # creating a ticket is safe; moving money needs a human
TOO_MANY_STEPS = "This is taking too many steps, so I handed it to a human agent."
MODEL_DOWN = "I cannot process this right now. Please try again later or contact a human agent."
ToolCaller = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


class State(TypedDict, total=False):
    user: str
    obs: list[dict[str, Any]]
    action: dict[str, Any]
    steps: int
    answer: str
    error: str


def idempotency_key(thread_id: str, user: str, args: dict[str, Any]) -> str:
    """Made by the code, never by the model. The same request in the same conversation always gives the same key, also when a
    step is repeated after a crash. Another conversation gives another key."""
    basis = json.dumps([thread_id, user, str(args.get("order_id", "")).strip().upper(), float(args.get("amount") or 0)])
    return hashlib.sha256(basis.encode()).hexdigest()[:32]


def build_graph(call_tool: ToolCaller, tool_names: set[str], llm: LLM, max_steps: int = 8, checkpointer: BaseCheckpointSaver | None = None):
    def finish(text: str, **extra: Any) -> dict[str, Any]:
        return {"action": {"type": "final", "text": text}, "answer": text, **extra}

    def observe(state: State, a: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        return {"obs": state.get("obs", []) + [{"tool": a["tool"], "args": a["args"], "result": result}], "steps": state.get("steps", 0) + 1}

    async def plan(state: State) -> dict[str, Any]:
        if state.get("steps", 0) >= max_steps:
            return finish(TOO_MANY_STEPS)
        try:
            # decide() blocks on the network: in a thread, other conversations keep running
            act = await asyncio.to_thread(llm.decide, state["user"], state.get("obs", []))
        except ModelError as e:
            return finish(MODEL_DOWN, error=str(e))
        return finish(act["text"]) if act["type"] == "final" else {"action": act}

    def after_plan(state: State) -> str:
        return END if state["action"]["type"] == "final" else "guard"

    async def guard(state: State) -> dict[str, Any]:
        a = state["action"]
        if a["tool"] not in tool_names:
            return {"action": {"type": "skip"}, **observe(state, a, {"status": "rejected", "reason": "unknown_tool"})}
        if a["tool"] in APPROVAL_REQUIRED:
            decision = interrupt({"approve_tool": a["tool"], "args": a["args"], "customer_message": state["user"]})
            if not (isinstance(decision, dict) and decision.get("approve") is True):
                return {"action": {"type": "skip"}, **observe(state, a, {"status": "declined_by_human"})}
        return {}

    def after_guard(state: State) -> str:
        return "plan" if state["action"]["type"] == "skip" else "act"

    async def act(state: State, config: RunnableConfig) -> dict[str, Any]:
        a = state["action"]
        args = dict(a["args"])
        if a["tool"] == "issue_refund":
            args["idempotency_key"] = idempotency_key(config["configurable"]["thread_id"], state["user"], args)
        return observe(state, a, await call_tool(a["tool"], args))

    g = StateGraph(State)
    g.add_node("plan", plan)
    g.add_node("guard", guard)
    g.add_node("act", act)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", after_plan, {END: END, "guard": "guard"})
    g.add_conditional_edges("guard", after_guard, {"plan": "plan", "act": "act"})
    g.add_edge("act", "plan")
    return g.compile(checkpointer=checkpointer or InMemorySaver())


async def mcp_caller(client: Any) -> tuple[ToolCaller, set[str]]:
    """Wrap a connected mcp.Client: returns (call_tool, names of tools the server exposes)."""
    names = {t.name for t in (await client.list_tools()).tools}

    async def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
        r = await client.call_tool(name, args)
        if r.is_error:
            return {"status": "error", "message": "".join(getattr(c, "text", "") for c in r.content)[:300]}
        return json.loads(r.content[0].text)

    return call, names


def receipt(obs: list[dict[str, Any]]) -> list[str]:
    """What really happened, written from the tool results and shown next to the model's words. A model can claim a refund
    that was never made; this list cannot."""
    lines = []
    for o in obs:
        r = o["result"]
        if o["tool"] == "issue_refund" and r.get("status") == "refunded":
            lines.append(f"Refunded {r['amount']:.2f} EUR for {r['order_id']}")
        if o["tool"] == "create_ticket" and r.get("status") == "created":
            lines.append(f"Opened ticket #{r['ticket_id']}")
    return lines


def _result(out: dict[str, Any]) -> dict[str, Any]:
    if "__interrupt__" in out:
        return {"waiting_for": out["__interrupt__"][0].value}
    obs = out.get("obs", [])
    return {"answer": out["answer"], "receipt": receipt(obs), "obs": obs, "error": out.get("error")}


async def start(graph: Any, user: str, thread_id: str) -> dict[str, Any]:
    """Run one customer message until it is answered or until a human has to approve something ('waiting_for')."""
    fresh = {"user": user, "obs": [], "steps": 0, "error": None}
    return _result(await graph.ainvoke(fresh, {"configurable": {"thread_id": thread_id}}))


async def resume(graph: Any, thread_id: str, approve: bool) -> dict[str, Any]:
    """Continue a conversation that waits for approval, possibly in another process than the one that started it."""
    return _result(await graph.ainvoke(Command(resume={"approve": approve}), {"configurable": {"thread_id": thread_id}}))


async def ask(graph: Any, user: str, thread_id: str, approver: Callable[[dict], bool] | None = None) -> dict[str, Any]:
    """start + resume in one call. `approver(request)` decides; None means 'no human available' = decline."""
    out, approvals = await start(graph, user, thread_id), []
    while "waiting_for" in out:
        ok = bool(approver(out["waiting_for"])) if approver else False
        approvals.append({"request": out["waiting_for"], "approved": ok})
        out = await resume(graph, thread_id, ok)
    return {**out, "approvals": approvals}
