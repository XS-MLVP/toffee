"""Toffee project commands and the pytest-based runner."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4


# Pytest modes that only inspect or collect tests. They must never start the
# managed coverage transaction, create an output directory, or commit a manifest.
_PYTEST_INFORMATION_OPTIONS = frozenset({
    "--collect-only", "--co", "--fixtures", "--fixtures-per-test", "--markers",
    "--setup-plan", "--setup-only", "--setup-show", "--help", "-h", "--version",
})


def _pytest_information_mode(arguments: list[str]) -> bool:
    return any(argument in _PYTEST_INFORMATION_OPTIONS for argument in arguments)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toffee")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("skill", help="print the directory of the bundled offline Toffee agent skill")
    run = commands.add_parser("run", help="run tests and collect coverage automatically")
    run.add_argument("--workers", "-j", type=int, default=1)
    run.add_argument("--output", type=Path)
    run.add_argument("--keep-coverage-inputs", action="store_true")
    run.add_argument("--export-coverage-json", action="store_true")
    run.add_argument("--native-coverage-tool", help="override the Verilator coverage processor")
    run.add_argument("--no-coverview", action="store_true", help="skip the Verilator source coverage pages")
    run.add_argument("--coverview-source-root", type=Path, metavar="DIR",
                     help="directory containing RTL sources for Coverview (default: pytest root directory)")
    init = commands.add_parser("init", help="create a minimal verification project without a DUT build")
    init.add_argument("directory", type=Path, nargs="?", default=Path("."))
    init.add_argument("--dut-package", type=Path, help="existing DUT package directory, relative to the project")
    check = commands.add_parser("check", help="check project layout, component imports and inheritance")
    check.add_argument("directory", type=Path, nargs="?", default=Path("."))
    check.add_argument("--json", action="store_true", help="print structured diagnostics")
    args, forwarded = parser.parse_known_args(argv)
    if args.command != "run":
        if forwarded:
            parser.error(f"unrecognized arguments: {' '.join(forwarded)}")
        if args.command == "skill":
            directory = Path(__file__).resolve().parent / "skills" / "toffee"
            if not (directory / "SKILL.md").is_file():
                parser.error("Toffee skill missing from this installation; reinstall uc-toffee")
            print(directory)
            return 0
        if args.command == "init":
            from .project import init_project

            try:
                project = init_project(args.directory, dut_package=args.dut_package)
            except (OSError, RuntimeError, ValueError) as error:
                init.error(str(error))
            print(f"Project: {project.root}\nDUT package: {project.dut_package}")
            return 0
        from .project import check_project

        result = check_project(args.directory)
        if args.json:
            print(json.dumps({
                "root": str(result.root), "ok": result.ok, "files_checked": result.files_checked,
                "diagnostics": [
                    {"path": item.path.as_posix(), "line": item.line, "code": item.code, "message": item.message}
                    for item in result.diagnostics
                ],
            }, ensure_ascii=False))
        else:
            for item in result.diagnostics:
                print(item)
            print(f"{result.files_checked} Python file(s) checked, {len(result.diagnostics)} problem(s)")
        return 0 if result.ok else 1
    if args.workers < 1:
        parser.error("--workers must be positive")
    if find_spec("pytest") is None or args.workers > 1 and find_spec("xdist") is None:
        parser.error('install the runner dependencies with pip install "uc-toffee[runner]"')
    if any(value.startswith(("-n", "--numprocesses", "--dist", "--tx", "--max-worker-restart"))
           for value in forwarded):
        parser.error("use --workers to select parallelism; the runner owns worker scheduling and restart policy")
    output = (args.output or Path("output") / ("toffee-" +
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8])).resolve()
    if output.exists():
        parser.error(f"output must be a new directory: {output}")
    pytest_arguments = forwarded[1:] if forwarded[:1] == ["--"] else forwarded
    information_mode = _pytest_information_mode(pytest_arguments)
    command = [sys.executable, "-m", "pytest", "-p", "toffee._pytest_plugin"]
    if not information_mode:
        command.append(f"--toffee-output={output}")
        command.append(f"--toffee-expected-workers={args.workers}")
    if args.workers > 1:
        command += ["-p", "xdist", "-n", str(args.workers), "--dist=load",
                    "--max-worker-restart=0"]
    if not information_mode:
        if args.keep_coverage_inputs:
            command.append("--toffee-keep-coverage-inputs")
        if args.export_coverage_json:
            command.append("--toffee-export-coverage-json")
        if args.native_coverage_tool:
            command.append(f"--toffee-native-coverage-tool={args.native_coverage_tool}")
        if args.no_coverview:
            command.append("--toffee-no-coverview")
        if args.coverview_source_root is not None:
            command.extend(["-o", f"toffee_coverview_source_root={args.coverview_source_root.resolve()}"])
    command += pytest_arguments
    env = os.environ.copy()
    # Also support python -m toffee from an uninstalled source checkout.
    source = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (source, env.get("PYTHONPATH"))))
    try:
        return subprocess.call(command, env=env)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
