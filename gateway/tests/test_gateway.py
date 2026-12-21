import os
os.environ.update(PROVIDER_ORDER="mock-a,mock-b", GATEWAY_API_KEY="test-key",
                  ENABLE_TEST_HOOKS="true")

from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)
AUTH = {"Authorization": "Bearer test-key"}
BODY = {"model": "auto", "messages": [{"role": "user", "content": "hi"}]}


def post(extra_headers={}, **extra):
    return client.post("/v1/chat/completions", json={**BODY, **extra},
                       headers={**AUTH, **extra_headers})


def test_bad_key():
    assert client.post("/v1/chat/completions", json=BODY).status_code == 401


def test_normal():
    r = post()
    assert r.status_code == 200 and r.headers["x-tomato-provider"] == "mock-a"


def test_chaos_fallback():
    r = post({"X-Tomato-Chaos": "fail-provider=mock-a"})
    assert r.status_code == 200 and r.headers["x-tomato-provider"] == "mock-b"


def test_stream():
    r = post(stream=True)
    assert "data: [DONE]" in r.text


def test_hook():
    assert client.get("/api/eval/providers").json() == {"providers": ["mock-a", "mock-b"]}
