from __future__ import annotations

import asyncio

import pytest

from toffee import ClockCycles, Execution, MemoryBackend, RisingEdge, XCommClockBackend
from toffee.coverage import CoverGroupDef, CoverPointDef
from toffee.coverage import Bin as CoreBin
from toffee.declarative import Fields, IllegalPolicy, wire
from examples.coverage.declarative_pipeline import PipelineCoverage, PipelineSample, StatePoint


def declarative_group(strategy="python"):
    import xspcomm
    clock = xspcomm.XClock(lambda _: 0)
    backend = XCommClockBackend(clock)
    state = xspcomm.XData(8, xspcomm.XData.InOut)
    taken = xspcomm.XData(1, xspcomm.XData.InOut)
    fields = Fields(PipelineSample)
    group = PipelineCoverage(instance="accumulate", illegal_policy=IllegalPolicy.RECORD)
    group.bind(trigger=RisingEdge(clock), strategy=strategy, accumulate=True, fields=(
        wire(fields.select(lambda s: s.state), state, source_id="dut.state"),
        wire(fields.select(lambda s: s.taken), taken, source_id="dut.taken"),
    ))
    return backend, group, state, taken


def test_declarative_fresh_group_accumulates_across_executions():
    backend, group, state, taken = declarative_group()
    async def run():
        for _ in range(2):
            async with Execution(backend, coverage=[group.runtime]):
                state.Set(1)
                taken.Set(0)
                await ClockCycles(backend.clock, 1)
    try:
        asyncio.run(run())
        assert group.samples == 2
        assert group.state.count(StatePoint.busy) == 2
    finally:
        backend.close()


def test_declarative_manual_samples_reject_clock_binding():
    backend, group, state, taken = declarative_group()
    group.sample(PipelineSample(1, False))
    assert group.samples == 1
    async def run():
        async with Execution(backend, coverage=[group.runtime]):
            state.Set(1)
            taken.Set(0)
            await ClockCycles(backend.clock, 1)
    try:
        with pytest.raises(ValueError, match="manual samples into clock-bound coverage"):
            asyncio.run(run())
        assert group.samples == 1
    finally:
        backend.close()


def test_core_group_accumulate_unchanged():
    backend = MemoryBackend(object())
    group = CoverGroupDef("core", (CoverPointDef("v", {"a": CoreBin.values(1)}),)).instantiate("core")
    group.bind(trigger=RisingEdge(backend.clock), fields={"v": _Value(1)},
               strategy="python", accumulate=True)
    async def run():
        for _ in range(2):
            async with Execution(backend, coverage=[group]):
                await ClockCycles(backend.clock, 1)
    asyncio.run(run())
    assert group.samples == 2
    assert group.report()["points"][0]["counts"] == {"a": 2}


class _Value:
    def __init__(self, value):
        self.value = value
