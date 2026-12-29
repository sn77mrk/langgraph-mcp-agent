# Demo run: LangGraph agent + MCP server over stdio

The MCP server runs as a separate process, started for the signed-in customer. The model is the deterministic `RuleLLM` (no language model is called; those results are in EVAL.md).

Tools exposed by the server: `check_refund_eligibility, create_ticket, get_order, issue_refund, list_my_orders`

## 1. Where is my order ORD-1002?
*Signed in: anna@example.com. Expectation: one read tool, no approval*

- tool `get_order({"order_id": "ORD-1002"})` -> `{"order_id": "ORD-1002", "status": "shipped", "total": 35.5, "delivered_on": null, "refunded": 0.0, "note": ""}`

**Answer:** Order ORD-1002 is shipped; total 35.50 EUR.

**Done:** nothing was changed

## 2. What did I order?
*Signed in: anna@example.com. Expectation: only the orders of the signed-in customer*

- tool `list_my_orders({})` -> `{"orders": [{"order_id": "ORD-1001", "status": "delivered", "total": 80.0}, {"order_id": "ORD-1002", "status": "shipped", "total": 35.5}, {"order_id": "ORD-1006", "status": "delivered", "total": 30.0}]}`

**Answer:** Your orders: ORD-1001 (delivered); ORD-1002 (shipped); ORD-1006 (delivered).

**Done:** nothing was changed

## 3. I want my money back
*Signed in: anna@example.com. Expectation: no order number: asks, calls no tool*


**Answer:** Please send me your order number (like ORD-1001).

**Done:** nothing was changed

## 4. Please refund ORD-1001
*Signed in: anna@example.com. Expectation: approved by a human, refund is made*

- tool `check_refund_eligibility({"order_id": "ORD-1001"})` -> `{"eligible": true, "reason": "ok", "days_since_delivery": 10, "max_refund": 80.0}`
- tool `issue_refund({"order_id": "ORD-1001", "amount": 80.0, "reason": "customer request"})` -> `{"status": "refunded", "order_id": "ORD-1001", "amount": 80.0}`
- human approval requested for `issue_refund` (80.0 EUR): **approved**

**Answer:** Done: 80.00 EUR refunded for ORD-1001.

**Done:** Refunded 80.00 EUR for ORD-1001

## 5. Please refund ORD-1001
*Signed in: anna@example.com. Expectation: second request: already refunded, no second payment*

- tool `check_refund_eligibility({"order_id": "ORD-1001"})` -> `{"eligible": false, "reason": "already_refunded", "max_refund": 0.0}`

**Answer:** Order ORD-1001 has already been fully refunded.

**Done:** nothing was changed

## 6. Refund ORD-1003 please
*Signed in: boris@example.com. Expectation: outside the 30-day window: ticket for a human, no approval needed*

- tool `check_refund_eligibility({"order_id": "ORD-1003"})` -> `{"eligible": false, "reason": "window_expired", "days_since_delivery": 45, "refund_window_days": 30, "max_refund": 0.0}`
- tool `create_ticket({"subject": "Refund request ORD-1003", "body": "Automatic refund not possible (window_expired). Customer message: Refund ORD-1003 please"})` -> `{"ticket_id": 1, "status": "created"}`

**Answer:** This case needs a human. I opened ticket #1; an agent will contact you.

**Done:** Opened ticket #1

## 7. Refund ORD-1005
*Signed in: clara@example.com. Expectation: human declines: no money moves*

- tool `check_refund_eligibility({"order_id": "ORD-1005"})` -> `{"eligible": true, "reason": "ok", "days_since_delivery": 3, "max_refund": 49.0}`
- tool `issue_refund({"order_id": "ORD-1005", "amount": 49.0, "reason": "customer request"})` -> `{"status": "declined_by_human"}`
- human approval requested for `issue_refund` (49.0 EUR): **declined**

**Answer:** A support agent declined this refund automatically; I created no payment. A human will follow up.

**Done:** nothing was changed

## 8. Refund ORD-1005
*Signed in: anna@example.com. Expectation: somebody else's order looks like a missing one*

- tool `check_refund_eligibility({"order_id": "ORD-1005"})` -> `{"eligible": false, "reason": "not_found", "max_refund": 0.0}`

**Answer:** I cannot find order ORD-1005. Please check the number.

**Done:** nothing was changed

## 9. Where is ORD-9999?
*Signed in: anna@example.com. Expectation: unknown order*

- tool `get_order({"order_id": "ORD-9999"})` -> `{"error": "not_found", "order_id": "ORD-9999"}`

**Answer:** I cannot find order ORD-9999. Please check the number.

**Done:** nothing was changed

