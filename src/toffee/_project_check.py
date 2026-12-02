"""Static checks for the component layout of an explicitly selected project."""
from __future__ import annotations

import ast
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from importlib.util import resolve_name
import os
from pathlib import Path

from . import Agent, Bundle, Driver, Monitor, Scoreboard, __all__ as _exports
from .project import ProjectCheck, ProjectDiagnostic, _CONFIG, _SOURCE_ROLES, _read_dut_path


_ROLES = {name: name for name in _SOURCE_ROLES} | {"scoreboard": "checker", "ports": "bundle"}
_RUNTIME = {"env", "agent", "driver", "monitor", "checker"}
_TESTS = {"tests"}
_FORBIDDEN = {
    "env": _TESTS,
    "agent": _TESTS,
    "driver": {"env", "agent", "monitor", "checker"} | _TESTS,
    "monitor": {"env", "agent", "driver", "checker"} | _TESTS,
    "checker": {"env", "agent", "driver"} | _TESTS,
    "model": _RUNTIME | _TESTS,
    "bundle": _RUNTIME | _TESTS,
    "transactions": _RUNTIME | _TESTS,
    "coverage": _TESTS,
}
_GENERATED = {"dut", "rtl", "build", "dist", "output", "results"}
_VENDORED = {
    "venv", ".venv", "node_modules", "site-packages", ".tox", ".nox", "__pycache__",
}
_FRAMEWORK_BASES = {
    "agent": Agent, "bundle": Bundle, "driver": Driver, "monitor": Monitor,
    "checker": Scoreboard,
}
_CONTRACTS = {"driver": Driver.__abstractmethods__, "monitor": Monitor.__abstractmethods__}
_NEUTRAL_BASES = {"object", "builtins.object", "abc.ABC", "typing.Generic", "typing.Protocol"}
_Reporter = Callable[[Path, int | None, str, str], None]

_DUT, _PIN, _SIGNAL_TREE = "$dut", "$pin", "$signal_tree"
_DRIVER = "$driver"
_DRIVER_SUBMITS = {"send", "submit"}
_PIN_TYPES = {"xspcomm.XData", "xspcomm.pyxspcomm.XData"}
_TREE_TYPES = {
    f"toffee.{name}" for name in ("Bundle", "PackedView", "SignalArray")
} | {"toffee.data.Bundle", "toffee.data.PackedView", "toffee.arrays.SignalArray"}
_PIN_WRITES = {
    "Set", "SetBits", "SetBytes", "SetVU8", "ImmSet", "WriteDirect", "WriteOnFall", "WriteOnRise",
    "SetWriteMode", "AsImmWrite", "AsRiseWrite", "AsFallWrite",
    "AsVPIWriteForce", "AsVPIWriteNoDelay", "AsVPIWriteRelease",
}
_WRITE_FUNCTIONS = {
    "toffee.signals.write_signal", "toffee.data.drive_data",
    "toffee.drive_ready_valid", "toffee.protocols.drive_ready_valid",
}
_OBSERVATION_KEYWORDS = ("capture", "decoder")


def _framework_types() -> dict[str, str]:
    import toffee

    types = {}
    for name in _exports:
        cls = getattr(toffee, name)
        if isinstance(cls, type):
            for role, base in _FRAMEWORK_BASES.items():
                if base in cls.__mro__:
                    types[f"toffee.{name}"] = role
                    types[f"{cls.__module__}.{cls.__name__}"] = role
    return types


def _role(parts: tuple[str, ...]) -> str | None:
    if not parts:
        return None
    role = _ROLES.get(parts[0])
    if role == "env" and len(parts) > 1:
        # A shared signal accessor or time helper can live under env/ without
        # being the assembly layer. Only assign a role from an explicit slot.
        return _ROLES.get(parts[1])
    return role


def _namespace(scope: Path) -> str:
    # Allow a flat project both on sys.path and as part of a Python package.
    parts = [scope.name if scope.name.isidentifier() else "_toffee_project"]
    for parent in scope.parents:
        if not parent.name.isidentifier() or not (parent / "__init__.py").is_file():
            break
        parts.insert(0, parent.name)
    return ".".join(parts)


