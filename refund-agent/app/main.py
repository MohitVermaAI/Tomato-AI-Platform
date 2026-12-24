from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from . import agent, orders

app = FastAPI(title="Tomato Refund Agent")

PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tomato Refund Agent</title><style>
:root{--bg:#f7f7f5;--card:#fff;--text:#1c1c1a;--line:#e3e3de;--accent:#d9381e}
@media (prefers-color-scheme: dark){:root{--bg:#151514;--card:#1f1f1d;--text:#ecece8;--line:#33332f;--accent:#ff6a4d}}
body{margin:0;padding:24px;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,sans-serif;max-width:720px;margin:auto}
textarea,button{width:100%;font:inherit;padding:10px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--text)}
button{background:var(--accent);color:#fff;border:0;margin-top:8px;cursor:pointer}pre{background:var(--card);border:1px solid var(--line);padding:12px;border-radius:8px;overflow-x:auto}
</style></head><body><h1>Tomato Refund Agent</h1>
<p>Try order IDs TOM-1001 to TOM-1008.</p>
<textarea id="m" rows="3">My pizza from order TOM-1001 arrived damaged. I want a refund.</textarea>
<button id="go">Send</button><button id="reset" style="background:var(--card);color:var(--text);border:1px solid var(--line)">Reset demo data</button><h3>Reply</h3><p id="reply"></p><h3>What the agent did</h3><pre id="log"></pre>
<script>
document.getElementById("reset").onclick = async () => {
  await fetch("/reset", {method: "POST"});
  document.getElementById("reply").textContent = "Demo orders were reset.";
  document.getElementById("log").textContent = "";
};
document.getElementById("go").onclick = async () => {
  const r = await fetch("/resolve", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({message: document.getElementById("m").value})});
  const d = await r.json();
  document.getElementById("reply").textContent = d.reply || d.error;
  document.getElementById("log").textContent = JSON.stringify({prompt_version: d.prompt_version, providers: d.providers, actions: d.actions}, null, 2);
};
</script></body></html>"""


class Request(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


@app.get("/", response_class=HTMLResponse)
async def home():
    return PAGE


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
