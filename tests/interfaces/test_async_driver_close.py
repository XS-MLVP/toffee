from __future__ import annotations

import asyncio

import pytest

from toffee import AsyncDriver, Execution, MemoryBackend
from toffee.async_drivers import DriverClosedError


class Signal:
    def __init__(self) -> None:
        self.value = 0

    def Set(self, value: int) -> None:
        self.value = value

    def U(self) -> int:
        return self.value

    def W(self) -> int:
        return 8


class IdleDriver(AsyncDriver[int, int]):
    def __init__(self, clock: object, *, capacity: int = 64) -> None:
        self.clock = clock
        super().__init__((Signal(),), name="idle", capacity=capacity)

    async def _drive_one(self, request: int):
        return request


@pytest.mark.asyncio
@pytest.mark.parametrize("capacity", [1, 64])
async def test_aclose_wakes_every_blocked_recv_accepted(capacity: int):
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = IdleDriver(clock, capacity=capacity).start(execution)
        waiters = [asyncio.create_task(driver.recv_accepted()) for _ in range(3)]
        await asyncio.sleep(0)
        assert all(not waiter.done() for waiter in waiters)

        await driver.aclose()
        await driver.aclose()

        for waiter in waiters:
            with pytest.raises(DriverClosedError, match="async driver is closed"):
                await asyncio.wait_for(waiter, timeout=1)


@pytest.mark.asyncio
async def test_recv_accepted_after_close_raises_and_repeated_aclose_is_safe():
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = IdleDriver(clock).start(execution)
        await driver.aclose()
        await driver.aclose()

        with pytest.raises(DriverClosedError, match="async driver is closed"):
            await asyncio.wait_for(driver.recv_accepted(), timeout=1)


@pytest.mark.asyncio
async def test_sync_close_also_wakes_blocked_recv_accepted():
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = IdleDriver(clock).start(execution)
        waiter = asyncio.create_task(driver.recv_accepted())
        await asyncio.sleep(0)
        assert not waiter.done()

        driver.close()

        with pytest.raises(DriverClosedError, match="async driver is closed"):
            await asyncio.wait_for(waiter, timeout=1)


@pytest.mark.asyncio
async def test_closed_driver_cannot_restart_before_waiter_consumes_close_signal():
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = IdleDriver(clock).start(execution)
        waiter = asyncio.create_task(driver.recv_accepted())
        for _ in range(3):
            await asyncio.sleep(0)

        driver.close()
        with pytest.raises(RuntimeError, match="closed async driver cannot be restarted"):
            driver.start(execution)
        with pytest.raises(DriverClosedError, match="async driver is closed"):
            await asyncio.wait_for(waiter, timeout=1)
