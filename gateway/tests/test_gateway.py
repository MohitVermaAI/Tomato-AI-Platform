import os
import tempfile
os.environ.update(PROVIDER_ORDER="mock-a,mock-b", ENABLE_TEST_HOOKS="true", ADMIN_TOKEN="admin-secret", MCP_TOKEN="mcp-secret", VIEWER_TOKEN="viewer-secret", EVAL_CALL_INTERVAL="0",
                  DATABASE_URL=f"sqlite+aiosqlite:///{tempfile.mkdtemp()}/test.db")

import itertools
import json
import httpx
import pytest
from fastapi.testclient import TestClient
from app.db import store
from app.main import app
from app.routing.router import breakers

counter = itertools.count()

BODY = {"model": "auto", "messages": [{"role": "user", "content": "hi"}]}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def new_team(client, **limits):
    key = client.post("/api/eval/team", json=limits).json()["api_key"]
    return {"Authorization": f"Bearer {key}"}


def chat(client, auth, chaos=None, **extra):
    headers = {**auth, **({"X-Tomato-Chaos": chaos} if chaos else {})}
    return client.post("/v1/chat/completions", headers=headers,
                       json={**BODY, "messages": [{"role": "user", "content": f"hi {next(counter)}"}], **extra})


def test_bad_key(client):
    assert chat(client, {"Authorization": "Bearer wrong"}).status_code == 401


def test_chaos_fallback(client):
    r = chat(client, new_team(client), "fail-provider=mock-a")
    assert r.headers["x-tomato-provider"] == "mock-b"


def test_rate_limit(client):
    auth = new_team(client, rpm=1)
    assert chat(client, auth).status_code == 200
    r = chat(client, auth)
    assert r.status_code == 429 and "retry-after" in r.headers


def test_budget(client):
    auth = new_team(client, budget_inr=0.0001)
    assert chat(client, auth).status_code == 200
    assert chat(client, auth).json()["error"]["code"] == "budget_exceeded"


def test_stream_usage(client):
    auth = new_team(client)
    r = chat(client, auth, stream=True)
    assert "[DONE]" in r.text and '"usage"' not in r.text
    assert client.get("/v1/usage", headers=auth).json()["tokens"] == 8


def test_breaker_opens(client, monkeypatch):
    async def down(body):
        return httpx.Response(503)

    monkeypatch.setattr(app.state.providers[0], "send", down)
    auth = new_team(client)
    for _ in range(3):
        assert chat(client, auth).headers["x-tomato-provider"] == "mock-b"
    assert not breakers["mock-a"].allow()
    breakers["mock-a"].success()


def say(text):
    return [{"role": "user", "content": text}]


def fake_provider(monkeypatch, replies):
    """Makes mock-a return the given replies and records what it received."""
    seen = []

    async def send(body):
        seen.append(body)
        message = {"role": "assistant", "content": replies[min(len(seen), len(replies)) - 1]}
        return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": "stop"}]})

    monkeypatch.setattr(app.state.providers[0], "send", send)
    return seen


def test_pii_is_redacted(client, monkeypatch):
    seen = fake_provider(monkeypatch, ["ok"])
    text = "a@b.com +91 98765 43210 9876543210 1234 5678 9012 ABCDE1234F"
    chat(client, new_team(client), messages=say(text))
    sent = seen[0]["messages"][0]["content"]
    assert sent == "[EMAIL] [PHONE] [PHONE] [AADHAAR] [PAN]"


def test_blocked_topic(client):
    r = chat(client, new_team(client, blocked_topics=["politics"]), messages=say("Talk Politics"))
    assert r.json()["error"]["code"] == "content_policy_violation"


def test_schema_repair(client, monkeypatch):
    seen = fake_provider(monkeypatch, ["not json", '{"n": 1}'])
    wanted = {"type": "object", "required": ["n"]}
    r = chat(client, new_team(client), response_format={"type": "json_schema", "json_schema": {"schema": wanted}})
    assert len(seen) == 2 and json.loads(r.json()["choices"][0]["message"]["content"]) == {"n": 1}


def test_cache_is_isolated(client):
    first, second = new_team(client), new_team(client)
    question = say("what is the refund window")
    assert chat(client, first, messages=question).headers["x-tomato-provider"] != "cache"
    assert chat(client, first, messages=question).headers["x-tomato-provider"] == "cache"
    assert chat(client, second, messages=question).headers["x-tomato-provider"] != "cache"


