"""Every blocked recv_accepted() waiter must be released on terminal paths."""

from __future__ import annotations

import asyncio

import pytest

from toffee import AsyncDriver, Execution, MemoryBackend
from toffee.async_drivers import DriverClosedError, DriverIncompleteError
from toffee.external import external_event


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
        return external_event("accept", request)


class FailingDriver(AsyncDriver[int, int]):
    def __init__(self, clock: object, *, capacity: int = 64) -> None:
        self.clock = clock
        super().__init__((Signal(),), name="failing", capacity=capacity)

    async def _drive_one(self, request: int):
        await asyncio.sleep(0)
        raise ValueError("drive failed")


class BlockingDriver(AsyncDriver[int, int]):
    def __init__(self, clock: object, *, capacity: int = 64) -> None:
        self.clock = clock
        self.driving = asyncio.Event()
        self.cleaned_up = asyncio.Event()
        super().__init__((Signal(),), name="blocking", capacity=capacity)

    async def _drive_one(self, request: int):
        self.driving.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.cleaned_up.set()


class DelayedCleanupDriver(AsyncDriver[int, int]):
    def __init__(self, clock: object, *, capacity: int = 64) -> None:
        self.clock = clock
        self.driving = asyncio.Event()
        self.release = asyncio.Event()
        super().__init__((Signal(),), name="delayed-cleanup", capacity=capacity)

    async def _drive_one(self, request: int):
        self.driving.set()
        try:
            await asyncio.Event().wait()
        finally:
            await self.release.wait()


class CleanupBoomDriver(AsyncDriver[int, int]):
    def __init__(self, clock: object, *, capacity: int = 64) -> None:
        self.clock = clock
        self.driving = asyncio.Event()
        super().__init__((Signal(),), name="cleanup-boom", capacity=capacity)

    async def _drive_one(self, request: int):
        self.driving.set()
        try:
            await asyncio.Event().wait()
        finally:
            raise RuntimeError("input cleanup boom")


async def _blocked_waiters(driver: AsyncDriver[int, int], count: int = 3):
    waiters = [asyncio.create_task(driver.recv_accepted()) for _ in range(count)]
    await asyncio.sleep(0)
    assert all(not waiter.done() for waiter in waiters)
    return waiters


async def _expect_error(waiters, error_type) -> None:
    for waiter in waiters:
        with pytest.raises(error_type):
            await asyncio.wait_for(waiter, timeout=1)


@pytest.mark.asyncio
@pytest.mark.parametrize("capacity", [1, 64])
async def test_aclose_wakes_all_waiters_with_a_processing_transfer(capacity: int):
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = IdleDriver(clock, capacity=capacity).start(execution)
        transfer = driver.submit(1)
        assert await driver.recv_accepted() is transfer
        waiters = await _blocked_waiters(driver)

        with pytest.raises(DriverIncompleteError):
            await driver.aclose()

        await _expect_error(waiters, (DriverIncompleteError, DriverClosedError))
        assert not driver._recv_waiter_futures
        assert not driver.has_outstanding


@pytest.mark.asyncio
@pytest.mark.parametrize("capacity", [1, 64])
async def test_drive_failure_wakes_all_waiters(capacity: int):
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = FailingDriver(clock, capacity=capacity).start(execution)
        waiters = await _blocked_waiters(driver)
        transfer = driver.submit(1)

        for _ in range(20):
            if driver._failure is not None:
                break
            await asyncio.sleep(0)
        assert driver._failure is not None

        await _expect_error(waiters, ValueError)
        with pytest.raises(ValueError, match="drive failed"):
            await transfer
        await driver.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("capacity", [1, 64])
async def test_response_failure_wakes_waiters_on_an_empty_stream(capacity: int):
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = IdleDriver(clock, capacity=capacity).start(execution)
        transfer = driver.submit(1)
        assert await driver.recv_accepted() is transfer
        waiters = await _blocked_waiters(driver)

        transfer.fail(ValueError("response rejected"))

        await _expect_error(waiters, ValueError)
        with pytest.raises(ValueError, match="response rejected"):
            await transfer
        await driver.aclose()


