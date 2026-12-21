from contextlib import asynccontextmanager
import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel
from . import config
from .db import create_team, find_team, init_db
from .providers import load_providers
from .router import AllProvidersFailed, chaos_failed, route

@asynccontextmanager
async def lifespan(app):
    await init_db()  # server start hote hi tables banao
    yield


app = FastAPI(title="Tomato AI Gateway", lifespan=lifespan)
providers = load_providers()


def error(status: int, message: str, kind: str):
    """OpenAI jaisa error format, taaki OpenAI SDK samajh sake."""
    return JSONResponse({"error": {"message": message, "type": kind}}, status_code=status)


@app.get("/health")
async def health():
    return {"status": "ok", "providers": [p.name for p in providers]}


@app.get("/api/eval/providers")
async def eval_providers():
    if not config.ENABLE_TEST_HOOKS:
        return error(404, "Not found", "not_found")
    return {"providers": [p.name for p in providers]}


class TeamIn(BaseModel):
    rpm: int | None = None
    budget_inr: float | None = None
    blocked_topics: list[str] = []


@app.post("/api/eval/team")
async def eval_team(data: TeamIn | None = None):
    if not config.ENABLE_TEST_HOOKS:
        return error(404, "Not found", "not_found")
    data = data or TeamIn()
    return {"api_key": await create_team(data.rpm, data.budget_inr, data.blocked_topics)}


@app.post("/v1/chat/completions")
async def chat(request: Request):
    token = request.headers.get("authorization", "").removeprefix("Bearer ")
    team = await find_team(token)
    if team is None:
        return error(401, "Invalid API key", "authentication_error")
    try:
        body = await request.json()
        assert isinstance(body["messages"], list)
    except Exception:
        return error(400, "JSON body with a 'messages' list is required", "invalid_request_error")

    failed = chaos_failed(request.headers.get("x-tomato-chaos"))
    try:
        provider, upstream, first, rest = await route(providers, body, failed)
    except AllProvidersFailed:
        return error(503, "All providers failed", "provider_error")

    headers = {"X-Tomato-Provider": provider.name}
    if first is None:
        return Response(upstream.content, upstream.status_code, headers,
                        media_type="application/json")

    async def stream():
        try:
            yield first
            async for chunk in rest:
                yield chunk
        except httpx.HTTPError:
            # Aadha jawab ja chuka hai, ab fallback nahi: saaf error bhejo
            yield b'data: {"error": {"message": "stream interrupted"}}\n\n'
        finally:
            await upstream.aclose()

    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)
