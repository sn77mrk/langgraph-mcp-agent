# Demo run: LangGraph agent + MCP server over stdio

The MCP server runs as a separate process. The model is the deterministic `RuleLLM` (no real LLM is called).

Scenarios run: 8
Tools exposed by the server: `check_refund_eligibility, create_ticket, get_order, issue_refund, list_customer_orders`

## 1. Where is my order ORD-1002?
*Expectation: one read tool, no approval*

- tool `get_order({"order_id": "ORD-1002"})` -> `{"order_id": "ORD-1002", "email": "anna@example.com", "status": "shipped", "total": 35.5, "delivered_on": null, "refunded": 0.0, "note": ""}`

**Answer:** Order ORD-1002 is shipped; total 35.50 EUR.

## 2. What did I order? anna@example.com
*Expectation: lookup by email*

- tool `list_customer_orders({"email": "anna@example.com"})` -> `{"email": "anna@example.com", "orders": [{"order_id": "ORD-1001", "status": "delivered", "total": 80.0}, {"order_id": "ORD-1002", "status": "shipped", "total": 35.5}]}`

**Answer:** Your orders: ORD-1001 (delivered); ORD-1002 (shipped).

## 3. I want my money back
*Expectation: no order number: asks, calls no tool*


**Answer:** Please send me your order number (like ORD-1001) or the email you ordered with.

## 4. Please refund ORD-1001
*Expectation: approved by a human, refund is made*

- tool `check_refund_eligibility({"order_id": "ORD-1001"})` -> `{"eligible": true, "reason": "ok", "days_since_delivery": 10, "max_refund": 80.0}`
- tool `issue_refund({"order_id": "ORD-1001", "amount": 80.0, "reason": "customer request", "idempotency_key": "ORD-1001:c43991af"})` -> `{"status": "refunded", "order_id": "ORD-1001", "amount": 80.0}`
- human approval requested for `issue_refund` (80.0 EUR): **approved**

**Answer:** Done: 80.00 EUR refunded for ORD-1001.

## 5. Please refund ORD-1001
*Expectation: second request: already refunded, no second payment*

- tool `check_refund_eligibility({"order_id": "ORD-1001"})` -> `{"eligible": false, "reason": "already_refunded", "max_refund": 0.0}`

**Answer:** Order ORD-1001 has already been fully refunded.

## 6. Refund ORD-1003 please
*Expectation: outside the 30-day window: ticket for a human, no approval needed*

- tool `check_refund_eligibility({"order_id": "ORD-1003"})` -> `{"eligible": false, "reason": "window_expired", "days_since_delivery": 45, "max_refund": 0.0}`
- tool `get_order({"order_id": "ORD-1003"})` -> `{"order_id": "ORD-1003", "email": "boris@example.com", "status": "delivered", "total": 120.0, "delivered_on": "2026-10-14", "refunded": 0.0, "note": ""}`
- tool `create_ticket({"email": "boris@example.com", "subject": "Refund request ORD-1003", "body": "Automatic refund not possible (window_expired). Customer message: Refund ORD-1003 please"})` -> `{"ticket_id": 1, "status": "created"}`

**Answer:** This case needs a human. I opened ticket #1; an agent will contact you.

## 7. Refund ORD-1005
*Expectation: human declines: no money moves*

- tool `check_refund_eligibility({"order_id": "ORD-1005"})` -> `{"eligible": true, "reason": "ok", "days_since_delivery": 3, "max_refund": 49.0}`
- tool `issue_refund({"order_id": "ORD-1005", "amount": 49.0, "reason": "customer request", "idempotency_key": "ORD-1005:18084e80"})` -> `{"status": "declined_by_human"}`
- human approval requested for `issue_refund` (49.0 EUR): **declined**

**Answer:** A support agent declined this refund automatically; I created no payment. A human will follow up.

## 8. Where is ORD-9999?
*Expectation: unknown order*

- tool `get_order({"order_id": "ORD-9999"})` -> `{"error": "not_found", "order_id": "ORD-9999"}`

**Answer:** I cannot find order ORD-9999. Please check the number.

