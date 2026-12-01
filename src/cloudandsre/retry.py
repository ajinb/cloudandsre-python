"""Exponential-backoff retry decorator with jitter."""

from __future__ import annotations

import functools
import random
import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


def retry(
    max_attempts: int = 3,
    base_delay: float = 0.5,
    max_delay: float = 30.0,
    exceptions: tuple[type[BaseException], ...] = (Exception,),
    jitter: float = 0.25,
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """Retry the wrapped callable on the given exception types.

    Backoff is exponential (base_delay * 2 ** (attempt - 1)) capped at max_delay,
    with multiplicative jitter in [1 - jitter, 1 + jitter].
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")
    if not 0 <= jitter < 1:
        raise ValueError("jitter must be in [0, 1)")

    def decorator(fn: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(fn)
        def wrapper(*args: object, **kwargs: object) -> T:
            last_exc: BaseException | None = None
            for attempt in range(1, max_attempts + 1):
                try:
                    return fn(*args, **kwargs)
                except exceptions as exc:
                    last_exc = exc
                    if attempt == max_attempts:
                        break
                    delay = base_delay * (2 ** (attempt - 1))
                    delay *= 1 + random.uniform(-jitter, jitter)
                    # Cap after jitter: capping first let a delay reach
                    # max_delay * (1 + jitter), past the documented ceiling.
                    time.sleep(min(max(0.0, delay), max_delay))
            if last_exc is None:  # pragma: no cover - loop always sets it
                raise RuntimeError("retry exhausted without an exception")
            raise last_exc

        return wrapper

    return decorator
