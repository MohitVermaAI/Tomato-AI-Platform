"""Eval runner: every prompt version is tried on every model, on every dataset case."""
import asyncio
import re
import time
from collections import Counter

import httpx
from ..core import config
from ..db import registry
from ..db.metrics import percentile
from ..prompts.render import render

MAX_CALLS = 300
background: set = set()  # keeps references so running tasks are not garbage collected


def normalize(text: str) -> str:
    return re.sub(r"[^\w ]+", "", text.lower()).strip()


def is_correct(answer: str, expected: str, match: str) -> bool:
    answer, expected = normalize(answer), normalize(expected)
    return expected in answer if match == "contains" else answer == expected


async def ask(provider, prompt: str):
    """One call to one provider, no fallback. Returns (answer, ms, cost, status); answer is None on failure."""
    body = {"messages": [{"role": "user", "content": prompt}], "temperature": 0, "max_tokens": 1000}
    status = None
    for number in range(4):
        started = time.monotonic()
        try:
            response = await provider.send(body)
            await response.aread()
        except httpx.HTTPError:
            status = "network"
            await asyncio.sleep(2 ** number)
            continue
        status = response.status_code
        if status == 200:
            data = response.json()
            usage = data.get("usage") or {}
            answer = data["choices"][0]["message"].get("content") or ""
            cost = provider.cost_inr(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
            return answer, (time.monotonic() - started) * 1000, cost, 200
        if status != 429 and status < 500:
            break
        if number == 3:
            break  # last attempt, nothing left to wait for
        fallback = (15, 30, 60)[number]  # per-minute limits need a long pause to clear
        try:
            wait = float(response.headers.get("retry-after", fallback))
        except ValueError:
            wait = fallback
        await asyncio.sleep(min(max(wait, 1), 60))
    return None, None, None, status


async def run_eval(run_id: int, prompt_name: str, versions: list, providers: list, dataset):
    try:
        templates = {v: (await registry.get_version(prompt_name, v))[1] for v in versions}
        locks = {p.name: asyncio.Semaphore(1) for p in providers}  # one call at a time per provider
        last_call: dict = {}
        jobs = [(v, p, case) for v in versions for p in providers for case in dataset.cases]

        async def one(job):
            version, provider, case = job
            async with locks[provider.name]:
                gap = config.EVAL_CALL_INTERVAL - (time.monotonic() - last_call.get(provider.name, -1e9))
                if gap > 0:
                    await asyncio.sleep(gap)  # keep under the provider's requests-per-minute limit
                last_call[provider.name] = time.monotonic()
                return job, await ask(provider, render(templates[version], case["vars"]))

        done = await asyncio.gather(*(one(j) for j in jobs))
        groups: dict = {}
        for (version, provider, case), outcome in done:
            groups.setdefault((version, provider.name), []).append((case, outcome))
        rows = []
        for (version, name), items in groups.items():
            answered = [(c, o) for c, o in items if o[0] is not None]
            correct = sum(is_correct(o[0], c["expected"], dataset.match) for c, o in answered)
            latencies = [o[1] for _, o in answered]
            codes = Counter(str(o[3]) for _, o in items if o[0] is None)
            rows.append({
                "version": version, "provider": name, "cases": len(items), "answered": len(answered),
                "errors": len(items) - len(answered), "error_codes": dict(codes),
                # Accuracy only counts questions that were answered; failed calls are reported separately
                "accuracy": round(correct / len(answered), 3) if answered else None,
                "p50_ms": percentile(latencies, 50), "p95_ms": percentile(latencies, 95),
                "avg_cost_inr": round(sum(o[2] for _, o in answered) / len(answered), 6) if answered else None,
                "total_cost_inr": round(sum(o[2] for _, o in answered), 6),
            })
        complete = not any(r["errors"] for r in rows)
        scored = [r for r in rows if r["accuracy"] is not None]
        best = max(scored, key=lambda r: (r["accuracy"], -(r["avg_cost_inr"] or 0))) if complete and scored else None
        await registry.finish_run(run_id, "done", {
            "rows": rows, "complete": complete,
            "best": {"version": best["version"], "provider": best["provider"]} if best else None})
    except Exception as error:
        await registry.finish_run(run_id, "failed", error=f"{type(error).__name__}: {error}"[:300])


def start(*args) -> None:
    task = asyncio.create_task(run_eval(*args))
    background.add(task)
    task.add_done_callback(background.discard)
