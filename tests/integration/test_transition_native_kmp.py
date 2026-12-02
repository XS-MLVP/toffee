"""KMP non-overlapping transitions against the real xcomm coverage engine."""
import pytest

from toffee import (Bin, ClockCycles, CoverGroupDef, CoverPointDef, Execution,
                    RisingEdge, XCommClockBackend)

pytestmark = pytest.mark.asyncio

PATTERNS = ((1, 1, 2), (1, 2, 1, 2, 3), (0, 0, 1))
SEQUENCE = [1, 2, 1, 1, 1, 2, 0, 0, 1, 1, 2,
            1, 2, 1, 2, 3, 3, 1, 2, 1, 2, 1, 2, 3]


def _reference_hits(seq, values):
    span = len(values) - 1
    hits = 0
    index = span
    while index < len(seq):
        if tuple(seq[index - span:index + 1]) == values:
            hits += 1
            index += span + 1
        else:
            index += 1
    return hits


def _kmp_supported(xspcomm):
    return hasattr(xspcomm, "XSequenceStepKind_KmpNext")


def _backend():
    xspcomm = pytest.importorskip("xspcomm")
    clock = xspcomm.XClock(lambda _: 0)
    backend = XCommClockBackend(clock)
    if not hasattr(backend._engine, "CoverageVersion"):
        backend.close()
        pytest.skip("installed xcomm has no coverage descriptor protocol")
    return xspcomm, backend


def _bind_group(xspcomm, backend, strategy, diagnostics="off"):
    value = xspcomm.XData(32, xspcomm.XData.InOut)
    bins = {f"kmp{index}": Bin.transition(*values, overlap=False)
            for index, values in enumerate(PATTERNS)}
    group = CoverGroupDef("kmp", (CoverPointDef("value", bins),)).instantiate(
        "dut").bind(trigger=RisingEdge(backend.clock), fields={"value": value},
                    strategy=strategy, diagnostics=diagnostics)
    return group, value


def _expected_counts():
    return {f"kmp{index}": _reference_hits(SEQUENCE, values)
            for index, values in enumerate(PATTERNS)}


async def _collect(strategy, diagnostics="off"):
    xspcomm, backend = _backend()
    group, value = _bind_group(xspcomm, backend, strategy, diagnostics)
    try:
        async with Execution(backend, coverage=[group]):
            for sample in SEQUENCE:
                value.Set(sample)
                await ClockCycles(backend.clock, 1)
        report = group.report()
        assert backend.watcher_count == 0 and backend._owner is None
        assert group._collector is None
        return report, _kmp_supported(xspcomm)
    finally:
        backend.close()


async def test_auto_falls_back_to_python_without_kmpnext_and_uses_native_with_it():
    report, kmp = await _collect("auto")
    assert report["points"][0]["counts"] == _expected_counts()
    if kmp:
        assert report["sampling_backend"] == "native"
    else:
        assert report["sampling_backend"] == "python"
        assert "KmpNext" in report["sampling_fallback"]


async def test_explicit_native_requires_kmpnext_support():
    xspcomm, backend = _backend()
    kmp = _kmp_supported(xspcomm)
    group, value = _bind_group(xspcomm, backend, "native")
    try:
        if not kmp:
            with pytest.raises(NotImplementedError, match="KmpNext support"):
                async with Execution(backend, coverage=[group]):
                    value.Set(1)
                    await ClockCycles(backend.clock, 1)
            assert group.samples == 0
            assert group._collector is None
            assert not backend._coverage_collectors
        else:
            async with Execution(backend, coverage=[group]):
                for sample in SEQUENCE:
                    value.Set(sample)
                    await ClockCycles(backend.clock, 1)
            report = group.report()
            assert report["sampling_backend"] == "native"
            assert report["points"][0]["counts"] == _expected_counts()
        assert backend.watcher_count == 0 and backend._owner is None
    finally:
        backend.close()


async def test_kmpnext_native_and_python_agree_on_diagnostics():
    xspcomm, backend = _backend()
    kmp = _kmp_supported(xspcomm)
    backend.close()
    if not kmp:
        pytest.skip("native KMP diagnostics require an xcomm build with KmpNext")
    native, _ = await _collect("native", "summary")
    python, _ = await _collect("python", "summary")
    assert native["points"][0]["counts"] == python["points"][0]["counts"]
    fields = ("started", "completed", "failed", "peak_active")
    by_bin = {item["bin"]: item for item in python["diagnostics"]["patterns"]}
    for item in native["diagnostics"]["patterns"]:
        expected = by_bin[item["bin"]]
        assert {name: item[name] for name in fields} == {
            name: expected[name] for name in fields}, item["bin"]
