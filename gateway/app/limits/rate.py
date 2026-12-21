"""Sliding window rate limit per API key (in memory, single instance)."""
import time
from collections import defaultdict, deque

hits: dict[str, deque] = defaultdict(deque)


def retry_after(key_hash: str, rpm: int | None) -> int | None:
    """Returns None if allowed, otherwise the seconds to wait."""
    if rpm is None:
        return None
    now = time.monotonic()
    window = hits[key_hash]
    while window and now - window[0] >= 60:
        window.popleft()
    if len(window) >= rpm:
        return int(60 - (now - window[0])) + 1 if window else 60
    window.append(now)
    return None
