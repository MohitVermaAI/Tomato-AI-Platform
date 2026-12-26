# Tomato AI Platform

An OpenAI-compatible LLM gateway for Tomato's product teams: routing, fallback, caching, guardrails,
budgets, a prompt registry with evals, and tracing. A refund-resolution agent runs on top of it as proof.

Live gateway: https://tomato-ai-platform-yf09.onrender.com  (dashboard: `/dashboard`, MCP server: `/mcp`)
Live refund agent: https://tomato-refund-agent.onrender.com
Both run on Render's free plan and sleep after 15 idle minutes, so the first request can take about a minute.

## What is in this repo

| Path | What it is |
|---|---|
| `gateway/` | The gateway (data plane) plus the admin API, dashboard, trace worker and eval runner, in one FastAPI service |
| `refund-agent/` | Reference app. It calls LLMs only through the gateway, with tools on a mock orders database |
| `scripts/` | `preflight.py` (checks before submitting), `live_check.py` and `sdk_check.py` (end-to-end checks of a running gateway), `load_test.py`, `prompt_eval_demo.py`, `mcp_demo.py`, `smoke_test.py`, `guardrail_test.py` |
| `ARCHITECTURE.md` | Diagram, data model, how it works, trade-offs, what breaks first |

## Requirements covered

| | Status | Where |
|---|---|---|
| M1 Gateway: streaming, tool calls, 2 providers (Groq, Gemini), per-team keys | Done | `gateway/app/api/chat.py` |
| M2 Policies, retries, fallback, circuit breaker, chaos header | Done | `gateway/app/routing/` |
| M3 Token and rupee budgets, per-key rpm, clear 429s | Done | `gateway/app/limits/` |
| M4 Semantic cache: threshold, TTL, per-team isolation, hit rate | Done | `gateway/app/cache/semantic.py` |
| M5 PII redaction, blocked topics, JSON schema repair | Done | `gateway/app/guardrails/` |
| M6 Versioned prompts, eval runs, promotion without a deploy | Done | `gateway/app/db/registry.py`, `gateway/app/evals/` |
| M7 Async traces, dashboard (p50, p95, errors, spend by team) | Done | `gateway/app/tracing/`, `/dashboard` |
| M8 Refund agent through the gateway | Done | `refund-agent/` |
| G1 Admin UI and control plane: named teams, limits, policies, key creation and revoking | Done. The dashboard, admin page and agent page share one design with light and dark themes, loading skeletons and busy buttons | `/admin`, `gateway/app/api/control.py`, `gateway/app/dashboard/` |
| G2 Load test | Done, numbers below | `scripts/load_test.py` |
| G3 Shadow traffic | Not done | |
| Bonus: MCP server over the platform | Done | `gateway/app/mcp_server.py` |
| Bonus: A/B routing, Hindi PII | Not done | |

## Run it locally

```bash
cd gateway
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp ../.env.example ../.env          # then fill in the keys and ADMIN_TOKEN
.venv/bin/python -m pytest          # 43 tests, no API keys needed (the refund agent has 8 more)
.venv/bin/python -m uvicorn app.main:app --env-file ../.env
```

Or with Docker: `docker compose up --build` (not tested by the author; the local steps above are).
Deployment used for the live link: Render (Docker, root directory `gateway`) with a Neon Postgres database.

## API

| Endpoint | Auth | Purpose |
|---|---|---|
| `POST /v1/chat/completions` | team key | OpenAI-compatible, `stream` and `tools` supported. Header `X-Tomato-Chaos: fail-provider=<name>` treats a provider as failing for that request |
| `GET /v1/models` | team key | Model names a client may use. Unknown names are routed by policy |
| `GET /v1/usage` | team key | Tokens, rupees spent, cache hit rate |
| `POST /mcp` | `MCP_TOKEN` or `ADMIN_TOKEN` | MCP server (streamable HTTP), see below |
| `POST /v1/prompts/{name}/render` | team key | The live version of a prompt, with variables filled in |
| `POST /api/eval/team`, `GET /api/eval/providers` | none, only if `ENABLE_TEST_HOOKS=true` | Hooks for the automated tests |
| `GET /dashboard`, `GET /api/admin/summary`, `GET /api/admin/traces` | `ADMIN_TOKEN` | Dashboard data |
| `/api/admin/prompts`, `/promote`, `/datasets`, `/evals` | `ADMIN_TOKEN` | Prompt registry and eval runs |
| `GET /admin` (page), `/api/admin/teams`, `/api/admin/teams/{id}/keys`, `DELETE /api/admin/keys/{key_id}` | `ADMIN_TOKEN` | Create, list and change teams and limits, create and revoke keys. Keys are shown once and stored only as hashes |

