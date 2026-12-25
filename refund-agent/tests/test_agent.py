import asyncio
import json
import pytest
from app import agent, orders, tools


@pytest.fixture(autouse=True)
def fresh_orders():
    orders.reset()


def test_eligibility_rules():
    assert tools.eligibility("TOM-1001", "damaged")["eligible"]
    assert tools.eligibility("TOM-1006", "wrong_item")["eligible"]  # exactly 7 days is still allowed
    assert not tools.eligibility("TOM-1002", "damaged")["eligible"]  # delivered 10 days ago
    assert not tools.eligibility("TOM-1003", "changed_mind")["eligible"]
    assert not tools.eligibility("TOM-1004", "damaged")["eligible"]  # not delivered yet
    assert not tools.eligibility("TOM-1008", "damaged")["eligible"]  # already refunded
    assert not tools.eligibility("TOM-9999", "damaged")["eligible"]


def test_refund_is_enforced_in_code():
    assert "error" in tools.issue_refund("TOM-1001", 99999, "damaged")  # more than the order total
    assert "error" in tools.issue_refund("TOM-1002", 100, "damaged")  # not eligible
    first = tools.issue_refund("TOM-1001", 549, "damaged")
    assert first["refund_id"].startswith("RF-")
    assert "error" in tools.issue_refund("TOM-1001", 549, "damaged")  # no double refund


def test_bad_tool_calls_do_not_crash():
    assert "error" in tools.execute("get_order", {})
    assert "error" in tools.execute("drop_database", {})


def scripted(steps):
    """A fake gateway that answers with the given assistant messages, one per call."""
    seen = []

    async def chat(messages):
        seen.append(json.loads(json.dumps(messages)))
        return steps[min(len(seen), len(steps)) - 1], "fake"
    return chat, seen


def call(name, arguments, call_id="c1"):
    return {"role": "assistant", "content": None, "reasoning": "thinking",
            "tool_calls": [{"id": call_id, "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)}}]}


async def prompt():
    return "system text", 3


def test_agent_refunds_a_damaged_order():
    chat, seen = scripted([
        call("get_order", {"order_id": "TOM-1001"}),
        call("check_refund_eligibility", {"order_id": "TOM-1001", "reason": "damaged"}),
        call("issue_refund", {"order_id": "TOM-1001", "amount_inr": 549, "reason": "damaged"}),
        {"role": "assistant", "content": "Refund done."}])
    result = asyncio.run(agent.run("pizza damaged TOM-1001", chat, prompt))
    assert result["reply"] == "Refund done." and result["prompt_version"] == 3
    assert [a["tool"] for a in result["actions"]] == ["get_order", "check_refund_eligibility", "issue_refund"]
    assert result["actions"][0]["result"]["customer_phone"] == "[hidden]"
    assert orders.orders["TOM-1001"]["refund"]["amount_inr"] == 549
    assistant = [m for m in seen[-1] if m["role"] == "assistant"][0]
    assert "reasoning" not in assistant  # extra provider fields are not sent back


def test_agent_cannot_be_talked_into_an_illegal_refund():
    chat, _ = scripted([call("issue_refund", {"order_id": "TOM-1002", "amount_inr": 720, "reason": "damaged"}),
                        {"role": "assistant", "content": "Sorry, not possible."}])
    asyncio.run(agent.run("refund me now", chat, prompt))
    assert orders.orders["TOM-1002"]["refund"] is None


def test_agent_escalates_when_it_loops():
    chat, _ = scripted([call("get_order", {"order_id": "TOM-1001"})])  # never finishes
    result = asyncio.run(agent.run("hello", chat, prompt))
    assert result["actions"][-1]["tool"] == "escalate_to_human" and len(orders.tickets) == 1


def test_reset_restores_the_demo_orders():
    from fastapi.testclient import TestClient
    from app.main import app
    tools.issue_refund("TOM-1001", 549, "damaged")
    assert orders.orders["TOM-1001"]["refund"] is not None
    assert TestClient(app).post("/reset").json() == {"status": "reset"}
    assert orders.orders["TOM-1001"]["refund"] is None and orders.orders["TOM-1008"]["refund"] is not None


def test_page_and_assets_are_served():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    assert "Tomato Refund Agent" in client.get("/").text and client.get("/ui/ui.css").status_code == 200
    assert client.get("/ui/main.py").status_code == 404