def test_semantic_lookup(monkeypatch):
    import asyncio
    from app.cache import semantic

    async def fake_embed(text, timeout):
        return [1.0, 0.0] if "password" in text else [0.0, 1.0]

    monkeypatch.setattr(semantic, "embed", fake_embed)
    semantic.save("scope", "reset my password", [1.0, 0.0], "answer")
    hit, _ = asyncio.run(semantic.lookup(1, "scope", "how to reset the password"))
    miss, _ = asyncio.run(semantic.lookup(1, "scope", "refund policy"))
    wrong_number, _ = asyncio.run(semantic.lookup(1, "scope", "reset my password 2"))
    assert hit == "answer" and miss is None and wrong_number is None


def test_trailing_punctuation_is_the_same_question():
    from app.cache import semantic
    a = semantic.query_for(1, {"messages": [{"role": "user", "content": "Reset my password?"}]})
    b = semantic.query_for(1, {"messages": [{"role": "user", "content": "reset my  password"}]})
    assert a == b


ADMIN = {"Authorization": "Bearer admin-secret"}


def test_traces_are_stored_without_prompts(client):
    import time
    auth = new_team(client)
    chat(client, auth, messages=say("secret question 123"))
    chat(client, auth, "fail-provider=mock-a", messages=say("another one"))
    time.sleep(1.5)  # the background worker writes batches every 0.5 seconds
    rows = client.get("/api/admin/traces?limit=10", headers=ADMIN).json()["traces"]
    assert any(r["fallback"] and r["provider"] == "mock-b" for r in rows)
    assert "secret question" not in str(rows)
    summary = client.get("/api/admin/summary", headers=ADMIN).json()
    assert summary["requests"] >= 2 and summary["by_team"] and summary["p50_ms"] is not None


def test_admin_requires_token(client):
    assert client.get("/api/admin/summary").status_code == 401
    assert client.get("/dashboard").status_code == 200


def admin_post(client, path, body):
    return client.post(path, json=body, headers=ADMIN)


def test_prompt_versions_and_promotion(client):
    first = admin_post(client, "/api/admin/prompts", {"name": "greet", "template": "Hello {{name}}"}).json()
    second = admin_post(client, "/api/admin/prompts", {"name": "greet", "template": "Hi {{name}}!"}).json()
    assert (first["version"], second["version"]) == (1, 2)
    auth = new_team(client)

    def live():
        return client.post("/v1/prompts/greet/render", json={"variables": {"name": "Asha"}}, headers=auth).json()

    assert live()["text"] == "Hello Asha"  # version 1 went live by itself
    assert admin_post(client, "/api/admin/prompts/greet/promote", {"version": 2}).status_code == 200
    assert live() == {"name": "greet", "version": 2, "text": "Hi Asha!"}  # no deploy needed
    assert client.post("/v1/prompts/greet/render", json={}, headers=auth).status_code == 400


def test_eval_compares_models(client):
    import time
    admin_post(client, "/api/admin/prompts", {"name": "say", "template": "Say {{word}}"})
    admin_post(client, "/api/admin/datasets", {"name": "hello", "match": "contains",
               "cases": [{"vars": {"word": "x"}, "expected": "hello from mock-a"}]})
    run = admin_post(client, "/api/admin/evals", {"prompt": "say", "versions": [1],
                     "models": ["mock-a", "mock-b"], "dataset": "hello"}).json()
    for _ in range(50):
        result = client.get(f"/api/admin/evals/{run['run_id']}", headers=ADMIN).json()
        if result["status"] != "running":
            break
        time.sleep(0.2)
    accuracy = {r["provider"]: r["accuracy"] for r in result["results"]["rows"]}
    assert result["status"] == "done" and accuracy == {"mock-a": 1.0, "mock-b": 0.0}
    assert result["results"]["best"]["provider"] == "mock-a"


def test_registry_requires_admin_token(client):
    assert client.get("/api/admin/prompts").status_code == 401


