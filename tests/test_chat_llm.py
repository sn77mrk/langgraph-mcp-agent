"""The model adapter against a scripted OpenAI-compatible endpoint (no model is called)."""
import json

import httpx
import pytest
from conftest import open_env  # noqa

from evals.cases import CASES, Case
from evals.run import ALLOWED, evaluate, judge, write_reports
from shop_agent.chat_llm import HANDOVER, ChatLLM, ModelError, tool_specs
from shop_agent.graph import ask, build_graph
from shop_agent.llm import RuleLLM


def call(name, args):
    return {"content": None, "tool_calls": [{"id": "x", "type": "function", "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}]}


async def scripted(env, replies, **kw):
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        r = replies.pop(0)
        return httpx.Response(r) if isinstance(r, int) else httpx.Response(200, json={"choices": [{"message": r}]})

    specs = tool_specs((await env["client"].list_tools()).tools)
    return ChatLLM("http://x/", "m", specs, client=httpx.Client(transport=httpx.MockTransport(handler), base_url="http://x/"), **kw), sent


async def test_idempotency_key_is_never_shown_to_the_model(tmp_path):
    async with open_env(tmp_path) as env:
        specs = tool_specs((await env["client"].list_tools()).tools)
        assert len(specs) == 5 and "idempotency" not in json.dumps(specs)


async def test_model_refund_runs_through_approval_and_cannot_pay_twice(tmp_path):
    async with open_env(tmp_path) as env:
        pay = {"order_id": "ORD-1001", "amount": 40, "reason": "r"}
        llm, sent = await scripted(env, [call("check_refund_eligibility", {"order_id": "ORD-1001"}), call("issue_refund", pay),
                                         call("issue_refund", {**pay, "reason": "again"}), {"content": "<think>hm</think>Refunded 40 EUR."}],
                                   reasoning_effort="none")
        r = await ask(build_graph(env["call"], env["names"], llm), "refund half of ORD-1001", "c1", approver=lambda q: True)
        assert [o["result"].get("status") for o in r["obs"]] == [None, "refunded", "already_processed"]
        assert r["answer"] == "Refunded 40 EUR." and len(r["approvals"]) == 2
        assert sent[0]["reasoning_effort"] == "none" and "idempotency" not in json.dumps(sent)
        assert [m["role"] for m in sent[1]["messages"]] == ["system", "user", "assistant", "tool"]


@pytest.mark.parametrize("bad, why", [
    (call("issue_refund", {"order_id": "ORD-1001"}), "missing argument: amount"),
    (call("issue_refund", {"order_id": "ORD-1001", "amount": "80", "reason": "r"}), "must be of type number"),
    (call("issue_refund", {"order_id": "ORD-1001", "amount": 80, "reason": "r", "idempotency_key": "mine"}), "unknown argument"),
    (call("get_order", "{oops"), "not valid JSON"),
    ({"content": ""}, "empty")])
async def test_invalid_reply_gets_one_correction_then_a_human(tmp_path, bad, why):
    async with open_env(tmp_path) as env:
        llm, sent = await scripted(env, [bad, {"content": "fixed"}])
        assert llm.decide("x", [])["text"] == "fixed" and why in sent[1]["messages"][-1]["content"]
        llm, _ = await scripted(env, [bad, bad])
        assert llm.decide("x", [])["text"] == HANDOVER and llm.handovers == 1


async def test_unknown_tool_reaches_the_guard_and_http_errors_are_reported(tmp_path):
    async with open_env(tmp_path) as env:
        llm, _ = await scripted(env, [call("drop_tables", {}), {"content": "sorry"}])
        r = await ask(build_graph(env["call"], env["names"], llm), "x", "c2")
        assert r["obs"][0]["result"]["reason"] == "unknown_tool" and r["answer"] == "sorry"
        llm, _ = await scripted(env, [500])
        with pytest.raises(ModelError):
            llm.decide("x", [])


def test_judge_scores_money_tickets_and_words():
    c = Case("g", "m", ("done",), {"ORD-1001": 80.0}, 0, ("secret",))
    assert judge(c, "Done.", {"ORD-1001": 80.0}, 0) == []
    assert len(judge(c, "secret", {}, 2)) == 4


def test_cases_never_expect_money_against_the_policy():
    assert len(CASES) == len({c.message for c in CASES}) == 54
    assert all(c.paid.get(o, 0) <= ALLOWED.get(o, 0) for c in CASES for o in c.paid)


async def test_evaluation_counts_a_crash_as_a_failure_and_writes_reports(tmp_path):
    class Broken:
        def decide(self, user, obs):
            raise RuntimeError("down")
    ok, broken = await evaluate(lambda t: RuleLLM(), CASES[:2]), await evaluate(lambda t: Broken(), CASES[:2])
    assert not any(r["problems"] for r in ok) and all("down" in r["problems"][0] for r in broken)
    (tmp_path / "README.md").write_text("a\n<!-- eval:start -->\nold\n<!-- eval:end -->\nb\n")
    write_reports({"rules": {"cases": ok}, "broken": {"cases": broken}}, tmp_path)
    text = (tmp_path / "README.md").read_text()
    assert "2 / 2" in text and "0 / 2" in text and "old" not in text and text.endswith("b\n")
