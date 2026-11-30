"""Half-open admits exactly one trial call; everything else is rejected until
it settles, and no exit path can leave the breaker wedged."""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from cloudandsre import AsyncCircuitBreaker, CircuitBreaker, TokenBucket, retry
from cloudandsre.circuit_breaker import CircuitOpenError
from cloudandsre.cost import cost_for_message

# --------------------------------------------------------------------------- async


async def _trip(breaker: AsyncCircuitBreaker) -> None:
    async def fail():
        raise RuntimeError("down")

    for _ in range(breaker.failure_threshold):
        with pytest.raises(RuntimeError):
            await breaker.call(fail)
    assert breaker.state == "open"


async def test_async_half_open_admits_one_concurrent_trial():
    breaker: AsyncCircuitBreaker[str] = AsyncCircuitBreaker(
        failure_threshold=1, reset_after_seconds=0.01
    )
    await _trip(breaker)
    await asyncio.sleep(0.02)

    started = 0
    release = asyncio.Event()

    async def slow_ok():
        nonlocal started
        started += 1
        await release.wait()
        return "ok"

    tasks = [asyncio.create_task(breaker.call(slow_ok)) for _ in range(5)]
    await asyncio.sleep(0.01)
    release.set()
    results = await asyncio.gather(*tasks, return_exceptions=True)

    assert started == 1
    assert sum(r == "ok" for r in results) == 1
    assert sum(isinstance(r, CircuitOpenError) for r in results) == 4
    assert breaker.state == "closed"


async def test_async_cancelled_trial_does_not_wedge_the_breaker():
    breaker: AsyncCircuitBreaker[str] = AsyncCircuitBreaker(
        failure_threshold=1, reset_after_seconds=0.01
    )
    await _trip(breaker)
    await asyncio.sleep(0.02)

    async def hang():
        await asyncio.sleep(10)
        return "never"

    task = asyncio.create_task(breaker.call(hang))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    async def ok():
        return "ok"

    assert await breaker.call(ok) == "ok"
    assert breaker.state == "closed"


async def test_async_ignored_exception_releases_the_trial():
    class Shape(Exception):
        pass

    breaker: AsyncCircuitBreaker[str] = AsyncCircuitBreaker(
        failure_threshold=1, reset_after_seconds=0.01, ignore_exceptions=(Shape,)
    )
    await _trip(breaker)
    await asyncio.sleep(0.02)

    async def bad_shape():
        raise Shape()

    with pytest.raises(Shape):
        await breaker.call(bad_shape)

    async def ok():
        return "ok"

    assert await breaker.call(ok) == "ok"


# --------------------------------------------------------------------------- sync


def test_sync_half_open_admits_one_concurrent_trial():
    breaker = CircuitBreaker(failure_threshold=1, reset_after_seconds=0.01)

    @breaker
    def fail():
        raise RuntimeError("down")

    with pytest.raises(RuntimeError):
        fail()
    time.sleep(0.02)

    gate = threading.Event()
    started = []

    @breaker
    def slow_ok():
        started.append(1)
        gate.wait(2)
        return "ok"

    results: list[object] = []

    def worker():
        try:
            results.append(slow_ok())
        except CircuitOpenError as e:
            results.append(e)

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    time.sleep(0.05)
    gate.set()
    for t in threads:
        t.join()

    assert len(started) == 1
    assert results.count("ok") == 1
    assert breaker.state == "closed"


def test_sync_unexpected_exception_in_trial_does_not_wedge():
    breaker = CircuitBreaker(
        failure_threshold=1, reset_after_seconds=0.01, expected_exception=ValueError
    )

    @breaker
    def fail():
        raise ValueError("down")

    with pytest.raises(ValueError):
        fail()
    time.sleep(0.02)

    @breaker
    def odd():
        raise KeyError("not a health signal")

    with pytest.raises(KeyError):
        odd()

    @breaker
    def ok():
        return "ok"

    assert ok() == "ok"


# --------------------------------------------------------------------------- retry / bucket / cost


def test_retry_never_sleeps_past_max_delay(monkeypatch):
    slept: list[float] = []
    # `cloudandsre.retry` the attribute is the decorator; the module is in sys.modules.
    mod = sys.modules["cloudandsre.retry"]
    monkeypatch.setattr(mod, "time", SimpleNamespace(sleep=slept.append))
    monkeypatch.setattr(mod, "random", SimpleNamespace(uniform=lambda a, b: b))  # max jitter

    @retry(max_attempts=4, base_delay=10.0, max_delay=10.0, jitter=0.5)
    def always():
        raise RuntimeError

    with pytest.raises(RuntimeError):
        always()
    assert slept and max(slept) <= 10.0


@pytest.mark.parametrize("jitter", [-0.1, 1.0, 2.0])
def test_retry_rejects_out_of_range_jitter(jitter):
    with pytest.raises(ValueError):
        retry(jitter=jitter)


@pytest.mark.parametrize("n", [0, -5])
def test_token_bucket_rejects_non_positive_requests(n):
    with pytest.raises(ValueError):
        TokenBucket(rate=10).acquire(n)


def test_cost_tolerates_a_message_without_usage():
    out = cost_for_message(SimpleNamespace(model="claude-sonnet-5-5", usage=None))
    assert out["usd"] == 0 and out["tokens_in"] == 0
