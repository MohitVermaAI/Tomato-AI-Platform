"""Checks the gateway with the official OpenAI Python SDK: streaming, tools, and token accounting.

Setup:  gateway/.venv/bin/python -m pip install openai
Usage:  BASE=https://your-gateway gateway/.venv/bin/python scripts/sdk_check.py
Makes about 12 model calls. Needs ENABLE_TEST_HOOKS=true on the gateway.
"""
import json
import os
import sys
import urllib.request
import uuid

import openai
from openai import OpenAI

BASE = os.environ.get("BASE", "http://localhost:8000").rstrip("/")
results = []


def check(name, passed, detail=""):
    results.append("PASS" if passed else "FAIL")
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def http(method, path, key=None, body=None):
    request = urllib.request.Request(BASE + path, json.dumps(body).encode() if body else None, method=method,
                                     headers={"Content-Type": "application/json", "User-Agent": "tomato-sdk-check",
                                              **({"Authorization": f"Bearer {key}"} if key else {})})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


def new_client(**options):
    key = http("POST", "/api/eval/team", body=options or None)["api_key"]
    return key, OpenAI(base_url=BASE + "/v1", api_key=key, timeout=120, max_retries=0)


def tokens_used(key):
    return http("GET", "/v1/usage", key)["tokens"]


WEATHER = {"type": "function", "function": {"name": "get_weather", "description": "Get the weather for a city",
           "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}
ASK = [{"role": "user", "content": "What is the weather in Paris? Use the get_weather tool."}]


def tool_loop(client, label, first_chaos=None, second_chaos=None, stream=False):
    """Full tool conversation. The chaos headers pin which provider answers each turn."""
    def headers(chaos):
        return {"X-Tomato-Chaos": f"fail-provider={chaos}"} if chaos else {}

    try:
        return _tool_loop(client, label, headers, first_chaos, second_chaos)
    except openai.APIStatusError as problem:
        check(label, False, f"{problem.status_code}: {str(problem.message)[:160]}")


def _tool_loop(client, label, headers, first_chaos, second_chaos):
    first = client.chat.completions.create(model="auto", messages=ASK, tools=[WEATHER], extra_headers=headers(first_chaos))
    message = first.choices[0].message
    if not message.tool_calls:
        return check(label, False, "the model did not call the tool")
    call = message.tool_calls[0]
    history = ASK + [message.model_dump(exclude_none=True),
                     {"role": "tool", "tool_call_id": call.id, "content": json.dumps({"city": "Paris", "sky": "sunny", "temp_c": 21})}]
    second = client.chat.completions.create(model="auto", messages=history, tools=[WEATHER], extra_headers=headers(second_chaos))
    answer = second.choices[0].message.content or ""
    check(label, bool(answer.strip()) and not second.choices[0].message.tool_calls, f"answer: {answer[:60]!r}")


print(f"Checking {BASE} with openai {openai.__version__}\n")
key, client = new_client()
ids = [m.id for m in client.models.list().data]
check("models.list() works and includes 'auto'", "auto" in ids)

# Token accounting must match what the provider reported
before = tokens_used(key)
reply = client.chat.completions.create(model="auto", messages=[{"role": "user", "content": f"Say hi ({uuid.uuid4().hex[:6]})"}])
check("non-streaming: /v1/usage grows by exactly the provider's token count",
      tokens_used(key) - before == reply.usage.total_tokens, f"provider {reply.usage.total_tokens}")

before = tokens_used(key)
chunks = list(client.chat.completions.create(model="auto", stream=True, stream_options={"include_usage": True},
              messages=[{"role": "user", "content": f"Count to five ({uuid.uuid4().hex[:6]})"}]))
reported = next((c.usage.total_tokens for c in reversed(chunks) if c.usage), None)
check("streaming: /v1/usage grows by exactly the provider's token count", reported and tokens_used(key) - before == reported,
      f"provider {reported}")

chunks = list(client.chat.completions.create(model="auto", stream=True,
              messages=[{"role": "user", "content": f"Say yes ({uuid.uuid4().hex[:6]})"}]))
check("streaming without include_usage: every chunk has choices, no usage chunk",
      all(c.choices for c in chunks) and not any(c.usage for c in chunks), f"{len(chunks)} chunks")

# Tools
reply = client.chat.completions.create(model="auto", messages=ASK, tools=[WEATHER])
calls = reply.choices[0].message.tool_calls or []
check("tool call, non-streaming: valid arguments", bool(calls) and "city" in json.loads(calls[0].function.arguments),
      calls[0].function.arguments if calls else "no tool call")

pieces = {}
for chunk in client.chat.completions.create(model="auto", messages=ASK, tools=[WEATHER], stream=True):
    for delta in (chunk.choices[0].delta.tool_calls or []) if chunk.choices else []:
        entry = pieces.setdefault(delta.index, {"name": "", "arguments": ""})
        entry["name"] += (delta.function.name or "") if delta.function else ""
        entry["arguments"] += (delta.function.arguments or "") if delta.function else ""
ok = bool(pieces) and pieces[0]["name"] == "get_weather"
try:
    ok = ok and "city" in json.loads(pieces[0]["arguments"])
except (KeyError, ValueError):
    ok = False
check("tool call, streaming: pieces add up to valid arguments", ok, str(pieces.get(0)))

tool_loop(client, "full tool conversation (default routing)")
tool_loop(client, "full tool conversation, Groq only", first_chaos="gemini", second_chaos="gemini")
tool_loop(client, "full tool conversation, Gemini only", first_chaos="groq", second_chaos="groq")
tool_loop(client, "tool conversation: Groq starts, Gemini continues", first_chaos="gemini", second_chaos="groq")
tool_loop(client, "tool conversation: Gemini starts, Groq continues", first_chaos="groq", second_chaos="gemini")

# Errors must be understood by the SDK
try:
    OpenAI(base_url=BASE + "/v1", api_key="wrong", max_retries=0).models.list()
    check("bad key raises AuthenticationError", False)
except openai.AuthenticationError:
    check("bad key raises AuthenticationError", True)

_, limited = new_client(rpm=1)
limited.chat.completions.create(model="auto", messages=[{"role": "user", "content": f"one ({uuid.uuid4().hex[:6]})"}])
try:
    limited.chat.completions.create(model="auto", messages=[{"role": "user", "content": f"two ({uuid.uuid4().hex[:6]})"}])
    check("rate limit raises RateLimitError", False)
except openai.RateLimitError as problem:
    check("rate limit raises RateLimitError", True, f"retry-after {problem.response.headers.get('retry-after')}")

print(f"\n{results.count('PASS')} passed, {results.count('FAIL')} failed")
sys.exit(1 if "FAIL" in results else 0)
