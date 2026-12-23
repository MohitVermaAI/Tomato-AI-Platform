"""Usage totals live in memory, so the hot path never waits for the database.
A background task writes the changes to the database once per second."""
import asyncio
import logging
from ..db import store

log = logging.getLogger("uvicorn.error")
totals: dict[int, list] = {}   # team_id -> [tokens, cost_inr]
pending: dict[int, list] = {}  # changes not yet written to the database


async def get(team_id: int) -> tuple[int, float]:
    if team_id not in totals:
        row = await store.get_usage(team_id)
        totals.setdefault(team_id, [row.tokens, row.cost_inr])  # keep any value added meanwhile
    tokens, cost = totals[team_id]
    return tokens, cost


def add(team_id: int, tokens: int, cost: float):
    """Call get() first for this team (budget.reserve does). Has no await, so it is race free."""
    for table in (totals, pending):
        entry = table.setdefault(team_id, [0, 0.0])
        entry[0] += tokens
        entry[1] += cost


async def flush():
    global pending
    batch, pending = pending, {}
    for team_id, (tokens, cost) in batch.items():
        try:
            await store.add_usage(team_id, tokens, cost)
        except Exception:
            log.exception("usage write failed, will retry")
            entry = pending.setdefault(team_id, [0, 0.0])
            entry[0] += tokens
            entry[1] += cost


async def flusher():
    while True:
        await asyncio.sleep(1)
        await flush()


def start() -> asyncio.Task:
    return asyncio.create_task(flusher())


async def stop(task: asyncio.Task):
    task.cancel()
    await flush()
