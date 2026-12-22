"""Eval runner: every prompt version is tried on every model, on every dataset case."""
import asyncio
import re
import time
from ..db import registry
from ..db.metrics import percentile
from ..prompts.render import render
from ..routing.router import attempt

MAX_CALLS = 300
background: set = set()  # keeps references so running tasks are not garbage collected


def normalize(text: str) -> str:
    return re.sub(r"[^\w ]+", "", text.lower()).strip()


def is_correct(answer: str, expected: str, match: str) -> bool:
    answer, expected = normalize(answer), normalize(expected)
    return expected in answer if match == "contains" else answer == expected


async def ask(provider, prompt: str):
    """One call to one provider. No fallback and no circuit breaker: we want this model's result."""
    body = {"messages": [{"role": "user", "content": prompt}], "temperature": 0, "max_tokens": 1000}
    for number in range(2):
        started = time.monotonic()
        result, retryable = await attempt(provider, body)
        if result:
            data = result[1].json()
            usage = data.get("usage") or {}
            answer = (data["choices"][0]["message"].get("content") or "")
            cost = provider.cost_inr(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
            return answer, (time.monotonic() - started) * 1000, cost
        if not retryable:
            break
        await asyncio.sleep(1)
    return None


async def run_eval(run_id: int, prompt_name: str, versions: list, providers: list, dataset):
    try:
        templates = {v: (await registry.get_version(prompt_name, v))[1] for v in versions}
        semaphore = asyncio.Semaphore(2)  # free provider tiers have low rate limits
        jobs = [(v, p, case) for v in versions for p in providers for case in dataset.cases]

        async def one(job):
            version, provider, case = job
            async with semaphore:
                outcome = await ask(provider, render(templates[version], case["vars"]))
            return job, outcome

        done = await asyncio.gather(*(one(j) for j in jobs))
        groups: dict = {}
        for (version, provider, case), outcome in done:
            groups.setdefault((version, provider.name), []).append((case, outcome))
        rows = []
        for (version, name), items in groups.items():
            ok = [o for _, o in items if o]
            correct = sum(1 for c, o in items if o and is_correct(o[0], c["expected"], dataset.match))
            latencies = [o[1] for o in ok]
            rows.append({
                "version": version, "provider": name, "cases": len(items), "errors": len(items) - len(ok),
                "accuracy": round(correct / len(items), 3),
                "p50_ms": percentile(latencies, 50), "p95_ms": percentile(latencies, 95),
                "avg_cost_inr": round(sum(o[2] for o in ok) / len(ok), 6) if ok else None,
                "total_cost_inr": round(sum(o[2] for o in ok), 6),
            })
        best = max(rows, key=lambda r: (r["accuracy"], -(r["avg_cost_inr"] or 0)))
        await registry.finish_run(run_id, "done", {"rows": rows, "best": {"version": best["version"], "provider": best["provider"]}})
    except Exception as error:
        await registry.finish_run(run_id, "failed", error=f"{type(error).__name__}: {error}"[:300])


def start(*args) -> None:
    task = asyncio.create_task(run_eval(*args))
    background.add(task)
    task.add_done_callback(background.discard)
