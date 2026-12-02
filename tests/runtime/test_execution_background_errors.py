"""Background handler and cleanup failures must reach the Execution boundary."""

import asyncio

import pytest

from toffee import ClockCycles, Execution, FallingEdge, MemoryBackend, RisingEdge, on


@pytest.mark.asyncio
async def test_handler_failure_after_body_final_await_fails_execution():
    clock = object()
    backend = MemoryBackend(clock)
    shared = ValueError("handler failed after the last event")

    @on(RisingEdge(clock))
    async def broken(event):
        raise shared

    with pytest.raises(ValueError) as caught:
        async with Execution(backend) as execution:
            execution.subscribe(broken.bind())
            await ClockCycles(clock, 2)

    # The same exception object is not reported again as an ExceptionGroup.
    assert caught.value is shared
    assert backend.watcher_count == 0 and backend._owner is None


@pytest.mark.asyncio
async def test_handler_cleanup_failure_fails_execution_on_immediate_exit():
    clock = object()
    backend = MemoryBackend(clock)
    started = asyncio.Event()

    @on(FallingEdge(clock))
    async def handler(event):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            raise RuntimeError("handler cleanup boom")

    with pytest.raises(RuntimeError, match="handler cleanup boom"):
        async with Execution(backend) as execution:
            execution.subscribe(handler.bind())
            await ClockCycles(clock, 2)
            await asyncio.sleep(0)
            assert started.is_set()
            # Exit immediately without another pump/await turn.

    assert backend.watcher_count == 0 and backend._owner is None


@pytest.mark.asyncio
async def test_body_and_handler_cleanup_failures_are_both_reported():
    clock = object()
    backend = MemoryBackend(clock)
    started = asyncio.Event()
    body = ValueError("body failed")

    @on(FallingEdge(clock))
    async def handler(event):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            raise RuntimeError("handler cleanup boom")

    with pytest.raises(BaseExceptionGroup) as caught:
        async with Execution(backend) as execution:
            execution.subscribe(handler.bind())
            await ClockCycles(clock, 2)
            await asyncio.sleep(0)
            assert started.is_set()
            raise body

    assert any(error is body for error in caught.value.exceptions)
    assert any(
        isinstance(error, RuntimeError) and "handler cleanup boom" in str(error)
        for error in caught.value.exceptions
    )
    assert backend.watcher_count == 0 and backend._owner is None


@pytest.mark.asyncio
async def test_primary_and_handler_cleanup_same_object_are_reported_once():
    clock = object()
    backend = MemoryBackend(clock)
    started = asyncio.Event()
    shared = ValueError("same failure object")

    @on(FallingEdge(clock))
    async def handler(event):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            raise shared

    with pytest.raises(ValueError) as caught:
        async with Execution(backend) as execution:
            execution.subscribe(handler.bind())
            await ClockCycles(clock, 2)
            await asyncio.sleep(0)
            assert started.is_set()
            raise shared

    assert caught.value is shared
    assert backend.watcher_count == 0 and backend._owner is None


@pytest.mark.asyncio
async def test_cleanup_cancelled_error_is_wrapped_as_runtime_error():
    class CancelledCleanupDriver:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            raise asyncio.CancelledError("cleanup was cancelled")

    backend = MemoryBackend(object())
    with pytest.raises(RuntimeError, match="cleanup was cancelled") as caught:
        async with Execution(backend, drivers=[CancelledCleanupDriver()]):
            pass

    assert isinstance(caught.value.__cause__, asyncio.CancelledError)
    assert backend.watcher_count == 0 and backend._owner is None


@pytest.mark.asyncio
async def test_body_cancellation_keeps_cancelled_semantics_with_cleanup_cancel():
    class CancelledCleanupDriver:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            raise asyncio.CancelledError("cleanup was cancelled")

    backend = MemoryBackend(object())
    entered = asyncio.Event()

    async def owner():
        async with Execution(backend, drivers=[CancelledCleanupDriver()]):
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(owner())
    await entered.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert task.cancelled()
    assert backend.watcher_count == 0 and backend._owner is None
