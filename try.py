import json
import urllib.error
import urllib.request

def ask(chaos=None):
    headers = {"Authorization": "Bearer change-me",
               "Content-Type": "applicaiton/json",
               "User-Agent": "tomato-test"}
    if chaos:
        headers["X-Tomato-Chaos"] = chaos
    body = {"model": "auto", "messages": [{"role": "user", "content": "Say Hello"}]}
    req = urllib.request.Request("http://localhost:8000/v1/chat/completions", json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(req) as res:
            print("Provider:", res.headers["X-Tomato-Provider"])
            print(json.load(res)["choices"][0]["message"]["content"])
    except urllib.error.HTTPError as e:
        print("Error", e.code, e.headers.get("X-Tomato-Provider"), e.read().decode())

print("--- Normal request ---")
ask()
print("--- Groq fail ---")
ask("fail-provider=groq")