"""Regression tests for coverage groups that outlive the case that created them."""
from __future__ import annotations

import gzip
import gc
import json
from toffee import Bin, CoverGroupDef, CoverPointDef
from toffee._coverage_capture import capture
from toffee._pytest_plugin import _WorkerCoverage


def _definition():
    return CoverGroupDef("group-registry", (CoverPointDef("v", {"a": Bin.values(1)}),))


def _merged(worker):
    data = json.loads(gzip.decompress((worker.root / "functional.json.gz").read_bytes()))
    return data["groups"]


def test_group_created_in_case_body_is_sampled_by_later_cases(tmp_path):
    worker = _WorkerCoverage(tmp_path / "worker", keep=False, tool=None)
    with capture(worker):
        group = _definition().instantiate("dut")
        group.sample({"v": 1})
    worker.end_case()
    group.sample({"v": 1})
    receipt = worker.finish(0)
    assert receipt["errors"] == []
    merged, = _merged(worker)
    assert merged["samples"] == group.samples == 2
    assert merged["points"][0]["counts"] == {"a": 2}
    assert len(merged["origins"]) == 1


def test_group_not_resampled_is_not_counted_twice(tmp_path):
    worker = _WorkerCoverage(tmp_path / "worker", keep=False, tool=None)
    with capture(worker):
        group = _definition().instantiate("dut")
        group.sample({"v": 1})
    worker.end_case()
    worker.finish(0)
    merged, = _merged(worker)
    assert merged["samples"] == group.samples == 1
    assert merged["points"][0]["counts"] == {"a": 1}


def test_group_dead_before_finish_keeps_its_merged_snapshot(tmp_path):
    worker = _WorkerCoverage(tmp_path / "worker", keep=False, tool=None)
    with capture(worker):
        group = _definition().instantiate("dut")
        group.sample({"v": 1})
    worker.end_case()
    del group
    worker.finish(0)
    merged, = _merged(worker)
    assert merged["samples"] == 1
    assert merged["points"][0]["counts"] == {"a": 1}


def test_latest_group_state_merges_with_a_released_group_sharing_the_instance(tmp_path):
    worker = _WorkerCoverage(tmp_path / "worker", keep=False, tool=None)
    with capture(worker):
        released = _definition().instantiate("dut")
        released.sample({"v": 1})
    worker.end_case()
    with capture(worker):
        survivor = _definition().instantiate("dut")
        survivor.sample({"v": 1}, metadata={"tick": 1})
    worker.end_case()
    del released
    gc.collect()
    with capture(worker):
        survivor.reset()
        for tick in (2, 3, 4):
            survivor.sample({"v": 1}, metadata={"tick": tick})
    origin = survivor.report()["active_origin"]
    receipt = worker.finish(0)
    assert receipt["errors"] == []
    merged, = _merged(worker)
    assert merged["samples"] == 4
    assert merged["points"][0]["counts"] == {"a": 4}
    assert len(merged["origins"]) == 2
    assert merged["points"][0]["provenance"]["a"][origin] == {
        "count": 3, "first": {"tick": 2}, "last": {"tick": 4},
    }


def test_keep_inputs_per_case_snapshots_stay_per_case(tmp_path):
    worker = _WorkerCoverage(tmp_path / "worker", keep=True, tool=None)
    with capture(worker):
        group = _definition().instantiate("dut")
        group.sample({"v": 1})
    worker.end_case()
    group.sample({"v": 1})
    worker.finish(0)
    snapshots = sorted((worker.root / "cases").glob("*.json"))
    assert [item.name for item in snapshots] == ["00000000.json"]
    per_case = json.loads(snapshots[0].read_text())
    assert per_case["groups"][0]["samples"] == 1
    assert per_case["groups"][0]["points"][0]["counts"] == {"a": 1}
    merged, = _merged(worker)
    assert merged["samples"] == 2
    assert merged["points"][0]["counts"] == {"a": 2}
