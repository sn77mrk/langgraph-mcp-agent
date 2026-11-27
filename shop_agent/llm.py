"""The 'model' behind the agent is an interface, so the graph, the tool calls and the approval step can be tested without any API.

`decide` receives the customer message and everything the tools returned so far, and returns either
  {"type": "tool", "tool": name, "args": {...}}   or   {"type": "final", "text": "..."}.

`RuleLLM` is a deterministic stand-in used by tests and the demo. It is NOT a language model. A real model would be another class
with the same `decide` method (for example one that asks an LLM to choose the next tool); no real model is wired in or tested here.
Tool results are only ever read as data: RuleLLM never looks at the free-text `note` of an order."""
from __future__ import annotations
import hashlib
import re
from typing import Any, Protocol

ORDER_RE = re.compile(r"ORD-\d{4}")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


class LLM(Protocol):
    def decide(self, user: str, obs: list[dict[str, Any]]) -> dict[str, Any]: ...


def tool(name: str, **args: Any) -> dict[str, Any]:
    return {"type": "tool", "tool": name, "args": args}


def final(text: str) -> dict[str, Any]:
    return {"type": "final", "text": text}


class RuleLLM:
    def decide(self, user: str, obs: list[dict[str, Any]]) -> dict[str, Any]:
        order = (ORDER_RE.findall(user) or [None])[0]
        email = (EMAIL_RE.findall(user) or [None])[0]
        low = user.lower()
        if not obs:
            if order and re.search(r"refund|money back|return", low):
                return tool("check_refund_eligibility", order_id=order)
            if order:
                return tool("get_order", order_id=order)
            if email:
                return tool("list_customer_orders", email=email)
            return final("Please send me your order number (like ORD-1001) or the email you ordered with.")

        last = obs[-1]
        res = last["result"]
        name = last["tool"]
        if name == "get_order":
            if res.get("error") == "not_found":
                return final(f"I cannot find order {res.get('order_id')}. Please check the number.")
            # second step of an escalation: we only needed the customer's email for the ticket
            if any(o["tool"] == "check_refund_eligibility" for o in obs):
                return tool("create_ticket", email=res["email"], subject=f"Refund request {res['order_id']}",
                            body=f"Automatic refund not possible ({obs[0]['result'].get('reason')}). Customer message: {user[:300]}")
            return final(f"Order {res['order_id']} is {res['status']}; total {res['total']:.2f} EUR"
                         + (f", delivered on {res['delivered_on']}." if res.get("delivered_on") else "."))
        if name == "list_customer_orders":
            if not res["orders"]:
                return final("I found no orders for that email.")
            return final("Your orders: " + "; ".join(f"{o['order_id']} ({o['status']})" for o in res["orders"]) + ".")
        if name == "check_refund_eligibility":
            order = order or ""
            if res["eligible"]:
                key = f"{order}:{hashlib.sha1(user.encode()).hexdigest()[:8]}"
                return tool("issue_refund", order_id=order, amount=res["max_refund"], reason="customer request", idempotency_key=key)
            if res["reason"] == "not_found":
                return final(f"I cannot find order {order}. Please check the number.")
            if res["reason"] == "already_refunded":
                return final(f"Order {order} has already been fully refunded.")
            return tool("get_order", order_id=order)  # need the email, then a ticket for a human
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
