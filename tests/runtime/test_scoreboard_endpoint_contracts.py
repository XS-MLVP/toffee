"""Scoreboard source endpoints must return awaitable notifications."""

import asyncio

import pytest

from toffee import (
    Execution,
    MemoryBackend,
    Scoreboard,
    Transfer,
    XEvent,
    XEventKind,
    XPhase,
    XTransfer,
)


def _event(tick):
    return XEvent(
        event_id=tick,
        tick=tick,
        phase=XPhase.RISING_STABLE,
        kind=XEventKind.CLOCK_RISE,
    )


class AsyncDriver:
    def __init__(self):
        self.accepted = asyncio.Queue()
        self.transfers = {}

    def submit(self, request):
        transfer = XTransfer(request)
        self.transfers[transfer.sequence_id] = transfer
        return transfer

    def accept(self, transfer, tick):
        transfer.mark_processing(_event(tick))
        self.accepted.put_nowait(transfer)

    async def recv_accepted(self):
        return await self.accepted.get()


class AsyncMonitor:
    def __init__(self):
        self.observations = asyncio.Queue()
        self.started = False
        self.closed = False

    def start(self, execution):
        del execution
        self.started = True
        return self

    def observe(self, tick, value):
        self.observations.put_nowait(Transfer(_event(tick), value))

    async def recv(self):
        return await self.observations.get()

    async def aclose(self):
        self.closed = True


class SyncAcceptedDriver(AsyncDriver):
    def recv_accepted(self):
        return self.transfers[next(iter(self.transfers))]


class SyncRecvMonitor(AsyncMonitor):
    def __init__(self, value):
        super().__init__()
        self.value = value

    def recv(self):
        return self.value


class NonTransferMonitor(AsyncMonitor):
    async def recv(self):
        return object()


class NonTransferDriver(AsyncDriver):
    async def recv_accepted(self):
        return 42


@pytest.mark.asyncio
async def test_sync_recv_accepted_returning_xtransfer_is_rejected_before_await():
    backend = MemoryBackend(object())
    async with Execution(backend) as execution:
        board = Scoreboard("sync-accepted").bind(
            execution,
            driver=SyncAcceptedDriver(),
            monitor=AsyncMonitor(),
            clock=backend.clock,
            response_timeout_cycles=4,
        )
        async with board:
            board.submit(1, expected=1)
            async with asyncio.timeout(2):
                with pytest.raises(TypeError, match="recv_accepted.*XTransfer"):
                    await board.drain(timeout_cycles=5)
    assert backend.watcher_count == 0


@pytest.mark.asyncio
async def test_sync_recv_returning_xtransfer_is_rejected_before_await():
    backend = MemoryBackend(object())
    async with Execution(backend) as execution:
        board = Scoreboard("sync-recv").bind(
            execution,
            driver=AsyncDriver(),
            monitor=SyncRecvMonitor(XTransfer(99)),
            clock=backend.clock,
            response_timeout_cycles=4,
        )
        async with board:
            board.submit(1, expected=1)
            async with asyncio.timeout(2):
                with pytest.raises(TypeError, match="Monitor recv.*XTransfer"):
                    await board.drain(timeout_cycles=5)
    assert backend.watcher_count == 0


@pytest.mark.asyncio
async def test_async_recv_resolving_to_a_non_transfer_is_rejected():
    backend = MemoryBackend(object())
    async with Execution(backend) as execution:
        board = Scoreboard("non-transfer").bind(
            execution,
            driver=AsyncDriver(),
            monitor=NonTransferMonitor(),
            clock=backend.clock,
            response_timeout_cycles=4,
        )
        async with board:
            board.submit(1, expected=1)
            async with asyncio.timeout(2):
                with pytest.raises(TypeError, match="resolve to a Transfer"):
                    await board.drain(timeout_cycles=5)
    assert backend.watcher_count == 0


@pytest.mark.asyncio
async def test_async_recv_accepted_resolving_to_a_non_xtransfer_is_rejected():
    backend = MemoryBackend(object())
    async with Execution(backend) as execution:
        board = Scoreboard("non-xtransfer").bind(
            execution,
            driver=NonTransferDriver(),
            monitor=AsyncMonitor(),
            clock=backend.clock,
            response_timeout_cycles=4,
        )
        async with board:
            board.submit(1, expected=1)
            async with asyncio.timeout(2):
                with pytest.raises(TypeError, match="resolve to an XTransfer"):
                    await board.drain(timeout_cycles=5)
    assert backend.watcher_count == 0


@pytest.mark.asyncio
async def test_normal_async_endpoint_return_values_still_check_transactions():
    backend = MemoryBackend(object())
    driver, monitor = AsyncDriver(), AsyncMonitor()
    async with Execution(backend) as execution:
        board = Scoreboard("normal").bind(
            execution,
            driver=driver,
            monitor=monitor,
            clock=backend.clock,
            response_timeout_cycles=4,
        )
        async with board:
            transfer = board.submit("request", expected="response")
            driver.accept(transfer, 2)
            monitor.observe(2, "response")
            assert await transfer == "response"
            status = await board.drain(timeout_cycles=5)
            assert status.checked == 1 and status.passed == 1
    assert monitor.started and monitor.closed
    assert backend.watcher_count == 0
