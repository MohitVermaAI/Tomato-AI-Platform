import html
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from . import agent, config, orders

app = FastAPI(title="Tomato Refund Agent")

PAGE = (Path(__file__).parent / "page.html").read_text().replace("__GATEWAY__", html.escape(config.GATEWAY_URL))



class Request(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


@app.get("/", response_class=HTMLResponse)
async def home():
    return PAGE


@app.get("/ui/{name}", include_in_schema=False)
async def ui_asset(name: str):
    if name not in ("ui.css", "ui.js"):
        return JSONResponse({"error": "Not found"}, status_code=404)
    return FileResponse(Path(__file__).parent / name)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/orders")
async def list_orders():
    return {oid: {k: v for k, v in o.items() if k != "customer_phone"} for oid, o in orders.orders.items()}


@app.post("/reset")
async def reset():
    """Puts the mock orders back to their starting state, so the demo can be repeated."""
    orders.reset()
    return {"status": "reset"}


@app.post("/resolve")
async def resolve(data: Request):
    try:
        return await agent.run(data.message)
    except agent.GatewayError as problem:
        return JSONResponse({"error": str(problem)}, status_code=502)
