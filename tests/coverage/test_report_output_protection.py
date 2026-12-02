from __future__ import annotations

from pathlib import Path

import pytest

from toffee import (
    Bin,
    CoverageDatabase,
    CoverGroupDef,
    CoverPointDef,
    generate_unified_coverage_report,
    generate_unified_coverage_site,
)
from toffee import coverage_report
from toffee.coverage_report import main


PACKAGE = Path(coverage_report.__file__).resolve().parent


def _functional_json(directory: Path) -> Path:
    group = CoverGroupDef("cli", (CoverPointDef("a", {"zero": Bin.values(0)}),)).instantiate("dut")
    group.sample({"a": 0})
    return CoverageDatabase([group]).write_json(directory / "functional.json")


def _snapshot(directory: Path) -> dict[str, bytes]:
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }


def test_cli_rejects_output_inside_site_without_deleting_site(tmp_path, capsys):
    functional = _functional_json(tmp_path)
    site = tmp_path / "site"
    assert main(["--functional", str(functional), "--site", str(site)]) == 0
    (site / "keep.txt").write_text("keep", encoding="utf-8")
    before = _snapshot(site)

    with pytest.raises(SystemExit) as caught:
        main([
            "--functional", str(functional), "--site", str(site),
            "--output", str(site / coverage_report._SITE_MARKER),
        ])
    assert caught.value.code == 2
    assert "--output must be outside the generated site directory" in capsys.readouterr().err
    assert _snapshot(site) == before


@pytest.mark.parametrize("relative", [
    "templates/unified_coverage.html",
    "templates/coverage_site.css",
    "_vendor/coverview/index.html",
])
def test_cli_rejects_output_over_report_resources(tmp_path, capsys, relative):
    functional = _functional_json(tmp_path)
    protected = PACKAGE / relative
    original = protected.read_bytes()
    try:
        with pytest.raises(SystemExit) as caught:
            main(["--functional", str(functional), "--output", str(protected)])
        assert caught.value.code == 2
        assert "cannot replace an input" in capsys.readouterr().err
        assert protected.read_bytes() == original
    finally:
        if protected.read_bytes() != original:
            protected.write_bytes(original)


def test_cli_rejects_rtl_output_over_template_asset(tmp_path, capsys):
    functional = _functional_json(tmp_path)
    protected = PACKAGE / "templates" / "coverage_navigation.css"
    original = protected.read_bytes()
    try:
        with pytest.raises(SystemExit) as caught:
            main(["--functional", str(functional), "--rtl-output", str(protected)])
        assert caught.value.code == 2
        assert "cannot replace an input" in capsys.readouterr().err
        assert protected.read_bytes() == original
    finally:
        if protected.read_bytes() != original:
            protected.write_bytes(original)


def test_cli_rejects_output_over_coverview_source_file(tmp_path, capsys):
    source = tmp_path / "src" / "dut.sv"
    source.parent.mkdir()
    source.write_text("module dut; endmodule\n", encoding="utf-8")
    trace = tmp_path / "line.info"
    trace.write_text(f"SF:{source}\nDA:1,1\nend_of_record\n", encoding="utf-8")
    site = tmp_path / "site"
    original = source.read_text(encoding="utf-8")

    with pytest.raises(SystemExit) as caught:
        main([
            "--line-coverage", f"rtl={trace}", "--site", str(site),
            "--coverview-source-root", str(source.parent), "--output", str(source),
        ])
    assert caught.value.code == 2
    assert "cannot replace an input" in capsys.readouterr().err
    assert source.read_text(encoding="utf-8") == original
    assert not site.exists()


def test_api_report_rejects_output_that_is_a_functional_input(tmp_path):
    functional = _functional_json(tmp_path)
    original = functional.read_bytes()
    with pytest.raises(ValueError, match="cannot replace an input"):
        generate_unified_coverage_report(functional_paths=[functional], output=functional)
    assert functional.read_bytes() == original


def test_api_report_rejects_output_over_template_asset(tmp_path):
    functional = _functional_json(tmp_path)
    protected = PACKAGE / "templates" / "coverage_site.css"
    original = protected.read_bytes()
    try:
        with pytest.raises(ValueError, match="cannot replace an input"):
            generate_unified_coverage_report(functional_paths=[functional], output=protected)
        assert protected.read_bytes() == original
    finally:
        if protected.read_bytes() != original:
            protected.write_bytes(original)


def test_api_site_rejects_functional_input_inside_output(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    functional = _functional_json(site)
    original = functional.read_bytes()
    with pytest.raises(ValueError, match="outside the generated site directory"):
        generate_unified_coverage_site(functional_paths=[functional], output_dir=site)
    assert functional.read_bytes() == original
    assert not (site / coverage_report._SITE_MARKER).exists()


def test_api_site_rejects_output_path_that_is_a_functional_input(tmp_path):
    functional = _functional_json(tmp_path)
    original = functional.read_bytes()
    with pytest.raises(ValueError, match="must be a directory"):
        generate_unified_coverage_site(functional_paths=[functional], output_dir=functional)
    assert functional.read_bytes() == original


def test_site_refuses_marker_with_unverified_content(tmp_path):
    functional = _functional_json(tmp_path)
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / coverage_report._SITE_MARKER).write_text("not a toffee site\n", encoding="utf-8")
    kept = foreign / "keep.txt"
    kept.write_text("user data", encoding="utf-8")

    with pytest.raises(FileExistsError, match="non-Toffee directory"):
        generate_unified_coverage_site(functional_paths=[functional], output_dir=foreign)
    assert kept.read_text(encoding="utf-8") == "user data"
    assert (foreign / coverage_report._SITE_MARKER).read_text(encoding="utf-8") == "not a toffee site\n"


def test_site_keeps_previous_output_when_rendering_fails(tmp_path, monkeypatch):
    functional = _functional_json(tmp_path)
    site = tmp_path / "site"
    generate_unified_coverage_site(functional_paths=[functional], output_dir=site)
    before = _snapshot(site)

    def broken(*args, **kwargs):
        raise OSError("injected render failure")

    monkeypatch.setattr(coverage_report, "_write_site_page", broken)
    with pytest.raises(OSError, match="injected render failure"):
        generate_unified_coverage_site(functional_paths=[functional], output_dir=site)
    assert _snapshot(site) == before
    assert not list(tmp_path.glob(".site.staging-*"))


def test_cli_still_replaces_an_independent_existing_report_file(tmp_path):
    functional = _functional_json(tmp_path)
    output = tmp_path / "report.html"
    output.write_text("old report", encoding="utf-8")
    assert main(["--functional", str(functional), "--output", str(output)]) == 0
    assert "<html" in output.read_text(encoding="utf-8")
