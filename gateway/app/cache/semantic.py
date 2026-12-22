"""Semantic cache, isolated per team (in memory, single instance)."""
import asyncio
import hashlib
import json
import logging
import math
import re
import time
from collections import defaultdict
import httpx
from ..core import config
from ..guardrails.text import text_of
from ..providers.base import client

log = logging.getLogger("uvicorn.error")  # shows in the server terminal
entries: dict[str, list] = defaultdict(list)  # scope -> [(expires, text, vector, answer)]
stats: dict[int, dict] = defaultdict(lambda: {"hits": 0, "lookups": 0})
NEGATIONS = re.compile(r"\b(not|no|never|without|cannot)\b|n't")
MAX_PER_SCOPE = 500
background: set = set()  # keeps references so tasks are not garbage collected


def query_for(team_id: int, body: dict) -> tuple[str, str] | None:
    """Returns (scope, question) if the request is safe to cache."""
    messages = body["messages"]
    turns = [m for m in messages if m.get("role") != "system"]
    if (len(turns) != 1 or turns[0].get("role") != "user" or body.get("tools")
            or body.get("response_format") or (body.get("temperature") or 0) > 0.3
            or not isinstance(turns[0].get("content"), str)):
        return None
    # Team, system prompt and every parameter must match exactly
    rest = {k: v for k, v in body.items() if k not in ("messages", "stream", "stream_options")}
    system = [text_of(m) for m in messages if m.get("role") == "system"]
    scope = hashlib.sha256(json.dumps([team_id, system, rest], sort_keys=True).encode())
    return scope.hexdigest(), " ".join(turns[0]["content"].lower().split()).rstrip(" ?!.")


async def embed(text: str, timeout: float) -> list[float] | None:
    key = config.REAL_PROVIDERS["gemini"]["key"]
    if not key:
        return None
    try:
        response = await client.post(config.EMBEDDING_URL, timeout=timeout,
                                     headers={"Authorization": f"Bearer {key}"},
                                     json={"model": config.EMBEDDING_MODEL, "input": text})
        response.raise_for_status()
        return response.json()["data"][0]["embedding"]
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        return None  # fail open: the cache must never break a request


def cosine(a, b) -> float:
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b)) / norm if norm else 0.0


def same_facts(a: str, b: str) -> bool:
    """Different numbers, IDs or negation mean a different question."""
    numbers = lambda t: sorted(re.findall(r"\w*\d\w*", t))
    return numbers(a) == numbers(b) and bool(NEGATIONS.search(a)) == bool(NEGATIONS.search(b))


async def lookup(team_id: int, scope: str, text: str):
    """Returns (answer or None, vector)."""
    stats[team_id]["lookups"] += 1
    live = [e for e in entries[scope] if e[0] > time.time()]
    entries[scope] = live
    answer = next((e[3] for e in live if e[1] == text), None)
    vector, reason = None, "exact" if answer is not None else "no stored vectors"
    # Only pay for an embedding call when there is something to compare with
    if answer is None and config.CACHE_SEMANTIC and any(e[2] for e in live):
        vector = await embed(text, config.CACHE_EMBED_TIMEOUT)
        reason = "embedding failed or timed out"
        if vector:
            scored = [(cosine(vector, e[2]), e[3]) for e in live if e[2] and same_facts(text, e[1])]
            score, best = max(scored, key=lambda s: s[0], default=(0, None))
            answer = best if score >= config.CACHE_THRESHOLD else None
            reason = f"best similarity {score:.3f}, threshold {config.CACHE_THRESHOLD}"
    if answer is not None:
        stats[team_id]["hits"] += 1
    log.info("cache %s (%d entries, %s)", "HIT" if answer is not None else "MISS", len(live), reason)
    return answer, vector


async def fill_vector(entry: list):
    entry[2] = await embed(entry[1], 15.0)


def save(scope: str, text: str, vector, answer: str):
    entry = [time.time() + config.CACHE_TTL_SECONDS, text, vector, answer]
    entries[scope].append(entry)
    del entries[scope][:-MAX_PER_SCOPE]
    if vector is None and config.CACHE_SEMANTIC:  # embed after the response, off the hot path
        task = asyncio.create_task(fill_vector(entry))
        background.add(task)
        task.add_done_callback(background.discard)


async def warm_up():
    """Opens the connection to the embedding API at startup."""
    if config.CACHE_SEMANTIC:
        await embed("warm up", 15.0)


def hit_rate(team_id: int) -> float:
    s = stats[team_id]
    return s["hits"] / s["lookups"] if s["lookups"] else 0.0
