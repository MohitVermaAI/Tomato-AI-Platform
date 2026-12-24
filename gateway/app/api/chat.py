import asyncio
import json
import time
import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from ..cache import semantic
from ..core.errors import error
from ..db import store
from ..guardrails import pii, schema
from ..guardrails.topics import blocked_topic, semantic_blocked_topic
from ..limits import budget, rate
from ..limits import usage as usage_totals
from ..routing.policy import order
from ..routing.router import AllProvidersFailed, chaos_failed, route
from ..tracing.trace import RequestTrace

router = APIRouter()


def bearer(request: Request) -> str:
    return request.headers.get("authorization", "").removeprefix("Bearer ")


def as_response(content: str, stream: bool, provider: str, model: str = "cache"):
    """Builds a finished answer, as JSON or as a one-chunk stream."""
    headers = {"X-Tomato-Provider": provider}
    choice = {"index": 0, "finish_reason": "stop"}
    if not stream:
        choice["message"] = {"role": "assistant", "content": content}
        return JSONResponse({"object": "chat.completion", "model": model, "choices": [choice]},
                            headers=headers)
    choice["delta"] = {"role": "assistant", "content": content}
    chunk = {"object": "chat.completion.chunk", "model": model, "choices": [choice]}
    sse = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"
    return Response(sse, headers=headers, media_type="text/event-stream")


@router.get("/v1/models")
async def models(request: Request):
    """Lets OpenAI-style clients list what they can ask for. Any other name is routed by the team policy."""
    if await store.find_team(bearer(request)) is None:
        return error(401, "Invalid API key", "authentication_error")
    names = ["auto", "cheapest", "fastest", "quality"] + [p.model for p in request.app.state.providers]
    return {"object": "list", "data": [{"id": n, "object": "model", "created": 0, "owned_by": "tomato"} for n in names]}


@router.get("/v1/usage")
async def usage(request: Request):
    team = await store.find_team(bearer(request))
    if team is None:
        return error(401, "Invalid API key", "authentication_error")
    tokens, cost_inr = await usage_totals.get(team.id)
    return {"tokens": tokens, "cost_inr": cost_inr, "budget_inr": team.budget_inr,
            "cache_hit_rate": semantic.hit_rate(team.id)}


def error_code_of(response) -> str | None:
    try:
        err = json.loads(response.body)["error"]
        return str(err.get("code") or err.get("type"))
    except Exception:
        return None


@router.post("/v1/chat/completions")
async def chat(request: Request):
    trace = RequestTrace()
    try:
        response = await handle(request, trace)
    except BaseException:
        trace.status = 500
        trace.emit()
        raise
    trace.status = response.status_code
    if response.status_code >= 400:
        trace.error_code = error_code_of(response)
    if not trace.deferred:
        trace.emit()
    return response


