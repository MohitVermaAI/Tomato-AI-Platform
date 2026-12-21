import json
import urllib.error
import urllib.request

BASE = "http://localhost:8000"


def call(path, body, headers={}):
    headers = {"Content-Type": "application/json", **headers}
    req = urllib.request.Request(BASE + path, json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(req) as res:
            return res.headers, json.load(res)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Error {e.code}: {e.read().decode()}")


_, team = call("/api/eval/team", {"rpm": 20})
auth = {"Authorization": f"Bearer {team['api_key']}"}
print("New team is ready.")

for title, chaos in [("Normal", {}), ("Groq fail", {"X-Tomato-Chaos": "fail-provider=groq"})]:
    body = {"model": "auto", "messages": [{"role": "user", "content": "Say hello"}]}
    headers, data = call("/v1/chat/completions", body, {**auth, **chaos})
    print(f"--- {title} ---")
    print("Provider:", headers["X-Tomato-Provider"])
    print(data["choices"][0]["message"]["content"])
