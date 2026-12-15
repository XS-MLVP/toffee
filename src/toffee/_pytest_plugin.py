"""Pytest plugin entry point for managed runs, coverage, and outcome reporting."""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timezone
from itertools import count
import json
from pathlib import Path
import shutil
import traceback
from typing import Any
from weakref import WeakKeyDictionary

import pytest

from ._artifact_io import fingerprint, write
from ._runner_artifacts import read_checked
from ._coverage_capture import capture
from ._verilator_coverage import NativeCollector, merge
from .coverage import CoverGroup, CoverageDatabase
from .coverage._report_cases import Trace
from .coverage._verification import read_plan
from .scoreboard import ScoreboardError
from .coverage.rtl import _coverview, from_verilator_dat
from .coverage_report import (
    _render_unified_coverage_html, _write_verilator_viewers, build_unified_coverage_model,
)
from .outcomes import case_status, phase_record


pytest_plugins = ["toffee._pytest_outcomes"]


class CoverageHooks:
    @pytest.hookspec
    def pytest_toffee_coverage(self, config, functional, native, pytest_exitstatus):
        """Inspect merged coverage before commit, without exporting a database.

        ``functional`` is the merged report or None; ``native`` contains final
        native artifact identities. Treat both as read-only. An exception
        rejects the coverage transaction and preserves available worker inputs.
        Test failure and coverage completion remain independent.
        """


def pytest_addhooks(pluginmanager):
    pluginmanager.add_hookspecs(CoverageHooks)


def pytest_addoption(parser):
    group = parser.getgroup("Toffee managed execution")
    group.addoption("--toffee-output")
    group.addoption("--toffee-keep-coverage-inputs", action="store_true")
    group.addoption("--toffee-export-coverage-json", action="store_true")
    group.addoption('--toffee-verification-plan', type=Path)
    group.addoption("--toffee-native-coverage-tool")
    group.addoption("--toffee-no-coverview", action="store_true")
    parser.addini("toffee_coverview_source_root", "Source root for Toffee's Coverview reports")
    # Set by the CLI so the final pytest configuration can be checked for
    # parallelism overrides coming from PYTEST_ADDOPTS or pytest.ini.
    group.addoption(
        "--toffee-expected-workers", type=int, default=None, help=argparse.SUPPRESS
    )


# These pytest modes inspect or dry-run collection instead of executing tests.
# Starting a coverage transaction would create an output directory and then
# fail to commit because no complete test phases exist.
_INFORMATION_OPTIONS = (
    "collectonly", "showfixtures", "show_fixtures_per_test", "markers",
    "setupplan", "setuponly", "setupshow", "help", "version",
)


def _pytest_information_mode(config) -> bool:
    return any(bool(getattr(config.option, name, False)) for name in _INFORMATION_OPTIONS)


def _validate_worker_configuration(config) -> None:
    """Reject parallelism overrides that could execute a test more than once.

    The CLI owns ``-n``/``--dist``/``--max-worker-restart``. ``PYTEST_ADDOPTS``
    and ``pytest.ini`` are applied before the CLI arguments, so they normally
    lose to the CLI options; however, a serial run (``--workers 1``) passes no
    xdist flags at all and an addopts ``-n N --dist=each`` can silently enable
    duplicate execution. Check the final parsed configuration instead of
    trying to inspect every configuration source.
    """

    # xdist workers inherit the option but do not own worker scheduling;
    # only the controller sees the final numprocesses/dist configuration.
    if hasattr(config, "workerinput"):
        return
    expected = config.getoption("toffee_expected_workers")
    if expected is None:
        return
    actual = getattr(config.option, "numprocesses", None)
    if expected == 1:
        if actual not in (None, 0, 1):
            raise pytest.UsageError(
                "toffee run --workers 1 requires a serial pytest run, but the "
                f"final configuration uses numprocesses={actual!r}. Remove "
                "-n/--numprocesses from PYTEST_ADDOPTS or pytest.ini addopts."
            )
    elif actual != expected:
        raise pytest.UsageError(
            f"toffee run --workers {expected} requires exactly {expected} xdist "
            f"worker(s), but the final configuration uses numprocesses={actual!r}. "
            "Remove the override from PYTEST_ADDOPTS or pytest.ini addopts."
        )
    if actual in (None, 0):
        return
    if actual > 1:
        dist = getattr(config.option, "dist", None)
        if dist != "load":
            raise pytest.UsageError(
                "toffee run requires --dist=load so each test executes once, but "
                f"the final configuration uses dist={dist!r}. Remove the override "
                "from PYTEST_ADDOPTS or pytest.ini addopts."
            )
    restart = getattr(config.option, "maxworkerrestart", None)
    if restart is not None:
        try:
            restart = int(restart)
        except (TypeError, ValueError):
            pass
    if restart not in (None, 0):
        raise pytest.UsageError(
            "toffee run requires --max-worker-restart=0, but the final "
            f"configuration uses --max-worker-restart={restart}. Remove the "
            "override from PYTEST_ADDOPTS or pytest.ini addopts."
        )


