import json
import urllib.error
import urllib.request

BASE = "http://localhost:8000"


def post(path, body, headers={}):
    headers = {"Content-Type": "application/json", "User-Agent": "tomato-smoke-test", **headers}
    request = urllib.request.Request(BASE + path, json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, response.headers, json.load(response)
    except urllib.error.HTTPError as e:
        return e.code, e.headers, json.load(e)


def ask(key, extra=None):
    body = {"model": "auto", "messages": [{"role": "user", "content": "Say hello"}]}
    status, headers, data = post("/v1/chat/completions", body,
                                 {"Authorization": f"Bearer {key}", **(extra or {})})
    detail = data["choices"][0]["message"]["content"] if status == 200 else data["error"]["message"]
    print(status, headers.get("X-Tomato-Provider"), detail)


def main():
    key = post("/api/eval/team", {"rpm": 2})[2]["api_key"]
    print("Normal request:")
    ask(key)
    print("Groq failing:")
    ask(key, {"X-Tomato-Chaos": "fail-provider=groq"})
    print("Third request (should be rate limited):")
    ask(key)


if __name__ == "__main__":
    main()