async def handle(request: Request, trace: RequestTrace):
    key = bearer(request)
    team = await store.find_team(key)
    if team is None:
        return error(401, "Invalid API key", "authentication_error")
    trace.team_id, trace.policy = team.id, team.policy
    try:
        body = await request.json()
        assert isinstance(body["messages"], list)
    except Exception:
        return error(400, "A JSON body with 'messages' is required", "invalid_request_error")
    trace.model, trace.stream = str(body.get("model")), bool(body.get("stream"))

    wait = rate.retry_after(store.hash_key(key), team.rpm)
    if wait is not None:
        return error(429, f"Rate limit of {team.rpm} requests per minute exceeded",
                     "rate_limit_error", "rate_limit_exceeded", {"Retry-After": str(wait)})

    topic = blocked_topic(body["messages"], team.blocked_topics)
    if topic:
        return error(400, f"Request blocked by team policy: {topic}",
                     "invalid_request_error", "content_policy_violation")
    # Everything after this line only sees redacted text
    original = body["messages"]
    body = {**body, "messages": pii.redact(original)}
    has_pii = body["messages"] != original
    wanted = schema.requested_schema(body)

    providers = order(request.app.state.providers, team.policy, body.get("model"))
    if team.blocked_topics:  # second layer: catches paraphrases, using the already redacted text
        waited = time.monotonic()
        topic = await semantic_blocked_topic(request.app.state.providers, body["messages"], team.blocked_topics,
                                             chaos_failed(request.headers.get("x-tomato-chaos")))
        trace.external += time.monotonic() - waited  # a call to another service, not gateway overhead
        if topic:
            return error(400, f"Request blocked by team policy: {topic}",
                         "invalid_request_error", "content_policy_violation")
    # Rough estimate for the reservation; real counts replace it afterwards
    prompt_estimate = len(json.dumps(body["messages"])) // 4
    output_estimate = body.get("max_tokens") or 500
    held_tokens = prompt_estimate + output_estimate
    held_cost = max((p.cost_inr(prompt_estimate, output_estimate) for p in providers), default=0)
    if not await budget.reserve(team, held_tokens, held_cost):
        return error(429, "Team budget exceeded", "insufficient_quota", "budget_exceeded")

    async def settle(provider=None, used=None, cost=0.0):
        tokens = 0
        if used:
            tokens = used.get("total_tokens", 0)
        if used and provider:
            cost = provider.cost_inr(used.get("prompt_tokens", 0), used.get("completion_tokens", 0))
        trace.tokens, trace.cost_inr = tokens, cost
        await budget.settle(team.id, held_tokens, held_cost, tokens, cost)

    chaos = request.headers.get("x-tomato-chaos")
    failed = chaos_failed(chaos)
    # Requests with PII are never cached: two customers can look identical once redacted
    query = None if has_pii or chaos else semantic.query_for(team.id, body)
    vector = None
    if query:
        waited = time.monotonic()
        answer, vector = await semantic.lookup(team.id, *query)
        trace.external += time.monotonic() - waited  # time spent waiting for the embedding API
        if answer is not None:
            trace.cache_hit, trace.provider = True, "cache"
            await settle()
            return as_response(answer, bool(body.get("stream")), "cache")

    def remember(content, finish_reason):
        if query and content and finish_reason == "stop":
            semantic.save(*query, vector, content)

    if wanted is not None:
        try:
            return await structured(providers, body, failed, wanted, settle, trace)
        except BaseException:
            await settle()
            raise

    trace.route_start()
    try:
        provider, upstream, first, rest = await route(providers, body, failed)
    except AllProvidersFailed as failure:
        trace.route_end()
        await settle()
        return error(503, f"All providers failed ({failure})", "provider_error")
    except BaseException:
        await settle()
        raise

    trace.route_end()
    trace.provider, trace.fallback = provider.name, provider is not providers[0]
    headers = {"X-Tomato-Provider": provider.name}
    if first is None:
        ok = upstream.status_code == 200
        data = upstream.json() if ok else {}
        await settle(provider, data.get("usage"))
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        if not message.get("tool_calls"):
            remember(message.get("content"), choice.get("finish_reason"))
        return Response(upstream.content, upstream.status_code, headers,
                        media_type="application/json")

    wants_usage = (body.get("stream_options") or {}).get("include_usage")

    async def stream():
        used, buffer = None, b""
        parts, finish, has_tools = [], None, False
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
                        for c in data.get("choices") or []:
                            delta = c.get("delta") or {}
                            parts.append(delta.get("content") or "")
                            has_tools = has_tools or bool(delta.get("tool_calls"))
                            finish = c.get("finish_reason") or finish
                        if not wants_usage:  # the gateway asked for usage itself, so the client must not see it
                            if not data.get("choices"):
                                continue  # usage-only or empty chunk
                            if data.get("usage") is not None:
                                data.pop("usage")
                                line = b"data: " + json.dumps(data).encode()
                    yield line + b"\n\n"
                chunk = await anext(rest, None)
            if not has_tools:
                remember("".join(parts), finish)
        except httpx.HTTPError:
            yield b'data: {"error": {"message": "stream interrupted"}}\n\n'
        finally:
            # Without provider counts (broken stream) charge the estimate
            used = used or {"total_tokens": held_tokens, "prompt_tokens": prompt_estimate,
                            "completion_tokens": output_estimate}
            await asyncio.shield(settle(provider, used))
            await upstream.aclose()
            trace.emit()

    trace.deferred = True  # the stream emits the trace when it finishes
    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)


async def structured(providers, body, failed, wanted, settle, trace):
    """Validates JSON output and retries once with the error message."""
    stream = bool(body.get("stream"))
    drop = ("response_format", "stream", "stream_options")
    request = {k: v for k, v in body.items() if k not in drop}
    request["messages"] = [schema.instruction(wanted), *body["messages"]]
    tokens, cost = 0, 0.0

    async def finish():
        await settle(used={"total_tokens": tokens}, cost=cost)

    for _ in range(2):  # first answer plus one repair
        try:
            trace.route_start()
            provider, upstream, _, _ = await route(providers, request, failed)
        except AllProvidersFailed as failure:
            trace.route_end()
            await finish()
            return error(503, f"All providers failed ({failure})", "provider_error")
        trace.route_end()
        trace.provider, trace.fallback = provider.name, provider is not providers[0]
        if upstream.status_code != 200:
            await finish()
            return Response(upstream.content, upstream.status_code, media_type="application/json")
        data = upstream.json()
        used = data.get("usage") or {}
        tokens += used.get("total_tokens", 0)
        cost += provider.cost_inr(used.get("prompt_tokens", 0), used.get("completion_tokens", 0))
        message = data["choices"][0]["message"]
        if message.get("tool_calls"):
            content, problem = None, None
        else:
            content, problem = schema.check(message.get("content") or "", wanted)
        if problem is None:
            await finish()
            if content is None:  # tool call: pass it through unchanged
                return JSONResponse(data, headers={"X-Tomato-Provider": provider.name})
            return as_response(content, stream, provider.name, data.get("model", provider.model))
        request["messages"] += [
            {"role": "assistant", "content": content},
            {"role": "user", "content": f"Invalid JSON: {problem}. Reply with corrected JSON only."}]
    await finish()
    return error(502, "Model output did not match the schema", "provider_error", "schema_validation_failed")
