from __future__ import annotations

from pathlib import Path
from textwrap import dedent

import pytest

from toffee._project_check import check


def write(root: Path, path: str, text: str) -> Path:
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(dedent(text).lstrip("\n"), encoding="utf-8")
    return file


def project(root: Path) -> Path:
    write(root, "toffee.toml", 'dut_package = "dut"\n')
    (root / "dut").mkdir(exist_ok=True)
    (root / "tests").mkdir(exist_ok=True)
    return root


VENDORED_AGENT = """
    from toffee import Monitor, as_xdata

    class VendorMonitor(Monitor):
        def sample(self, bundle):
            pin = as_xdata(bundle.cfg)
            pin.Set(1)
"""


@pytest.mark.parametrize("directory", [
    "venv/lib/python3.12/site-packages/vendor",
    ".venv/lib/python3.12/site-packages/vendor",
    "node_modules/vendor",
    "tools/node_modules/vendor",
    "site-packages/vendor",
    ".tox/py312/lib/python3.12/site-packages/vendor",
    ".nox/py312/lib/python3.12/site-packages/vendor",
    "vendor.egg-info",
    "__pycache__",
])
def test_vendored_directories_are_not_checked_as_project_sources(tmp_path, directory):
    root = project(tmp_path / "project")
    write(root, "env/__init__.py", "")
    write(root, f"{directory}/agent.py", VENDORED_AGENT)
    result = check(root)
    assert result.ok, result.diagnostics
    assert result.files_checked == 1


def test_project_monitor_writes_are_still_reported(tmp_path):
    root = project(tmp_path / "project")
    write(root, "env/monitor.py", """
        from toffee import Monitor

        class Sampler(Monitor):
            def sample(self, dut):
                dut.req_valid.Set(1)
    """)
    rows = check(root).diagnostics
    assert [(d.path.as_posix(), d.line, d.code) for d in rows] == [
        ("env/monitor.py", 5, "monitor-write"),
    ]
