"""Dashboard numbers, computed from the trace table."""
import math
import time
from collections import defaultdict
from sqlalchemy import select
from .store import Session, Trace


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


async def summary(hours: float) -> dict:
    since = time.time() - hours * 3600
    async with Session() as session:
        rows = (await session.scalars(select(Trace).where(Trace.ts >= since).limit(100000))).all()
    by_team, by_provider = defaultdict(list), defaultdict(list)
    for r in rows:
        by_team[r.team_id].append(r)
        if r.provider:
            by_provider[r.provider].append(r)
    total = group(rows)
    total.update(
        rejected_rate=rate(sum(400 <= r.status < 500 for r in rows), len(rows)),  # 4xx: limits, policy
        cache_hit_rate=rate(sum(r.cache_hit for r in rows), len(rows)),
        fallback_rate=rate(sum(r.fallback for r in rows), len(rows)),
        overhead_p95_ms=percentile([r.overhead_ms for r in rows if r.status == 200], 95),
    )
    return {
        "hours": hours, **total,
        "by_team": sorted(({"team_id": k, **group(v)} for k, v in by_team.items()),
                          key=lambda t: -t["spend_inr"]),
        "by_provider": [{"provider": k, **group(v)} for k, v in by_provider.items()],
    }


async def recent(limit: int) -> list:
    async with Session() as session:
        rows = await session.scalars(select(Trace).order_by(Trace.ts.desc()).limit(limit))
        return [{c.name: getattr(r, c.name) for c in Trace.__table__.columns} for r in rows]
