import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from .api import chat, eval_hooks
from .cache import semantic
from .db.store import init_db
from .providers.base import load_providers


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    warm = asyncio.create_task(semantic.warm_up())
    yield
    warm.cancel()


app = FastAPI(title="Tomato AI Gateway", lifespan=lifespan)
app.state.providers = load_providers()
app.include_router(chat.router)
app.include_router(eval_hooks.router)


@app.get("/health")
async def health():
    return {"status": "ok", "providers": [p.name for p in app.state.providers]}