def pytest_configure(config):
    config.addinivalue_line("markers", "toffee_functional_coverage(enabled): enable or pause automatic functional sampling for this test; native DUT collection is unaffected")
    if config.getoption("toffee_output") and not _pytest_information_mode(config):
        _validate_worker_configuration(config)
        plugin = _ExecutionCoverage(config)
        config._toffee_managed_coverage = plugin
        config.pluginmanager.register(plugin, "toffee-managed-coverage")


def pytest_unconfigure(config):
    plugin = getattr(config, "_toffee_managed_coverage", None)
    if plugin is not None:
        plugin.close()


@pytest.fixture
def toffee_assert():
    """Check a named condition, retaining its evidence for a verification plan."""
    from ._coverage_capture import record_check

    def check(name: str, condition: bool, message: str = ''):
        if not isinstance(name, str) or not name.strip():
            raise ValueError('a named assertion needs a nonempty name')
        passed = bool(condition)
        record_check(name, passed, str(message))
        if not passed:
            raise _NamedFailure(message or name)

    return check


class _NamedFailure(AssertionError):
    pass


@pytest.fixture
def toffee_register_dut(request):
    """Register factory-owned DUTs before an early Finish(), without ownership transfer."""
    plugin = getattr(request.config, '_toffee_managed_coverage', None)
    if plugin is None or plugin.coverage is None:
        raise pytest.UsageError('toffee_register_dut requires managed worker execution')
    return plugin.coverage.native.discover


