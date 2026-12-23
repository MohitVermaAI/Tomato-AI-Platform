"""Load test for gateway overhead.

Run the gateway with a fake provider that answers after a fixed delay (like a real one). The time the
client sees, minus that delay, is the gateway's own overhead:

    PROVIDER_ORDER=mock-a,mock-b ENABLE_TEST_HOOKS=true CACHE_SEMANTIC=false MOCK_DELAY_MS=500 \
        python -m uvicorn app.main:app --port 8000

Then:  python3 scripts/load_test.py --delay-ms 500 [--url ...] [--concurrency 50] [--requests 500] [--no-stream]
With --delay-ms 0 (and MOCK_DELAY_MS=0) it measures raw capacity instead: the server is saturated, so
latency then mostly shows queueing, not per-request overhead.
"""
import argparse
import asyncio
import math
import random
import time
import httpx


def percentile(values, p):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(p / 100 * len(ordered)) - 1)] if ordered else float("nan")


async def main():
    args = argparse.ArgumentParser()
    args.add_argument("--url", default="http://localhost:8000")
    args.add_argument("--concurrency", type=int, default=50)
    args.add_argument("--requests", type=int, default=500)
    args.add_argument("--no-stream", action="store_true")
    args.add_argument("--delay-ms", type=float, default=0, help="must equal MOCK_DELAY_MS of the gateway")
    args = args.parse_args()
    stream = not args.no_stream

    limits = httpx.Limits(max_connections=args.concurrency + 5)
    async with httpx.AsyncClient(base_url=args.url, limits=limits, timeout=60) as client:
        key = (await client.post("/api/eval/team")).json()["api_key"]
        headers = {"Authorization": f"Bearer {key}"}
        first_byte, total, errors = [], [], 0
        counter = iter(range(args.requests + 20))

        async def one(number):
            nonlocal errors
            body = {"model": "auto", "stream": stream,
                    "messages": [{"role": "user", "content": f"load test request {number}"}]}
            started = time.perf_counter()
            seen_first = None
            try:
                async with client.stream("POST", "/v1/chat/completions", json=body, headers=headers) as response:
                    if response.status_code != 200:
                        errors += 1
                        await response.aread()
                        return
                    async for _ in response.aiter_lines():
                        seen_first = seen_first or time.perf_counter() - started
            except httpx.HTTPError:
                errors += 1
                return
            if number >= 20:  # the first 20 requests only warm things up
                first_byte.append(seen_first * 1000 - args.delay_ms)  # provider delay is not gateway overhead
                total.append((time.perf_counter() - started) * 1000 - args.delay_ms)

        async def worker():
            await asyncio.sleep(random.random() * (args.delay_ms / 1000 or 0.5))  # real users do not start in sync
            for number in counter:
                await one(number)

        for _ in range(20):  # warm-up, one by one
            await one(next(counter))
        started = time.perf_counter()
        await asyncio.gather(*(worker() for _ in range(args.concurrency)))
        elapsed = time.perf_counter() - started

    print(f"\n{args.concurrency} concurrent {'streams' if stream else 'requests'}, {len(total)} measured, {errors} errors")
    print(f"throughput: {len(total) / elapsed:.0f} requests/second")
    print(f"{'overhead':16}{'p50':>8}{'p95':>8}{'p99':>8}   (milliseconds, provider delay {args.delay_ms:.0f} ms removed)")
    for label, values in (("first byte", first_byte), ("total", total)):
        print(f"{label:16}{percentile(values, 50):8.1f}{percentile(values, 95):8.1f}{percentile(values, 99):8.1f}")
    verdict = "PASS" if percentile(total, 95) < 50 and not errors else "FAIL"
    print(f"\ngateway overhead p95 (total): {percentile(total, 95):.1f} ms -> {verdict} (target: under 50 ms)")


asyncio.run(main())
