from __future__ import annotations

import json
import os

import pytest

from toffee import Bin, CoverageDatabase, CoverGroupDef, CoverPointDef
from toffee.coverage_report import main


def _functional_json(directory):
    group = CoverGroupDef("cli", (CoverPointDef("a", {"zero": Bin.values(0)}),)).instantiate("dut")
    group.sample({"a": 0})
    return CoverageDatabase([group]).write_json(directory / "functional.json")


def test_cli_rejects_output_hard_linked_to_input(tmp_path, capsys):
    functional = _functional_json(tmp_path)
    original = functional.read_bytes()
    output = tmp_path / "report.html"
    os.link(functional, output)
    with pytest.raises(SystemExit) as caught:
        main(["--functional", str(functional), "--output", str(output)])
    assert caught.value.code == 2 and "cannot replace an input" in capsys.readouterr().err
    assert functional.read_bytes() == original


def test_cli_rejects_output_symlinked_to_input(tmp_path, capsys):
    functional = _functional_json(tmp_path)
    original = functional.read_bytes()
    output = tmp_path / "report.html"
    output.symlink_to(functional)
    with pytest.raises(SystemExit) as caught:
        main(["--functional", str(functional), "--output", str(output)])
    assert caught.value.code == 2 and "cannot replace an input" in capsys.readouterr().err
    assert functional.read_bytes() == original


def test_cli_rejects_rtl_output_hard_linked_to_input(tmp_path, capsys):
    functional = _functional_json(tmp_path)
    original = functional.read_bytes()
    rtl_output = tmp_path / "rtl.json"
    os.link(functional, rtl_output)
    with pytest.raises(SystemExit) as caught:
        main(["--functional", str(functional), "--rtl-output", str(rtl_output)])
    assert caught.value.code == 2 and "cannot replace an input" in capsys.readouterr().err
    assert functional.read_bytes() == original


def test_cli_still_writes_a_separate_output_path(tmp_path):
    functional = _functional_json(tmp_path)
    original = functional.read_bytes()
    output = tmp_path / "report.html"
    assert main(["--functional", str(functional), "--output", str(output)]) == 0
    assert "<html" in output.read_text(encoding="utf-8")
    assert functional.read_bytes() == original
    json.loads(original)
