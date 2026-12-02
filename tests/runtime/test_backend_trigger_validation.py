"""Both backends reject trigger shapes they cannot execute consistently."""

from types import SimpleNamespace

import pytest

from toffee import (
    ClockCycles,
    CombStable,
    DriveStable,
    Execution,
    FallingEdge,
    Hold,
    MemoryBackend,
    RisingEdge,
    Sequence,
    SimTimeout,
    Value,
    ValueChange,
    Wait,
    Within,
    XCommClockBackend,
    XEventKind,
)
from toffee.ir import ConstantExpr
from toffee.triggers import CompiledTrigger, PythonPredicateTrigger


def _make_backend(kind):
    if kind == "memory":
        clock = object()
        return MemoryBackend(clock), clock, SimpleNamespace(value=0)
    xspcomm = pytest.importorskip("xspcomm")
    clock = xspcomm.XClock(lambda _cycle: 0)
    signal = xspcomm.XData(1, xspcomm.XData.InOut)
    signal.Set(0)
    return XCommClockBackend(clock), clock, signal


BACKENDS = ("memory", "native")


@pytest.mark.parametrize("kind", BACKENDS)
@pytest.mark.parametrize(
    ("factory", "message"),
    [
        (lambda clock, signal: RisingEdge(None), "RisingEdge.*source"),
        (lambda clock, signal: FallingEdge(None), "FallingEdge.*source"),
        (lambda clock, signal: DriveStable(None), "DriveStable.*source"),
        (lambda clock, signal: ClockCycles(None, 1), "ClockCycles.*source"),
        (lambda clock, signal: SimTimeout(1, None), "SimTimeout.*clock source"),
    ],
)
def test_backends_reject_missing_clock_sources(kind, factory, message):
    backend, clock, signal = _make_backend(kind)
    try:
        with pytest.raises(ValueError, match=message):
            backend.arm(factory(clock, signal))
        assert backend.watcher_count == 0
    finally:
        backend.close()


@pytest.mark.parametrize("kind", BACKENDS)
def test_comb_stable_with_default_source_remains_armable(kind):
    backend, _clock, _signal = _make_backend(kind)
    try:
        handle = backend.arm(CombStable())
        assert backend.disarm(handle)
    finally:
        backend.close()


@pytest.mark.parametrize("kind", BACKENDS)
@pytest.mark.parametrize(
    "factory",
    [
        lambda clock, signal: Value(signal, 0),
        lambda clock, signal: ValueChange(signal),
        lambda clock, signal: CompiledTrigger(
            "compiled", None, ConstantExpr(True)
        ),
        lambda clock, signal: PythonPredicateTrigger("python", lambda: True),
    ],
)
def test_backends_reject_value_triggers_without_a_sample(kind, factory):
    backend, clock, signal = _make_backend(kind)
    try:
        with pytest.raises(ValueError, match="sample"):
            backend.arm(factory(clock, signal))
        assert backend.watcher_count == 0
    finally:
        backend.close()


@pytest.mark.parametrize("kind", BACKENDS)
@pytest.mark.parametrize(
    "factory",
    [
        lambda clock, signal: Value(
            signal, 0, sample=ClockCycles(clock, 1)
        ),
        lambda clock, signal: ValueChange(signal, sample=CombStable),
        lambda clock, signal: CompiledTrigger(
            "compiled", None, ConstantExpr(True), sample=42
        ),
        lambda clock, signal: PythonPredicateTrigger(
            "python", lambda: True, sample=SimpleNamespace(source=clock)
        ),
    ],
)
def test_backends_reject_illegal_sample_types(kind, factory):
    backend, clock, signal = _make_backend(kind)
    try:
        with pytest.raises(TypeError, match="sample"):
            backend.arm(factory(clock, signal))
        assert backend.watcher_count == 0
    finally:
        backend.close()


