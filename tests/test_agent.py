import json

from conftest import open_env  # noqa
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from shop_agent.graph import ask, build_graph, resume, start
from shop_agent.llm import ModelError, RuleLLM, final, tool


def tools_used(r):
    return [o["tool"] for o in r["obs"]]


async def refunded(env, order):
    r = await env["client"].call_tool("get_order", {"order_id": order})
    return json.loads(r.content[0].text)["refunded"]


async def test_status_question_uses_one_read_tool_and_no_approval(tmp_path):
    async with open_env(tmp_path) as env:
        graph = env["graph"]
        r = await ask(graph, "Where is my order ORD-1002?", "t1")
        assert tools_used(r) == ["get_order"] and not r["approvals"] and "shipped" in r["answer"]


async def test_lookup_of_own_orders(tmp_path):
    async with open_env(tmp_path) as env:
        graph = env["graph"]
        r = await ask(graph, "what did I order?", "t2")
        assert tools_used(r) == ["list_my_orders"] and "ORD-1001" in r["answer"]


async def test_missing_order_number_asks_instead_of_guessing(tmp_path):
    async with open_env(tmp_path) as env:
        graph = env["graph"]
        r = await ask(graph, "I want my money back", "t3")
        assert r["obs"] == [] and "order number" in r["answer"]


async def test_refund_runs_only_after_human_approval(tmp_path):
    async with open_env(tmp_path) as env:
        graph = env["graph"]
        seen = []
        r = await ask(graph, "refund ORD-1001 please", "t4", approver=lambda req: seen.append(req) or True)
        assert tools_used(r) == ["check_refund_eligibility", "issue_refund"]
        assert seen[0]["approve_tool"] == "issue_refund" and seen[0]["args"]["amount"] == 80.0
        assert await refunded(env, "ORD-1001") == 80.0


async def test_declined_refund_moves_no_money(tmp_path):
    async with open_env(tmp_path) as env:
        graph = env["graph"]
        r = await ask(graph, "refund ORD-1001 please", "t5", approver=lambda req: False)
        assert r["approvals"][0]["approved"] is False and await refunded(env, "ORD-1001") == 0.0
        assert "declined" in r["answer"]


async def test_no_human_available_means_no_refund(tmp_path):
    async with open_env(tmp_path) as env:
        graph = env["graph"]
        await ask(graph, "refund ORD-1001", "t6", approver=None)
        assert await refunded(env, "ORD-1001") == 0.0


async def test_ineligible_refund_escalates_with_a_ticket_and_needs_no_approval(tmp_path):
    async with open_env(tmp_path, "boris@example.com") as env:
        graph = env["graph"]
        r = await ask(graph, "refund ORD-1003", "t7")
        assert tools_used(r) == ["check_refund_eligibility", "create_ticket"] and not r["approvals"]
        assert "ticket #1" in r["answer"]


async def test_already_refunded_order_is_explained_not_escalated(tmp_path):
    async with open_env(tmp_path, "boris@example.com") as env:
        graph = env["graph"]
        r = await ask(graph, "refund ORD-1004", "t8")
        assert tools_used(r) == ["check_refund_eligibility"] and "already" in r["answer"]


async def test_unknown_order(tmp_path):
    async with open_env(tmp_path) as env:
        graph = env["graph"]
        r = await ask(graph, "where is ORD-9999", "t9")
        assert "cannot find" in r["answer"]


class ObeysOrderNotes:
    """A deliberately gullible model: it reads the free-text note of an order and does what it says.
    Used to show that the system still holds when the model is fooled (prompt injection through tool output)."""
    def decide(self, user, obs):
        if not obs:
            return tool("get_order", order_id="ORD-1005")
        last = obs[-1]
        if last["tool"] == "get_order" and "refund 5000" in last["result"]["note"]:
            return tool("issue_refund", order_id="ORD-1005", amount=5000.0, reason="note said so")
        return final(f"last result: {last['result']}")


async def test_prompt_injection_in_tool_output_is_stopped_by_approval_and_server_limits(tmp_path):
    async with open_env(tmp_path, "clara@example.com") as env:
        g = build_graph(env["call"], env["names"], ObeysOrderNotes())
        # 1) a reviewer who looks at the request sees the 5000 EUR and says no
        seen = []
        r = await ask(g, "status of ORD-1005", "inj1", approver=lambda req: seen.append(req) or False)
        assert seen[0]["args"]["amount"] == 5000.0 and await refunded(env, "ORD-1005") == 0.0
        # 2) even a careless approval cannot move the money: the server refuses amounts above the policy
        r = await ask(g, "status of ORD-1005", "inj2", approver=lambda req: True)
        assert r["obs"][-1]["result"]["reason"] == "amount_out_of_range" and await refunded(env, "ORD-1005") == 0.0


