"""Callback failures are aggregated and never leak across Executions."""

import pytest

from toffee import (
    Bin,
    ClockCycles,
    CoverGroupDef,
    CoverPointDef,
    Execution,
    IllegalBinError,
    RisingEdge,
    XCommClockBackend,
)
from toffee.backend import RunLimit


def _clock_and_backend(xspcomm):
    clock = xspcomm.XClock(lambda _cycle: 0)
    return clock, XCommClockBackend(clock)


def _fail_once(label, failures):
    def callback(_cycle):
        if label not in failures:
            failures.append(label)
            raise RuntimeError(label)

    return callback


def test_one_native_batch_reports_every_callback_failure():
    xspcomm = pytest.importorskip("xspcomm")
    clock = xspcomm.XClock(lambda _cycle: 0)
    failures = []
    clock.StepFal(_fail_once("fall", failures))
    clock.StepRis(_fail_once("rise", failures))
    backend = XCommClockBackend(clock)
    try:
        handle = backend.arm(ClockCycles(clock, 2))
        with pytest.raises(BaseExceptionGroup) as caught:
            backend.run_until(RunLimit(max_ticks=16))
        messages = [str(error) for error in caught.value.exceptions]
        assert messages == ["fall", "rise"]
        assert failures == ["fall", "rise"]
        assert getattr(clock, "exceptions", []) == []
        backend.disarm(handle)
    finally:
        backend.close()


@pytest.mark.asyncio
async def test_execution_reports_all_callback_failures_and_clears_them():
    xspcomm = pytest.importorskip("xspcomm")
    clock = xspcomm.XClock(lambda _cycle: 0)
    failures = []
    clock.StepFal(_fail_once("fall", failures))
    clock.StepRis(_fail_once("rise", failures))
    backend = XCommClockBackend(clock)
    try:
        with pytest.raises(BaseExceptionGroup) as caught:
            async with Execution(backend, max_batch_ticks=16):
                await ClockCycles(clock, 2)
        messages = [str(error) for error in caught.value.exceptions]
        assert messages == ["fall", "rise"]
        assert getattr(clock, "exceptions", []) == []
    finally:
        backend.close()


@pytest.mark.asyncio
async def test_illegal_bin_callback_failure_does_not_pollute_the_next_execution():
    xspcomm = pytest.importorskip("xspcomm")
    clock = xspcomm.XClock(lambda _cycle: 0)
    signal = xspcomm.XData(8, xspcomm.XData.InOut)
    signal.Set(7)
    backend = XCommClockBackend(clock)
    fired = []

    def once(_cycle):
        if not fired:
            fired.append(True)
            raise RuntimeError("callback-boom")

    clock.StepRis(once)
    schema = CoverGroupDef(
        "g",
        (
            CoverPointDef(
                "value",
                {
                    "ok": Bin.values(1),
                    "bad": Bin.illegal(Bin.values(7)),
                },
            ),
        ),
    )
    group = schema.instantiate("dut", illegal_policy="raise").bind(
        trigger=RisingEdge(clock),
        fields={"value": signal},
        strategy="native",
    )
    try:
        with pytest.raises(IllegalBinError):
            async with Execution(backend, coverage=[group]):
                await ClockCycles(clock, 2)
        assert fired == [True]
        assert getattr(clock, "exceptions", []) == []

        async with Execution(backend, max_batch_ticks=64):
            event = await RisingEdge(clock)
        assert event.tick >= 0
        assert getattr(clock, "exceptions", []) == []
    finally:
        backend.close()


def test_reset_discards_stale_callback_failures_even_when_reset_is_rejected():
    xspcomm = pytest.importorskip("xspcomm")
    clock, backend = _clock_and_backend(xspcomm)

    def fail(_cycle):
        raise RuntimeError("stale")

    clock.StepRis(fail)
    with pytest.raises(RuntimeError, match="stale"):
        clock.Step(1)
    assert getattr(clock, "exceptions", [])

    handle = backend.arm(RisingEdge(clock))
    try:
        with pytest.raises(RuntimeError, match="active watchers"):
            backend.clear_execution_state()
        assert getattr(clock, "exceptions", []) == []
        backend.disarm(handle)
    finally:
        backend.close()


def test_close_discards_stale_callback_failures():
    xspcomm = pytest.importorskip("xspcomm")
    clock, backend = _clock_and_backend(xspcomm)

    def fail(_cycle):
        raise RuntimeError("stale-close")

    clock.StepRis(fail)
    with pytest.raises(RuntimeError, match="stale-close"):
        clock.Step(1)
    assert getattr(clock, "exceptions", [])
    backend.close()
    assert getattr(clock, "exceptions", []) == []