@pytest.mark.parametrize("kind", BACKENDS)
@pytest.mark.parametrize(
    "factory",
    [
        lambda clock, signal: Value(
            signal, 0, sample=RisingEdge(None)
        ),
        lambda clock, signal: ValueChange(
            signal, sample=FallingEdge(None)
        ),
        lambda clock, signal: CompiledTrigger(
            "compiled", None, ConstantExpr(True), sample=DriveStable(None)
        ),
        lambda clock, signal: PythonPredicateTrigger(
            "python", lambda: True, sample=RisingEdge(None)
        ),
    ],
)
def test_backends_reject_samples_without_a_clock_source(kind, factory):
    backend, clock, signal = _make_backend(kind)
    try:
        with pytest.raises(
            ValueError, match="sample requires a non-None clock source"
        ):
            backend.arm(factory(clock, signal))
        assert backend.watcher_count == 0
    finally:
        backend.close()


@pytest.mark.parametrize("kind", BACKENDS)
@pytest.mark.parametrize(
    "factory",
    [
        lambda clock, signal: Value(
            signal, 0, sample=RisingEdge(clock)
        ),
        lambda clock, signal: ValueChange(
            signal, sample=FallingEdge(clock)
        ),
        lambda clock, signal: CompiledTrigger(
            "compiled", None, ConstantExpr(True), sample=DriveStable(clock)
        ),
        lambda clock, signal: PythonPredicateTrigger(
            "python", lambda: True, sample=RisingEdge(clock)
        ),
        lambda clock, signal: Value(
            signal, 0, sample=CombStable()
        ),
    ],
)
def test_backends_accept_well_formed_samples(kind, factory):
    backend, clock, signal = _make_backend(kind)
    try:
        handle = backend.arm(factory(clock, signal))
        assert backend.disarm(handle)
        assert backend.watcher_count == 0
    finally:
        backend.close()


@pytest.mark.parametrize(
    "factory",
    [
        lambda: ClockCycles(object(), True),
        lambda: ClockCycles(object(), 1.0),
        lambda: ClockCycles(object(), float("nan")),
        lambda: ClockCycles(object(), float("inf")),
        lambda: SimTimeout(True, object()),
        lambda: SimTimeout(2.5, object()),
        lambda: SimTimeout(float("nan"), object()),
        lambda: Within(True, 2, True),
        lambda: Within(0, 2.0, True),
        lambda: Within(0, float("nan"), True),
        lambda: Hold(True, cycles=True),
        lambda: Hold(True, cycles=1.5),
        lambda: Hold(True, cycles=float("nan")),
    ],
)
def test_cycle_parameters_reject_non_integers(factory):
    with pytest.raises(TypeError, match="integer"):
        factory()


@pytest.mark.parametrize(
    "factory",
    [
        lambda: ClockCycles(object(), 0),
        lambda: ClockCycles(object(), -1),
        lambda: ClockCycles(object(), 1 << 64),
        lambda: SimTimeout(0, object()),
        lambda: SimTimeout(-1, object()),
        lambda: SimTimeout(1 << 64, object()),
        lambda: Within(-1, 2, True),
        lambda: Within(0, 0, True),
        lambda: Within(0, 1 << 64, True),
        lambda: Within(3, 2, True),
        lambda: Hold(True, cycles=0),
        lambda: Hold(True, cycles=-1),
        lambda: Hold(True, cycles=1 << 64),
    ],
)
def test_cycle_parameters_reject_out_of_range(factory):
    with pytest.raises(ValueError):
        factory()


def test_cycle_parameter_upper_bound_is_uint64():
    trigger = ClockCycles(object(), (1 << 64) - 1)
    assert trigger.cycles == (1 << 64) - 1
    assert Within(0, (1 << 64) - 1, True).maximum == (1 << 64) - 1
    assert Sequence(Wait(True), Within(0, 4, True), Hold(True, cycles=2))


@pytest.mark.asyncio
async def test_execution_default_sample_is_resolved_before_backend_validation():
    clock = object()
    signal = SimpleNamespace(value=1)
    backend = MemoryBackend(clock)
    try:
        async with Execution(backend, default_sample=RisingEdge(clock)):
            event = await Value(signal, 1)
            assert event.kind is XEventKind.VALUE
    finally:
        backend.close()


@pytest.mark.asyncio
async def test_execution_without_default_sample_reports_the_missing_sample():
    backend = MemoryBackend(object())
    try:
        async with Execution(backend):
            with pytest.raises(ValueError, match="sample"):
                await Value(SimpleNamespace(value=1), 1)
        assert backend.watcher_count == 0
    finally:
        backend.close()
