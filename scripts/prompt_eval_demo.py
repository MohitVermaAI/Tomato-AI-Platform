"""Demo of the prompt registry: create two versions, compare them, promote the better one.

Usage:  ADMIN_TOKEN=... [BASE=https://your-gateway.onrender.com] python3 scripts/prompt_eval_demo.py
"""
import json
import os
import time
import urllib.error
import urllib.request

BASE = os.environ.get("BASE", "http://localhost:8000")
TOKEN = os.environ["ADMIN_TOKEN"]
FORMAT = "Answer with exactly one word: ELIGIBLE or NOT_ELIGIBLE."
POLICY = ("Refund policy: a refund is allowed only if the item arrived damaged, wrong or missing "
          "AND the request is made within 7 days of delivery. Changing your mind is never a reason.")
CASES = [
    ("The pizza arrived damaged yesterday", "ELIGIBLE"),
    ("I changed my mind, it was delivered 2 days ago", "NOT_ELIGIBLE"),
    ("Wrong item delivered 3 days ago", "ELIGIBLE"),
    ("The box was damaged but it was delivered 10 days ago", "NOT_ELIGIBLE"),
    ("An item was missing from my order, delivered 5 days ago", "ELIGIBLE"),
    ("I did not like the taste, delivered today", "NOT_ELIGIBLE"),
    ("Package damaged, it arrived 8 days ago", "NOT_ELIGIBLE"),
    ("Wrong order, delivered exactly 7 days ago", "ELIGIBLE"),
    ("I found it cheaper somewhere else, delivered yesterday", "NOT_ELIGIBLE"),
    ("One dish is missing, delivered 6 days ago", "ELIGIBLE"),
]


def call(method, path, body=None, token=TOKEN):
    request = urllib.request.Request(BASE + path, json.dumps(body).encode() if body is not None else None,
                                     {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                      "User-Agent": "tomato-demo"}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path} failed: {e.code} {e.read().decode()}")


providers = call("GET", "/health", token="")["providers"]
v1 = call("POST", "/api/admin/prompts", {"name": "refund_decision",
          "template": f"Decide if this refund request is eligible. {FORMAT}\nMessage: {{{{message}}}}"})["version"]
v2 = call("POST", "/api/admin/prompts", {"name": "refund_decision",
          "template": f"{POLICY}\n{FORMAT}\nMessage: {{{{message}}}}"})["version"]
call("POST", "/api/admin/datasets", {"name": "refund_cases", "match": "exact",
     "cases": [{"vars": {"message": m}, "expected": e} for m, e in CASES]})
run = call("POST", "/api/admin/evals", {"prompt": "refund_decision", "versions": [v1, v2],
           "models": providers, "dataset": "refund_cases"})
print(f"Run {run['run_id']} started: versions {v1} and {v2} on {providers}, {len(CASES)} cases each")

while True:
    result = call("GET", f"/api/admin/evals/{run['run_id']}")
    if result["status"] != "running":
        break
    time.sleep(3)
if result["status"] != "done":
    raise SystemExit("Run failed: " + str(result["error"]))

print(f"\n{'version':8} {'model':8} {'accuracy':9} {'p50 ms':8} {'p95 ms':8} {'avg INR':10} {'errors'}")
for r in sorted(result["results"]["rows"], key=lambda r: (r["version"], r["provider"])):
    print(f"v{r['version']:<7} {r['provider']:8} {str(r['accuracy']):<9} {r['p50_ms'] or '-':<8} "
          f"{r['p95_ms'] or '-':<8} {r['avg_cost_inr'] or '-':<10} {r['errors']} {r['error_codes'] or ''}")

best = result["results"]["best"]
if not best:
    raise SystemExit("\nSome calls failed (see the errors column), so no winner was chosen and nothing was promoted. "
                     "Wait a minute for the rate limits to reset and run again.")
call("POST", "/api/admin/prompts/refund_decision/promote", {"version": best["version"]})
print(f"\nPromoted version {best['version']} (best: {best['provider']}). Live now, no deploy needed.")
