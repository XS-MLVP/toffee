"""Initialize and statically check a Toffee verification project."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import tomllib


_CONFIG = "toffee.toml"
_SOURCE_ROLES = (
    "env", "agent", "driver", "monitor", "checker", "scoreboard", "model",
    "bundle", "ports", "transactions", "coverage", "tests",
)


@dataclass(frozen=True, slots=True)
class ProjectLayout:
    root: Path
    dut_package: Path


@dataclass(frozen=True, slots=True)
class ProjectDiagnostic:
    path: Path
    line: int | None
    code: str
    message: str

    def __str__(self) -> str:
        where = f"{self.path}:{self.line}" if self.line is not None else str(self.path)
        return f"{where}: [{self.code}] {self.message}"


@dataclass(frozen=True, slots=True)
class ProjectCheck:
    root: Path
    files_checked: int
    diagnostics: tuple[ProjectDiagnostic, ...]

    @property
    def ok(self) -> bool:
        return not self.diagnostics


def _dut_path(root: Path, value: str | Path) -> Path:
    path = Path(os.path.abspath(root / value))
    for location in (path, path.resolve()):
        if root.is_relative_to(location):
            raise ValueError("the DUT package may not contain the project directory")
        if location.is_relative_to(root):
            parts = location.relative_to(root).parts
            if parts[0] in (*_SOURCE_ROLES, "testbenches"):
                raise ValueError("the DUT package may not replace verification sources")
    return path


def _read_dut_path(root: Path) -> Path | None:
    config = root / _CONFIG
    if config.is_symlink():
        raise ValueError(f"{_CONFIG} must not be a symbolic link")
    if not config.exists():
        return None
    if not config.is_file():
        raise ValueError(f"{_CONFIG} must be a file")
    with config.open("rb") as stream:
        data = tomllib.load(stream)
    value = data.get("dut_package")
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"{_CONFIG} requires a nonempty dut_package path")
    return _dut_path(root, value)


def _directory_slot(path: Path) -> None:
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise ValueError(f"expected a directory, not a symlink or file: {path}")


def init_project(
    directory: str | Path = ".", *, dut_package: str | Path | None = None,
) -> ProjectLayout:
    """Create the minimal single-DUT layout without overwriting existing files.

    ``dut_package`` points at an existing package directory, relative to the
    project if not absolute. Omitting it reserves ``dut/`` for a later build.
    This command never builds, copies, or imports a DUT.
    """
    root = Path(directory).resolve()
    _directory_slot(root)
    grouped = root / "testbenches"
    if grouped.exists() or grouped.is_symlink():
        raise ValueError("this project already uses testbenches/; use 'toffee check' without reinitializing it")
    recorded = _read_dut_path(root)
    requested = _dut_path(root, dut_package) if dut_package is not None else None
    if recorded is not None and requested is not None and recorded.resolve() != requested.resolve():
        raise ValueError(f"{_CONFIG} already records a different DUT package; it was not changed")
    default = root / "dut"
    package = recorded or requested or _dut_path(root, default)
    directories = [root / "tests"]
    env_file = root / "env.py"
    env_dir = root / "env"
    if env_file.exists() or env_file.is_symlink():
        if env_file.is_symlink() or not env_file.is_file() or env_dir.exists() or env_dir.is_symlink():
            raise ValueError("use either env.py or env/ for the environment, not both or a symbolic link")
    else:
        directories.append(env_dir)
    if package == default:
        directories.append(default)
    elif not package.is_dir():
        raise ValueError(f"existing DUT package directory not found: {package}")
    for path in directories:
        _directory_slot(path)

    root.mkdir(parents=True, exist_ok=True)
    for path in directories:
        path.mkdir(exist_ok=True)
    if recorded is None:
        try:
            entry = Path(os.path.relpath(package, root)).as_posix()
        except ValueError:  # Different drives on Windows.
            entry = package.as_posix()
        quoted = json.dumps(entry, ensure_ascii=False).replace("\x7f", r"\u007f")
        with (root / _CONFIG).open("x", encoding="utf-8") as stream:
            stream.write(f"dut_package = {quoted}\n")
    return ProjectLayout(root, package)


def check_project(directory: str | Path = ".") -> ProjectCheck:
    """Check directory and component boundaries without importing project code."""
    from ._project_check import check

    path = Path(directory)
    try:
        root = path.resolve()
    except (OSError, RuntimeError, ValueError) as error:
        return ProjectCheck(path, 0, (ProjectDiagnostic(Path("."), None, "layout", str(error)),))
    return check(root)
