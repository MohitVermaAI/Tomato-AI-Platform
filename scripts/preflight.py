"""Final checks before submitting. Run it from the repository root:  python3 scripts/preflight.py
Optional: GATEWAY=https://... AGENT=https://... to check other deployments."""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

GATEWAY = os.environ.get("GATEWAY", "https://tomato-ai-platform-yf09.onrender.com").rstrip("/")
AGENT = os.environ.get("AGENT", "https://tomato-refund-agent.onrender.com").rstrip("/")
UNLOCK = "2026-12-20T18:30:00Z"  # 21 December 2026, 00:00 in India
SECRETS = r"gsk_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|tk-[A-Za-z0-9_-]{40,}"
results = []


def check(name, passed, detail=""):
    results.append(passed)
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def git(*args):
    done = subprocess.run(["git", *args], capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else None


def fetch(url, method="GET"):
    request = urllib.request.Request(url, method=method, headers={"User-Agent": "tomato-preflight"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, response.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:  # network problems
        return 0, str(e)


print("Local repository")
check("no uncommitted changes", git("status", "--porcelain") == "", "run git status")
unpushed = git("rev-list", "--count", "@{u}..HEAD")
check("everything is pushed", unpushed == "0", f"{unpushed} commits not pushed" if unpushed else "no upstream branch")
bad = [f for f in (git("ls-files") or "").splitlines() if re.search(r"(^|/)\.env$|\.db$|\.venv/|__pycache__", f)]
check("no .env, database or cache files are tracked", not bad, ", ".join(bad[:3]))
history = subprocess.run(["git", "log", "-p", "--all"], capture_output=True, text=True, errors="replace").stdout
found = len(re.findall(SECRETS, history))
check("no API keys anywhere in the git history", found == 0, f"{found} matches" if found else "")

print("\nGitHub")
match = re.search(r"github\.com[/:]([^/]+)/([^/\s]+?)(?:\.git)?$", git("remote", "get-url", "origin") or "")
if match:
    status, body = fetch(f"https://api.github.com/repos/{match[1]}/{match[2]}")
    info = json.loads(body) if status == 200 else {}
    check("repository is public", info.get("private") is False, f"api status {status}")
    check("repository was created after the brief unlocked", info.get("created_at", "") >= UNLOCK, f"created {info.get('created_at')}")
else:
    check("origin remote points to GitHub", False)

print("\nLive deployments (the first request can take a minute)")
status, body = fetch(GATEWAY + "/health")
providers = json.loads(body).get("providers", []) if status == 200 else []
check("gateway health, two providers", status == 200 and len(providers) >= 2, f"{providers}")
for path in ("/", "/dashboard", "/admin", "/docs", "/ui/ui.css"):
    check(f"gateway {path} opens", fetch(GATEWAY + path)[0] == 200)
check("/v1/models refuses a request without a key", fetch(GATEWAY + "/v1/models")[0] == 401)
check("/mcp refuses a request without a token", fetch(GATEWAY + "/mcp", "POST")[0] == 401)
check("/api/admin/teams refuses a request without a token", fetch(GATEWAY + "/api/admin/teams")[0] == 401)
check("refund agent health", fetch(AGENT + "/health")[0] == 200)
check("refund agent page opens", "Tomato Refund Agent" in fetch(AGENT + "/")[1])

print("\nDocs")
readme = open("README.md", encoding="utf-8").read() if os.path.exists("README.md") else ""
check("README names both live links", GATEWAY in readme and AGENT in readme)
check("README has test logins and an AI usage log", "## Test logins" in readme and "## AI usage log" in readme)
check("README test login has a real token, not the placeholder", "REPLACE_WITH" not in readme)
architecture = open("ARCHITECTURE.md", encoding="utf-8").read() if os.path.exists("ARCHITECTURE.md") else ""
check("ARCHITECTURE.md has a diagram, a data model and trade-offs",
      "```mermaid" in architecture and "## Data model" in architecture and "## Trade-offs" in architecture)
check(".env.example exists", os.path.exists(".env.example"))

print(f"\n{results.count(True)} passed, {results.count(False)} failed")
sys.exit(1 if False in results else 0)
