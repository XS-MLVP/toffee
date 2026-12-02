from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from textwrap import dedent
import tomllib

import pytest

from toffee.project import check_project, init_project


def write(root: Path, path: str, text: str) -> Path:
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(dedent(text).lstrip("\n"), encoding="utf-8")
    return file


def cli(cwd: Path, *arguments: str) -> subprocess.CompletedProcess:
    source = str(Path(__file__).resolve().parents[2] / "src")
    pythonpath = os.pathsep.join(filter(None, (source, os.environ.get("PYTHONPATH"))))
    return subprocess.run(
        [sys.executable, "-m", "toffee", *arguments], cwd=cwd, capture_output=True,
        text=True, env={**os.environ, "PYTHONPATH": pythonpath, "PYTHONDONTWRITEBYTECODE": "1"},
        timeout=30,
    )


def test_init_creates_only_the_minimum_and_is_idempotent(tmp_path):
    root = tmp_path / "a new project"
    assert cli(tmp_path, "init", str(root)).returncode == 0
    assert {p.name for p in root.iterdir()} == {"env", "tests", "dut", "toffee.toml"}
    assert all(not list((root / role).iterdir()) for role in ("env", "tests", "dut"))
    config = root / "toffee.toml"
    assert tomllib.loads(config.read_text()) == {"dut_package": "dut"}
    original = write(root, "tests/test_kept.py", "raise RuntimeError('not imported')\n")
    stamp = config.stat().st_mtime_ns
    assert init_project(root).dut_package == root / "dut"
    assert config.stat().st_mtime_ns == stamp
    assert original.read_text() == "raise RuntimeError('not imported')\n"
    result = cli(root, "check", "--json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "root": str(root), "ok": True, "files_checked": 1, "diagnostics": [],
    }


def test_init_records_existing_dut_without_copying_or_rewriting(tmp_path):
    root = tmp_path / "project"
    env = write(root, "env.py", "# preexisting, compact environment\n")
    generated = write(tmp_path, "builds/原 DUT/__init__.py", "raise RuntimeError('do not import')\n")
    stamp = generated.stat().st_mtime_ns
    build = init_project(root, dut_package="../builds/原 DUT")
    assert build.dut_package == generated.parent
    assert tomllib.loads((root / "toffee.toml").read_text(encoding="utf-8")) == {"dut_package": "../builds/原 DUT"}
    assert not (root / "dut").exists() and not (root / "env").exists()
    assert check_project(root).ok
    assert generated.stat().st_mtime_ns == stamp
    assert env.read_text().startswith("# preexisting")
    with pytest.raises(ValueError, match="already records"):
        init_project(root, dut_package="dut")
    assert init_project(root).dut_package == build.dut_package


def test_init_refuses_conflicts_before_writing(tmp_path):
    root = tmp_path / "project"
    with pytest.raises(ValueError, match="DUT package directory not found"):
        init_project(root, dut_package="unbuilt")
    assert not root.exists()
    collision = write(root, "tests", "keep this file\n")
    with pytest.raises(ValueError, match="expected a directory"):
        init_project(root)
    assert list(root.iterdir()) == [collision]
    assert collision.read_text() == "keep this file\n"
    (root / "testbenches").mkdir()
    with pytest.raises(ValueError, match="already uses testbenches"):
        init_project(root)
    with pytest.raises(ValueError, match="replace verification sources"):
        init_project(tmp_path / "other", dut_package="monitor/generated")


