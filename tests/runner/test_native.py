"""Exercise native lifetime and unfiltered merge through a real coverage tool."""
from __future__ import annotations

from base64 import b64decode
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import sys
from zipfile import ZipFile

import pytest

from .test_execution import run_cli

TOOL = shutil.which("verilator_coverage")
pytestmark = pytest.mark.skipif(TOOL is None, reason="requires Verilator coverage processor")

NATIVE = r'''
from pathlib import Path
import pytest

class DUT:
    def __init__(self): self.count = 0; self.path = None
    def SetCoverage(self, filename): self.path = Path(filename)
    def GetCovMetrics(self): return 1
    def GetXClock(self): return None
    def Finish(self):
        source = str(Path(__file__).with_suffix('.sv'))
        records = [(1, 'v_line', self.count), (2, 'v_toggle', 7), (3, 'v_branch', 0)]
        self.path.write_text('# SystemC::Coverage-3\n' + ''.join(
            f"C '\x01f\x02{source}\x01l\x02{line}\x01page\x02{kind}/DUT\x01o\x02{line}\x01h\x02TOP.DUT' {count}\n"
            for line, kind, count in records))

@pytest.fixture
def dut():
    dut = DUT()
    try: yield dut
    finally: dut.Finish()

@pytest.mark.parametrize('n', range(1, 41))
def test_counter(dut, n):
    dut.count = n
'''
# Keep this source a normal user test: the fixture owns the DUT and calls
# Finish(); it never imports Toffee's collector or emits a receipt.


def points(path):
    import re
    return {match[1]: int(match[2]) for line in path.read_bytes().splitlines()
            if (match := re.fullmatch(rb"C '(.*)' ([0-9]+)", line)) is not None}


def test_native_serial_parallel_counts_zero_points_and_cleanup(tmp_path):
    (tmp_path / "test_user.sv").write_text("module DUT;\nwire toggle;\nendmodule\n")
    measurements = []
    for workers in (1, 3):
        output, _ = run_cli(tmp_path, NATIVE, workers=workers,
            options=("--native-coverage-tool", TOOL), output_name=f"artifacts-{workers}")
        manifest = json.loads((output / "manifest.json").read_text())
        assert manifest["state"] == "committed" and manifest["cleanup_complete"]
        assert manifest["tests"] == {"PASS": 40}
        assert sum(w["native_inputs"] for w in manifest["workers"]) == 40
        native, = output.glob("native/*/coverage.dat")
        measurement = points(native)
        assert sorted(measurement.values()) == [0, 280, 820]
        assert not (output / "_workers").exists()
        assert not list(output.glob("native/*/coverage.info"))
        assert {row["kind"] for row in manifest["artifacts"]} == {"native", "html", "coverview"}
        assert manifest["coverview_enabled"]
        text = (output / "coverage.html").read_text()
        assert "50.0% · 1 / 2 source lines" in text
        assert "<td>branch</td><td>branch point</td><td>0 / 1</td>" in text
        assert "<td>toggle</td><td>toggle point</td><td>1 / 1</td>" in text
        viewer, = (output / "coverview").glob("*.html")
        artifact, = [row for row in manifest["artifacts"] if row["kind"] == "coverview"]
        assert Path(artifact["path"]) == viewer and artifact["sha256"] == sha256(viewer.read_bytes()).hexdigest()
        assert 'href="#coverview"' in text
        assert f'href="coverview/{viewer.name}#/test_user.sv?L=3"' in text
        assert 'LCOV line coverage' not in text
        page = viewer.read_text()
        assert 'href="../coverage.html#coverview"' in page
        archive = re.search(r'let embeddedZipArchive = "([^"]+)";', page)[1]
        with ZipFile(BytesIO(b64decode(archive))) as bundle:
            assert b"SF:test_user.sv\nDA:1,820\nDA:3,0\n" in bundle.read("line.info")
            assert b"### FILE: test_user.sv\nmodule DUT;" in bundle.read("sources.txt")
        measurements.append(measurement)
    assert measurements[0] == measurements[1]


