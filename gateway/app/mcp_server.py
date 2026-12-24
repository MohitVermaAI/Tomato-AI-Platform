"""MCP server: lets an AI assistant ask questions about the platform, for example
"which team spent the most yesterday?". Read-only, and it only returns numbers, never prompts or answers."""
from typing import Any, Literal
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from .api.admin import mcp_token_ok
from .db import metrics, registry
from .routing.router import breakers

Period = Literal["today", "yesterday", "last_hour", "last_24h", "last_7d"]

mcp = FastMCP(
    "Tomato AI Platform",
    instructions="Read-only questions about the Tomato LLM gateway: spend, usage, errors, provider health and live prompt "
                 "versions. Days are calendar days in Indian time (IST). Money is in rupees.",
    stateless_http=True, json_response=True, streamable_http_path="/mcp",
    # The endpoint is protected by a bearer token, and it is served under the hosting platform's own domain
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


@mcp.tool()
async def top_spenders(period: Period = "yesterday", limit: int = 5) -> dict[str, Any]:
    """Which teams spent the most money in a period (default: yesterday). Sorted from highest spend."""
    since, until, label = metrics.window(period)
    data = await metrics.summary_between(since, until, {"period": period, **label})
    return {"period": period, **label, "total_spend_inr": data["spend_inr"], "total_requests": data["requests"],
            "teams": data["by_team"][:max(1, min(limit, 50))]}


@mcp.tool()
async def team_usage(team_id: int, period: Period = "last_24h") -> dict[str, Any]:
    """Requests, tokens, spend, latency and error rate for one team."""
    since, until, label = metrics.window(period)
    data = await metrics.summary_between(since, until, {"period": period, **label})
    team = next((t for t in data["by_team"] if t["team_id"] == team_id), None)
    return {"period": period, **label, "team_id": team_id, **(team or {"requests": 0, "spend_inr": 0, "tokens": 0})}


@mcp.tool()
async def platform_summary(period: Period = "last_24h") -> dict[str, Any]:
    """Totals for the whole platform: requests, spend, p50 and p95 latency, error rate, cache hit rate, fallback rate."""
    since, until, label = metrics.window(period)
    data = await metrics.summary_between(since, until, {"period": period, **label})
    return {k: v for k, v in data.items() if k not in ("by_team", "by_provider")}


@mcp.tool()
async def provider_health(period: Period = "last_hour") -> dict[str, Any]:
    """Per provider: requests, error rate, latency, and whether its circuit breaker is open right now."""
    since, until, label = metrics.window(period)
    data = await metrics.summary_between(since, until, {"period": period, **label})
    return {"period": period, **label, "providers": [
        {**p, "circuit_breaker": breakers[p["provider"]].state() if p["provider"] in breakers else "closed"}
        for p in data["by_provider"] if p["provider"] != "cache"]}  # the cache is not a provider


@mcp.tool()
async def recent_errors(period: Period = "last_24h", limit: int = 10) -> dict[str, Any]:
    """The latest failed or rejected requests (status 400 and above) with their error codes."""
    since, until, label = metrics.window(period)
    return {"period": period, **label, "errors": await metrics.errors_between(since, until, max(1, min(limit, 100)))}


@mcp.tool()
async def live_prompts() -> dict[str, Any]:
    """Which version of each registered prompt is live right now, and how many versions exist."""
    return {"prompts": [{"name": p["name"], "live_version": p["active_version"], "versions": len(p["versions"]),
                         "variables": next((v["variables"] for v in p["versions"] if v["version"] == p["active_version"]), [])}
                        for p in await registry.list_prompts()]}


class McpAuth:
    """Only requests with the admin token may reach /mcp."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            given = dict(scope["headers"]).get(b"authorization", b"").decode().removeprefix("Bearer ")
            if not mcp_token_ok(given):
                body = b'{"error": {"message": "Invalid admin token", "type": "authentication_error"}}'
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