def test_check_accepts_aliases_indirect_inheritance_and_plain_helpers(tmp_path):
    write(tmp_path, "env/monitor/base.py", "from toffee.monitors import SamplingMonitor as Core\n")
    write(tmp_path, "env/monitor/__init__.py", "from .base import Core as Passive\n")
    write(tmp_path, "env/signal_access.py", "def read_pin(pin): return pin.U()\n")
    write(tmp_path, "env/monitor/sampling.py", """
        from . import Passive
        from ..signal_access import read_pin
        Local = Passive
        class Base(Local[int]): pass
        class Sampler(Base): pass
        class ResultDecoder:
            def start(self): pass
    """)
    write(tmp_path, "env/driver.py", """
        import toffee as tf
        class Driver(tf.SyncDriver[int]): pass
    """)
    write(tmp_path, "env/agent.py", """
        from .driver import Driver
        from .monitor.sampling import Sampler
        from toffee import Agent, Scoreboard
        class BusAgent(Agent): pass
    """)
    write(tmp_path, "scoreboard.py", "from toffee import Scoreboard\nboard = Scoreboard('dut')\n")
    write(tmp_path, "tests/selftest/test_driver.py", "from env.driver import Driver\n")
    check = check_project(tmp_path)
    assert check.ok, check.diagnostics
    assert check.files_checked == 8


def test_compact_env_can_define_and_compose_toffee_components(tmp_path):
    write(tmp_path, "env.py", """
        from toffee import Driver, Monitor, Scoreboard
        class Writer(Driver): pass
        class Reader(Monitor): pass
        board = Scoreboard('dut')
    """)
    assert check_project(tmp_path).ok


def test_check_reports_relative_absolute_and_reexported_role_dependencies(tmp_path):
    write(tmp_path, "env/driver/main.py", "from .. import monitor\n")
    write(tmp_path, "env/monitor/__init__.py", "")
    write(tmp_path, "env/monitor/sampling.py", """
        from env import driver
        from bridge import writer
        def sample():
            from ..agent import wire
    """)
    write(tmp_path, "env/agent.py", "wire = None\n")
    write(tmp_path, "bridge.py", "from env.driver import main as writer\n")
    write(tmp_path, "tests/testcase/test_board.py", "from bridge import writer\n")
    assert [(d.path.as_posix(), d.line, d.code) for d in check_project(tmp_path).diagnostics] == [
        ("env/driver/main.py", 1, "dependency"),
        ("env/monitor/sampling.py", 1, "dependency"),
        ("env/monitor/sampling.py", 2, "dependency"),
        ("env/monitor/sampling.py", 4, "dependency"),
    ]


@pytest.mark.parametrize("directory", ["testcase", "functional"])
def test_functional_test_may_use_a_driver(tmp_path, directory):
    write(tmp_path, "env/driver.py", "from toffee import SyncSingleCycleDriver as Driver\n")
    write(tmp_path, f"tests/{directory}/test_input.py", """
        from env.driver import Driver
        from toffee import AsyncSingleCycleDriver

        async def test_sequence(driver: Driver):
            await driver.send(1)
    """)
    assert check_project(tmp_path).ok


def test_monitor_write_diagnostics_require_a_known_writer_or_signal(tmp_path):
    write(tmp_path, "shared.py", "from toffee.data import drive_data as write\n")
    write(tmp_path, "env/monitor/sampling.py", """
        from xspcomm import XData as Pin
        from toffee import Bundle
        from shared import write as setter
        def capture(dut, pin: 'Pin', bits: Bundle, logger, uncertain):
            dut.req_valid.Set(1)
            alias = dut.req_valid
            alias.value = 0
            pin.SetBytes(b'1')
            bits.drive({'req': 1})
            setter(bits, {'req': 1})
            logger.Set(1)
            logger.value = 0
            if uncertain:
                alias = logger
            alias.Set(1)
    """)
    rows = check_project(tmp_path).diagnostics
    assert [(d.path.as_posix(), d.line, d.code) for d in rows] == [
        ("env/monitor/sampling.py", line, "monitor-write") for line in (5, 7, 8, 9, 10)
    ]


