"""Exponential-backoff retry decorator with jitter and an optional overall deadline.

Works on both plain and ``async def`` functions: coroutine functions are awaited
and back off with ``asyncio.sleep`` so the event loop keeps running.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import random
import time
from collections.abc import Callable
from typing import Any, TypeVar

T = TypeVar("T")


def _backoff(attempt: int, base_delay: float, max_delay: float, jitter: float) -> float:
    """Sleep before attempt ``attempt + 1``: exponential, jittered, capped after jitter."""
    delay = base_delay * (2 ** (attempt - 1))
    delay *= 1 + random.uniform(-jitter, jitter)
    # Cap after jitter: capping first let a delay reach max_delay * (1 + jitter).
    return min(max(0.0, delay), max_delay)


def retry(
    max_attempts: int = 3,
    base_delay: float = 0.5,
    max_delay: float = 30.0,
    exceptions: tuple[type[BaseException], ...] = (Exception,),
    jitter: float = 0.25,
    deadline: float | None = None,
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """Retry the wrapped callable on the given exception types.

    Backoff is exponential (base_delay * 2 ** (attempt - 1)) with multiplicative
    jitter in [1 - jitter, 1 + jitter], capped at max_delay.

    ``deadline`` bounds the whole call, retries and sleeps included, in seconds.
    A retry whose backoff would end past the deadline is not attempted; the
    last exception is raised instead. Useful when the caller has an SLO.

    The decorated function may be ``async def``; it is then awaited, and the
    backoff uses ``asyncio.sleep``.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")
    if not 0 <= jitter < 1:
        raise ValueError("jitter must be in [0, 1)")
    if deadline is not None and deadline <= 0:
        raise ValueError("deadline must be positive")

    def decorator(fn: Callable[..., T]) -> Callable[..., T]:
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                stop_at = None if deadline is None else time.monotonic() + deadline
                for attempt in range(1, max_attempts + 1):
                    try:
                        return await fn(*args, **kwargs)
                    except exceptions:
                        if attempt == max_attempts:
                            raise
                        delay = _backoff(attempt, base_delay, max_delay, jitter)
                        if stop_at is not None and time.monotonic() + delay >= stop_at:
                            raise
                        await asyncio.sleep(delay)
                raise RuntimeError("unreachable")  # pragma: no cover

            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> T:
            stop_at = None if deadline is None else time.monotonic() + deadline
            for attempt in range(1, max_attempts + 1):
                try:
                    return fn(*args, **kwargs)
                except exceptions:
                    if attempt == max_attempts:
                        raise
                    delay = _backoff(attempt, base_delay, max_delay, jitter)
                    if stop_at is not None and time.monotonic() + delay >= stop_at:
                        raise
                    time.sleep(delay)
            raise RuntimeError("unreachable")  # pragma: no cover

        return wrapper

    return decorator
