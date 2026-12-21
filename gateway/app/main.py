import secrets
import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from . import config
from .providers import load_providers
from .router import AllProvidersFailed, chaos_failed, route

app = FastAPI(title="Tomato AI Gateway")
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


@app.post("/v1/chat/completions")
async def chat(request: Request):
    token = request.headers.get("authorization", "").removeprefix("Bearer ")
    if not secrets.compare_digest(token.encode(), config.GATEWAY_API_KEY.encode()):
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