Any model name the gateway does not know (for example `"auto"`) is routed by the team's policy.

## MCP server

An AI assistant can ask the platform questions such as "which team spent the most yesterday?". Tools (all read-only,
numbers only, never prompts or answers): `top_spenders`, `team_usage`, `platform_summary`, `provider_health`
(includes circuit breaker state), `recent_errors`, `live_prompts`. Periods are `today`, `yesterday`, `last_hour`,
`last_24h`, `last_7d`; days are calendar days in Indian time.

Connect any MCP client that supports streamable HTTP to `https://<gateway>/mcp` with the header
`Authorization: Bearer <MCP_TOKEN>`. `MCP_TOKEN` is a separate read-only token that is accepted only on `/mcp`, so it can be shared
without giving admin access. To try it from a terminal:

    ADMIN_TOKEN=<MCP_TOKEN or ADMIN_TOKEN> BASE=https://<gateway> python3 scripts/mcp_demo.py

## Measured results

**Load test (G2).** 50 concurrent streams, 500 requests, fake provider with a fixed 500 ms delay (removed from the numbers),
semantic cache off, 8 core laptop, Python 3.10, uvloop and httptools, server started with `--log-level warning`.

| Concurrency | p50 | p95 | p99 |
|---|---|---|---|
| 50 streams | 12.5 ms | 42.6 ms | 58.1 ms |
| 10 streams | 16.8 ms | 40.6 ms | 50.5 ms |

The margin to the 50 ms target is thin. The same test with every request logged to a terminal gave p95 of 332 ms,
so access logging is off in the Docker image. The load generator ran on the same machine as the gateway.
Numbers on the free Render plan will be higher because it has a very small CPU.
Reproduce with the command in the header of `scripts/load_test.py`.

**Prompt evals.** Refund-eligibility prompt, 10 cases, temperature 0. v1 has no policy text, v2 includes it.
v1 scored 0.6 to 0.8 across runs (varies by run and model), v2 scored 1.0 on both Groq and Gemini in every complete run.
Ten cases is a small sample.

## Known limits

- State is in memory (rate limits, circuit breakers, usage totals, cache, trace queue). The gateway must run as one
  instance. Moving this state to Redis is the first step to scale out.
- Usage is written to the database once per second, so a crash can lose about one second of usage.
- Topic blocking has two layers: keywords, then a small model call that catches paraphrases. The model call adds latency and one extra provider request for teams that use blocked topics, can be fooled by a determined prompt injection, and is skipped (fail open) if the providers are down.
- The cache vector store is in memory, not pgvector or Qdrant. The similarity threshold was chosen from one measured pair, not tuned on a dataset.
- Prices in `gateway/app/core/config.py` are estimates and USD to INR is a fixed setting.
- The control plane, trace worker and eval runner run inside the gateway process, not as separate services.

## Test logins

| What | How to get in |
|---|---|
| Live gateway | https://tomato-ai-platform-yf09.onrender.com (landing page with a quick start) |
| Dashboard and admin page | Open `/dashboard` or `/admin` and enter the read-only token `ukrID9J8IMzLoSRHTlBBSNAS21753KfZ`. It can read everything and change nothing |
| An API key to call the gateway | No login needed. `POST /api/eval/team` creates a team and returns its `api_key` (the test hook the brief asks for) |
| MCP server | `/mcp` with the same read-only token as `Authorization: Bearer ...` |
| Refund agent | https://tomato-refund-agent.onrender.com, no login. Use orders TOM-1001 to TOM-1008, and *Reset demo data* to repeat a demo |

The admin token (which can create teams, revoke keys and change budgets) is not shared.

## AI usage log

This project was built with an AI assistant (Claude, in a chat). How I used it:

- **Planning.** I gave it the brief. We agreed on the architecture and an order of work: gateway, limits, guardrails, cache, traces, prompt registry and evals, refund agent, control plane, MCP server.
- **Code, tests and docs.** The assistant wrote most of the code, the tests and the documentation, one step at a time. I ran every step on my machine, pasted the real output back, and decided what to do next.
- **Real services.** I created the accounts (Groq, Gemini, Neon, Render, UptimeRobot), set the keys, deployed, and ran the live checks and load test myself.
- **What real runs found.** Several problems only appeared with real providers and were fixed after measuring: Gemini rejecting tool calls made by another provider, free-tier rate limits making an eval look worse than it was, slow embedding calls, and access logging slowing the gateway.
- **Product choices I asked for.** The control plane and admin page, the separate read-only tokens, the loading skeletons and busy buttons, and the light and dark themes.

Limits I know about are listed in "Known limits" above and in `ARCHITECTURE.md`.
