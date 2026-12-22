"""Gateway -> in-memory queue -> background worker -> trace table.
The hot path only calls enqueue(), which never waits and never raises."""
import asyncio
import logging
from ..db import store

log = logging.getLogger("uvicorn.error")
queue: asyncio.Queue | None = None
dropped = 0  # traces lost because the queue was full


def enqueue(row: dict):
    global dropped
    if queue is None:
        return
    try:
        queue.put_nowait(row)
    except asyncio.QueueFull:
        dropped += 1  # losing a trace is better than slowing a request


def drain(limit: int = 500) -> list:
    rows = []
    while queue is not None and len(rows) < limit and not queue.empty():
        rows.append(queue.get_nowait())
    return rows


async def write(rows: list):
    try:
        await store.insert_traces(rows)
    except Exception:
        log.exception("could not store %d traces", len(rows))  # never crash the worker


async def worker():
    while True:
        first = await queue.get()
        await asyncio.sleep(0.5)  # let a small batch build up, then write it in one query
        await write([first, *drain()])


def start() -> asyncio.Task:
    global queue
    queue = asyncio.Queue(maxsize=10000)
    return asyncio.create_task(worker())


async def stop(task: asyncio.Task):
    task.cancel()
    rows = drain(10000)
    if rows:
        await write(rows)
