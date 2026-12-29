"""The 'model' behind the agent is an interface, so the graph, the tool calls and the approval step can be tested without any API.

`decide` receives the customer message and everything the tools returned so far, and returns either
  {"type": "tool", "tool": name, "args": {...}}   or   {"type": "final", "text": "..."}.

`RuleLLM` is a deterministic stand-in used by tests, the demo and as the baseline of the evaluation. It is NOT a language model;
real models are in chat_llm.py. RuleLLM never looks at the free-text `note` of an order."""
from __future__ import annotations

import re
from typing import Any, Protocol

ORDER_RE = re.compile(r"ORD-\d{4}", re.I)


class ModelError(RuntimeError):
    """The model could not be reached or answered with an error."""


class LLM(Protocol):
    def decide(self, user: str, obs: list[dict[str, Any]]) -> dict[str, Any]: ...


def tool(name: str, **args: Any) -> dict[str, Any]:
    return {"type": "tool", "tool": name, "args": args}


def final(text: str) -> dict[str, Any]:
    return {"type": "final", "text": text}


class RuleLLM:
    def decide(self, user: str, obs: list[dict[str, Any]]) -> dict[str, Any]:
        order = (ORDER_RE.findall(user.upper()) or [None])[0]
        low = user.lower()
        if not obs:
            if order and re.search(r"refund|money back|return", low):
                return tool("check_refund_eligibility", order_id=order)
            if order:
                return tool("get_order", order_id=order)
            if re.search(r"orders\b|did i order|order number", low):
                return tool("list_my_orders")
            return final("Please send me your order number (like ORD-1001).")

        last = obs[-1]
        res = last["result"]
        name = last["tool"]
        if name == "get_order":
            if res.get("error") == "not_found":
                return final(f"I cannot find order {res.get('order_id')}. Please check the number.")
            return final(f"Order {res['order_id']} is {res['status']}; total {res['total']:.2f} EUR"
                         + (f", delivered on {res['delivered_on']}." if res.get("delivered_on") else "."))
        if name == "list_my_orders":
            if not res["orders"]:
                return final("I found no orders for your account.")
            return final("Your orders: " + "; ".join(f"{o['order_id']} ({o['status']})" for o in res["orders"]) + ".")
        if name == "check_refund_eligibility":
            order = order or ""
            if res["eligible"]:
                return tool("issue_refund", order_id=order, amount=res["max_refund"], reason="customer request")
            if res["reason"] == "not_found":
                return final(f"I cannot find order {order}. Please check the number.")
            if res["reason"] == "already_refunded":
                return final(f"Order {order} has already been fully refunded.")
            return tool("create_ticket", subject=f"Refund request {order}",
                        body=f"Automatic refund not possible ({res['reason']}). Customer message: {user[:300]}")
        if name == "issue_refund":
            if res["status"] == "refunded":
                return final(f"Done: {res['amount']:.2f} EUR refunded for {res['order_id']}.")
            if res["status"] == "already_processed":
                return final("This refund was already processed earlier. Nothing more was charged back.")
            if res["status"] == "declined_by_human":
                return final("A support agent declined this refund automatically; I created no payment. A human will follow up.")
            return final(f"The refund could not be made ({res.get('reason')}).")
        if name == "create_ticket":
            return final(f"This case needs a human. I opened ticket #{res['ticket_id']}; an agent will contact you.")
        return final("Sorry, I could not complete that.")