def test_observation_callbacks_must_not_write_dut_signals(tmp_path):
    write(tmp_path, "env/driver.py", """
        from toffee import AsyncSingleCycleDriver as Base
        class Writer(Base):
            def __init__(self): pass
    """)
    write(tmp_path, "env/helpers.py", """
        from toffee import Bundle
        def snapshot(bits: Bundle, event):
            bits.drive({'data': 4})
            return event
    """)
    write(tmp_path, "tests/test_observers.py", """
        from env import helpers
        from toffee import Bundle, ReadyValidMonitor, RisingEdge, on

        def test_lambda():
            bits = Bundle(data=object())
            @on(RisingEdge(object()), capture=lambda event: bits.drive({'data': 9}))
            async def handler(item): pass

        def test_nested_function():
            bits = Bundle(data=object())
            def capture(event):
                bits.drive({'data': 9})
                return event
            @on(RisingEdge(object()), capture=capture)
            async def handler(item): pass

        def test_decoder():
            bits = Bundle(data=object())
            def decode(event):
                bits.drive({'data': 9})
                return event
            ReadyValidMonitor(None, decoder=decode)

        def test_imported_callback():
            @on(RisingEdge(object()), capture=helpers.snapshot)
            async def handler(item): pass

        def test_read_only_capture_is_allowed():
            bits = Bundle(data=object())
            @on(RisingEdge(object()), capture=lambda event: (bits.sample(), event))
            async def handler(item): pass

        def test_driver_submission():
            from env.driver import Writer
            drv = Writer()
            def capture(event):
                drv.send(1)
                return event
            @on(RisingEdge(object()), capture=capture)
            async def handler(item): pass

        def test_driver_read_is_allowed(drv):
            def capture(event):
                drv.recv()
                return event
            @on(RisingEdge(object()), capture=capture)
            async def handler(item): pass
    """)
    rows = [(d.path.as_posix(), d.line, d.code) for d in check_project(tmp_path).diagnostics]
    assert rows == [
        ("env/helpers.py", 3, "observation-write"),
        ("tests/test_observers.py", 6, "observation-write"),
        ("tests/test_observers.py", 12, "observation-write"),
        ("tests/test_observers.py", 20, "observation-write"),
        ("tests/test_observers.py", 37, "observation-write"),
    ]


def test_observation_callback_enforces_annotated_driver(tmp_path):
    write(tmp_path, "env/driver.py", """
        from toffee import AsyncSingleCycleDriver as Base
        class Writer(Base):
            def __init__(self): pass
    """)
    write(tmp_path, "tests/test_annotated.py", """
        from env.driver import Writer
        from toffee import RisingEdge, on

        def test_capture(drv: Writer):
            def capture(event):
                drv.send(1)
                return event
            @on(RisingEdge(object()), capture=capture)
            async def handler(item): pass
    """)
    rows = [(d.path.as_posix(), d.line, d.code) for d in check_project(tmp_path).diagnostics]
    assert rows == [("tests/test_annotated.py", 6, "observation-write")]


def test_observation_check_ignores_unresolved_receivers(tmp_path):
    write(tmp_path, "tests/test_chatter.py", """
        from toffee import RisingEdge, on

        def test_capture_side_channel():
            logger, cache = object(), {}
            def capture(event):
                logger.Set(1)
                logger.value = 0
                cache.drive({'data': 1})
                return event
            @on(RisingEdge(object()), capture=capture)
            async def handler(item): pass
    """)
    assert check_project(tmp_path).ok


def test_monitor_subclass_in_compact_env_is_still_passive(tmp_path):
    write(tmp_path, "env.py", """
        from toffee import Bundle, SamplingMonitor as Passive
        class Local(Passive): pass
        class Observer(Local):
            bits: Bundle
            def capture(self):
                self.dut.req_valid.ImmSet(1)
                self.bits.drive({'req': 1})
        def drive(dut):
            dut.req_valid.Set(1)
    """)
    assert [(d.line, d.code) for d in check_project(tmp_path).diagnostics] == [
        (6, "monitor-write"), (7, "monitor-write"),
    ]


