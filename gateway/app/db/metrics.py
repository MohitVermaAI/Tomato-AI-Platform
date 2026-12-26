"""Dashboard numbers, computed from the trace table."""
import math
import time
from datetime import datetime, timedelta, timezone
from collections import defaultdict
from sqlalchemy import select
from .store import Session, Team, Trace


def percentile(values: list, p: int):
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, math.ceil(p / 100 * len(ordered)) - 1)], 1)


def rate(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 0.0


def group(rows) -> dict:
    ok = [r.latency_ms for r in rows if r.status == 200]
    return {
        "requests": len(rows), "tokens": sum(r.tokens for r in rows),
        "spend_inr": round(sum(r.cost_inr for r in rows), 4),
        "error_rate": rate(sum(r.status >= 500 for r in rows), len(rows)),
        "p50_ms": percentile(ok, 50), "p95_ms": percentile(ok, 95),
    }


IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving, so a fixed offset is enough
PERIODS = ("today", "yesterday", "last_hour", "last_24h", "last_7d")


def window(period: str) -> tuple[float, float, dict]:
    """Returns (start, end, readable range) for a named period. Days are calendar days in Indian time."""
    now = datetime.now(IST)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    ranges = {
        "today": (midnight, now), "yesterday": (midnight - timedelta(days=1), midnight),
        "last_hour": (now - timedelta(hours=1), now), "last_24h": (now - timedelta(hours=24), now),
        "last_7d": (now - timedelta(days=7), now),
    }
    if period not in ranges:
        raise ValueError(f"Unknown period '{period}'. Use one of: {', '.join(PERIODS)}")
    start, end = ranges[period]
    return start.timestamp(), end.timestamp(), {"from": start.isoformat(timespec="minutes"), "to": end.isoformat(timespec="minutes")}


async def summary(hours: float) -> dict:
    return await summary_between(time.time() - hours * 3600, None, {"hours": hours})


async def summary_between(since: float, until: float | None, label: dict) -> dict:
    query = select(Trace).where(Trace.ts >= since)
    if until is not None:
        query = query.where(Trace.ts < until)
    async with Session() as session:
        rows = (await session.scalars(query.limit(100000))).all()
    by_team, by_provider = defaultdict(list), defaultdict(list)
    for r in rows:
        by_team[r.team_id].append(r)
        if r.provider:
            by_provider[r.provider].append(r)
    async with Session() as session:
        names = dict((await session.execute(select(Team.id, Team.name))).all())
    total = group(rows)
    total.update(
        rejected_rate=rate(sum(400 <= r.status < 500 for r in rows), len(rows)),  # 4xx: limits, policy
        cache_hit_rate=rate(sum(r.cache_hit for r in rows), len(rows)),
        fallback_rate=rate(sum(r.fallback for r in rows), len(rows)),
        overhead_p95_ms=percentile([r.overhead_ms for r in rows if r.status == 200], 95),
    )
    return {
        **label, **total,
        "by_team": sorted(({"team_id": k, "name": names.get(k), **group(v)} for k, v in by_team.items()),
                          key=lambda t: -t["spend_inr"]),
        "by_provider": [{"provider": k, **group(v)} for k, v in by_provider.items()],
    }


async def timeseries(hours: float, buckets: int = 24) -> dict:
    """Requests, errors and spend per time slot over the last `hours`, for the dashboard chart."""
    now = time.time()
    since = now - hours * 3600
    width = (now - since) / buckets
    async with Session() as session:
        rows = (await session.execute(select(Trace.ts, Trace.status, Trace.cost_inr).where(Trace.ts >= since).limit(100000))).all()
    slots = [{"start": since + i * width, "requests": 0, "errors": 0, "spend_inr": 0.0} for i in range(buckets)]
    for ts, status, cost in rows:
        slot = slots[min(buckets - 1, int((ts - since) / width))]
        slot["requests"] += 1
        slot["errors"] += status >= 400
        slot["spend_inr"] += cost
    return {"hours": hours, "bucket_seconds": width, "buckets": [{**s, "spend_inr": round(s["spend_inr"], 5)} for s in slots]}


async def errors_between(since: float, until: float, limit: int) -> list:
    query = select(Trace).where(Trace.ts >= since, Trace.ts < until, Trace.status >= 400).order_by(Trace.ts.desc()).limit(limit)
    async with Session() as session:
        rows = (await session.scalars(query)).all()
    return [{"time": datetime.fromtimestamp(r.ts, IST).isoformat(timespec="seconds"), "team_id": r.team_id,
             "status": r.status, "error_code": r.error_code, "provider": r.provider, "latency_ms": round(r.latency_ms)}
            for r in rows]


async def recent(limit: int) -> list:
    async with Session() as session:
        rows = await session.scalars(select(Trace).order_by(Trace.ts.desc()).limit(limit))
        return [{c.name: getattr(r, c.name) for c in Trace.__table__.columns} for r in rows]