@pytest.mark.asyncio
async def test_aclose_cancellation_still_releases_waiters_and_driver():
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = BlockingDriver(clock).start(execution)
        transfer = driver.submit(1)
        await driver.driving.wait()
        waiters = await _blocked_waiters(driver)

        close_task = asyncio.create_task(driver.aclose())
        await asyncio.sleep(0)
        close_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await close_task
        await driver.cleaned_up.wait()

        assert driver._closed
        assert not driver._recv_waiter_futures
        await _expect_error(waiters, (DriverIncompleteError, DriverClosedError))
        assert transfer.state.name == "CANCELLED"
        # A retry must not hang after the interrupted close released state.
        await driver.aclose()


@pytest.mark.asyncio
async def test_waiters_are_released_before_slow_input_cleanup_finishes():
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = DelayedCleanupDriver(clock).start(execution)
        transfer = driver.submit(1)
        await driver.driving.wait()
        waiters = await _blocked_waiters(driver)

        close_task = asyncio.create_task(driver.aclose())
        await asyncio.sleep(0)
        await _expect_error(waiters, DriverClosedError)
        assert not close_task.done()

        driver.release.set()
        await asyncio.wait_for(close_task, timeout=1)
        assert driver._closed
        assert transfer.state.name == "CANCELLED"


@pytest.mark.asyncio
async def test_aclose_cleanup_failure_still_releases_waiters():
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = CleanupBoomDriver(clock).start(execution)
        transfer = driver.submit(1)
        await driver.driving.wait()
        waiters = await _blocked_waiters(driver)

        with pytest.raises(RuntimeError, match="input cleanup boom"):
            await driver.aclose()

        assert driver._closed
        assert not driver._recv_waiter_futures
        await _expect_error(waiters, (DriverIncompleteError, DriverClosedError))
        assert transfer.state.name == "CANCELLED"
        await driver.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("capacity", [1, 64])
async def test_partial_waiter_cancellation_and_repeated_aclose(capacity: int):
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = IdleDriver(clock, capacity=capacity).start(execution)
        waiters = await _blocked_waiters(driver)
        waiters[0].cancel()
        result, = await asyncio.gather(waiters[0], return_exceptions=True)
        assert isinstance(result, asyncio.CancelledError)

        await driver.aclose()
        await driver.aclose()

        await _expect_error(waiters[1:], DriverClosedError)
        assert not driver._recv_waiter_futures


@pytest.mark.asyncio
@pytest.mark.parametrize("capacity", [1, 64])
async def test_cancelling_a_woken_waiter_does_not_strand_the_others(capacity: int):
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = IdleDriver(clock, capacity=capacity).start(execution)
        waiters = await _blocked_waiters(driver)

        await driver.aclose()
        # Cancel one consumer before it gets to run after the wake-up.
        waiters[0].cancel()
        result, = await asyncio.gather(waiters[0], return_exceptions=True)
        assert isinstance(result, asyncio.CancelledError)

        await _expect_error(waiters[1:], DriverClosedError)
        assert not driver._recv_waiter_futures


@pytest.mark.asyncio
@pytest.mark.parametrize("capacity", [1, 64])
async def test_full_accepted_queue_failure_wakes_later_waiters(capacity: int):
    clock = object()
    async with Execution(MemoryBackend(clock)) as execution:
        driver = IdleDriver(clock, capacity=capacity).start(execution)
        for index in range(capacity):
            transfer = driver.submit(index)
            await transfer.wait_processing()
            transfer.complete(transfer.accepted_event, index)
        assert driver._accepted.qsize() == capacity

        overflow = driver.submit(capacity)
        with pytest.raises(RuntimeError, match="accepted stream is full"):
            await overflow

        waiters = [asyncio.create_task(driver.recv_accepted()) for _ in range(3)]
        await asyncio.sleep(0)
        await _expect_error(waiters, RuntimeError)
        await driver.aclose()