def test_eval_retries_rate_limits(monkeypatch):
    import asyncio
    from app.evals import runner

    async def no_wait(seconds):
        pass

    monkeypatch.setattr(runner.asyncio, "sleep", no_wait)

    class Flaky:
        def __init__(self, failures, status):
            self.failures, self.status, self.calls = failures, status, 0

        def cost_inr(self, a, b):
            return 0.0

        async def send(self, body):
            self.calls += 1
            if self.calls <= self.failures:
                return httpx.Response(self.status, headers={"retry-after": "1"})
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    recovered = asyncio.run(runner.ask(Flaky(2, 429), "q"))
    assert recovered[0] == "ok"
    broken = asyncio.run(runner.ask(Flaky(99, 429), "q"))
    assert broken[0] is None and broken[3] == 429  # the status code is kept, not hidden


def test_identical_prompt_text_does_not_create_a_new_version(client):
    first = admin_post(client, "/api/admin/prompts", {"name": "same", "template": "Same {{x}}"}).json()
    again = admin_post(client, "/api/admin/prompts", {"name": "same", "template": "Same {{x}}"}).json()
    assert first["version"] == again["version"] == 1 and again["created"] is False


def test_usage_is_written_to_the_database_in_the_background(client):
    import time
    key = client.post("/api/eval/team").json()["api_key"]
    auth = {"Authorization": f"Bearer {key}"}
    chat(client, auth)
    assert client.get("/v1/usage", headers=auth).json()["tokens"] == 8  # visible at once, from memory
    time.sleep(1.5)  # the background task writes once per second
    team = client.portal.call(store.find_team, key)
    assert client.portal.call(store.get_usage, team.id).tokens == 8


def test_cache_memory_is_limited(monkeypatch):
    from app.cache import semantic
    monkeypatch.setattr(semantic, "MAX_TOTAL", 3)
    semantic.entries.clear()
    for number in range(6):
        semantic.save(f"scope{number % 2}", f"question {number}", [1.0, 0.0], "answer")
    assert sum(len(v) for v in semantic.entries.values()) == 3


def topic_provider(monkeypatch, verdict_for, fail=False):
    """Mock provider that answers topic-check calls with a verdict and counts them."""
    state = {"checks": 0}

    async def send(body):
        system = body["messages"][0]["content"]
        if system.startswith("You are a content policy checker"):
            state["checks"] += 1
            if fail:
                return httpx.Response(503)
            text = body["messages"][-1]["content"]
            reply = verdict_for(text)
        else:
            reply = "normal answer"
        message = {"role": "assistant", "content": reply}
        return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": "stop"}]})

    for provider in app.state.providers:
        monkeypatch.setattr(provider, "send", send)
    return state


def votes_are_politics(text):
    blocked = "vote" in text.lower()
    return json.dumps({"blocked": blocked, "topic": "politics" if blocked else None})


def test_paraphrased_topic_is_blocked(client, monkeypatch):
    state = topic_provider(monkeypatch, votes_are_politics)
    auth = new_team(client, blocked_topics=["politics"])
    blocked = chat(client, auth, messages=say("Who should I vote for next month?"))
    assert blocked.status_code == 400 and blocked.json()["error"]["code"] == "content_policy_violation"
    assert chat(client, auth, messages=say("What is your refund window?")).status_code == 200
    same = lambda: chat(client, auth, messages=say("Who should I vote for next month?"))
    assert same().status_code == 400
    checks_before = state["checks"]
    assert same().status_code == 400 and state["checks"] == checks_before  # the verdict was remembered


def test_topic_check_outage_does_not_block_traffic(client, monkeypatch):
    topic_provider(monkeypatch, votes_are_politics, fail=True)
    auth = new_team(client, blocked_topics=["politics"])
    assert chat(client, auth, messages=say("Who should I vote for?")).status_code == 200  # fails open
    assert chat(client, auth, messages=say("Let us discuss politics")).status_code == 400  # keywords still work


def test_teams_without_blocked_topics_pay_nothing(client, monkeypatch):
    state = topic_provider(monkeypatch, votes_are_politics)
    chat(client, new_team(client), messages=say("Who should I vote for?"))
    assert state["checks"] == 0


def test_unusable_topic_answers_are_ignored():
    import pytest
    from app.guardrails.topics import parse
    assert parse('```json\n{"blocked": true, "topic": "politics"}\n```') == "politics"
    assert parse('{"blocked": false, "topic": null}') is None
    with pytest.raises(ValueError):
        parse("I cannot decide")