@dataclass(frozen=True, eq=False, slots=True)
class _Class:
    name: str
    line: int
    module_role: str | None
    bases: tuple[_Ref, ...]
    methods: frozenset[str]


_Ref = str | _Class | None


@dataclass(slots=True)
class _Module:
    name: str
    role: str | None
    path: Path | None = None
    bindings: dict[str, _Ref] = field(default_factory=dict)
    imports: list[tuple[str, int]] = field(default_factory=list)
    classes: list[_Class] = field(default_factory=list)
    syntax: ast.Module | None = None

    @property
    def package(self) -> str:
        if self.path is not None and self.path.name == "__init__.py":
            return self.name
        return self.name.rpartition(".")[0]


def _imports(node: ast.AST, package: str) -> list[tuple[str, str, str]]:
    """Return (imported object, bound name, bound object) without loading it."""
    if isinstance(node, ast.Import):
        return [(a.name, a.asname or a.name.split(".")[0], a.name if a.asname else a.name.split(".")[0])
                for a in node.names]
    if isinstance(node, ast.ImportFrom):
        name = "." * node.level + (node.module or "")
        try:
            base = resolve_name(name, package)
        except ImportError:
            return []  # Not necessarily contained in the selected project's namespace.
        return [(base, "*", base) if a.name == "*" else
                (f"{base}.{a.name}", a.asname or a.name, f"{base}.{a.name}")
                for a in node.names]
    return []


def _ref(expr: ast.AST | None, names: dict[str, _Ref]) -> _Ref:
    if isinstance(expr, ast.Name):
        return names.get(expr.id, expr.id if expr.id == "object" else None)
    if isinstance(expr, ast.Attribute):
        parent = _ref(expr.value, names)
        return f"{parent}.{expr.attr}" if isinstance(parent, str) else None
    if isinstance(expr, ast.Subscript):
        return _ref(expr.value, names)
    return None


def _read_module(module: _Module, tree: ast.Module) -> None:
    for node in ast.walk(tree):
        module.imports.extend((target, node.lineno) for target, _, _ in _imports(node, module.package))
    for node in tree.body:
        for _, bound, value in _imports(node, module.package):
            if bound != "*":
                module.bindings[bound] = value
        if isinstance(node, ast.ClassDef):
            cls = _Class(
                node.name, node.lineno, module.role,
                tuple(_ref(b, module.bindings) for b in node.bases),
                frozenset(n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))),
            )
            module.bindings[node.name] = cls
            module.classes.append(cls)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            ref = _ref(node.value, module.bindings)
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name):
                    module.bindings[target.id] = ref
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            module.bindings[node.name] = None


