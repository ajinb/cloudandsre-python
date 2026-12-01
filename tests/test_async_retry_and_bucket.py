"""retry on coroutine functions, the overall deadline, and AsyncTokenBucket."""

from __future__ import annotations

import asyncio
import time

import pytest

from cloudandsre import AsyncTokenBucket, retry


async def test_retry_awaits_coroutines_and_succeeds_after_failures():
    calls = 0

    @retry(max_attempts=3, base_delay=0.001, jitter=0.0)
    async def flaky():
        nonlocal calls
        calls += 1
        if calls < 3:
            raise ConnectionError("blip")
        return "ok"

    assert await flaky() == "ok"
    assert calls == 3


async def test_async_retry_reraises_after_last_attempt():
    @retry(max_attempts=2, base_delay=0.001, exceptions=(ConnectionError,))
    async def down():
        raise ConnectionError("down")

    with pytest.raises(ConnectionError):
        await down()


async def test_async_retry_does_not_block_the_event_loop():
    ticks = 0

    async def heartbeat():
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0.005)

    @retry(max_attempts=2, base_delay=0.1, jitter=0.0)
    async def fail_once():
        if not hasattr(fail_once, "seen"):
            fail_once.seen = True
            raise ConnectionError
        return "ok"

    hb = asyncio.create_task(heartbeat())
    assert await fail_once() == "ok"
    hb.cancel()
    assert ticks >= 5  # the loop kept running during the 100 ms backoff


async def test_async_retry_ignores_unlisted_exceptions():
    calls = 0

    @retry(max_attempts=5, base_delay=0.001, exceptions=(ConnectionError,))
    async def bad():
        nonlocal calls
        calls += 1
        raise ValueError("not transient")

    with pytest.raises(ValueError):
        await bad()
    assert calls == 1


def test_deadline_stops_retrying_before_overrunning():
    calls = 0

    @retry(max_attempts=10, base_delay=0.2, jitter=0.0, deadline=0.3)
    def slow_fail():
        nonlocal calls
        calls += 1
        raise ConnectionError

    started = time.monotonic()
    with pytest.raises(ConnectionError):
        slow_fail()
    # 0.2 s sleep fits, the next 0.4 s would overrun the 0.3 s deadline.
    assert calls == 2
    assert time.monotonic() - started < 0.3


async def test_async_deadline():
    calls = 0

    @retry(max_attempts=10, base_delay=0.2, jitter=0.0, deadline=0.3)
    async def slow_fail():
        nonlocal calls
        calls += 1
        raise ConnectionError

    with pytest.raises(ConnectionError):
        await slow_fail()
    assert calls == 2


def test_deadline_must_be_positive():
    with pytest.raises(ValueError):
        retry(deadline=0)


# --------------------------------------------------------------------------- AsyncTokenBucket


async def test_async_bucket_paces_callers():
    bucket = AsyncTokenBucket(rate=50, capacity=1)
    started = time.monotonic()
    for _ in range(4):
        assert await bucket.acquire()
    # 1 token up front, then 3 more at 50/s ≈ 60 ms.
    assert time.monotonic() - started >= 0.05


async def test_async_bucket_timeout_returns_false():
    bucket = AsyncTokenBucket(rate=1, capacity=1)
    assert await bucket.acquire()
    assert await bucket.acquire(timeout=0.01) is False


async def test_async_bucket_serves_waiters_in_arrival_order():
    bucket = AsyncTokenBucket(rate=100, capacity=1)
    await bucket.acquire()
    order: list[int] = []

    async def take(i):
        await bucket.acquire()
        order.append(i)

    await asyncio.gather(*(take(i) for i in range(5)))
    assert order == [0, 1, 2, 3, 4]


@pytest.mark.parametrize("n", [0, -1, 5])
async def test_async_bucket_rejects_bad_requests(n):
    with pytest.raises(ValueError):
        await AsyncTokenBucket(rate=10, capacity=2).acquire(n)
