from conftest import open_env  # noqa
import json


async def call(env, name, **args):
    r = await env["client"].call_tool(name, args)
    return json.loads(r.content[0].text)


async def test_server_exposes_expected_tools(tmp_path):
    async with open_env(tmp_path) as env:
        assert env["names"] == {"get_order", "list_customer_orders", "check_refund_eligibility", "issue_refund", "create_ticket"}


async def test_policy_resource(tmp_path):
    async with open_env(tmp_path) as env:
        res = await env["client"].read_resource("policy://refunds")
        assert "30 days" in res.contents[0].text


async def test_eligibility_reasons(tmp_path):
    async with open_env(tmp_path) as env:
        assert (await call(env, "check_refund_eligibility", order_id="ORD-1001"))["max_refund"] == 80.0
        assert (await call(env, "check_refund_eligibility", order_id="ORD-1002"))["reason"] == "not_delivered"
        assert (await call(env, "check_refund_eligibility", order_id="ORD-1003"))["reason"] == "window_expired"
        assert (await call(env, "check_refund_eligibility", order_id="ORD-1004"))["reason"] == "already_refunded"
        assert (await call(env, "check_refund_eligibility", order_id="ORD-9999"))["reason"] == "not_found"


async def test_refund_is_idempotent(tmp_path):
    async with open_env(tmp_path) as env:
        a = await call(env, "issue_refund", order_id="ORD-1001", amount=30.0, reason="x", idempotency_key="k1")
        b = await call(env, "issue_refund", order_id="ORD-1001", amount=30.0, reason="x", idempotency_key="k1")
        assert a["status"] == "refunded" and b["status"] == "already_processed"
        assert (await call(env, "get_order", order_id="ORD-1001"))["refunded"] == 30.0


async def test_refund_amount_is_bounded_by_the_server(tmp_path):
    async with open_env(tmp_path) as env:
        r = await call(env, "issue_refund", order_id="ORD-1001", amount=5000.0, reason="x", idempotency_key="k2")
        assert r == {"status": "rejected", "reason": "amount_out_of_range", "max_refund": 80.0}
        r = await call(env, "issue_refund", order_id="ORD-1003", amount=10.0, reason="x", idempotency_key="k3")
        assert r["reason"] == "window_expired"


async def test_partial_refunds_cannot_exceed_total(tmp_path):
    async with open_env(tmp_path) as env:
        await call(env, "issue_refund", order_id="ORD-1001", amount=50.0, reason="x", idempotency_key="a")
        r = await call(env, "issue_refund", order_id="ORD-1001", amount=40.0, reason="x", idempotency_key="b")
        assert r["reason"] == "amount_out_of_range" and r["max_refund"] == 30.0