class _WorkerCoverage:
    def __init__(self, root: Path, *, keep: bool, tool: str | None):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=False)
        self._groups: WeakKeyDictionary[CoverGroup, int] = WeakKeyDictionary()
        self._next_group = count()
        self._pending: dict[int, CoverGroup] = {}
        self._snapshots: dict[int, dict[str, Any]] = {}
        self._case_hits: dict[str, list[list[Any]]] = {}
        self.checks = {}
        self.current_case = None
        self._enabled = True
        self.keep = keep
        self.case_index = 0
        self.native = NativeCollector(root / "native", keep=keep, tool=tool)
        self.errors: list[str] = []

    def record_check(self, name, passed, message=''):
        if self.current_case is None:
            return
        checks = self.checks.setdefault(self.current_case, {})
        if name not in checks:
            checks[name] = dict(name=name, passed=0, failed=0)
        check = checks[name]
        check['passed' if passed else 'failed'] += 1
        if not passed and message:
            check.setdefault('message', message[:400])

    def register(self, group: CoverGroup) -> None:
        key = self._groups.get(group)
        if key is None:
            key = next(self._next_group)
            self._groups[group] = key
            group._set_capture_enabled(self._enabled)
            if self._enabled and group.samples:
                # A fixture may first register a group sampled before pytest started.
                self._snapshots[key] = group.report()
        if self._enabled:
            self._pending[key] = group

    def set_enabled(self, enabled: bool) -> None:
        if self._enabled == enabled:
            return
        self._enabled = enabled
        for group, key in list(self._groups.items()):
            if group._set_capture_enabled(enabled):
                self._pending[key] = group

    @staticmethod
    def _new_hits(snapshot, previous):
        # Shared groups are cumulative. A reset changes the active origin;
        # imported origins from merge() are not observations of this test.
        origin = snapshot["active_origin"]
        for kind in ("points", "crosses"):
            before = {row["name"]: row["provenance"] for row in previous.get(kind, ())}
            for item in snapshot[kind]:
                old = before.get(item["name"], {})
                for bin_id, evidence in item["provenance"].items():
                    if origin not in evidence:
                        continue
                    prior = old.get(bin_id, {}).get(origin, {}).get("count", 0)
                    delta = evidence[origin]["count"] - prior
                    if delta:
                        yield [origin, kind, item["name"], bin_id, delta]

    def _checkpoint(self, nodeid: str | None = None) -> dict[int, dict[str, Any]]:
        # Each object contributes only its latest state, including when it
        # is later released or reset. Retain its report, not its DUT binding.
        snapshots = {key: group.report() for key, group in self._pending.items()}
        if nodeid is not None:
            hits = self._case_hits.setdefault(nodeid, [])
            for key, snapshot in snapshots.items():
                hits.extend(self._new_hits(snapshot, self._snapshots.get(key, {})))
        self._snapshots.update(snapshots)
        self._pending.clear()
        return snapshots

    @staticmethod
    def _database(snapshots: Iterable[dict[str, Any]]) -> CoverageDatabase:
        database = CoverageDatabase()
        for snapshot in snapshots:
            group = CoverGroup.from_report(snapshot)
            try:
                existing = database[group.instance]
            except KeyError:
                database.add(group)
            else:
                existing.merge(group)
        return database

    def end_case(self, nodeid: str | None = None):
        # Long-lived collectors can advance without another manual sample().
        self._pending.update((key, group) for group, key in self._groups.items()
                             if group._collector is not None)
        snapshots = self._checkpoint(nodeid)
        if self.keep and snapshots:
            database = self._database(snapshots.values())
            write(self.root / "cases" / f"{self.case_index:08d}.json", database.report())
        self.case_index += 1
        self.native.end_case()

    def finish(self, status):
        self._pending.update((key, group) for group, key in self._groups.items()
                             if key in self._snapshots)
        self._checkpoint()
        functional = None
        if self._snapshots:
            database = self._database(self._snapshots.values())
            report = database.report()
            # reset() discards an origin and all of its earlier contributions.
            origins = {key for group in report['groups'] for key in group['origins']}
            report['case_hits'] = {test: [hit for hit in hits if hit[0] in origins]
                                   for test, hits in self._case_hits.items() if hits}
            functional = write(self.root / "functional.json.gz", report, compressed=True)
        native = self.native.finish()
        return dict(version=1, worker=self.root.name, pytest_exitstatus=int(status),
                    checks={test: list(entries.values()) for test, entries in self.checks.items()},
                    functional=functional, native=native, native_inputs=self.native.inputs,
                    errors=self.errors)


