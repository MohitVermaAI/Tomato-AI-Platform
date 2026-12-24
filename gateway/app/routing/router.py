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
    """Carries why each provider was not used, so the caller (and the log) can say so."""
    def __init__(self, reasons: dict):
        self.reasons = reasons
        super().__init__(", ".join(f"{name}: {why}" for name, why in reasons.items()) or "no providers configured")


def chaos_failed(header: str | None) -> set[str]:
    """'fail-provider=groq' -> {'groq'}"""
    return {p.split("=", 1)[1].strip() for p in (header or "").split(",")
            if p.strip().startswith("fail-provider=")}


async def attempt(provider, body):
    """One call. Returns (result, retryable, reason). result is None on failure."""
    response = None
    try:
        started = time.monotonic()
        response = await provider.send(body)
        status = response.status_code
        if status in FALLBACK_STATUS or status >= 500:
            await response.aclose()
            return None, status >= 500 or status == 408, f"status {status}"
        first = rest = None
        if body.get("stream") and status == 200:
            rest = response.aiter_bytes()
            first = await anext(rest)  # nothing has reached the client yet
        else:
            await response.aread()
        record_latency(provider.name, time.monotonic() - started)
        return (provider, response, first, rest), False, ""
    except (httpx.HTTPError, StopAsyncIteration) as problem:
        if response is not None:
            await response.aclose()
        return None, True, type(problem).__name__


async def route(providers, body: dict, failed: set[str]):
    reasons = {}
    for provider in providers:
        # Chaos only affects this request, so it does not touch the breaker
        if provider.name in failed:
            reasons[provider.name] = "skipped (chaos header)"
            continue
        breaker = breakers.setdefault(provider.name, CircuitBreaker())
        if not breaker.allow():
            reasons[provider.name] = "skipped (circuit breaker open)"
            continue
        try:
            for number in range(ATTEMPTS):
                result, retryable, why = await attempt(provider, body)
                if result:
                    breaker.success()
                    return result
                reasons[provider.name] = why
                if not retryable or number == ATTEMPTS - 1:
                    break
                await asyncio.sleep(0.2 * 2 ** number + random.random() * 0.1)
            breaker.failure()
        except BaseException:
            breaker.probing = False  # never leave the breaker stuck in half-open
            raise
    raise AllProvidersFailed(reasons)
