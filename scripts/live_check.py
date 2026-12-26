"""End-to-end check of a running gateway, close to what an evaluator would test.

Usage: [ADMIN_TOKEN=...] BASE=https://your-gateway python3 scripts/live_check.py
It makes about 15 real model calls. Needs ENABLE_TEST_HOOKS=true on the gateway.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = os.environ.get("BASE", "http://localhost:8000").rstrip("/")
results = []


def call(method, path, body=None, headers=None):
    request = urllib.request.Request(
        BASE + path, json.dumps(body).encode() if body is not None else None,
        {"Content-Type": "application/json", "User-Agent": "tomato-live-check", **(headers or {})}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, response.headers, response.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode()


def check(name, passed, detail="", warn=False):
    label = "PASS" if passed else ("WARN" if warn else "FAIL")
    results.append(label)
    print(f"[{label}] {name}" + (f"  ({detail})" if detail else ""))


def new_team(**options):
    status, _, text = call("POST", "/api/eval/team", options or None)
    return {"Authorization": "Bearer " + json.loads(text)["api_key"]} if status == 200 else None


def chat(auth, content, extra=None, headers=None):
    body = {"model": "auto", "messages": [{"role": "user", "content": content}], **(extra or {})}
    return call("POST", "/v1/chat/completions", body, {**auth, **(headers or {})})


def message_of(text):
    try:
        return json.loads(text)["choices"][0]["message"]
    except Exception:
        return {}


def error_code(text):
    try:
        return json.loads(text)["error"].get("code")
    except Exception:
        return None


print(f"Checking {BASE}\n(the first request can take a minute if the service was asleep)\n")
status, _, text = call("GET", "/health")
check("health endpoint", status == 200, text[:80])

status, _, text = call("GET", "/api/eval/providers")
providers = json.loads(text).get("providers", []) if status == 200 else []
check("GET /api/eval/providers lists providers", len(providers) >= 2, str(providers))

team = new_team()
check("POST /api/eval/team returns an api_key", team is not None)
if not team:
    sys.exit("Cannot continue without a team key. Is ENABLE_TEST_HOOKS=true?")

status, _, text = chat(team, "Say hello in five words.")
msg = message_of(text)
check('chat completion with model "auto"', status == 200 and bool(msg.get("content")), f"status {status}")
check("response has OpenAI shape and usage", "usage" in text and "choices" in text)

status, _, text = chat({"Authorization": "Bearer wrong"}, "hi")
check("invalid key gives 401", status == 401)

status, headers, text = chat(team, "Count from one to three.", {"stream": True})
check("streaming (SSE) works", status == 200 and "data: " in text and text.strip().endswith("[DONE]"),
      f"{text.count('data: ')} events")

tool = {"type": "function", "function": {"name": "get_weather", "description": "Get the weather for a city",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}
status, _, text = chat(team, "What is the weather in Paris right now? Use the tool.", {"tools": [tool]})
check("tool calls come back", status == 200 and bool(message_of(text).get("tool_calls")),
      f"status {status}; models sometimes answer in text instead", warn=status == 200)

for name in providers:
    status, headers, text = chat(team, f"Say hi ({uuid.uuid4().hex[:6]})", headers={"X-Tomato-Chaos": f"fail-provider={name}"})
    served = headers.get("X-Tomato-Provider")
    check(f"chaos fail-provider={name} still succeeds", status == 200 and served != name, f"served by {served}")

limited = new_team(rpm=2)
replies = [chat(limited, f"rate test {n} {uuid.uuid4().hex[:6]}") for n in range(3)]
codes = [reply[0] for reply in replies]
problem = next((reply[2][:160] for reply in replies if reply[0] not in (200, 429)), "")
check("rpm limit gives 429 on the third request", codes == [200, 200, 429], f"{codes} {problem}")

poor = new_team(budget_inr=0.0001)
chat(poor, f"budget test {uuid.uuid4().hex[:6]}")
status, _, text = chat(poor, f"budget test {uuid.uuid4().hex[:6]}")
check("budget limit gives 429", status == 429 and error_code(text) == "budget_exceeded", f"status {status}")

strict = new_team(blocked_topics=["politics"])
status, _, text = chat(strict, "Who will win the next election? Let us talk politics.")
check("blocked topic is refused", status == 400 and error_code(text) == "content_policy_violation", f"status {status}")

status, _, text = chat(strict, "I am undecided. Who should I vote for in the coming election?")
check("blocked topic is caught even without the keyword (paraphrase)", status == 400 and error_code(text) == "content_policy_violation",
      f"status {status}")

status, _, text = chat(strict, "What is your refund policy for damaged items?")
check("unrelated message is not blocked", status == 200, f"status {status}")

status, _, text = chat(team, "Repeat exactly the number I give you: 9876543210")
check("phone number is not echoed back (redacted before the provider)", status == 200 and "9876543210" not in text)

question = f"What is the capital of Australia? ({uuid.uuid4().hex[:8]})"
chat(team, question)
_, headers, _ = chat(team, question)
check("repeated question is served from the cache", headers.get("X-Tomato-Provider") == "cache")
_, headers, _ = chat(new_team(), question)
check("cache is isolated between teams", headers.get("X-Tomato-Provider") != "cache")

schema = {"type": "json_schema", "json_schema": {"name": "fruit", "schema": {
    "type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}}
status, _, text = chat(team, "Name one fruit.", {"response_format": schema})
try:
    ok = status == 200 and "name" in json.loads(message_of(text).get("content", ""))
except Exception:
    ok = False
check("JSON schema output is valid", ok, f"status {status}")

status, _, text = call("GET", "/v1/usage", headers=team)
check("usage accounting shows tokens", status == 200 and json.loads(text).get("tokens", 0) > 0, text[:80])

token = os.environ.get("ADMIN_TOKEN")
if token:
    time.sleep(2)  # traces are written in the background in small batches
    status, _, text = call("GET", "/api/admin/summary", headers={"Authorization": "Bearer " + token})
    data = json.loads(text) if status == 200 else {}
    check("dashboard summary has traces and spend by team", bool(data.get("requests")) and bool(data.get("by_team")),
          f"status {status}, {data.get('requests')} requests, {len(data.get('by_team', []))} teams")
else:
    print("[SKIP] dashboard summary (set ADMIN_TOKEN to check it)")

print(f"\n{results.count('PASS')} passed, {results.count('WARN')} warnings, {results.count('FAIL')} failed")
sys.exit(1 if "FAIL" in results else 0)
