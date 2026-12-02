"""Parallelism overrides must not execute a test more than once."""

from __future__ import annotations

import json

from .test_execution import SAMPLE, run_cli


def test_env_addopts_cannot_enable_parallel_duplicate_execution(tmp_path):
    output, result = run_cli(
        tmp_path,
        SAMPLE,
        workers=1,
        expected=4,
        env_extra={"PYTEST_ADDOPTS": "-p xdist -n2 --dist=each"},
    )
    assert "requires a serial pytest run" in result.stderr
    assert not output.exists()


def test_pytest_ini_cannot_enable_parallel_duplicate_execution(tmp_path):
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\naddopts = -p xdist -n2 --dist=each\n", encoding="utf-8"
    )
    output, result = run_cli(tmp_path, SAMPLE, workers=1, expected=4)
    assert "requires a serial pytest run" in result.stderr
    assert not output.exists()


def test_cli_worker_count_wins_over_prepended_env_addopts(tmp_path):
    # PYTEST_ADDOPTS is prepended, so the CLI's own -n2 must remain effective.
    output, _ = run_cli(
        tmp_path,
        SAMPLE,
        workers=2,
        env_extra={"PYTEST_ADDOPTS": "-n1"},
    )
    manifest = json.loads((output / "manifest.json").read_text())
    assert len(manifest["workers"]) == 2


def test_worker_restart_override_is_rejected_with_one_injected_worker(tmp_path):
    output, result = run_cli(
        tmp_path,
        SAMPLE,
        workers=1,
        expected=4,
        env_extra={
            "PYTEST_ADDOPTS": "-p xdist -n1 --max-worker-restart=2"
        },
    )
    assert "--max-worker-restart=0" in result.stderr
    assert not output.exists()
