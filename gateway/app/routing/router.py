"""Retry with backoff, then fall back to the next provider."""
import asyncio
import random
import time
import httpx
from .breaker import CircuitBreaker
from .policy import record_latency

FALLBACK_STATUS = {401, 403, 404, 408, 429}
ATTEMPTS = 2
breakers: dict[str, CircuitBreaker] = {}


class AllProvidersFailed(Exception):
    pass


def chaos_failed(header: str | None) -> set[str]:
    """'fail-provider=groq' -> {'groq'}"""
    return {p.split("=", 1)[1].strip() for p in (header or "").split(",")
            if p.strip().startswith("fail-provider=")}


async def attempt(provider, body):
    """One call. Returns (result, retryable). result is None on failure."""
    response = None
    try:
        started = time.monotonic()
        response = await provider.send(body)
        status = response.status_code
        if status in FALLBACK_STATUS or status >= 500:
            await response.aclose()
            return None, status >= 500 or status == 408
        first = rest = None
        if body.get("stream") and status == 200:
            rest = response.aiter_bytes()
            first = await anext(rest)  # nothing has reached the client yet
        else:
            await response.aread()
        record_latency(provider.name, time.monotonic() - started)
        return (provider, response, first, rest), False
    except (httpx.HTTPError, StopAsyncIteration):
        if response is not None:
            await response.aclose()
        return None, True


async def route(providers, body: dict, failed: set[str]):
    for provider in providers:
        # Chaos only affects this request, so it does not touch the breaker
        if provider.name in failed:
            continue
        breaker = breakers.setdefault(provider.name, CircuitBreaker())
        if not breaker.allow():
            continue
        try:
            for number in range(ATTEMPTS):
                result, retryable = await attempt(provider, body)
                if result:
                    breaker.success()
                    return result
                if not retryable or number == ATTEMPTS - 1:
                    break
                await asyncio.sleep(0.2 * 2 ** number + random.random() * 0.1)
            breaker.failure()
        except BaseException:
            breaker.probing = False  # never leave the breaker stuck in half-open
            raise
    raise AllProvidersFailed()
