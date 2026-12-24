"""Circuit breaker: closed -> open -> half-open -> closed."""
import time


class CircuitBreaker:
    def __init__(self, threshold: int = 3, cooldown: float = 30.0):
        self.threshold, self.cooldown = threshold, cooldown
        self.failures = 0
        self.opened_at = None
        self.probing = False

    def allow(self) -> bool:
        if self.opened_at is None:
            return True  # closed
        if self.probing or time.monotonic() - self.opened_at < self.cooldown:
            return False  # open
        self.probing = True  # half-open: let one test request through
        return True

    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "half-open" if self.probing or time.monotonic() - self.opened_at >= self.cooldown else "open"

    def success(self):
        self.failures, self.opened_at, self.probing = 0, None, False

    def failure(self):
        self.failures += 1
        if self.probing or self.failures >= self.threshold:
            self.opened_at = time.monotonic()
        self.probing = False
