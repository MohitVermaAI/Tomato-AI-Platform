import os
import tempfile
os.environ.update(PROVIDER_ORDER="mock-a,mock-b", ENABLE_TEST_HOOKS="true",
                  DATABASE_URL=f"sqlite+aiosqlite:///{tempfile.mkdtemp()}/test.db")

import pytest
from fastapi.testclient import TestClient
from app.main import app

BODY = {"model": "auto", "messages": [{"role": "user", "content": "hi"}]}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:  # "with" se startup chalta hai (tables bante hain)
        key = c.post("/api/eval/team").json()["api_key"]
        c.team_auth = {"Authorization": f"Bearer {key}"}
        yield c


def post(client, extra_headers={}, **extra):
    return client.post("/v1/chat/completions", json={**BODY, **extra},
                       headers={**client.team_auth, **extra_headers})


def test_bad_key(client):
    r = client.post("/v1/chat/completions", json=BODY,
                    headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_normal(client):
    assert post(client).headers["x-tomato-provider"] == "mock-a"


def test_chaos_fallback(client):
    r = post(client, {"X-Tomato-Chaos": "fail-provider=mock-a"})
    assert r.headers["x-tomato-provider"] == "mock-b"


def test_stream(client):
    assert "data: [DONE]" in post(client, stream=True).text


def test_team_with_limits(client):
    r = client.post("/api/eval/team",
                    json={"rpm": 5, "budget_inr": 10, "blocked_topics": ["politics"]})
    assert r.json()["api_key"].startswith("tk-")


def test_providers(client):
    assert client.get("/api/eval/providers").json() == {"providers": ["mock-a", "mock-b"]}
