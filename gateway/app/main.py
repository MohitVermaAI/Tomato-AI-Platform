import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from .api import admin, chat, eval_hooks
from .cache import semantic
from .db.store import init_db
from .providers.base import load_providers
from .tracing import pipeline


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    warm = asyncio.create_task(semantic.warm_up())
    worker = pipeline.start()
    yield
    warm.cancel()
    await pipeline.stop(worker)  # write any traces still waiting


app = FastAPI(title="Tomato AI Gateway", lifespan=lifespan)
app.state.providers = load_providers()
app.include_router(chat.router)
app.include_router(eval_hooks.router)
app.include_router(admin.router)


@app.get("/health")
async def health():
    return {"status": "ok", "providers": [p.name for p in app.state.providers]}
