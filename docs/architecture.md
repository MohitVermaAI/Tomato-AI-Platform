# Architecture

## Services

```
Team apps / Refund agent
        | team API key
        v
  GATEWAY (FastAPI, one process)  ----->  Groq, Gemini  (and the embedding API for the cache)
   |  hot path: auth, limits, guardrails, cache, routing
   |  background: trace worker, usage writer, eval runner
   v
  Postgres (Neon) or SQLite: teams, keys, usage, traces, prompts, datasets, eval runs
        ^
  Admin API and dashboard (same process, protected by ADMIN_TOKEN)
```

The refund agent is a separate service. It never calls a provider directly.

An MCP server (`/mcp`, same process, same admin token) exposes read-only questions about spend, usage, errors, provider health
and live prompt versions. It reads the same trace tables as the dashboard, so it never sees prompts or answers.

## Where the hot path ends

For one request, in order: look up the team (30 second memory cache), check the per-key rate limit, check blocked topics by
keyword, redact PII, order the providers by policy, check blocked topics with a small model call (only for teams that use topics),
reserve budget (memory), look in the cache, call the provider
(with retries and fallback), send the answer, settle usage (memory), put a trace on a queue.
The hot path ends when the answer is sent and `queue.put_nowait()` returns. Nothing after that waits for a database.
Background tasks write traces in batches (every 0.5 s) and usage deltas (every 1 s). If the trace queue is full
(10,000 items), the trace is dropped, never the request.

## Routing and the circuit breaker

Each team has a policy: `cheapest` (lowest listed price), `fastest` (lowest recent latency, moving average) or `quality`
(a score in config). A model name equal to a policy name overrides the team policy for that request. A model name of a known
provider is tried first. Anything else, such as `auto`, follows the policy.

For each provider the gateway makes up to 2 attempts, with a 0.2 s pause plus up to 0.1 s of random jitter between them, on 5xx, timeouts and network errors.
429 and auth errors skip straight to the next provider. A failure of a whole provider counts once towards its breaker:

- closed: requests flow. 3 failures in a row open it.
- open: the provider is skipped for 30 seconds.
- half-open: after 30 seconds one request is let through. Success closes the breaker. Failure opens it for another 30 seconds.

For streams, fallback only happens before the first chunk is sent. After that, an error ends the stream with an error event.
The chaos header skips a provider for that request only and does not touch the breaker.

## How the cache avoids wrong answers

- The cache key scope includes the team, the system prompt and every request parameter, so teams never share entries.
- Only single-turn plain questions are cached. Requests with tools, a response format, temperature above 0.3,
  multiple turns or detected PII are never cached (two customers can look identical after redaction).
- Exact text match is tried first. A semantic match needs cosine similarity of at least 0.95 (configurable).
- Even then the question must contain the same numbers and IDs and the same negation status as the cached one.
- Only answers that ended normally are stored. Entries expire after 1 hour. The cache holds at most 2000 entries.
- If the embedding API is slow or down, the lookup fails open to a normal provider call.
- Requests with the chaos header skip the cache so failure tests exercise the real path.

## Guardrails

PII (email, Indian phone numbers, Aadhaar, PAN) is replaced with placeholders in every message, including tool results,
before a provider sees it. Traces store only metadata, never prompts or answers.

Blocked topics are checked in two layers, both returning 400 `content_policy_violation`. First a keyword match (free, instant).
If that finds nothing and the team has blocked topics, a small model call (cheapest provider, temperature 0) classifies the redacted
message, which catches paraphrases such as "who should I vote for?" for the topic "politics". Verdicts are remembered for 10 minutes.
If no provider can answer the check, the request is allowed and only the keyword layer applied. The check was chosen over
embedding similarity because a similarity threshold for short topic words could not be calibrated without real data.
For JSON output the gateway puts the schema in a system message, validates the answer, and on failure
retries once with the validation error. If that fails too the caller gets a 502.

## Budgets

Before a call the gateway reserves an estimated cost, so parallel requests cannot all pass a nearly empty budget.
After the call the reservation is replaced by the real token counts from the provider (for streams the gateway asks for a usage chunk
and hides it from clients that did not request it). Cost is tokens times the configured price, converted to rupees.

## What breaks first at 10x traffic

1. The single process. Each request costs a few milliseconds of CPU, so one process tops out at a few hundred requests per second.
   More workers need shared state first (rate limits, usage, breakers, cache), which means Redis.
2. Embedding API latency and quota, since every cacheable request with a populated cache waits for one embedding.
3. Database connections and write volume from traces, even batched.
4. The providers' own rate limits, which the fallback chain only partly hides.

## Deviations from the brief

The control plane, trace worker and eval runner are modules in the gateway process, not separate deployments, to fit a free
single-service deployment. The trace queue is in memory, not Redis Streams or Kafka. The vector store is in memory.
Teams and keys are managed through the admin API and the `/admin` page, which live in the gateway process too.
Rate limits and budgets are enforced in memory, so a change made in the admin UI applies to the next request on that instance only.
