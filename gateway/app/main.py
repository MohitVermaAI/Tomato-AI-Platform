import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from .api import admin, chat, control, eval_hooks, registry as prompt_api
from .cache import semantic
from .db import registry
from .db.store import init_db
from .limits import usage
from .mcp_server import McpAuth, mcp
from .providers.base import load_providers
from .tracing import pipeline


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await registry.fail_interrupted()
    warm = asyncio.create_task(semantic.warm_up())
    worker = pipeline.start()
    flusher = usage.start()
    async with mcp.session_manager.run():  # the MCP endpoint needs its session manager running
        yield
    warm.cancel()
    await pipeline.stop(worker)  # write any traces still waiting
    await usage.stop(flusher)


app = FastAPI(title="Tomato AI Gateway", lifespan=lifespan)
app.state.providers = load_providers()
app.include_router(chat.router)
app.include_router(eval_hooks.router)
app.include_router(admin.router)
app.include_router(control.router)
app.include_router(prompt_api.router)
app.router.routes.extend(mcp.streamable_http_app().routes)  # serves POST /mcp
app.add_middleware(McpAuth)


@app.get("/health")
async def health():
    return {"status": "ok", "providers": [p.name for p in app.state.providers]}
