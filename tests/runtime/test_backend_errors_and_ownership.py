"""Backend callback errors are reported once and trigger sources are owned."""

from types import SimpleNamespace

import pytest

from toffee import (
    ClockCycles,
    CombStable,
    DriveStable,
    Execution,
    FallingEdge,
    MemoryBackend,
    RisingEdge,
    SimTimeout,
    Value,
    ValueChange,
    XCommClockBackend,
)


@pytest.mark.asyncio
async def test_callback_error_is_not_replayed_by_a_later_execution():
    xspcomm = pytest.importorskip("xspcomm")
    clock = xspcomm.XClock(lambda _cycle: 0)
    fired = []

    def callback(_cycle):
        if not fired:
            fired.append(True)
            raise RuntimeError("boom")

    clock.StepFal(callback)
    backend = XCommClockBackend(clock)
    try:
        with pytest.raises(RuntimeError, match="boom"):
            async with Execution(backend, max_batch_ticks=64):
                await RisingEdge(clock)
        assert getattr(clock, "exceptions", []) == []

        async with Execution(backend, max_batch_ticks=64):
            event = await RisingEdge(clock)
        assert event.tick >= 0
        assert getattr(clock, "exceptions", []) == []
    finally:
        backend.close()


FOREIGN_TRIGGERS = [
    RisingEdge,
    FallingEdge,
    DriveStable,
    CombStable,
    lambda source: ClockCycles(source, 1),
    lambda source: SimTimeout(1, source),
    lambda source: ValueChange(
        SimpleNamespace(value=0), sample=RisingEdge(source)
    ),
    lambda source: Value(
        SimpleNamespace(value=0), 0, sample=FallingEdge(source)
    ),
]


@pytest.mark.parametrize("factory", FOREIGN_TRIGGERS)
def test_memory_backend_rejects_foreign_clock_source(factory):
    clock, foreign = object(), object()
    backend = MemoryBackend(clock)
    try:
        with pytest.raises(ValueError, match="belong to its Execution backend"):
            backend.arm(factory(foreign))
        assert backend.watcher_count == 0
        handle = backend.arm(RisingEdge(clock))
        assert backend.disarm(handle)
    finally:
        backend.close()


def test_clockless_memory_backend_rejects_sourced_trigger():
    backend = MemoryBackend()
    try:
        with pytest.raises(ValueError, match="clockless backend"):
            backend.arm(RisingEdge(object()))
        handle = backend.arm(CombStable())
        assert backend.disarm(handle)
    finally:
        backend.close()