def test_coverview_source_root_and_summary_only_options(tmp_path):
    source = tmp_path / "rtl" / "dut.sv"
    source.parent.mkdir()
    source.write_text("module DUT;\nwire toggle;\nendmodule\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    native = NATIVE.replace("str(Path(__file__).with_suffix('.sv'))", repr(str(source)))
    native = native.replace("range(1, 41)", "range(1, 3)")

    default, _ = run_cli(tests, native, options=("--native-coverage-tool", TOOL))
    assert "0 of 1 files with source text" in (default / "coverage.html").read_text()
    configured, _ = run_cli(tests, native, output_name="configured",
                            options=("--native-coverage-tool", TOOL, "--coverview-source-root", str(tmp_path)))
    assert "1 of 1 files with source text" in (configured / "coverage.html").read_text()
    assert "#/rtl%2Fdut.sv?L=3" in (configured / "coverage.html").read_text()

    disabled, _ = run_cli(tests, native, output_name="disabled",
                          options=("--native-coverage-tool", TOOL, "--no-coverview"))
    assert "1 / 2 source lines" in (disabled / "coverage.html").read_text()
    assert not (disabled / "coverview").exists()
    manifest = json.loads((disabled / "manifest.json").read_text())
    assert manifest["state"] == "committed" and manifest["coverview_enabled"] is False
    assert {row["kind"] for row in manifest["artifacts"]} == {"native", "html"}


def test_debug_retains_raw_native_inputs(tmp_path):
    (tmp_path / "test_user.sv").write_text("module DUT;\nwire toggle;\nendmodule\n")
    output, _ = run_cli(tmp_path, NATIVE, workers=2,
        options=("--native-coverage-tool", TOOL, "--keep-coverage-inputs"))
    assert len(list(output.glob("_workers/*/native/raw/*.dat"))) == 40
    assert len(list(output.glob("native/*/coverage.dat"))) == 1


def test_native_merge_failure_keeps_unconsumed_data(tmp_path):
    tool = tmp_path / "broken-merger"
    tool.write_text("#!/bin/sh\necho 'injected merger failure' >&2\nexit 9\n")
    tool.chmod(0o755)
    (tmp_path / "test_user.sv").write_text("module DUT;\nwire toggle;\nendmodule\n")
    text = NATIVE.replace("range(1, 41)", "range(1, 3)")
    output, _ = run_cli(tmp_path, text, workers=2, expected=1,
        options=("--native-coverage-tool", str(tool)))
    assert json.loads((output / "manifest.json").read_text())["state"] == "incomplete"
    assert list(output.glob("_workers/*/native/raw/*.dat"))
    assert not list(output.glob("native/*/coverage.dat"))


def test_session_dut_is_exported_once_per_worker(tmp_path):
    (tmp_path / "test_user.sv").write_text("module DUT;\nwire toggle;\nendmodule\n")
    text = NATIVE.replace("@pytest.fixture\n", "@pytest.fixture(scope='session')\n")
    text = text.replace("dut.count = n", "dut.count += n")
    output, _ = run_cli(tmp_path, text, workers=2, options=("--native-coverage-tool", TOOL))
    manifest = json.loads((output / "manifest.json").read_text())
    assert sum(w["native_inputs"] for w in manifest["workers"]) == 2
    native, = output.glob("native/*/coverage.dat")
    assert sorted(points(native).values()) == [0, 14, 820]


def test_toggle_only_tables_are_retained_without_fake_line_hits(tmp_path):
    (tmp_path / "test_user.sv").write_text("module DUT;\nwire toggle;\nendmodule\n")
    text = NATIVE.replace("[(1, 'v_line', self.count), (2, 'v_toggle', 7), (3, 'v_branch', 0)]",
                          "[(2, 'v_toggle', 7)]").replace("range(1, 41)", "range(1, 3)")
    output, _ = run_cli(tmp_path, text, workers=2, options=("--native-coverage-tool", TOOL))
    native, = output.glob("native/*/coverage.dat")
    assert list(points(native).values()) == [14]
    assert not list(output.glob("native/*/coverage.info"))
    text = (output / "coverage.html").read_text()
    assert "Source-line coverage unavailable in this input" in text
    assert "<td>toggle</td><td>toggle point</td><td>1 / 1</td>" in text


def test_duplicate_worker_native_receipt_is_rejected(tmp_path):
    (tmp_path / "test_user.sv").write_text("module DUT;\nwire toggle;\nendmodule\n")
    text = NATIVE.replace("range(1, 41)", "range(1, 3)") + '''
def test_duplicate():
    from toffee._verilator_coverage import NativeCollector
    original = NativeCollector.finish
    def duplicated(self):
        records = original(self)
        return records + records
    NativeCollector.finish = duplicated
'''
    output, _ = run_cli(tmp_path, text, workers=1, expected=1, options=("--native-coverage-tool", TOOL))
    assert json.loads((output / "manifest.json").read_text())["state"] == "incomplete"
    assert list(output.glob("_workers/*/native/*/merged.dat"))


def test_dut_created_by_fixture_factory_in_body_is_discovered_before_finish(tmp_path):
    (tmp_path / "test_user.sv").write_text("module DUT;\nwire toggle;\nendmodule\n")
    header = NATIVE[:NATIVE.index('@pytest.fixture')]
    text = header + '''
class Factory:
    def __init__(self): self._instances = []
    def create(self):
        dut = DUT()
        self._instances.append(dut)
        return dut
    def close(self):
        for dut in self._instances: dut.Finish()
@pytest.fixture
def factory():
    result = Factory()
    try: yield result
    finally: result.close()
@pytest.mark.parametrize('n', [1, 2, 3])
def test_factory(factory, n):
    factory.create().count = n
'''
    output, _ = run_cli(tmp_path, text, workers=2, options=("--native-coverage-tool", TOOL))
    native, = output.glob("native/*/coverage.dat")
    assert sorted(points(native).values()) == [0, 6, 21]


@pytest.mark.parametrize("batch", [1, 7, 1000])
def test_native_batch_boundaries_match_one_shot_merge(tmp_path, batch):
    (tmp_path / "test_user.sv").write_text("module DUT;\nwire toggle;\nendmodule\n")
    text = NATIVE.replace("def test_counter(dut, n):", "def test_counter(dut, n, request):")
    text = text.replace("    dut.count = n", f"    request.config._toffee_managed_coverage.coverage.native.batch = {batch}\n    dut.count = n")
    output, _ = run_cli(tmp_path, text, options=("--native-coverage-tool", TOOL))
    native, = output.glob("native/*/coverage.dat")
    measured = points(native)
    assert sorted(measured.values()) == [0, 280, 820]
    assert not (output / "_workers").exists()


@pytest.mark.parametrize("later_batch", [False, True])
def test_successful_merger_with_wrong_counts_is_rejected_without_consuming_inputs(tmp_path, later_batch):
    tool = tmp_path / "wrong-count-merger"
    tool.write_text(f'''#!{sys.executable}
from pathlib import Path
import subprocess
import sys
subprocess.run([{str(Path(TOOL).resolve())!r}, *sys.argv[1:]], check=True)
if sys.argv[1] == '--write' and ({not later_batch!r} or any(Path(p).name == 'merged.dat' for p in sys.argv[3:])):
    output = Path(sys.argv[2])
    rows = output.read_bytes().splitlines(keepends=True)
    point, count = rows[1].rstrip(b'\\n').rsplit(b' ', 1)
    rows[1] = point + b' ' + str(int(count) + 1).encode() + b'\\n'
    output.write_bytes(b''.join(rows))
''')
    tool.chmod(0o755)
    (tmp_path / "test_user.sv").write_text("module DUT;\nwire toggle;\nendmodule\n")
    output, result = run_cli(tmp_path, NATIVE, expected=1,
        options=("--native-coverage-tool", str(tool)))
    assert "native merger changed coverage counts" in result.stdout + result.stderr
    assert json.loads((output / "manifest.json").read_text())["state"] == "incomplete"
    assert not list(output.glob("native/*/coverage.dat"))
    retained = list(output.glob("_workers/*/native/raw/*.dat"))
    assert len(retained) == (24 if later_batch else 40)
    aggregates = list(output.glob("_workers/*/native/*/merged.dat"))
    if later_batch:
        aggregate, = aggregates
        assert sorted(points(aggregate).values()) == [0, 112, 136]
    else:
        assert not aggregates


def test_native_counter_sum_overflow_is_rejected_before_input_cleanup(tmp_path):
    (tmp_path / "test_user.sv").write_text("module DUT;\nwire toggle;\nendmodule\n")
    text = NATIVE.replace("range(1, 41)", "range(1, 3)").replace("dut.count = n", "dut.count = 2**63 - 1")
    output, result = run_cli(tmp_path, text, expected=1, options=("--native-coverage-tool", TOOL))
    assert "count sum exceeds the supported counter range" in result.stdout + result.stderr
    assert json.loads((output / "manifest.json").read_text())["state"] == "incomplete"
    assert len(list(output.glob("_workers/*/native/raw/*.dat"))) == 2
    assert not list(output.glob("_workers/*/native/*/merged.dat"))
    assert not list(output.glob("native/*/coverage.dat"))
