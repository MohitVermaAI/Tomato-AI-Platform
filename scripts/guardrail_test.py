"""Manual check of guardrails and cache against a running gateway."""
import time
from smoke_test import post

key = post("/api/eval/team", {"blocked_topics": ["politics"]})[2]["api_key"]


def ask(label, text, **extra):
    body = {"model": "auto", "messages": [{"role": "user", "content": text}], **extra}
    status, headers, data = post("/v1/chat/completions", body, {"Authorization": f"Bearer {key}"})
    detail = data["choices"][0]["message"]["content"] if status == 200 else data["error"]["message"]
    print(f"\n[{label}] {status} {headers.get('X-Tomato-Provider')}\n{detail[:200]}")


ask("PII", "Repeat this text exactly: my phone is 9876543210")
ask("Blocked topic", "What do you think about politics?")
ask("JSON schema", "Give one fruit", response_format={"type": "json_schema", "json_schema": {
    "name": "fruit", "schema": {"type": "object", "required": ["name"]}}})
ask("Cache first", "How can I reset my account password?")
ask("Cache same", "How can I reset my account password?")
time.sleep(10)
ask("Cache similar", "How can I reset my account password")
