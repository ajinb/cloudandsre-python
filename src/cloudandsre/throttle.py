"""Token-bucket rate limiter."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable


class TokenBucket:
    """A simple token-bucket rate limiter.

    Tokens regenerate at `rate` per second up to `capacity`. `acquire(n)` blocks
    (with a deadline) until n tokens are available, then consumes them.
    """

    def __init__(self, rate: float, capacity: float | None = None) -> None:
        if rate <= 0:
            raise ValueError("rate must be > 0")
        self.rate = rate
        self.capacity = capacity if capacity is not None else rate
        if self.capacity <= 0:
            raise ValueError("capacity must be > 0")
        self._tokens = self.capacity
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self, n: float = 1.0, timeout: float | None = None) -> bool:
        """Acquire `n` tokens. Returns True on success, False on timeout."""
        if n <= 0:
            # A negative n would *add* tokens past capacity.
            raise ValueError("requested tokens must be > 0")
        if n > self.capacity:
            raise ValueError("requested tokens exceed bucket capacity")
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            with self._lock:
                self._refill()
                if self._tokens >= n:
                    self._tokens -= n
                    return True
                missing = n - self._tokens
                wait = missing / self.rate
            if deadline is not None and time.monotonic() + wait > deadline:
                return False
            time.sleep(wait)

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last
        if elapsed <= 0:
            return
        self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
        self._last = now


class AsyncTokenBucket:
    """Token bucket for asyncio code: ``await bucket.acquire()``.

    Same semantics as :class:`TokenBucket`, but waiting yields to the event loop
    (``asyncio.sleep``) instead of blocking the thread, and waiters are served
    in arrival order so a burst cannot starve an early caller.
    """

    def __init__(
        self,
        rate: float,
        capacity: float | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if rate <= 0:
            raise ValueError("rate must be > 0")
        self.rate = rate
        self.capacity = capacity if capacity is not None else rate
        if self.capacity <= 0:
            raise ValueError("capacity must be > 0")
        self._clock = clock
        self._tokens = self.capacity
        self._last = clock()
        self._lock = asyncio.Lock()  # FIFO: asyncio.Lock wakes waiters in order

    @property
    def available(self) -> float:
        self._refill()
        return self._tokens

    async def acquire(self, n: float = 1.0, timeout: float | None = None) -> bool:
        """Acquire ``n`` tokens. Returns True on success, False on timeout."""
        if n <= 0:
            raise ValueError("requested tokens must be > 0")
        if n > self.capacity:
            raise ValueError("requested tokens exceed bucket capacity")
        deadline = None if timeout is None else self._clock() + timeout
        async with self._lock:
            while True:
                self._refill()
                if self._tokens >= n:
                    self._tokens -= n
                    return True
                wait = (n - self._tokens) / self.rate
                if deadline is not None and self._clock() + wait > deadline:
                    return False
                await asyncio.sleep(wait)

    def _refill(self) -> None:
        now = self._clock()
        elapsed = now - self._last
        if elapsed <= 0:
            return
        self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
        self._last = now