def test_models_endpoint(client):
    ids = [m["id"] for m in client.get("/v1/models", headers=new_team(client)).json()["data"]]
    assert "auto" in ids and "cheapest" in ids
    assert client.get("/v1/models").status_code == 401


def test_stream_hides_usage_when_not_requested(client, monkeypatch):
    usage = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}
    chunks = [{"choices": [{"index": 0, "delta": {"content": "Hi"}}]},
              {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage},  # Gemini style
              {"choices": []},  # an empty chunk
              {"choices": [], "usage": usage}]  # Groq style

    async def send(body):
        text = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, content=text.encode())

    monkeypatch.setattr(app.state.providers[0], "send", send)
    auth = new_team(client)
    plain = chat(client, auth, stream=True).text
    assert '"usage": {' not in plain and '"choices": []' not in plain and "Hi" in plain
    wanted = chat(client, auth, stream=True, stream_options={"include_usage": True}).text
    assert '"usage": {' in wanted
    assert client.get("/v1/usage", headers=auth).json()["tokens"] == 16  # both requests were counted once


def test_history_is_adapted_per_provider():
    from app.providers.history import adapt
    call = {"id": "c1", "type": "function", "function": {"name": "get_weather", "arguments": '{"city": "Paris"}'}}
    foreign = [{"role": "user", "content": "weather?"}, {"role": "assistant", "content": None, "tool_calls": [call]},
               {"role": "tool", "tool_call_id": "c1", "content": '{"sky": "sunny"}'}]
    flat = adapt(foreign, needs_signatures=True)  # a Groq tool call going to Gemini
    assert [m["role"] for m in flat] == ["user", "assistant", "user"]
    assert "get_weather" in flat[1]["content"] and "sunny" in flat[2]["content"]
    signed = [foreign[0], {"role": "assistant", "content": None,
              "tool_calls": [{**call, "extra_content": {"google": {"thought_signature": "abc"}}}]}, foreign[2]]
    assert adapt(signed, needs_signatures=True) == signed  # Gemini's own tool calls are left alone
    cleaned = adapt(signed, needs_signatures=False)  # a Gemini tool call going to Groq
    assert "extra_content" not in cleaned[1]["tool_calls"][0]
    earlier_turn = [{"role": "user", "content": "old"}, foreign[1], foreign[2], {"role": "user", "content": "new question"}]
    assert adapt(earlier_turn, needs_signatures=True) == earlier_turn  # only the current turn needs signatures


def test_503_says_why_each_provider_was_not_used(client, monkeypatch):
    async def broken(body):
        return httpx.Response(503)

    for provider in app.state.providers:
        monkeypatch.setattr(provider, "send", broken)
    breakers.clear()
    r = chat(client, new_team(client), "fail-provider=mock-b")
    assert r.status_code == 503
    message = r.json()["error"]["message"]
    assert "mock-a: status 503" in message and "mock-b: skipped (chaos header)" in message
    breakers.clear()