class _Index:
    def __init__(self, scope: Path, grouped: bool) -> None:
        self.scope = scope
        self.grouped = grouped
        self.prefix = _namespace(scope)
        self.names: dict[str, _Module] = {}
        self.modules: dict[tuple[str, ...], _Module] = {}
        self.framework = _framework_types()

    def add(self, parts: tuple[str, ...], path: Path | None = None) -> _Module:
        if parts in self.modules:
            entry = self.modules[parts]
            if path is not None:
                entry.path = path
            return entry
        name = ".".join((self.prefix, *parts))
        role = _role(parts[2:] if self.grouped else parts)
        entry = self.modules[parts] = self.names[name] = _Module(name, role, path)
        if parts:
            self.names[".".join(parts)] = entry
            self.names[".".join((self.prefix.split(".")[-1], *parts))] = entry
        return entry

    def lookup(self, ref: str) -> tuple[_Module | None, str]:
        name, _, attribute = ref.rpartition(".")
        if ref in self.names:
            return self.names[ref], ""
        if name in self.names:
            return self.names[name], attribute
        return None, ""

    def resolve(self, ref: _Ref) -> _Ref:
        seen = set()
        while isinstance(ref, str) and ref not in seen and ref not in self.framework:
            seen.add(ref)
            module, attribute = self.lookup(ref)
            if module is None or attribute not in module.bindings:
                break
            target = module.bindings[attribute]
            if target is None:
                break
            ref = target
        return ref

    def _direct_roles(self, ref: str, module: _Module | None) -> set[str]:
        roles = {module.role} if module is not None and module.role else set()
        binding = self.resolve(ref)
        if isinstance(binding, str):
            linked, _ = self.lookup(binding)
            role = self.framework.get(binding) or (linked.role if linked is not None else None)
        elif isinstance(binding, _Class):
            role = binding.module_role
            roles.update(self.ancestry(binding)[0])
        else:
            role = None
        if role is not None:
            roles.add(role)
        return roles

    def imported_roles(self, ref: str) -> dict[str, str]:
        roles: dict[str, str] = {}
        pending = deque([ref])
        seen_refs: set[str] = set()
        seen_helpers: set[str] = set()
        while pending:
            target = pending.popleft()
            if target in seen_refs:
                continue
            seen_refs.add(target)
            module, _ = self.lookup(target)
            for role in self._direct_roles(target, module):
                roles.setdefault(role, target)
            # A non-role helper doesn't break the dependency chain. Stop at
            # recognized roles; their own code is checked against its rules.
            if module is not None and module.role is None and module.name not in seen_helpers:
                seen_helpers.add(module.name)
                pending.extend(name for name, _ in module.imports)
        return roles

    def ancestry(self, cls: _Class, seen: frozenset[_Class] = frozenset()) -> tuple[set[str], set[str], bool]:
        roles: set[str] = set()
        methods = set(cls.methods)
        known = cls not in seen
        if known:
            for parent in cls.bases:
                base = self.resolve(parent)
                if isinstance(base, _Class):
                    inherited, declared, resolved = self.ancestry(base, seen | {cls})
                    roles.update(inherited)
                    methods.update(declared)
                    known &= resolved
                elif isinstance(base, str) and base in self.framework:
                    roles.add(self.framework[base])
                elif base not in _NEUTRAL_BASES:
                    known = False
        return roles, methods, known