class _ExecutionCoverage:
    def __init__(self, config):
        self.config = config
        self.root = Path(config.getoption("toffee_output")).resolve()
        self.worker = getattr(config, "workerinput", {}).get("workerid")
        self.distributed = bool(self.worker or getattr(config.option, "numprocesses", 0))
        self.keep = config.getoption("toffee_keep_coverage_inputs")
        self.export_json = config.getoption("toffee_export_coverage_json")
        self.coverview_enabled = not config.getoption("toffee_no_coverview")
        self.receipts: dict[str, Any] = {}
        self.started: set[str] = set()
        self.errors: list[str] = []
        self.collection: list[str] | None = None
        self.reports: dict[str, dict[str, Any]] = {}
        self.coverage = None
        self.capture = None
        if self.worker is None:
            try:
                self.plan = read_plan(config.getoption('toffee_verification_plan'))
            except (OSError, ValueError) as error:
                raise pytest.UsageError(str(error)) from error
            self.root.mkdir(parents=True, exist_ok=False)
            write(self.root / "manifest.json", dict(format="xreactor-execution", version=1, state="running"))
        if self.worker or not self.distributed:
            self.coverage = _WorkerCoverage(self.root / "_workers" / (self.worker or "main"),
                keep=self.keep, tool=config.getoption("toffee_native_coverage_tool"))
            self.capture = capture(self.coverage)
            self.capture.__enter__()

    @pytest.hookimpl(optionalhook=True)
    def pytest_configure_node(self, node):
        worker = node.gateway.id
        if worker in self.started:
            self.errors.append(f"worker restarted: {worker}")
        self.started.add(worker)

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(self, node, ids):
        if self.collection is None:
            self.collection = list(ids)
        elif self.collection != list(ids):
            self.errors.append(f"worker collection differs: {node.gateway.id}")

    def pytest_collection_finish(self, session):
        if not self.distributed:
            self.collection = [item.nodeid for item in session.items]

    def pytest_collectreport(self, report):
        if report.failed:
            self.errors.append(f"collection failed: {report.nodeid}")

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_fixture_setup(self, fixturedef, request):
        if self.coverage is None:
            yield
            return
        outcome = yield
        if outcome.excinfo is None:
            try:
                self.coverage.native.discover(outcome.get_result())
            except Exception:
                self.coverage.errors.append(traceback.format_exc())
                raise

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_protocol(self, item):
        marker = item.get_closest_marker("toffee_functional_coverage")
        if marker is not None and (len(marker.args) != 1 or type(marker.args[0]) is not bool or marker.kwargs):
            raise pytest.UsageError("toffee_functional_coverage requires one boolean argument")
        enabled = marker is None or marker.args[0]
        try:
            if self.coverage:
                # Take a baseline for any observations made outside a test,
                # e.g. at module collection time.
                self.coverage._checkpoint()
                self.coverage.current_case = item.nodeid
                self.coverage.set_enabled(enabled)
            yield
        finally:
            if self.coverage:
                self.coverage.current_case = None
                self.coverage.set_enabled(True)

    def pytest_runtest_makereport(self, item, call):
        if not self.coverage or not call.excinfo:
            return
        error = call.excinfo.value
        if isinstance(error, AssertionError) and not isinstance(error, (ScoreboardError, _NamedFailure)):
            self.coverage.record_check(f'assertion:{call.when}', False, str(error))

    def pytest_runtest_call(self, item):
        if self.coverage:
            try:
                for value in item.funcargs.values():
                    self.coverage.native.discover(value)
            except Exception:
                self.coverage.errors.append(traceback.format_exc())
                raise

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_teardown(self, item, nextitem):
        discovery_error = None
        if self.coverage:
            try:
                # Factories may have constructed DUTs in the test body. Route
                # their exports before the owning fixtures call Finish().
                for value in item.funcargs.values():
                    self.coverage.native.discover(value)
            except Exception as error:
                discovery_error = error
                self.coverage.errors.append(traceback.format_exc())
        outcome = yield
        if self.coverage:
            try:
                self.coverage.end_case(item.nodeid)
            except Exception:
                self.coverage.errors.append(traceback.format_exc())
                if outcome.excinfo is None:
                    raise
        if discovery_error is not None and outcome.excinfo is None:
            raise discovery_error

    def pytest_runtest_logreport(self, report):
        if self.worker:
            return
        phase = phase_record(report)
        if report.failed or report.skipped:
            crash = getattr(report.longrepr, 'reprcrash', None)
            message = crash.message if crash else (report.longrepr[-1] if isinstance(report.longrepr, tuple)
                                                   else str(report.longrepr))
            phase['message'] = str(message).strip().partition('\n')[0][:400]
        self.reports.setdefault(report.nodeid, {})[report.when] = phase

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node, error):
        worker = node.gateway.id
        output = getattr(node, "workeroutput", {})
        row = output.get("toffee_coverage")
        if error or row is None or worker in self.receipts:
            detail = error or output.get("toffee_coverage_error", "missing or duplicate receipt")
            self.errors.append(f"worker did not finish cleanly: {worker}: {detail}")
        else:
            self.receipts[worker] = row

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session, exitstatus):
        try:
            if self.coverage:
                receipt = self.coverage.finish(exitstatus)
                identity = write(self.coverage.root / "receipt.json", receipt)
                if self.worker:
                    self.config.workeroutput["toffee_coverage"] = identity
                    return
                self.receipts["main"] = identity
            self._finalize(session)
        except Exception:
            if not session.exitstatus:
                session.exitstatus = pytest.ExitCode.TESTS_FAILED
            error = traceback.format_exc()
            if self.worker:
                self.config.workeroutput["toffee_coverage_error"] = error
            else:
                write(self.root / "manifest.json", dict(format="xreactor-execution", version=1,
                    state="incomplete", pytest_exitstatus=int(session.exitstatus),
                    errors=[*self.errors, error], inputs_retained=True))
            reporter = self.config.pluginmanager.getplugin("terminalreporter")
            if reporter:
                reporter.write_line(error, red=True)

    def _finalize(self, session):
        existing = json.loads((self.root / "manifest.json").read_text())
        if existing.get("state") == "committed":
            # Recovery after an interrupted cleanup consumes no worker input
            # again. Verify the committed outputs, then finish cleanup only.
            for row in existing["artifacts"]:
                expected = {key: row[key] for key in ("path", "size", "sha256")}
                path = Path(row["path"])
                if not path.is_relative_to(self.root) or fingerprint(path) != expected:
                    raise ValueError("committed coverage artifact changed before cleanup recovery")
            self._cleanup(existing, session)
            return
        if self.distributed and self.started != set(self.receipts):
            self.errors.append("not every started worker produced a receipt")
        if self.errors or session.exitstatus not in (0, 1):
            raise ValueError(f"incomplete execution: {self.errors}, exit={session.exitstatus}")
        database = CoverageDatabase()
        case_hits = {}
        checks = {}
        native: dict[str, list[dict[str, Any]]] = {}
        worker_metadata = []
        native_paths: set[str] = set()
        for worker, identity in sorted(self.receipts.items()):
            root = self.root / "_workers" / worker
            receipt = read_checked(identity, root)
            if receipt["errors"]:
                raise ValueError(f"worker coverage failed: {worker}:\n" + "\n".join(receipt["errors"]))
            if receipt["worker"] != worker or receipt["pytest_exitstatus"] not in (0, 1):
                raise ValueError(f"invalid worker receipt: {worker}")
            checks.update(receipt['checks'])
            if receipt["functional"]:
                data = read_checked(receipt["functional"], root, compressed=True)
                database.merge(CoverageDatabase.from_dict(data))
                case_hits.update(data['case_hits'])
            worker_builds: set[str] = set()
            for row in receipt["native"]:
                artifact = row["artifact"]
                key = row["build"]["build_id"]
                if key in worker_builds or artifact["path"] in native_paths:
                    raise ValueError("duplicate worker native contribution")
                worker_builds.add(key)
                native_paths.add(artifact["path"])
                if not Path(artifact["path"]).is_relative_to(root) or fingerprint(Path(artifact["path"])) != artifact:
                    raise ValueError("native input identity mismatch")
                native.setdefault(row["build"]["build_id"], []).append(row)
            worker_metadata.append(dict(worker=worker, receipt_sha256=identity["sha256"],
                native_inputs=receipt["native_inputs"]))
        artifacts, rtl_coverage, native_datasets = [], [], []
        native_names = Counter(rows[0]["build"]["name"] for rows in native.values())
        for key, rows in sorted(native.items()):
            build, points = rows[0]["build"], rows[0]["points"]
            if any(row["build"] != build or row["points"] != points for row in rows):
                raise ValueError("worker native build or point universe differs")
            target = self.root / "native" / key / "coverage.dat"
            merge([Path(row["artifact"]["path"]) for row in rows], target, build, points)
            artifacts.append(dict(kind="native", build=build,
                input_files=sum(row["input_files"] for row in rows), **fingerprint(target)))
            name = build["name"]
            if native_names[name] > 1:
                name = f"{name} ({key})"
            rtl_coverage.append(from_verilator_dat(target, name=name))
            native_datasets.append((name, target))
        if self.collection is None or set(self.reports) != set(self.collection):
            raise ValueError("reported tests differ from collected tests")
        cases = []
        for nodeid, phases in sorted(self.reports.items()):
            status = case_status(phases)
            if status == 'INCOMPLETE':
                raise ValueError("one or more tests did not finish every execution phase")
            detail = ' · '.join(f"{phase}: {row['message']}" for phase, row in phases.items()
                                if 'message' in row)
            if status == 'UNCERTAIN':
                detail = ' · '.join(phases['call']['uncertain'].values())
            elif status in ('XFAIL', 'XPASS'):
                detail = next((row['wasxfail'] for row in phases.values() if row['wasxfail']), detail)
            cases.append(dict(nodeid=nodeid, status=status, detail=detail,
                              checks=checks.get(nodeid, []),
                              duration=sum(row['duration'] for row in phases.values()), hits=case_hits.get(nodeid, [])))
        functional = database.report() if database.groups else None
        trace = Trace(functional, cases)
        if self.export_json and functional:
            artifacts.append(dict(kind="functional", **write(self.root / "functional-coverage.json",
                                                              dict(functional, test_cases=cases))))
        if functional or rtl_coverage or cases:
            report = self.root / "coverage.html"
            coverview_section = ""
            coverview_pages = []
            if native_datasets and self.coverview_enabled:
                project_root = self.config.rootpath
                source_root, maps = _coverview.source_directories(
                    project_root / self.config.getini("toffee_coverview_source_root"), (),
                )
                directory = self.root / "coverview"
                coverview_section, coverview_pages = _write_verilator_viewers(
                    directory,
                    ((name, _coverview.from_dat(path, name=name, root=source_root, maps=maps, site=directory))
                     for name, path in native_datasets),
                    back_href="../coverage.html#coverview",
                )
                artifacts.extend(dict(kind="coverview", **fingerprint(page)) for page in coverview_pages)
            model = build_unified_coverage_model(functional=functional, line_coverage=(), rtl_coverage=rtl_coverage,
                test_cases=cases, verification_plan=self.plan,
                title=f"Toffee Verification Report (test exit status {int(session.exitstatus)})")
            _render_unified_coverage_html(model, report, coverview_section=coverview_section,
                                          has_coverview=bool(coverview_pages), trace=trace)
            artifacts.append(dict(kind="html", **fingerprint(report)))
        uncertain = [dict(nodeid=nodeid, **phases["call"]["uncertain"])
                     for nodeid, phases in sorted(self.reports.items())
                     if case_status(phases) == "UNCERTAIN"]
        self.config.hook.pytest_toffee_coverage(config=self.config, functional=functional,
            native=[row for row in artifacts if row["kind"] == "native"],
            pytest_exitstatus=int(session.exitstatus))
        manifest = dict(format="xreactor-execution", version=1, state="committed",
            finished_at=datetime.now(timezone.utc).isoformat(), pytest_exitstatus=int(session.exitstatus),
            verification=trace.snapshot, tests=trace.snapshot['tests'], uncertain=uncertain,
            workers=worker_metadata, coverage_complete=trace.snapshot['complete'],
            functional_groups=len(database.groups), artifacts=artifacts, coverview_enabled=self.coverview_enabled,
            keep_coverage_inputs=self.keep, cleanup_complete=False)
        write(self.root / "manifest.json", manifest)
        # Commit precedes cleanup. The final manifest never requires consumed
        # input paths to exist; input receipt hashes remain provenance.
        self._cleanup(manifest, session)

    def _cleanup(self, manifest, session):
        try:
            if not self.keep:
                inputs = self.root / "_workers"
                if inputs.exists():
                    shutil.rmtree(inputs)
            manifest["cleanup_complete"] = True
            manifest.pop("cleanup_error", None)
        except OSError as error:
            # The data transaction is already committed. Preserve that fact;
            # a deletion failure must not turn into a second additive merge.
            manifest["cleanup_error"] = str(error)
            if not session.exitstatus:
                session.exitstatus = pytest.ExitCode.TESTS_FAILED
        write(self.root / "manifest.json", manifest)

    def pytest_terminal_summary(self, terminalreporter):
        if not self.worker:
            terminalreporter.write_line(f"Toffee artifacts: {self.root}")

    def close(self):
        if self.capture is not None:
            self.capture.__exit__(None, None, None)
            self.capture = None
