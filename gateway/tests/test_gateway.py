import os
import tempfile
os.environ.update(PROVIDER_ORDER="mock-a,mock-b", ENABLE_TEST_HOOKS="true",
                  DATABASE_URL=f"sqlite+aiosqlite:///{tempfile.mkdtemp()}/test.db")

import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.routing.router import breakers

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
    return client.post("/v1/chat/completions", json={**BODY, **extra}, headers=headers)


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
