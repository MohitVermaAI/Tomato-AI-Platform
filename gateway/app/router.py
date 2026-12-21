"""Routing + fallback: ek provider fail ho to agla try karo."""
import httpx

# Ye errors provider ki taraf ke hain, to doosra provider try karna sahi hai.
# 400 jaisi galti client ki hai, wo seedha wapas jaati hai.
FALLBACK_STATUS = {401, 403, 404, 408, 429}


class AllProvidersFailed(Exception):
    pass


def chaos_failed(header: str | None) -> set[str]:
    """'fail-provider=groq' -> {'groq'}"""
    parts = (header or "").split(",")
    return {p.split("=", 1)[1].strip() for p in parts
            if p.strip().startswith("fail-provider=")}


async def route(providers, body: dict, failed: set[str]):
    """Returns (provider, response, first_chunk, baaki_stream)."""
    # Agar client ne kisi provider ka model maanga hai to wo pehle, warna policy order
    ordered = sorted(providers, key=lambda p: p.model != body.get("model"))
    for provider in ordered:
        if provider.name in failed:
            continue
        response = None
        try:
            response = await provider.send(body)
            if response.status_code in FALLBACK_STATUS or response.status_code >= 500:
                await response.aclose()
                continue
            if body.get("stream") and response.status_code == 200:
                # Pehla chunk yahin padho: ab tak client ko kuch nahi gaya,
                # isliye fail hone par fallback safe hai
                chunks = response.aiter_bytes()
                first = await anext(chunks)
                return provider, response, first, chunks
            await response.aread()
            return provider, response, None, None
        except (httpx.HTTPError, StopAsyncIteration):
            if response is not None:
                await response.aclose()
    raise AllProvidersFailed()
