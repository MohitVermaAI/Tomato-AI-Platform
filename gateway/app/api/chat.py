import asyncio
import json
import httpx
from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse
from ..core.errors import error
from ..db import store
from ..limits import budget, rate
from ..routing.policy import order
from ..routing.router import AllProvidersFailed, chaos_failed, route

router = APIRouter()


def bearer(request: Request) -> str:
    return request.headers.get("authorization", "").removeprefix("Bearer ")


@router.get("/v1/usage")
async def usage(request: Request):
    team = await store.find_team(bearer(request))
    if team is None:
        return error(401, "Invalid API key", "authentication_error")
    used = await store.get_usage(team.id)
    return {"tokens": used.tokens, "cost_inr": used.cost_inr, "budget_inr": team.budget_inr}


@router.post("/v1/chat/completions")
async def chat(request: Request):
    key = bearer(request)
    team = await store.find_team(key)
    if team is None:
        return error(401, "Invalid API key", "authentication_error")
    try:
        body = await request.json()
        assert isinstance(body["messages"], list)
    except Exception:
        return error(400, "A JSON body with 'messages' is required", "invalid_request_error")

    wait = rate.retry_after(store.hash_key(key), team.rpm)
    if wait is not None:
        return error(429, f"Rate limit of {team.rpm} requests per minute exceeded",
                     "rate_limit_error", "rate_limit_exceeded", {"Retry-After": str(wait)})

    providers = order(request.app.state.providers, team.policy, body.get("model"))
    # Rough estimate for the reservation; real counts replace it afterwards
    prompt_estimate = len(json.dumps(body["messages"])) // 4
    output_estimate = body.get("max_tokens") or 500
    held_tokens = prompt_estimate + output_estimate
    held_cost = max((p.cost_inr(prompt_estimate, output_estimate) for p in providers), default=0)
    if not await budget.reserve(team, held_tokens, held_cost):
        return error(429, "Team budget exceeded", "insufficient_quota", "budget_exceeded")

    async def settle(provider=None, used=None):
        tokens = cost = 0
        if used:
            tokens = used.get("total_tokens", 0)
            cost = provider.cost_inr(used.get("prompt_tokens", 0), used.get("completion_tokens", 0))
        await budget.settle(team.id, held_tokens, held_cost, tokens, cost)

    try:
        failed = chaos_failed(request.headers.get("x-tomato-chaos"))
        provider, upstream, first, rest = await route(providers, body, failed)
    except AllProvidersFailed:
        await settle()
        return error(503, "All providers failed", "provider_error")
    except BaseException:
        await settle()
        raise

    headers = {"X-Tomato-Provider": provider.name}
    if first is None:
        ok = upstream.status_code == 200
        await settle(provider, upstream.json().get("usage") if ok else None)
        return Response(upstream.content, upstream.status_code, headers,
                        media_type="application/json")

    wants_usage = (body.get("stream_options") or {}).get("include_usage")

    async def stream():
        used, buffer = None, b""
        try:
            chunk = first
            while chunk is not None:
                *lines, buffer = (buffer + chunk).split(b"\n")
                for line in lines:
                    line = line.rstrip(b"\r")
                    if not line:
                        continue
                    if line.startswith(b"data: {"):
                        data = json.loads(line[6:])
                        used = data.get("usage") or used
                        # Hide the usage-only chunk if the client did not ask for it
                        if not wants_usage and data.get("usage") and not data.get("choices"):
                            continue
                    yield line + b"\n\n"
                chunk = await anext(rest, None)
        except httpx.HTTPError:
            yield b'data: {"error": {"message": "stream interrupted"}}\n\n'
        finally:
            # Without provider counts (broken stream) charge the estimate
            used = used or {"total_tokens": held_tokens, "prompt_tokens": prompt_estimate,
                            "completion_tokens": output_estimate}
            await asyncio.shield(settle(provider, used))
            await upstream.aclose()

    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)
