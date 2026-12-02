from __future__ import annotations

from .test_execution import SAMPLE, run_cli


def test_fixtures_does_not_create_managed_output(tmp_path):
    output, result = run_cli(tmp_path, SAMPLE, options=("--fixtures",))
    assert "fixtures defined from" in result.stdout
    assert not output.exists()
    assert not list(tmp_path.rglob("manifest.json"))


def test_markers_does_not_create_managed_output(tmp_path):
    output, result = run_cli(tmp_path, SAMPLE, options=("--markers",))
    assert "pytest.mark.uncertain" in result.stdout
    assert not output.exists()
    assert not list(tmp_path.rglob("manifest.json"))


def test_collect_only_keeps_no_measurement_output(tmp_path):
    output, result = run_cli(tmp_path, SAMPLE, options=("--collect-only",))
    assert "test_hits" in result.stdout
    assert not output.exists()
    assert not list(tmp_path.rglob("manifest.json"))


def test_full_run_still_commits_manifest(tmp_path):
    output, _ = run_cli(tmp_path, SAMPLE)
    assert (output / "manifest.json").is_file()
    assert (output / "coverage.html").is_file()