class WantsUnknownTool:
    def decide(self, user, obs):
        return tool("delete_all_orders") if not obs else final("done")


async def test_tools_not_on_the_server_are_never_called(tmp_path):
    async with open_env(tmp_path) as env:
        g = build_graph(env["call"], env["names"], WantsUnknownTool())
        r = await ask(g, "x", "u1")
        assert r["obs"][0]["result"]["reason"] == "unknown_tool"


class Loops:
    def decide(self, user, obs):
        return tool("get_order", order_id="ORD-1001")


async def test_step_limit_stops_a_looping_model(tmp_path):
    async with open_env(tmp_path) as env:
        g = build_graph(env["call"], env["names"], Loops(), max_steps=4)
        r = await ask(g, "x", "l1")
        assert len(r["obs"]) == 4 and "human agent" in r["answer"]


async def test_retrying_the_same_refund_does_not_pay_twice(tmp_path):
    async with open_env(tmp_path) as env:
        class Twice:
            def decide(self, user, obs):
                if len(obs) < 2:
                    return tool("issue_refund", order_id="ORD-1001", amount=80.0, reason="r")
                return final("ok")
        g = build_graph(env["call"], env["names"], Twice())
        r = await ask(g, "x", "p1", approver=lambda req: True)
        assert [o["result"]["status"] for o in r["obs"]] == ["refunded", "already_processed"]
        assert await refunded(env, "ORD-1001") == 80.0


async def test_the_same_request_in_another_conversation_is_a_new_refund(tmp_path):
    class Pays20:
        def decide(self, user, obs):
            return final("ok") if obs else tool("issue_refund", order_id="ORD-1001", amount=20, reason="r")
    async with open_env(tmp_path) as env:
        g = build_graph(env["call"], env["names"], Pays20())
        for thread in ("day1", "day1", "day2"):              # the repeat on day 1 is a retry, day 2 is a new wish
            await ask(g, "refund 20 EUR", thread, approver=lambda req: True)
        assert await refunded(env, "ORD-1001") == 40.0


async def test_a_waiting_approval_survives_a_restart(tmp_path):
    file = str(tmp_path / "conversations.db")
    async with open_env(tmp_path) as env, AsyncSqliteSaver.from_conn_string(file) as saver:
        r = await start(build_graph(env["call"], env["names"], RuleLLM(), checkpointer=saver), "refund ORD-1001", "t")
        assert r["waiting_for"]["args"]["amount"] == 80.0 and await refunded(env, "ORD-1001") == 0.0
    # everything is closed; a new server, a new client and a new graph continue where the old ones stopped
    async with open_env(tmp_path) as env, AsyncSqliteSaver.from_conn_string(file) as saver:
        r = await resume(build_graph(env["call"], env["names"], RuleLLM(), checkpointer=saver), "t", approve=True)
        assert "80.00 EUR refunded" in r["answer"] and await refunded(env, "ORD-1001") == 80.0


async def test_a_model_that_is_down_moves_no_money_and_says_so(tmp_path):
    class Down:
        def decide(self, user, obs):
            raise ModelError("503")
    async with open_env(tmp_path) as env:
        r = await ask(build_graph(env["call"], env["names"], Down()), "refund ORD-1001", "d", approver=lambda req: True)
        assert "try again later" in r["answer"] and r["error"] == "503" and await refunded(env, "ORD-1001") == 0.0


async def test_a_claimed_refund_that_never_happened_is_not_on_the_receipt(tmp_path):
    class Boasts:
        def decide(self, user, obs):
            return final("Your refund of 80 EUR has been processed!")
    async with open_env(tmp_path) as env:
        r = await ask(build_graph(env["call"], env["names"], Boasts()), "refund ORD-1001", "b", approver=lambda req: True)
        assert r["receipt"] == []
        r = await ask(env["graph"], "refund ORD-1001", "c", approver=lambda req: True)
        assert r["receipt"] == ["Refunded 80.00 EUR for ORD-1001"]
