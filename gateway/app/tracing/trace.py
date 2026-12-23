"""One trace per request. It never contains prompts or answers, only metadata."""
import time
from dataclasses import dataclass, field
from . import pipeline


@dataclass
class RequestTrace:
    team_id: int | None = None
    policy: str | None = None
    model: str | None = None
    provider: str | None = None
    status: int = 200
    error_code: str | None = None
    stream: bool = False
    cache_hit: bool = False
    fallback: bool = False
    tokens: int = 0
    cost_inr: float = 0.0
    deferred: bool = False  # a stream finishes its own trace when it ends
    started: float = field(default_factory=time.monotonic)
    route_started: float | None = None
    route_ended: float | None = None
    emitted: bool = False
    external: float = 0.0  # seconds spent waiting for other services (the embedding API)

    def route_start(self):
        self.route_started = self.route_started or time.monotonic()

    def route_end(self):
        self.route_ended = time.monotonic()

    def emit(self):
        if self.emitted or self.team_id is None:  # requests without a valid key are not traced
            return
        self.emitted = True
        now = time.monotonic()
        # Gateway overhead = total time minus the time spent waiting for the provider
        overhead = now - self.started
        if self.route_started is not None:
            overhead = self.route_started - self.started
            if not self.deferred and self.route_ended:
                overhead += now - self.route_ended
        overhead = max(0.0, overhead - self.external)
        pipeline.enqueue({
            "ts": time.time(), "team_id": self.team_id, "policy": self.policy,
            "model": self.model, "provider": self.provider, "status": self.status,
            "error_code": self.error_code, "stream": self.stream, "cache_hit": self.cache_hit,
            "fallback": self.fallback, "tokens": self.tokens, "cost_inr": self.cost_inr,
            "latency_ms": (now - self.started) * 1000, "overhead_ms": overhead * 1000,
        })
