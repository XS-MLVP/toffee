import asyncio
from types import SimpleNamespace

import pytest

from toffee import (
    Bundle, Execution, MemoryBackend, ReadyValid, ReadyValidMonitor, Role,
)


class Signal:
    def __init__(self, value=0, *, width=8):
        self.value = value
        self._width = width

    def W(self):
        return self._width

    def U(self):
        return self.value


def make_interface(clock):
    return ReadyValid(
        clock, Signal(1, width=1), Signal(1, width=1),
        Bundle(data=Signal(9)), role=Role.MONITOR,
    )


@pytest.mark.parametrize("decoder", [42, object()], ids=["int", "object"])
def test_non_callable_decoder_is_rejected_at_construction(decoder):
    interface = SimpleNamespace(role=Role.MONITOR)
    with pytest.raises(TypeError, match="synchronous and callable"):
        ReadyValidMonitor(interface, decoder=decoder)


def test_async_decoder_is_rejected_at_construction():
    interface = SimpleNamespace(role=Role.MONITOR)

    async def decoder(value):
        return value.data.as_int()

    with pytest.raises(TypeError, match="synchronous and callable"):
        ReadyValidMonitor(interface, decoder=decoder)


@pytest.mark.asyncio
async def test_sync_decoder_still_receives_snapshot():
    clock = object()
    backend = MemoryBackend(clock)
    async with asyncio.timeout(2), Execution(backend) as execution:
        monitor = ReadyValidMonitor(
            make_interface(clock), decoder=lambda value: value.data.as_int(),
        ).start(execution)
        transfer = await monitor.recv()
        await monitor.aclose()
    assert transfer.value == 9
    assert transfer.accepted_tick == 2


@pytest.mark.asyncio
async def test_sync_decoder_returning_awaitable_raises_instead_of_leaking():
    clock = object()
    backend = MemoryBackend(clock)

    async def decoder(value):
        return value.data.as_int()

    async with asyncio.timeout(2), Execution(backend) as execution:
        monitor = ReadyValidMonitor(
            make_interface(clock), decoder=lambda value: decoder(value),
        ).start(execution)
        with pytest.raises(TypeError, match="monitor decoder must be synchronous"):
            await monitor.recv()
        await monitor.aclose()
