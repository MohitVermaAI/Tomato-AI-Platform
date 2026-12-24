"""Asks the platform's MCP server questions, the way an AI assistant would.

Setup:  gateway/.venv/bin/python -m pip install "mcp>=1.12,<2"      (the gateway requirements already include it)
Usage:  ADMIN_TOKEN=... [BASE=https://your-gateway] python3 scripts/mcp_demo.py
"""
import asyncio
import json
import os

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

BASE = os.environ.get("BASE", "http://localhost:8000").rstrip("/")
TOKEN = os.environ["ADMIN_TOKEN"]


async def ask(session, tool, **arguments):
    result = await session.call_tool(tool, arguments)
    if result.isError:
        return {"error": result.content[0].text}
    return result.structuredContent or json.loads(result.content[0].text)


async def main():
    async with streamablehttp_client(BASE + "/mcp", headers={"Authorization": f"Bearer {TOKEN}"}) as (read, write, _):
        async with ClientSession(read, write) as session:
            info = await session.initialize()
            tools = (await session.list_tools()).tools
            print(f"Connected to '{info.serverInfo.name}'. Tools: {', '.join(t.name for t in tools)}\n")

            for period in ("yesterday", "today"):
                data = await ask(session, "top_spenders", period=period, limit=3)
                print(f"Which team spent the most {period}?  ({data.get('from')} to {data.get('to')})")
                for rank, team in enumerate(data.get("teams", []), 1):
                    print(f"  {rank}. team {team['team_id']}: INR {team['spend_inr']} over {team['requests']} requests")
                if not data.get("teams"):
                    print("  no traffic in that period")

            summary = await ask(session, "platform_summary", period="last_24h")
            print(f"\nLast 24 hours: {summary['requests']} requests, INR {summary['spend_inr']}, "
                  f"p95 {summary['p95_ms']} ms, errors (5xx) {summary['error_rate']:.1%}, cache hits {summary['cache_hit_rate']:.1%}")
            for provider in (await ask(session, "provider_health", period="last_24h"))["providers"]:
                print(f"  {provider['provider']}: {provider['requests']} requests, breaker {provider['circuit_breaker']}")
            for prompt in (await ask(session, "live_prompts"))["prompts"]:
                print(f"  prompt '{prompt['name']}': version {prompt['live_version']} is live ({prompt['versions']} versions)")


asyncio.run(main())
