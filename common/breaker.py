from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, TypeVar

T = TypeVar("T")


class CircuitBreakerError(Exception):
    pass

class AsyncCircuitBreaker:
    def __init__(self, fail_max: int = 5, reset_timeout: float = 30.0, name: str = "default"):
        self.fail_max = fail_max
        self.reset_timeout = reset_timeout
        self.name = name
        self._failures = 0
        self._opened_at: float | None = None
        self._lock = asyncio.Lock()

    async def call_async(self, func: Callable[[], Awaitable[T]]) -> T:
        async with self._lock:
            if self._opened_at is not None:
                if time.monotonic() - self._opened_at < self.reset_timeout:
                    raise CircuitBreakerError(f"{self.name}: circuit open")
                # half-open probe
                self._opened_at = None

        try:
            result = await func()
        except Exception:
            async with self._lock:
                self._failures += 1
                if self._failures >= self.fail_max:
                    self._opened_at = time.monotonic()
            raise
        else:
            async with self._lock:
                self._failures = 0
            return result


_osrm_breaker = AsyncCircuitBreaker(fail_max=5, reset_timeout=30, name="osrm")
_nominatim_breaker = AsyncCircuitBreaker(fail_max=5, reset_timeout=30, name="nominatim")


def osrm_breaker() -> AsyncCircuitBreaker:
    return _osrm_breaker


def nominatim_breaker() -> AsyncCircuitBreaker:
    return _nominatim_breaker