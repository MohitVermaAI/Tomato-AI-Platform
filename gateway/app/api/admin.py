"""Dashboard API. Protected by ADMIN_TOKEN."""
import secrets
import html
from pathlib import Path
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse
from ..core import config
from ..core.errors import error
from ..db import metrics

router = APIRouter()


def token_ok(given: str) -> bool:
    return bool(config.ADMIN_TOKEN) and secrets.compare_digest(given.encode(), config.ADMIN_TOKEN.encode())


def viewer_ok(given: str) -> bool:
    return bool(config.VIEWER_TOKEN) and secrets.compare_digest(given.encode(), config.VIEWER_TOKEN.encode())


def mcp_token_ok(given: str) -> bool:
    """/mcp is read-only, so the viewer token and its own MCP token work as well as the admin token."""
    return token_ok(given) or viewer_ok(given) or (bool(config.MCP_TOKEN) and secrets.compare_digest(given.encode(), config.MCP_TOKEN.encode()))


def authorized(request: Request) -> bool:
    """The admin token may do everything. The viewer token may only read (GET)."""
    given = request.headers.get("authorization", "").removeprefix("Bearer ")
    return token_ok(given) or (request.method == "GET" and viewer_ok(given))


def deny(request: Request):
    """A viewer who tries to change something is told so, instead of being told the token is wrong."""
    given = request.headers.get("authorization", "").removeprefix("Bearer ")
    if viewer_ok(given):
        return error(403, "This login is read-only", "permission_error")
    return error(401, "Invalid admin token", "authentication_error")


@router.get("/", include_in_schema=False)
async def home():
    page = (Path(__file__).parent.parent / "dashboard" / "home.html").read_text()
    return HTMLResponse(page.replace("__AGENT__", html.escape(config.AGENT_URL)))


@router.get("/dashboard", include_in_schema=False)
async def dashboard():
    return FileResponse(Path(__file__).parent.parent / "dashboard" / "index.html")


@router.get("/ui/{name}", include_in_schema=False)
async def ui_asset(name: str):
    """Shared stylesheet and theme script of the dashboard and admin pages."""
    if name not in ("ui.css", "ui.js"):
        return error(404, "Not found", "not_found")
    return FileResponse(Path(__file__).parent.parent / "dashboard" / name)


@router.get("/admin", include_in_schema=False)
async def admin_page():
    return FileResponse(Path(__file__).parent.parent / "dashboard" / "admin.html")


@router.get("/api/admin/summary")
async def summary(request: Request, hours: float = 24):
    if not authorized(request):
        return error(401, "Invalid admin token", "authentication_error")
    return await metrics.summary(min(max(hours, 0.1), 720))


@router.get("/api/admin/timeseries")
async def timeseries(request: Request, hours: float = 24):
    if not authorized(request):
        return error(401, "Invalid admin token", "authentication_error")
    return await metrics.timeseries(min(max(hours, 0.1), 720))


@router.get("/api/admin/traces")
async def traces(request: Request, limit: int = 50):
    if not authorized(request):
        return error(401, "Invalid admin token", "authentication_error")
    return {"traces": await metrics.recent(min(max(limit, 1), 200))}
