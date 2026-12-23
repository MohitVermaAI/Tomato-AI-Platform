"""Semantic cache, isolated per team (in memory, single instance)."""
import asyncio
import hashlib
import json
import logging
import re
import time
from collections import defaultdict
import httpx
import numpy as np
from ..core import config
from ..guardrails.text import text_of
from ..providers.base import client

log = logging.getLogger("uvicorn.error")  # shows in the server terminal
entries: dict[str, list] = defaultdict(list)  # scope -> [(expires, text, vector, answer)]
stats: dict[int, dict] = defaultdict(lambda: {"hits": 0, "lookups": 0})
NEGATIONS = re.compile(r"\b(not|no|never|without|cannot)\b|n't")
MAX_PER_SCOPE = 500
MAX_TOTAL = 2000  # a vector is about 12 KB, so this keeps the cache near 25 MB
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


def unit(vector) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float32)
    norm = np.linalg.norm(array)
    return array / norm if norm else array


def cosine(a, b) -> float:
    return float(unit(a) @ unit(b))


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
    if answer is None and config.CACHE_SEMANTIC and any(e[2] is not None for e in live):
        vector = await embed(text, config.CACHE_EMBED_TIMEOUT)
        reason = "embedding failed or timed out"
        if vector:
            near = [e for e in live if e[2] is not None and same_facts(text, e[1])]
            score, best = 0.0, None
            if near:
                scores = np.stack([e[2] for e in near]) @ unit(vector)  # one matrix product for all entries
                top = int(np.argmax(scores))
                score, best = float(scores[top]), near[top][3]
            answer = best if score >= config.CACHE_THRESHOLD else None
            reason = f"best similarity {score:.3f}, threshold {config.CACHE_THRESHOLD}"
    if answer is not None:
        stats[team_id]["hits"] += 1
    log.info("cache %s (%d entries, %s)", "HIT" if answer is not None else "MISS", len(live), reason)
    return answer, vector


async def fill_vector(entry: list):
    vector = await embed(entry[1], 15.0)
    entry[2] = unit(vector) if vector is not None else None


def save(scope: str, text: str, vector, answer: str):
    entry = [time.time() + config.CACHE_TTL_SECONDS, text, unit(vector) if vector is not None else None, answer]
    entries[scope].append(entry)
    del entries[scope][:-MAX_PER_SCOPE]
    while sum(len(v) for v in entries.values()) > MAX_TOTAL:  # evict the oldest entry of any team
        oldest = min((v for v in entries.values() if v), key=lambda v: v[0][0])
        oldest.pop(0)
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
