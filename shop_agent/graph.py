"""LangGraph agent: plan -> (guard -> act)* -> end.

  plan   asks the model for the next step
  guard  allow-list check (tool must exist on the MCP server) and a human-approval interrupt for WRITE tools
  act    calls the tool through the MCP client and stores the result as an observation
Limits: max_steps tool calls per request, then the case is handed to a human."""
from __future__ import annotations
import json
from typing import Any, Awaitable, Callable, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .llm import LLM

WRITE_TOOLS = {"issue_refund", "create_ticket"}
APPROVAL_REQUIRED = {"issue_refund"}      # creating a ticket is safe; money movement needs a human
ToolCaller = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


class State(TypedDict, total=False):
    user: str
    obs: list[dict[str, Any]]
    action: dict[str, Any]
    steps: int
    answer: str


def build_graph(call_tool: ToolCaller, tool_names: set[str], llm: LLM, max_steps: int = 6):
    async def plan(state: State) -> dict:
        if state.get("steps", 0) >= max_steps:
            return {"action": {"type": "final", "text": "This is taking too many steps, so I handed it to a human agent."},
                    "answer": "This is taking too many steps, so I handed it to a human agent."}
        act = llm.decide(state["user"], state.get("obs", []))
        return {"action": act, "answer": act["text"]} if act["type"] == "final" else {"action": act}

    def after_plan(state: State) -> str:
        return END if state["action"]["type"] == "final" else "guard"

    async def guard(state: State) -> dict:
        a = state["action"]
        if a["tool"] not in tool_names:
            res = {"status": "rejected", "reason": "unknown_tool"}
            return {"action": {"type": "skip"}, "obs": state.get("obs", []) + [{"tool": a["tool"], "args": a["args"], "result": res}],
                    "steps": state.get("steps", 0) + 1}
        if a["tool"] in APPROVAL_REQUIRED:
            decision = interrupt({"approve_tool": a["tool"], "args": a["args"], "customer_message": state["user"]})
            if not (isinstance(decision, dict) and decision.get("approve") is True):
                res = {"status": "declined_by_human"}
                return {"action": {"type": "skip"}, "obs": state.get("obs", []) + [{"tool": a["tool"], "args": a["args"], "result": res}],
                        "steps": state.get("steps", 0) + 1}
        return {}

    def after_guard(state: State) -> str:
        return "plan" if state["action"]["type"] == "skip" else "act"

    async def act(state: State) -> dict:
        a = state["action"]
        res = await call_tool(a["tool"], a["args"])
        return {"obs": state.get("obs", []) + [{"tool": a["tool"], "args": a["args"], "result": res}], "steps": state.get("steps", 0) + 1}

    g = StateGraph(State)
    g.add_node("plan", plan)
    g.add_node("guard", guard)
    g.add_node("act", act)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", after_plan, {END: END, "guard": "guard"})
    g.add_conditional_edges("guard", after_guard, {"plan": "plan", "act": "act"})
    g.add_edge("act", "plan")
    return g.compile(checkpointer=InMemorySaver())


async def mcp_caller(client) -> tuple[ToolCaller, set[str]]:
    """Wrap a connected mcp.Client: returns (call_tool, names of tools the server exposes)."""
    names = {t.name for t in (await client.list_tools()).tools}

    async def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
        r = await client.call_tool(name, args)
        if r.is_error:
            return {"status": "error", "message": "".join(getattr(c, "text", "") for c in r.content)[:300]}
        return json.loads(r.content[0].text)

    return call, names


async def ask(graph, user: str, thread_id: str, approver: Callable[[dict], bool] | None = None) -> dict[str, Any]:
    """Run one customer message. If the graph pauses for approval, `approver(request)` decides; None means 'no human available' = decline."""
    cfg = {"configurable": {"thread_id": thread_id}}
    out = await graph.ainvoke({"user": user, "obs": [], "steps": 0}, cfg)
    approvals = []
    while "__interrupt__" in out:
        req = out["__interrupt__"][0].value
        ok = bool(approver(req)) if approver else False
        approvals.append({"request": req, "approved": ok})
        out = await graph.ainvoke(Command(resume={"approve": ok}), cfg)
    return {"answer": out["answer"], "obs": out.get("obs", []), "approvals": approvals}