class _MonitorWrites(ast.NodeVisitor):
    """Recognize known Toffee writers and statically identified signal receivers."""

    def __init__(self, module: _Module, index: _Index, path: Path, report: _Reporter) -> None:
        self.names = module.bindings.copy()
        self.package = module.package
        self.index = index
        self.path = path
        self.report = report
        self.fields: dict[str, str | None] = {}

    def _symbol(self, expr: ast.AST | None) -> str | None:
        ref = self.index.resolve(_ref(expr, self.names))
        return ref if isinstance(ref, str) else None

    def _declared(self, annotation: ast.expr | None) -> str | None:
        if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
            try:
                annotation = ast.parse(annotation.value, mode="eval").body
            except SyntaxError:
                return None
        ref = self.index.resolve(_ref(annotation, self.names))
        if isinstance(ref, _Class):
            families = self.index.ancestry(ref)[0]
            if "driver" in families:
                return _DRIVER
            if "bundle" in families:
                return _SIGNAL_TREE
            return None
        if ref in _PIN_TYPES:
            return _PIN
        if ref in _TREE_TYPES:
            return _SIGNAL_TREE
        return None

    def _origin(self, expr: ast.AST | None) -> str | None:
        if isinstance(expr, ast.Attribute):
            if isinstance(expr.value, ast.Name) and expr.value.id == "self":
                if expr.attr == "dut":
                    return _DUT
                return self.fields.get(expr.attr)
            if self._origin(expr.value) in {_DUT, _PIN, _SIGNAL_TREE}:
                return _PIN
        if isinstance(expr, ast.Subscript) and self._origin(expr.value) in {_DUT, _PIN, _SIGNAL_TREE}:
            return _PIN
        if isinstance(expr, ast.Call):
            return self._declared(expr.func) or (
                _PIN if self._symbol(expr.func) in {"toffee.as_xdata", "toffee.signals.as_xdata"} else None
            )
        if isinstance(expr, ast.Name):
            symbol = self._symbol(expr)
            return symbol if symbol in {_DUT, _PIN, _SIGNAL_TREE, _DRIVER} else None
        return None

    def _error(self, node: ast.AST, operation: str) -> None:
        self.report(self.path, node.lineno, "monitor-write", f"Monitor must not write DUT signals: {operation}")

    def visit_Call(self, node: ast.Call) -> None:
        ref = self._symbol(node.func)
        if ref in _WRITE_FUNCTIONS:
            self._error(node, ref)
        elif isinstance(node.func, ast.Attribute):
            origin = self._origin(node.func.value)
            method = node.func.attr
            if origin == _DRIVER and method in _DRIVER_SUBMITS:
                self._error(node, method)
            elif (origin == _PIN and method in _PIN_WRITES) or (origin == _SIGNAL_TREE and method == "drive"):
                self._error(node, method)
        self._visit_children(node)

    def _visit_children(self, node: ast.Call) -> None:
        self.visit(node.func)
        for argument in node.args:
            self.visit(argument)
        for keyword in node.keywords:
            self.visit(keyword.value)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.ctx, ast.Store) and node.attr == "value" and self._origin(node.value) == _PIN:
            self._error(node, "assignment to signal.value")
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import | ast.ImportFrom) -> None:
        for _, name, value in _imports(node, self.package):
            if name != "*":
                self.names[name] = value

    visit_ImportFrom = visit_Import

    def visit_Assign(self, node: ast.Assign) -> None:
        self.generic_visit(node)
        ref = self._origin(node.value) or self._symbol(node.value)
        for target in node.targets:
            if isinstance(target, ast.Name):
                self.names[target.id] = ref

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self.generic_visit(node)
        if isinstance(node.target, ast.Name):
            self.names[node.target.id] = self._origin(node.value) or self._declared(node.annotation)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        outer = self.names
        self.names = outer.copy()
        args = node.args
        for argument in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg):
            if argument is not None:
                kind = self._declared(argument.annotation)
                self.names[argument.arg] = kind or (_DUT if argument.arg == "dut" else None)
        for decorator in node.decorator_list:
            self.visit(decorator)
        for statement in node.body:
            self.visit(statement)
        self.names = outer

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        outer, fields = self.names, self.fields
        self.names = outer.copy()
        self.fields = {
            stmt.target.id: self._declared(stmt.annotation)
            for stmt in node.body
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
        }
        for statement in node.body:
            self.visit(statement)
        self.names, self.fields = outer, fields

    def visit_If(self, node: ast.If) -> None:
        # Keep only aliases proved on both paths for subsequent statements.
        self.visit(node.test)
        before = self.names
        branches = []
        for statements in (node.body, node.orelse):
            self.names = before.copy()
            for statement in statements:
                self.visit(statement)
            branches.append(self.names)
        left, right = branches
        self.names = {name: ref for name, ref in left.items() if ref == right.get(name)}