def test_neutral_helper_does_not_hide_an_indirect_component_import(tmp_path):
    write(tmp_path, "env/driver.py", "from toffee import SyncDriver as Writer\n")
    write(tmp_path, "env/handoff.py", """
        from .driver import Writer
        def sample(): return Writer
    """)
    write(tmp_path, "env/monitor.py", "from .handoff import sample\n")
    only, = check_project(tmp_path).diagnostics
    assert only.path == Path("env/monitor.py") and only.line == 1
    assert only.code == "dependency" and "handoff.sample reaches" in only.message
    assert "driver.Writer" in only.message


def test_check_distinguishes_wrong_bases_full_protocol_and_unknown_base(tmp_path):
    write(tmp_path, "env/monitor.py", """
        from toffee import SyncDriver as Writer, SamplingMonitor as Reader
        from third_party import MaybeMonitor
        class Wrong(Writer[int]): pass
        class Missing:
            def start(self, execution): pass
            async def recv(self): pass
            async def aclose(self): pass
        class Unknown(MaybeMonitor):
            def start(self, execution): pass
            async def recv(self): pass
            async def aclose(self): pass
        class Mixed(Writer[int], Reader[int]): pass
    """)
    rows = [d for d in check_project(tmp_path).diagnostics if d.code == "inheritance"]
    assert [(d.line, d.message.split()[0]) for d in rows] == [(3, "Wrong"), (4, "Missing"), (12, "Mixed")]


def test_check_scopes_dut_but_resolves_sibling_component_bases(tmp_path):
    for mark in ("suites", "suites/front", "suites/front/queue"):
        write(tmp_path, f"{mark}/__init__.py", "")
    suite = tmp_path / "suites/front/queue"
    write(suite, "testbenches/shared/env/driver.py", "from toffee import SyncDriver as Base\n")
    write(suite, "testbenches/shared/env/monitor.py", "from .driver import Base\n")
    root = suite / "testbenches/ring"
    write(root, "env/monitor.py", """
        from suites.front.queue.testbenches.shared.env.driver import Base
        class Wrong(Base): pass
    """)
    report = check_project(root)
    assert report.files_checked == 1
    assert {str(d.path) for d in report.diagnostics} == {"env/monitor.py"}
    assert any(d.code == "inheritance" and d.line == 2 for d in report.diagnostics)
    assert len(check_project(suite).diagnostics) == 3


def test_check_rejects_conflicting_slots_and_bad_sources_without_loading_dut(tmp_path):
    root = tmp_path / "project"
    init_project(root)
    write(root, "dut/bad_native.py", "! invalid but deliberately outside project sources\n")
    write(root, "env/monitor.py", "def bad_syntax(:\n")
    write(root, "env/monitor/__init__.py", "")
    write(root, "env/driver", "not a directory")
    write(root, "env/no_execution.py", """
        from pathlib import Path
        Path('ran-project').touch()
    """)
    result = cli(root, "check", "--json")
    assert result.returncode == 1, result.stderr
    rows = json.loads(result.stdout)["diagnostics"]
    assert [(r["path"], r["line"], r["code"]) for r in rows] == [
        ("env/driver", None, "layout"),
        ("env/monitor.py", None, "layout"),
        ("env/monitor.py", 1, "parse"),
    ]
    assert not (root / "ran-project").exists()
    assert not list(root.rglob("__pycache__"))
    assert not check_project(tmp_path).ok  # A container of projects is not itself a project.


def test_project_source_symlink_is_rejected(tmp_path):
    root = tmp_path / "project"
    outsider = write(tmp_path, "outside/monitor.py", "! do not read\n")
    (root / "env").mkdir(parents=True)
    try:
        (root / "env/monitor.py").symlink_to(outsider)
    except OSError:
        pytest.skip("requires symlink support")
    only, = check_project(root).diagnostics
    assert only.code == "layout" and "symbolic link" in only.message