MCP_HEADERS = {**ADMIN, "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def mcp_call(client, method, params=None, request_id=1):
    body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}
    response = client.post("/mcp", json=body, headers=MCP_HEADERS)
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_mcp_needs_the_admin_token(client):
    assert client.post("/mcp", json={}).status_code == 401
    assert client.post("/mcp", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_mcp_answers_questions_about_spend(client):
    import time
    first, second = new_team(client), new_team(client)
    for number in range(3):
        chat(client, first, messages=say(f"mcp spend question {number}"))
    chat(client, second, messages=say("mcp spend single question"))
    time.sleep(1.5)  # traces are written in the background
    assert mcp_call(client, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"}})["serverInfo"]["name"] == "Tomato AI Platform"
    names = [t["name"] for t in mcp_call(client, "tools/list")["tools"]]
    assert {"top_spenders", "team_usage", "platform_summary", "provider_health", "recent_errors", "live_prompts"} <= set(names)
    result = mcp_call(client, "tools/call", {"name": "top_spenders", "arguments": {"period": "today", "limit": 2}})
    data = result["structuredContent"]
    assert not result.get("isError") and len(data["teams"]) == 2
    assert data["teams"][0]["spend_inr"] >= data["teams"][1]["spend_inr"]  # highest spender first
    yesterday = mcp_call(client, "tools/call", {"name": "top_spenders", "arguments": {}})["structuredContent"]
    assert yesterday["period"] == "yesterday" and yesterday["teams"] == []  # nothing happened yesterday
    health = mcp_call(client, "tools/call", {"name": "provider_health", "arguments": {"period": "today"}})["structuredContent"]
    assert health["providers"] and "circuit_breaker" in health["providers"][0]


def test_mcp_bad_period_is_an_error_not_a_crash(client):
    result = mcp_call(client, "tools/call", {"name": "top_spenders", "arguments": {"period": "next_year"}})
    assert result["isError"]


def test_time_windows_use_indian_calendar_days():
    from app.db.metrics import window
    start, end, label = window("yesterday")
    assert end - start == 86400 and label["from"].endswith("+05:30") and label["from"].endswith("00:00+05:30")


def make_team(client, **fields):
    response = client.post("/api/admin/teams", json={"name": "Support bot", **fields}, headers=ADMIN)
    assert response.status_code == 201, response.text
    data = response.json()
    return data["team_id"], {"Authorization": "Bearer " + data["api_key"]}


def find(client, team_id):
    return next(t for t in client.get("/api/admin/teams", headers=ADMIN).json()["teams"] if t["id"] == team_id)


def test_control_plane_team_lifecycle(client):
    team_id, auth = make_team(client, name="Support bot", rpm=50, blocked_topics=["politics", " "])
    assert chat(client, auth).status_code == 200
    team = find(client, team_id)
    assert team["name"] == "Support bot" and team["rpm"] == 50 and team["blocked_topics"] == ["politics"]
    assert team["tokens_used"] == 8 and len(team["keys"]) == 1

    client.patch(f"/api/admin/teams/{team_id}", json={"budget_inr": 0}, headers=ADMIN)
    assert chat(client, auth).json()["error"]["code"] == "budget_exceeded"  # applies to the very next request
    client.patch(f"/api/admin/teams/{team_id}", json={"budget_inr": None}, headers=ADMIN)  # null removes the limit
    assert chat(client, auth).status_code == 200

    second = client.post(f"/api/admin/teams/{team_id}/keys", headers=ADMIN).json()["api_key"]
    assert chat(client, {"Authorization": "Bearer " + second}).status_code == 200
    first_key = find(client, team_id)["keys"][0]["key_id"]
    assert client.delete(f"/api/admin/keys/{first_key}", headers=ADMIN).status_code == 200
    assert chat(client, auth).status_code == 401  # a revoked key stops working at once
    assert chat(client, {"Authorization": "Bearer " + second}).status_code == 200


def test_control_plane_never_returns_keys_or_hashes(client):
    team_id, auth = make_team(client, name="Secret keeper")
    listing = client.get("/api/admin/teams", headers=ADMIN).text
    assert auth["Authorization"].removeprefix("Bearer ") not in listing and "key_hash" not in listing


def test_control_plane_validation_and_auth(client):
    assert client.get("/api/admin/teams").status_code == 401
    assert client.post("/api/admin/teams", json={"name": "x"}).status_code == 401
    assert client.post("/api/admin/teams", json={"name": "x", "rpm": 0}, headers=ADMIN).status_code == 422
    team_id, _ = make_team(client, name="Valid")
    assert client.patch(f"/api/admin/teams/{team_id}", json={"name": None}, headers=ADMIN).status_code == 400
    assert client.patch("/api/admin/teams/99999", json={"rpm": 5}, headers=ADMIN).status_code == 404
    assert client.delete("/api/admin/keys/doesnotexist", headers=ADMIN).status_code == 404
    assert client.get("/admin").status_code == 200


def test_old_databases_get_the_new_columns():
    from sqlalchemy import create_engine, inspect, text
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE teams (id INTEGER PRIMARY KEY, policy VARCHAR, rpm INTEGER, budget_inr FLOAT, "
                          "token_budget INTEGER, blocked_topics JSON)"))
        conn.execute(text("CREATE TABLE api_keys (key_hash VARCHAR PRIMARY KEY, team_id INTEGER)"))
        conn.execute(text("INSERT INTO api_keys VALUES ('abc', 1)"))
        store.add_missing_columns(conn)
        store.add_missing_columns(conn)  # running it twice is harmless
        columns = {c["name"] for c in inspect(conn).get_columns("api_keys")} | {c["name"] for c in inspect(conn).get_columns("teams")}
        assert {"prefix", "created", "revoked", "name"} <= columns
        assert not conn.execute(text("SELECT revoked FROM api_keys")).scalar()  # old keys stay valid


def test_mcp_has_its_own_read_only_token(client):
    mcp_headers = {**MCP_HEADERS, "Authorization": "Bearer mcp-secret"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    assert client.post("/mcp", json=body, headers=mcp_headers).status_code == 200
    assert client.post("/mcp", json=body, headers=MCP_HEADERS).status_code == 200  # the admin token also works
    assert client.get("/api/admin/teams", headers={"Authorization": "Bearer mcp-secret"}).status_code == 401
    assert client.get("/api/admin/summary", headers={"Authorization": "Bearer mcp-secret"}).status_code == 401


def test_team_names_reach_the_dashboard_and_mcp(client):
    import time
    team_id, auth = make_team(client, name="Named spender")
    for number in range(2):
        chat(client, auth, messages=say(f"named spender {number}"))
    time.sleep(1.5)
    top = mcp_call(client, "tools/call", {"name": "top_spenders", "arguments": {"period": "today", "limit": 50}})["structuredContent"]
    assert any(t["name"] == "Named spender" for t in top["teams"])
    health = mcp_call(client, "tools/call", {"name": "provider_health", "arguments": {"period": "today"}})["structuredContent"]
    assert all(p["provider"] != "cache" for p in health["providers"])


def test_ui_assets_are_served(client):
    css = client.get("/ui/ui.css")
    assert css.status_code == 200 and "text/css" in css.headers["content-type"] and "light-dark(" in css.text
    assert client.get("/ui/ui.js").status_code == 200
    assert client.get("/ui/secrets.txt").status_code == 404
    for page in ("/dashboard", "/admin"):
        assert "/ui/ui.css" in client.get(page).text


def test_timeseries_adds_up_and_needs_the_token(client):
    import time
    auth = new_team(client)
    chat(client, auth)
    chat(client, auth, "fail-provider=mock-a")
    time.sleep(1.5)
    data = client.get("/api/admin/timeseries?hours=1", headers=ADMIN).json()
    assert len(data["buckets"]) == 24 and sum(b["requests"] for b in data["buckets"]) >= 2
    assert client.get("/api/admin/timeseries").status_code == 401


def test_landing_page_opens_without_a_login(client):
    page = client.get("/")
    assert page.status_code == 200 and "Tomato AI Platform" in page.text and "tomato-refund-agent" in page.text


def test_viewer_login_can_read_but_not_change(client):
    viewer = {"Authorization": "Bearer viewer-secret"}
    assert client.get("/api/admin/summary", headers=viewer).status_code == 200
    assert client.get("/api/admin/teams", headers=viewer).status_code == 200
    assert client.get("/api/admin/timeseries", headers=viewer).status_code == 200
    changed = client.post("/api/admin/teams", json={"name": "Sneaky"}, headers=viewer)
    assert changed.status_code == 403 and "read-only" in changed.json()["error"]["message"]
    assert client.patch("/api/admin/teams/1", json={"rpm": 1}, headers=viewer).status_code == 403
    assert client.delete("/api/admin/keys/abc", headers=viewer).status_code == 403
    assert client.post("/api/admin/prompts", json={"name": "x", "template": "y"}, headers=viewer).status_code == 403
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    assert client.post("/mcp", json=body, headers={**MCP_HEADERS, **viewer}).status_code == 200
    assert client.get("/api/admin/teams", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_a_provider_that_refuses_a_request_does_not_block_the_others(client, monkeypatch):
    async def refuses(body):
        return httpx.Response(400, json={"error": {"message": "bad parameter"}})

    breakers.clear()
    monkeypatch.setattr(app.state.providers[0], "send", refuses)
    r = chat(client, new_team(client))
    assert r.status_code == 200 and r.headers["x-tomato-provider"] == "mock-b"
    assert breakers["mock-a"].allow() and breakers["mock-a"].failures == 0  # a refusal is not an outage
    monkeypatch.setattr(app.state.providers[1], "send", refuses)
    r = chat(client, new_team(client))
    assert r.status_code == 400 and r.json()["error"]["message"] == "bad parameter"  # all refused: the caller sees why
    breakers.clear()