class _ObservationWrites(_MonitorWrites):
    """Report writes inside ``capture=`` callbacks and ``decoder=`` callables.

    Observation callbacks must be pure: a write there perturbs the value the
    next consumer samples. The runtime cannot enforce that without wrapping
    signal handles, so the guarantee lives here as a best-effort static lint.
    Lambdas, same-module functions and functions imported from another module
    of the project are resolved; dynamic dispatch (``getattr``, factories) is
    not, and is documented as out of scope.
    """

    def __init__(self, module: _Module, index: _Index, path: Path, report: _Reporter) -> None:
        super().__init__(module, index, path, report)
        self.module = module
        self.active = False
        self.kind = "capture"
        self._visiting: set[object] = set()

    def _error(self, node: ast.AST, operation: str) -> None:
        if not self.active:
            return
        self.report(self.path, node.lineno, "observation-write",
                    f"{self.kind}= must not write DUT signals: {operation}")

    def _visit_children(self, node: ast.Call) -> None:
        self.visit(node.func)
        for argument in node.args:
            self.visit(argument)
        for keyword in node.keywords:
            if keyword.arg in _OBSERVATION_KEYWORDS:
                self._observe(keyword.arg, keyword.value)
            else:
                self.visit(keyword.value)

    def _observe(self, kind: str, value: ast.AST) -> None:
        node, module = self._resolve_function(value)
        if node is None:
            return
        key = (module.name if module is not None else self.module.name,
               getattr(node, "name", None) or id(node))
        if key in self._visiting or len(self._visiting) >= 8:
            return
        if module is not None and module.path is None:
            return
        outer = (self.names, self.package, self.path, self.kind, self.active)
        self._visiting.add(key)
        if module is not None:
            self.names, self.package, self.path = (
                module.bindings.copy(), module.package, module.path)
        self.kind, self.active = kind, True
        try:
            self.visit(node)
        finally:
            self.names, self.package, self.path, self.kind, self.active = outer
            self._visiting.discard(key)

    def _resolve_function(self, value: ast.AST) -> tuple[ast.AST | None, _Module | None]:
        if isinstance(value, (ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef)):
            return value, None
        if isinstance(value, ast.Name):
            bound = self.names.get(value.id)
            if isinstance(bound, (ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef)):
                return bound, None
        ref = self._symbol(value)
        if not isinstance(ref, str):
            return None, None
        module, attribute = self.index.lookup(ref)
        if module is None or not attribute or module.syntax is None or module.path is None:
            return None, None
        for node in module.syntax.body:
            if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == attribute):
                return node, module
        return None, None

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        # Record the def before visiting it so a later statement can pass it to
        # capture=/decoder= by name, including a def nested in a test function.
        self.names[node.name] = node
        super().visit_FunctionDef(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Assign(self, node: ast.Assign) -> None:
        super().visit_Assign(node)
        if isinstance(node.value, ast.Lambda):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.names[target.id] = node.value

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        super().visit_AnnAssign(node)
        if isinstance(node.value, ast.Lambda) and isinstance(node.target, ast.Name):
            self.names[node.target.id] = node.value


def _read_layout(root: Path, report: _Reporter) -> Path | None:
    try:
        package = _read_dut_path(root)
    except (OSError, RuntimeError, ValueError) as error:
        report(root / _CONFIG, None, "layout", str(error))
        return None
    if package is not None:
        if not ((root / "env").is_dir() or (root / "env.py").is_file()):
            report(root / "env", None, "layout", "expected env/ or env.py")
        if not (root / "tests").is_dir():
            report(root / "tests", None, "layout", "expected a tests/ directory")
        if not package.is_dir():
            report(root / _CONFIG, None, "layout", f"DUT package directory not found: {package}")
    return package


def _source_paths(
    start: Path, index: _Index, skip: Path | None, report: _Reporter,
) -> Iterator[tuple[Path, tuple[str, ...]]]:
    def unreadable(error: OSError) -> None:
        report(Path(error.filename or start), None, "read", str(error))

    for directory, children, files in os.walk(start, onerror=unreadable):
        parent = Path(directory)
        parts = parent.relative_to(index.scope).parts
        # At a project or testbench root, do not inspect generated DUT/RTL and results.
        at_bench = len(parts) == (2 if index.grouped else 0)
        at_env = parts[2 if index.grouped else 0:] == ("env",)
        children[:] = sorted(k for k in children
                             if not k.startswith(".") and k not in _VENDORED
                             and not k.endswith(".egg-info")
                             and not (at_bench and k in _GENERATED) and parent / k != skip)
        if at_bench or at_env:
            for name in _ROLES:
                if name in files:
                    report(parent / name, None, "layout", f"expected a directory named {name}")
                if name in children and f"{name}.py" in files:
                    report(parent / f"{name}.py", None, "layout", f"use either {name}.py or {name}/, not both")
        for name in children[:]:
            child = parent / name
            if child.is_symlink():
                report(child, None, "layout", "source directory must not be a symbolic link")
                children.remove(name)
            else:
                index.add((*parts, name))
        for name in sorted(files):
            if not name.endswith(".py") or name.startswith("."):
                continue
            path = parent / name
            if path.is_symlink() or not path.is_file():
                report(path, None, "layout", "Python source must be a regular file, not a symbolic link")
            else:
                yield path, parts if name == "__init__.py" else (*parts, path.stem)


def _check_classes(module: _Module, path: Path, index: _Index, report: _Reporter) -> None:
    role = module.role
    if role not in _TESTS:
        monitors = set()
        for cls in module.classes:
            families, methods, known = index.ancestry(cls)
            if "monitor" in families:
                monitors.add(cls.line)
            if role is None:
                continue
            if len(families) > 1:
                roles = ", ".join(sorted(families))
                report(path, cls.line, "inheritance", f"{cls.name} combines unrelated Toffee roles: {roles}")
            elif families and role != "env" and role not in families:
                family = next(iter(families))
                report(path, cls.line, "inheritance", f"{cls.name} inherits a Toffee {family} but is defined in {role}")
            elif role in _CONTRACTS and not families and known and _CONTRACTS[role] <= methods:
                base = _FRAMEWORK_BASES[role].__name__
                report(path, cls.line, "inheritance", f"{cls.name} implements the Toffee {base} interface but does not inherit toffee.{base}")
        if module.syntax is not None and (role == "monitor" or monitors):
            writes = _MonitorWrites(module, index, path, report)
            if role == "monitor":
                writes.visit(module.syntax)
            else:
                for node in module.syntax.body:
                    if isinstance(node, ast.ClassDef) and node.lineno in monitors:
                        writes.visit(node)
            return
    if module.syntax is not None:
        _ObservationWrites(module, index, path, report).visit(module.syntax)


def check(root: Path) -> ProjectCheck:
    diagnostics: set[ProjectDiagnostic] = set()

    def report(path: Path, line: int | None, code: str, message: str) -> None:
        if path.is_relative_to(root):
            diagnostics.add(ProjectDiagnostic(path.relative_to(root), line, code, message))

    if not root.is_dir():
        report(root, None, "layout", f"project directory not found: {root}")
        return ProjectCheck(root, 0, tuple(diagnostics))

    # Checking an individual testbench still resolves inherited components in
    # sibling testbenches, but only reports problems under the requested root.
    if root.parent.name == "testbenches":
        scope = root.parent.parent
    elif root.name == "testbenches":
        scope = root.parent
    else:
        scope = root
    bench = scope / "testbenches"
    if bench.is_symlink() or (bench.exists() and not bench.is_dir()):
        report(bench, None, "layout", "testbenches must be a local directory")
        return ProjectCheck(root, 0, tuple(diagnostics))
    grouped = bench.is_dir()
    if not grouped and not any((root / name).exists() or (root / name).is_symlink()
                               for name in (_CONFIG, *_ROLES, *(f"{k}.py" for k in _ROLES))):
        report(root, None, "layout", "no Toffee project layout found; select an env/ project or a testbenches/ suite")
        return ProjectCheck(root, 0, tuple(diagnostics))

    skip = None if grouped else _read_layout(root, report)
    index = _Index(scope, grouped)
    if grouped:
        index.add(("testbenches",))
    else:
        index.add(())
    files_checked = 0
    for path, parts in _source_paths(bench if grouped else scope, index, skip, report):
        entry = index.add(parts, path)
        if path.is_relative_to(root):
            files_checked += 1
        try:
            syntax = ast.parse(path.read_bytes(), filename=str(path))
            _read_module(entry, syntax)
            # The writer checks need bodies for any module that defines a
            # callback passed to capture=/decoder= or to a monitor class, and
            # those modules are not identifiable from the layout alone.
            if path.is_relative_to(root):
                entry.syntax = syntax
        except (SyntaxError, UnicodeError, ValueError, OSError) as error:
            report(path, getattr(error, "lineno", None), "parse", getattr(error, "msg", str(error)))

    for module in index.modules.values():
        if module.path is None or not module.path.is_relative_to(root):
            continue
        forbidden = _FORBIDDEN.get(module.role, set())
        if forbidden:
            for target, line in module.imports:
                for role, reached in index.imported_roles(target).items():
                    if role not in forbidden:
                        continue
                    if reached == target:
                        message = f"{module.role} must not import {role}: {target}"
                    else:
                        message = f"{module.role} must not depend on {role}: {target} reaches {reached}"
                    report(module.path, line, "dependency", message)
        _check_classes(module, module.path, index, report)

    return ProjectCheck(root, files_checked, tuple(sorted(
        diagnostics, key=lambda row: (row.path.as_posix(), row.line or 0, row.code, row.message),
    )))
