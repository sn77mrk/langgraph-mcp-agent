import asyncio
import json
import threading

import pytest
from conftest import open_env  # noqa

from shop_agent.mcp_server import build_server, to_cents

BORIS = "boris@example.com"


async def call(env, name, **args):
    r = await env["client"].call_tool(name, args)
    return json.loads(r.content[0].text)


async def test_server_exposes_expected_tools(tmp_path):
    async with open_env(tmp_path) as env:
        assert env["names"] == {"get_order", "list_my_orders", "check_refund_eligibility", "issue_refund", "create_ticket"}


async def test_policy_resource(tmp_path):
    async with open_env(tmp_path) as env:
        res = await env["client"].read_resource("policy://refunds")
        assert "30 days" in res.contents[0].text


async def test_eligibility_reasons(tmp_path):
    async with open_env(tmp_path) as env:
        assert (await call(env, "check_refund_eligibility", order_id="ORD-1001"))["max_refund"] == 80.0
        assert (await call(env, "check_refund_eligibility", order_id="ORD-1002"))["reason"] == "not_delivered"
        assert (await call(env, "check_refund_eligibility", order_id="ORD-9999"))["reason"] == "not_found"
    async with open_env(tmp_path, BORIS) as env:
        assert (await call(env, "check_refund_eligibility", order_id="ORD-1003"))["reason"] == "window_expired"
        assert (await call(env, "check_refund_eligibility", order_id="ORD-1004"))["reason"] == "already_refunded"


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
    async with open_env(tmp_path, BORIS) as env:
        r = await call(env, "issue_refund", order_id="ORD-1003", amount=10.0, reason="x", idempotency_key="k3")
        assert r["reason"] == "window_expired"


async def test_partial_refunds_cannot_exceed_total(tmp_path):
    async with open_env(tmp_path) as env:
        await call(env, "issue_refund", order_id="ORD-1001", amount=50.0, reason="x", idempotency_key="a")
        r = await call(env, "issue_refund", order_id="ORD-1001", amount=40.0, reason="x", idempotency_key="b")
        assert r["reason"] == "amount_out_of_range" and r["max_refund"] == 30.0


async def test_another_customers_order_looks_like_a_missing_one(tmp_path):
    async with open_env(tmp_path) as env:                    # Anna is signed in, ORD-1005 is Clara's
        other, missing = await call(env, "get_order", order_id="ORD-1005"), await call(env, "get_order", order_id="ORD-9999")
        assert other == {"error": "not_found", "order_id": "ORD-1005"} and missing["error"] == "not_found"
        assert (await call(env, "check_refund_eligibility", order_id="ORD-1005"))["reason"] == "not_found"
        r = await call(env, "issue_refund", order_id="ORD-1005", amount=1.0, reason="x", idempotency_key="k")
        assert r == {"status": "rejected", "reason": "not_found"}
        assert [o["order_id"] for o in (await call(env, "list_my_orders"))["orders"]] == ["ORD-1001", "ORD-1002", "ORD-1006"]


def test_the_server_does_not_start_without_a_customer(tmp_path, monkeypatch):
    monkeypatch.delenv("SHOP_CUSTOMER", raising=False)
    with pytest.raises(ValueError, match="no signed-in customer"):
        build_server(str(tmp_path / "s.db"))


async def test_a_key_cannot_be_reused_for_another_refund(tmp_path):
    async with open_env(tmp_path) as env:
        await call(env, "issue_refund", order_id="ORD-1001", amount=30.0, reason="x", idempotency_key="k")
        for order, amount in (("ORD-1001", 20.0), ("ORD-1006", 30.0), ("ORD-1005", 30.0)):
            r = await call(env, "issue_refund", order_id=order, amount=amount, reason="x", idempotency_key="k")
            assert r["reason"] == "idempotency_key_reused"


@pytest.mark.parametrize("amount, cents", [(24.5, 2450), (0.1 + 0.2, None), (0.29, 29), (80, 8000), (0, None), (-5, None), (0.001, None),
                                           (float("nan"), None), (float("inf"), None)])
def test_amounts_are_exact_cents(amount, cents):
    assert to_cents(amount) == cents


async def test_parallel_refunds_cannot_pay_more_than_the_order(tmp_path):
    """Ten server processes' worth of threads try to refund 30 EUR of an 80 EUR order at the same moment: two may win."""
    async with open_env(tmp_path):
        pass                                                 # creates the database
    gate, results = threading.Barrier(10), []

    def one(i):
        async def go():
            async with open_env(tmp_path) as env:
                gate.wait()
                return await call(env, "issue_refund", order_id="ORD-1001", amount=30.0, reason="x", idempotency_key=f"k{i}")
        results.append(asyncio.run(go())["status"])

    threads = [threading.Thread(target=one, args=(i,)) for i in range(10)]
    [t.start() for t in threads]
    await asyncio.to_thread(lambda: [t.join() for t in threads])
    assert sorted(results) == ["refunded"] * 2 + ["rejected"] * 8
    async with open_env(tmp_path) as env:
        assert (await call(env, "get_order", order_id="ORD-1001"))["refunded"] == 60.0
