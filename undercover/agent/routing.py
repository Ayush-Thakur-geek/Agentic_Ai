import asyncio
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from time import monotonic
from typing import Literal

from pydantic import BaseModel, Field


class Candidate(BaseModel):
    model: str
    provider: Literal["openrouter", "nvidia"] = "openrouter"
    rpm: int = Field(gt=0)
    in_flight: int = Field(default=1, gt=0)


class Routing(BaseModel):
    models: list[Candidate] = Field(default_factory=list)
    provider_rpm: dict[str, int] = Field(default_factory=dict)
    workers: int = Field(default=3, ge=1)
    deadline_seconds: float = Field(default=60, gt=0)
    request_timeout_seconds: float = Field(default=90, gt=0)
    shadow_every: int = Field(default=0, ge=0)
    probe_timeout_seconds: float = Field(default=20, gt=0)
    unhealthy_retry_seconds: float = Field(default=300, gt=0)
    limit_retry_seconds: float = Field(default=18000, gt=0)


class Capacity:
    """One shared request budget for the pilot dispatcher and all its workers."""

    def __init__(self, config: Routing, clock: Callable[[], float] = monotonic):
        self.config = config
        self.clock = clock
        self.windows: dict[str, deque[float]] = defaultdict(deque)
        self.active: dict[str, int] = defaultdict(int)
        self.cooldown: dict[str, float] = defaultdict(float)
        for m in config.models:
            if config.provider_rpm.get(m.provider, 0) < 1:
                raise ValueError("Configure a verified shared provider RPM")

    def delay(self, m: Candidate) -> float:
        now = self.clock()
        wait = max(
            0.0, self.cooldown[m.provider] - now, self.cooldown[self.key(m)] - now
        )
        for key, limit in self.limits(m):
            window = self.windows[key]
            while window and window[0] <= now - 60:
                window.popleft()
            if len(window) >= limit:
                wait = max(wait, window[0] + 60 - now)
        if self.active[self.key(m)] >= m.in_flight:
            wait = max(wait, 0.02)
        return wait

    @staticmethod
    def key(m: Candidate) -> str:
        return f"{m.provider}/{m.model}"

    def limits(self, m: Candidate):
        return (
            (m.provider, self.config.provider_rpm[m.provider]),
            (self.key(m), m.rpm),
        )

    @asynccontextmanager
    async def acquire(self, m: Candidate) -> AsyncIterator[None]:
        while delay := self.delay(m):
            await asyncio.sleep(min(delay, 0.1))
        # No await between checking and reserving on the dispatcher's event loop.
        for key, _ in self.limits(m):
            self.windows[key].append(self.clock())
        key = self.key(m)
        self.active[key] += 1
        try:
            yield
        finally:
            self.active[key] -= 1

    def throttle(self, m: Candidate, seconds: float, *, upstream: bool = False) -> None:
        key = self.key(m) if upstream else m.provider
        self.cooldown[key] = max(self.cooldown[key], self.clock() + seconds)
