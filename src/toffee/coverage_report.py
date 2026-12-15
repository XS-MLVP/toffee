"""Render Toffee functional coverage, RTL summaries, and Coverview source views."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import quote

from .coverage import CoverageDatabase
from .coverage import rtl as rtl_data
from .coverage import _report_navigation as navigation
from .coverage._report_cases import Trace, cases_from_metadata
from .coverage._report_navigation import slug as _site_slug
from .coverage._verification import read_plan
from .coverage.rtl import _coverview


REPORT_SCHEMA_VERSION = 1

_SITE_MARKER = ".xreactor-coverage-site"
_SITE_MARKER_TEXT = "toffee unified coverage site v1\n"
_TEMPLATE_DIR = Path(__file__).with_name("templates")
_COVERVIEW_VENDOR = _coverview._VENDOR


def _same_file(left: Path, right: Path) -> bool:
    """Return True when both paths refer to one file, including hard and symbolic links."""
    try:
        if os.path.samefile(left, right):
            return True
    except OSError:
        pass
    else:
        return False
    return left.resolve() == right.resolve()


def _template_files(template: str | Path | None = None) -> list[Path]:
    files = [path for path in _TEMPLATE_DIR.iterdir() if path.is_file()]
    if template is not None:
        candidate = Path(template)
        if not any(_same_file(candidate, path) for path in files):
            files.append(candidate)
    return files


def _vendor_files() -> list[Path]:
    return [path for path in _COVERVIEW_VENDOR.rglob("*") if path.is_file()]


def _protected_report_files(template: str | Path | None = None) -> list[Path]:
    return [*_template_files(template), *_vendor_files()]


def _coverview_source_files(
    coverview_inputs: Sequence[tuple[str, str | Path]],
    line_coverage: Sequence[tuple[str, str | Path]],
    root: Path | None,
    maps: Sequence[tuple[Any, Path]],
) -> list[Path]:
    """Resolve the sources a Coverview bundle would read, without writing anything."""
    names: list[str] = []
    for _, path in coverview_inputs:
        for key in _coverview.point_counts(Path(path)):
            filename = _coverview.point_fields(key).get(b"f", b"").decode("utf-8", errors="replace")
            if filename:
                names.append(filename)
    for _, path in line_coverage:
        names.extend(_read_lcov(Path(path)))
    files: list[Path] = []
    for name in names:
        _, source = _coverview._resolve_source(name, root, maps)
        if source is None:
            candidate = Path(name)
            if candidate.is_absolute() and candidate.is_file():
                source = candidate
        if source is not None:
            files.append(source)
    return list(dict.fromkeys(files))


def _validate_file_output(
    destination: str | Path,
    *,
    inputs: Sequence[str | Path],
    template: str | Path | None = None,
    source_files: Sequence[Path] = (),
) -> Path:
    """Reject a report file that would replace an input or a rendered resource."""
    output = Path(destination)
    for protected in (*inputs, *_protected_report_files(template), *source_files):
        if _same_file(output, Path(protected)):
            raise ValueError("a report output cannot replace an input file")
    resolved = output.resolve()
    for directory in (_TEMPLATE_DIR, _COVERVIEW_VENDOR):
        if resolved.is_relative_to(directory.resolve()):
            raise ValueError("a report output cannot be written inside report templates or vendored resources")
    return output


def _validate_site_output(
    directory: str | Path,
    *,
    inputs: Sequence[str | Path],
    source_directories: Sequence[Path | None] = (),
) -> Path:
    """Reject a site destination that would replace or contain protected files."""
    site = Path(directory)
    if site.is_symlink():
        raise ValueError("the generated site directory must not be a symbolic link")
    if site.exists() and not site.is_dir():
        raise ValueError("the generated site directory must be a directory")
    resolved = site.resolve()
    for path in inputs:
        if Path(path).resolve().is_relative_to(resolved):
            raise ValueError("report inputs must be outside the generated site directory")
    for source in source_directories:
        if source is not None and source.resolve().is_relative_to(resolved):
            raise ValueError("Coverview source directories must be outside the generated site directory")
    for protected in (_TEMPLATE_DIR, _COVERVIEW_VENDOR):
        protected_root = protected.resolve()
        if (resolved == protected_root or resolved.is_relative_to(protected_root)
                or protected_root.is_relative_to(resolved)):
            raise ValueError("the generated site directory must not overlap report templates or vendored resources")
    return site


def _percentage(hit: int, found: int) -> float:
    return hit * 100.0 / found if found else 0.0


def _line_ranges(lines: Iterable[int]) -> list[str]:
    ordered = sorted(set(lines))
    if not ordered:
        return []
    ranges: list[str] = []
    start = previous = ordered[0]
    for line in ordered[1:]:
        if line == previous + 1:
            previous = line
            continue
        ranges.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = line
    ranges.append(str(start) if start == previous else f"{start}-{previous}")
    return ranges


def parse_lcov(path: str | Path, *, name: str | None = None) -> dict[str, Any]:
    """Parse an LCOV tracefile into the report's simulator-neutral model."""

    source = Path(path)
    return _summarize_lcov(source, _read_lcov(source), name=name)


def _read_lcov(source: Path) -> dict[str, dict[str, Any]]:
    files: dict[str, dict[str, Any]] = {}
    current: dict[str, Any] | None = None
    for raw in source.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("SF:"):
            filename = line[3:]
            current = files.setdefault(
                filename,
                {"lines": {}, "reported_found": 0, "reported_hit": 0},
            )
        elif current is not None and line.startswith("DA:"):
            fields = line[3:].split(",")
            if len(fields) < 2:
                raise ValueError(f"malformed LCOV DA record in {source}: {raw!r}")
            try:
                line_number, count = int(fields[0]), int(fields[1])
                if line_number <= 0 or count < 0:
                    raise ValueError
            except ValueError:
                raise ValueError(f"malformed LCOV DA record in {source}: {raw!r}") from None
            current["lines"][line_number] = current["lines"].get(line_number, 0) + count
        elif current is not None and line.startswith("LF:"):
            current["reported_found"] += int(line[3:])
        elif current is not None and line.startswith("LH:"):
            current["reported_hit"] += int(line[3:])
        elif line == "end_of_record":
            current = None

    if not files:
        raise ValueError(f"LCOV tracefile contains no source records: {source}")
    return files


def _summarize_lcov(source: Path, files: Mapping[str, Mapping[str, Any]], *, name: str | None) -> dict[str, Any]:
    normalized: list[dict[str, Any]] = []
    total_found = total_hit = 0
    for filename, record in sorted(files.items()):
        line_counts: dict[int, int] = record["lines"]
        if line_counts:
            found = len(line_counts)
            hit = sum(count > 0 for count in line_counts.values())
            uncovered = _line_ranges(
                line_number
                for line_number, count in line_counts.items()
                if count == 0
            )
        else:
            found = record["reported_found"]
            hit = record["reported_hit"]
            uncovered = []
        total_found += found
        total_hit += hit
        normalized.append({
            "path": filename,
            "lines_found": found,
            "lines_hit": hit,
            "line_coverage": _percentage(hit, found),
            "uncovered_lines": uncovered,
        })

    return {
        "name": source.stem if name is None else name,
        "format": "lcov",
        "source": str(source.resolve()),
        "lines_found": total_found,
        "lines_hit": total_hit,
        "line_coverage": _percentage(total_hit, total_found),
        "files": normalized,
    }


def load_functional_coverage(paths: Sequence[str | Path]) -> dict[str, Any] | None:
    """Load one runner export or merge raw coverage shards from one execution."""

    if not paths:
        return None
    database = None
    cases = []
    for path in paths:
        source = json.loads(Path(path).read_text(encoding='utf-8'))
        loaded = CoverageDatabase.from_dict(source)
        # The runner exports final verdicts after combining all of its workers.
        # Per-group run IDs identify sampling origins, not pytest executions.
        if 'test_cases' in source and len(paths) > 1:
            raise ValueError('a runner export represents one execution; use it as the only --functional input')
        if database is None:
            database = loaded
        else:
            database.merge(loaded)
        cases.extend(source['test_cases'] if 'test_cases' in source else cases_from_metadata(source))
    result = database.report()
    if cases:
        result['test_cases'] = cases
    return result


def build_unified_coverage_model(
    *,
    functional: Mapping[str, Any] | None,
    line_coverage: Sequence[Mapping[str, Any]],
    rtl_coverage: Sequence[Mapping[str, Any]] = (),
    test_cases: Sequence[Mapping[str, Any]] | None = None,
    native_reports: Mapping[str, str] | None = None,
    native_viewers: Mapping[str, str] | None = None,
    title: str = "Toffee Verification Report",
    verification_plan: Mapping[str, Any] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Build the stable, renderer-independent unified report model."""

    links = navigation.native_links(native_reports, native_viewers)
    data = dict(functional) if functional is not None else None
    if data:
        embedded = data.pop('test_cases', None)
        if test_cases is None:
            test_cases = embedded if embedded is not None else cases_from_metadata(data)
    return {
        "format": "xreactor-unified-coverage",
        "version": REPORT_SCHEMA_VERSION,
        "title": title,
        "generated_at": generated_at or datetime.now(timezone.utc).isoformat(),
        # These metrics deliberately remain independent; averaging them hides
        # holes and has no verification-methodology meaning.
        "functional": data,
        **({'test_cases': list(test_cases)} if test_cases else {}),
        **({'verification_plan': verification_plan} if verification_plan else {}),
        "line_coverage": [dict(item) for item in line_coverage],
        **({"rtl_coverage": [dict(item) for item in rtl_coverage]} if rtl_coverage else {}),
        **({"native_links": links} if links else {}),
    }


def render_unified_coverage_html(
    model: Mapping[str, Any],
    output: str | Path,
    *,
    template: str | Path | None = None,
) -> Path:
    """Render a self-contained HTML file with no runtime dependencies."""
    return _render_unified_coverage_html(model, Path(output), template=template)


def _render_unified_coverage_html(
    model: Mapping[str, Any],
    destination: Path,
    *,
    template: str | Path | None = None,
    coverview_section: str = "",
    has_coverview: bool = False,
    trace: Trace | None = None,
) -> Path:
    template_path = (
        Path(__file__).with_name("templates") / "unified_coverage.html"
        if template is None
        else Path(template)
    )
    if destination.resolve() == template_path.resolve() or (
        destination.exists() and template_path.exists() and destination.samefile(template_path)
    ):
        raise ValueError("report output cannot replace the HTML template")
    for protected in _protected_report_files(template_path):
        if _same_file(destination, protected):
            raise ValueError("report output cannot replace a report template or vendored resource")
    document = template_path.read_text(encoding="utf-8")
    title = str(model.get("title", "Toffee Verification Report"))
    templates = Path(__file__).with_name("templates")
    functional = model.get("functional")
    trace = trace or Trace(functional, model.get('test_cases', ()))
    queue, gaps = trace.issues(False)
    payload = navigation.script_json(dict(model, verification=trace.snapshot, evidence=trace.detail_evidence()))
    rtl = model.get("rtl_coverage", ())
    line = model.get("line_coverage", ())
    links = model.get("native_links", {})
    links = navigation.native_links(*({sim: row[kind] for sim, row in links.items() if kind in row}
                                      for kind in ("report", "viewer")))
    group_ids = {row["instance"]: f"#group-{index}" for index, row in enumerate(
        functional["groups"] if functional else ())}
    replacements = {"TITLE": _escape_html(title), "REPORT_JSON": payload,
                    "PAGE_SIZE": str(navigation.PAGE_SIZE),
                    "GENERATED": _escape_html(str(model.get("generated_at", ""))),
                    "RTL_SUMMARY": (navigation.native_section(rtl, links, prefix="")
                                    + coverview_section + _rtl_summary(rtl)),
                    "LCOV_SUMMARY": _single_lcov(line),
                    "OVERVIEW": navigation.overview(functional, line, rtl, links, site=False,
                                                    results=trace.results(False), point_summary=trace.point_summary(False),
                                                    has_coverview=has_coverview) + queue + trace.points(False, preview=True),
                    'HEADER': navigation.header(), 'GAPS': gaps, 'MATRIX': trace.matrix(False),
                    'PLAN': trace.plan(model.get('verification_plan'), False),
                    "CASES": trace.directory(False), "POINTS": trace.points(False),
                    "FUNCTIONAL_INDEX": navigation.group_directory(functional, group_ids.__getitem__),
                    "SITE_CSS": (templates / "coverage_site.css").read_text(encoding="utf-8"),
                    "NAV_CSS": (templates / "coverage_navigation.css").read_text(encoding="utf-8"),
                    "INTERACTION": _interaction_script(),
                    "SINGLE_SCRIPT": (templates / "coverage_single.js").read_text(encoding="utf-8")}
    document = re.sub(r"@@(" + "|".join(replacements) + r")@@",
                      lambda match: replacements[match[1]], document)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(document, encoding="utf-8")
    return destination


def generate_unified_coverage_report(
    *,
    functional_paths: Sequence[str | Path] = (),
    line_coverage: Sequence[tuple[str, str | Path]] = (),
    rtl_coverage: Sequence[Mapping[str, Any]] = (),
    native_reports: Mapping[str, str] | None = None,
    native_viewers: Mapping[str, str] | None = None,
    output: str | Path,
    title: str = "Toffee Verification Report",
    verification_plan: str | Path | None = None,
    template: str | Path | None = None,
) -> Path:
    """Load coverage artifacts and generate one self-contained HTML report."""

    _validate_file_output(
        output,
        inputs=(*functional_paths, *(path for _, path in line_coverage),
                *((verification_plan,) if verification_plan else ())),
        template=template,
    )
    functional = load_functional_coverage(functional_paths)
    line_reports = [parse_lcov(path, name=name) for name, path in line_coverage]
    if functional is None and not line_reports and not rtl_coverage and not (native_reports or native_viewers):
        raise ValueError("at least one functional or line-coverage input, or an RTL summary, is required")
    model = build_unified_coverage_model(
        functional=functional,
        line_coverage=line_reports,
        rtl_coverage=rtl_coverage,
        native_reports=native_reports,
        native_viewers=native_viewers,
        verification_plan=read_plan(verification_plan),
        title=title,
    )
    return render_unified_coverage_html(model, output, template=template)


def _interaction_script():
    return '\n'.join((_TEMPLATE_DIR / name).read_text(encoding='utf-8')
                     for name in ('coverage_interaction.js', 'coverage_matrix.js'))


def _valid_site_marker(directory: Path) -> bool:
    marker = directory / _SITE_MARKER
    if marker.is_symlink() or not marker.is_file():
        return False
    try:
        return marker.read_text(encoding="utf-8") == _SITE_MARKER_TEXT
    except (OSError, UnicodeError):
        return False


def _prepare_site(directory: Path) -> Path:
    """Create a staging directory that replaces a verified Toffee site on commit."""
    directory = Path(directory)
    if directory.is_symlink():
        raise FileExistsError(
            f"refusing to replace symbolic-link directory {directory}; "
            "choose an empty output directory"
        )
    if directory.exists() and not directory.is_dir():
        raise FileExistsError(
            f"refusing to replace non-directory {directory}; choose an empty output directory"
        )
    if directory.exists() and any(directory.iterdir()) and not _valid_site_marker(directory):
        raise FileExistsError(
            f"refusing to replace non-Toffee directory {directory}; "
            "choose an empty output directory"
        )
    directory.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{directory.name}.staging-", dir=directory.parent))
    (staging / _SITE_MARKER).write_text(_SITE_MARKER_TEXT, encoding="utf-8")
    return staging


def _commit_site(staging: Path, directory: Path) -> None:
    """Swap a fully rendered staging directory into place without deleting it first."""
    backup = staging.parent / f"{staging.name}.old"
    try:
        if directory.exists() or directory.is_symlink():
            os.replace(directory, backup)
        os.replace(staging, directory)
    except BaseException:
        if (backup.exists() or backup.is_symlink()) and not directory.exists():
            os.replace(backup, directory)
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if backup.exists() or backup.is_symlink():
        shutil.rmtree(backup, ignore_errors=True)


def _site_page(title: str, body: str, *, root_prefix: str, section: str) -> str:
    escaped = _escape_html(title)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escaped}</title><link rel="stylesheet" href="{root_prefix}assets/site.css">
<script defer src="{root_prefix}assets/interaction.js"></script>
</head><body data-coverage-page-size="{navigation.PAGE_SIZE}">{navigation.header(section, root_prefix)}
<main><h1>{escaped}</h1>{body}</main></body></html>\n"""


def _write_site_page(path: Path, title: str, body: str, *, root_prefix: str, section: str = "functional") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_site_page(title, body, root_prefix=root_prefix, section=section), encoding="utf-8")


def _bar(value: float) -> str:
    level = "bad" if value < 70 else "warn" if value < 90 else "good"
    width = max(0.0, min(100.0, value))
    return (
        f'<div class="bar"><i class="{level}" style="width:{width:.3f}%"></i></div>'
    )


def _metric(label: str, value: str, detail: str, coverage: float | None = None) -> str:
    progress = "" if coverage is None else _bar(coverage)
    return (
        '<section class="card"><div class="muted">'
        f"{_escape_html(label)}</div><div class=\"metric\">{_escape_html(value)}</div>"
        f'<div class="muted">{_escape_html(detail)}</div>{progress}</section>'
    )


def _functional_group_page(group: Mapping[str, Any]) -> str:
    schema = group["schema"]
    description = schema.get("description", "")
    parts = [
        '<p><a href="../../index.html">← All covergroups</a></p>',
        (
            f'<p class="description">{_escape_html(description)}</p>'
            if description
            else '<p class="muted">No covergroup description provided.</p>'
        ),
        '<div class="grid">',
        _metric("Coverage", f"{group['coverage']:.2f}%", f"goal {group['goal']:.2f}%", group["coverage"]),
        _metric("Samples", str(group["samples"]), f"gated {group['gated']}"),
        _metric("Bins below threshold", str(navigation.group_gaps(group)), "Normal bins only"),
        "</div>",
        '<details><summary>Collection details</summary>'
        f'<p>Sampling: {_escape_html(group.get("sampling_backend", "manual"))}</p>'
        f'<p>{_escape_html(group.get("sampling_fallback") or "")}</p>'
        f'<p>Schema digest: <code>{_escape_html(group["schema_digest"])}</code></p></details>',
        '<p class="muted">Select a point or cross to inspect bins, matchers, thresholds and diagnostics.</p>',
    ]
    state = "accepted" if group["covered"] else "not accepted"
    parts.append(f'<p class="{ "good" if group["covered"] else "bad"}">'
                 f'Coverage acceptance: {state}. Group goal: '
                 f'{"met" if group.get("goal_met") else "not met"}; item goals: '
                 f'{"met" if group.get("items_goal_met") else "not met"}.</p>')
    illegal_hits = group.get("illegal_hits", ())
    if illegal_hits:
        parts.append(f'<div class="alert bad">{len(illegal_hits)} illegal hit(s)</div>')
    if not group.get("collection_complete", True):
        parts.append('<div class="alert bad">Coverage collection is incomplete.</div>')
    diagnostics = group.get("diagnostics")
    if diagnostics and diagnostics["collected_runs"]:
        parts.append('<details><summary>Pattern diagnostics (optional)</summary>')
        parts.append(f'<p>Collected in {diagnostics["collected_runs"]} run(s); '
                     f'not collected in {diagnostics["uncollected_runs"]} run(s). '
                     'These counters do not contribute to coverage percentages.</p>')
        fields = ("started", "completed", "failed", "expired", "aborted", "cleared",
                  "unfinished_at_close", "peak_active")
        parts.append('<table><thead><tr><th>Pattern</th>' + ''.join(
            f'<th>{name.replace("_", " ").title()}</th>' for name in fields) + '</tr></thead><tbody>')
        for pattern in diagnostics["patterns"]:
            name = ('Sampling trigger' if pattern["kind"] == "trigger" else
                    f'{pattern["point"]}.{pattern["bin"]}')
            parts.append(f'<tr><td>{_escape_html(name)}</td>' + ''.join(
                f'<td>{pattern[field]}</td>' for field in fields) + '</tr>')
        parts.append('</tbody></table></details>')

    for heading, items, directory in (
        ("Coverpoints", group["points"], "points"),
        ("Crosses", group.get("crosses", ()), "crosses"),
    ):
        definitions = {
            item["name"]: item
            for item in schema["points" if directory == "points" else "crosses"]
        }
        kind = "point" if directory == "points" else "cross"
        entries = []
        for item in items:
            gaps, illegal = navigation.item_attention(item, definitions[item["name"]], kind)
            entries.append((item, gaps, illegal, bool(gaps) or illegal or not item["goal_met"]))
        entries.sort(key=lambda row: (not row[3], not row[2], -row[1], row[0]["name"]))
        parts.append(f"<h2>{heading}</h2>")
        if not entries:
            parts.append('<p class="muted">No entries.</p>')
            continue
        rows = []
        for item, gaps, illegal, attention in entries:
            state = "good" if item["goal_met"] else "bad"
            href = f'{directory}/{_site_slug(item["name"])}.html'
            meaning = definitions[item["name"]].get("description", "")
            status = "Illegal hits" if illegal else "Goal not met" if not item["goal_met"] else "Goal met"
            rows.append(("gap" if attention else "", f'{item["name"]} {meaning} {status}',
                f'<th scope="row"><a href="{href}">{_escape_html(item["name"])}</a></th>'
                f'<td>{_escape_html(meaning) if meaning else "—"}</td>'
                f'<td class="{state}">{item["coverage"]:.2f}% / {item["goal"]:.2f}%</td>'
                f'<td>{gaps}</td><td>{status}</td>'))
        parts.append(navigation.paged_table(f"Search {heading.lower()}",
                     ("Name", "Meaning", "Coverage / goal", "Bins below threshold", "Status"), rows, key=directory))
    return "".join(parts)


def _functional_item_page(
    item: Mapping[str, Any],
    definition: Mapping[str, Any],
    *,
    kind: str,
    trace: Trace,
    group_index: int,
) -> str:
    key = (group_index, 'points' if kind == 'point' else 'crosses', item['name'])
    origins = trace.groups[group_index].get('origins', {})
    description = definition.get("description", "")
    parts = [
        '<p><a href="../index.html">← Back to covergroup</a></p>',
        (
            f'<p class="description">{_escape_html(description)}</p>'
            if description
            else f'<p class="muted">No {kind} description provided.</p>'
        ),
        '<div class="grid">',
        _metric("Coverage", f"{item['coverage']:.2f}%", f"goal {item['goal']:.2f}%", item["coverage"]),
        _metric('Passing-only coverage', '—' if trace.analysis[key].passing is None else f'{trace.analysis[key].passing:.2f}%',
                trace.analysis[key].status, trace.analysis[key].passing),
        _metric("Samples", str(item["samples"]), f"gated {item['gated']}"),
        _metric("Diagnostics", str(item["unmatched"]),
                f"unmatched · ignored {item['ignored']} · unknown {item.get('unknown', 0)}"),
        "</div>",
        trace.contributors(key),
    ]
    def bin_filter(row):
        _, category, hits, threshold, _, _ = row
        if category == "illegal" and hits:
            return "illegal"
        if category == "normal" and hits < threshold:
            return "partial" if hits else "zero"
        return ""

    entries = sorted(navigation.functional_bins(item, definition, kind),
                     key=lambda row: (not bin_filter(row), bin_filter(row) != "illegal", row[0]))
    rows = []
    for row in entries:
        name, bin_kind, count, at_least, description, identity = row
        description = json.dumps(description, ensure_ascii=False, sort_keys=True)
        covered = count >= at_least
        required_hits = str(at_least) if bin_kind == "normal" else "—"
        if bin_kind == "normal":
            status = "covered" if covered else "below threshold"
        elif bin_kind == "illegal":
            status = "illegal hit" if count else "not hit"
        else:
            status = _escape_html(bin_kind)
        status_class = ("good" if covered else "bad") if bin_kind == "normal" else (
            "bad" if bin_kind == "illegal" and count else "muted")
        evidence = []
        for origin_id, record in item.get("provenance", {}).get(identity, {}).items():
            origin = origins.get(origin_id, {})
            evidence.append(json.dumps({"run": origin.get("run_id", origin_id),
                                        "metadata": origin.get("metadata", {}), **record}, ensure_ascii=False))
        proof = (f'<details class="bin-evidence"><summary>Show evidence ({len(evidence)})</summary><code>'
                 + "<br>".join(_escape_html(value) for value in evidence) + '</code></details>') if evidence else "—"
        linked = trace.by_bin.get((key, identity), ())
        if linked:
            proof = '<details><summary>Test cases (' + str(len(linked)) + ')</summary>' + ''.join(
                f'<p>{trace.case_link(index)} × {hits}</p>' for index, hits in linked.items()) + '</details>' + proof
        info = trace.analysis[key].bins.get(identity)
        support = f'{info.passed if info.passed is not None else "—"} · {info.state}' if info else '—'
        rows.append((bin_filter(row), f'{name} {bin_kind} {status} {support} {description}',
            f'<th scope="row"><code>{_escape_html(name)}</code></th>'
            f'<td>{_escape_html(bin_kind)}</td><td>{count}</td><td>{required_hits}</td>'
            f'<td class="{status_class}">{status}</td><td>{support}</td>'
            f'<td><code>{_escape_html(description)}</code></td><td data-bin-id="{quote(identity, safe="")}">{proof}</td>'))
    parts.append(navigation.paged_table("Search bins", ("Bin", "Kind", "Hits", "Required hits", "Status",
                     'PASS hits / evidence', "Matcher / definition", "Run evidence"), rows, bins=True, key="bins"))
    return "".join(parts)


def generate_unified_coverage_site(
    *,
    functional_paths: Sequence[str | Path] = (),
    line_coverage: Sequence[tuple[str, str | Path]] = (),
    rtl_coverage: Sequence[Mapping[str, Any]] = (),
    native_reports: Mapping[str, str] | None = None,
    native_viewers: Mapping[str, str] | None = None,
    output_dir: str | Path,
    title: str = "Toffee Verification Report",
    verification_plan: str | Path | None = None,
    coverview_inputs: Sequence[tuple[str, str | Path]] = (),
    coverview_source_root: str | Path | None = None,
    coverview_source_maps: Sequence[tuple[str, str | Path]] = (),
) -> Path:
    """Generate a navigable static site with per-group and source pages.

    The destination may be replaced only when it contains Toffee's marker,
    preventing accidental deletion of an unrelated directory.
    """

    root = Path(output_dir)
    source_root, maps = _coverview.source_directories(coverview_source_root, coverview_source_maps)
    _validate_site_output(
        root,
        inputs=(
            *functional_paths,
            *((verification_plan,) if verification_plan else ()),
            *(path for _, path in line_coverage),
            *(path for _, path in coverview_inputs),
            *_protected_report_files(),
        ),
        source_directories=(source_root, *(path for _, path in maps)),
    )
    functional = load_functional_coverage(functional_paths)
    links = navigation.native_links(native_reports, native_viewers)
    if functional is None and not line_coverage and not rtl_coverage and not links and not coverview_inputs:
        raise ValueError("at least one functional or line-coverage input, or an RTL summary, is required")
    resolved_site = root.resolve()
    coverview_reports = []
    for name, path in coverview_inputs:
        report = _coverview.from_dat(Path(path), name=name, root=source_root, maps=maps, site=resolved_site)
        coverview_reports.append((name, report))
    line_reports = []
    lcov_viewers = []
    for name, path in line_coverage:
        data = _read_lcov(Path(path))
        line_reports.append(_summarize_lcov(Path(path), data, name=name))
        lcov_viewers.append(_coverview.from_lcov(data, name=name, root=source_root, maps=maps, site=resolved_site))
    if any(lcov_viewers):
        viewer = _coverview.viewer_template()
    site = root
    root = _prepare_site(site)
    try:
        assets = root / "assets"
        assets.mkdir()
        templates = Path(__file__).with_name("templates")
        (assets / "site.css").write_text("\n".join((templates / name).read_text(encoding="utf-8")
                                                   for name in ("coverage_site.css", "coverage_navigation.css")),
                                         encoding="utf-8")
        (assets / 'interaction.js').write_text(_interaction_script(), encoding='utf-8')

        trace = Trace(functional, (functional or {}).get('test_cases', ()))
        queue, gaps = trace.issues(True)
        _write_site_page(root / 'cases/index.html', 'By test', trace.directory(True),
                         root_prefix='../', section='cases')
        for index, case in enumerate(trace.cases):
            _write_site_page(root / 'cases' / f'{index}.html', case['nodeid'], trace.case_page(index),
                             root_prefix='../', section='cases')
        _write_site_page(root / 'functional/points.html', 'By function', trace.points(True),
                         root_prefix='../', section='points')
        _write_site_page(root / 'functional/matrix.html', 'Coverage lookup', trace.matrix(True),
                         root_prefix='../', section='matrix')
        _write_site_page(root / 'functional/gaps.html', 'Bin evidence gaps', gaps, root_prefix='../', section='gaps')
        _write_site_page(root / 'functional/plan.html', 'Verification plan', trace.plan(read_plan(verification_plan), True),
                         root_prefix='../', section='plan')
        if functional is not None:
            for group_index, group in enumerate(functional["groups"]):
                slug = _site_slug(group["instance"])
                relative = f"groups/{slug}/index.html"
                group_root = root / "functional" / "groups" / slug
                point_schema = {
                    item["name"]: item for item in group["schema"]["points"]
                }
                cross_schema = {
                    item["name"]: item for item in group["schema"].get("crosses", ())
                }
                for item in group["points"]:
                    _write_site_page(
                        group_root / "points" / f'{_site_slug(item["name"])}.html',
                        f'{group["instance"]} · point · {item["name"]}',
                        _functional_item_page(
                            item, point_schema[item["name"]], kind="point", trace=trace, group_index=group_index
                        ),
                        root_prefix="../../../../",
                        section="points",
                    )
                for item in group.get("crosses", ()):
                    _write_site_page(
                        group_root / "crosses" / f'{_site_slug(item["name"])}.html',
                        f'{group["instance"]} · cross · {item["name"]}',
                        _functional_item_page(
                            item, cross_schema[item["name"]], kind="cross", trace=trace, group_index=group_index
                        ),
                        root_prefix="../../../../",
                        section="points",
                    )
                _write_site_page(
                    root / "functional" / relative,
                    f"Functional · {group['instance']}",
                    _functional_group_page(group),
                    root_prefix="../../../",
                )
            _write_site_page(
                root / "functional" / "index.html",
                "Functional coverage",
                navigation.group_directory(functional, lambda name: f"groups/{_site_slug(name)}/index.html"),
                root_prefix="../",
            )
        else:
            _write_site_page(
                root / "functional" / "index.html",
                "Functional coverage",
                '<p class="muted">No functional coverage input.</p>',
                root_prefix="../",
            )

        line_rows: list[str] = []
        for index, (report, detail) in enumerate(zip(line_reports, lcov_viewers), start=1):
            name = report["name"]
            slug = _site_slug(name)
            directory = root / "line" / f"{index}-{slug}"
            directory.mkdir(parents=True)
            body = '<p><a href="../index.html">← RTL &amp; line coverage</a></p>'
            if detail is None:
                body += '<p>No per-line records were provided for this LCOV dataset.</p>'
            else:
                (directory / "source.html").write_text(_coverview.render_report(viewer, detail), encoding="utf-8")
                body += _coverview_entry("source.html", detail)
                skipped = len(report["files"]) - detail.source_files
                if skipped:
                    body += f'<p>Files with summary counts only: {skipped}. Their counts are listed below.</p>'
            _write_site_page(directory / "index.html", name, body + _single_lcov([report]),
                             root_prefix="../../", section="rtl")
            line_rows.append(
                f'<tr><td><a href="{directory.name}/index.html">{_escape_html(name)}</a></td>'
                f'<td>{report["line_coverage"]:.2f}%</td><td>{report["lines_hit"]}</td>'
                f'<td>{report["lines_found"]}</td><td>{len(report["files"])}</td></tr>'
            )
        line_body = navigation.native_section(rtl_coverage, links, prefix="../")
        coverview_section, coverview_pages = _write_verilator_viewers(root / "line" / "coverview", coverview_reports)
        line_body += coverview_section
        line_body += _rtl_summary(rtl_coverage)
        if line_rows:
            line_body += (
                '<section id="lcov"><h2>LCOV line coverage</h2>'
                '<p class="muted">Select a provider and source file for execution counts and missed-line navigation.</p>'
                '<div class="table-scroll"><table><thead><tr><th>Provider</th><th>Coverage</th><th>Hit</th>'
                '<th>Found</th><th>Files</th></tr></thead><tbody>'
                + "".join(line_rows)
                + "</tbody></table></div></section>"
            )
        _write_site_page(
            root / "line" / "index.html", "RTL & line coverage", line_body, root_prefix="../", section="rtl"
        )

        overview = navigation.overview(functional, line_reports, rtl_coverage, links, site=True,
                                        results=trace.results(True), point_summary=trace.point_summary(True),
                                        has_coverview=bool(coverview_pages))
        overview += queue + trace.points(True, preview=True)
        _write_site_page(root / "index.html", title, overview, root_prefix="", section="overview")
        _commit_site(root, site)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return site / "index.html"


def _write_verilator_viewers(
    directory: Path,
    reports: Iterable[tuple[str, _coverview.CoverviewReport | None]],
    *,
    back_href: str = "../index.html",
) -> tuple[str, list[Path]]:
    """Write one offline source view per dataset, with links relative to the RTL page."""
    viewer = None
    entries, pages = [], []
    for index, (name, report) in enumerate(reports, start=1):
        entries.append(f'<h3>{_escape_html(name)}</h3>')
        if report is None:
            entries.append('<p>No Verilator RTL coverage points with a source location.</p>')
            continue
        if viewer is None:
            viewer = _coverview.viewer_template(back_href=back_href)
            directory.mkdir(parents=True)
        page = directory / f"{index}-{_site_slug(name)}.html"
        page.write_text(_coverview.render_report(viewer, report), encoding="utf-8")
        pages.append(page)
        entries.append(_coverview_entry(f"{directory.name}/{page.name}", report))
    if not entries:
        return "", pages
    return ('<section id="coverview"><h2>Verilator source coverage</h2>'
            '<p>Source lines are counted once using the recorded line and branch spans. '
            'Individual branch outcomes are shown separately.</p>' + ''.join(entries) + '</section>'), pages


def _coverview_entry(href: str, report: _coverview.CoverviewReport) -> str:
    missing = len(report.missing_sources)
    details = f"{report.source_files - missing} of {report.source_files} files with source text"
    if missing:
        details += " · Files without source text still show coverage counts"
    if report.unlocated_points:
        details += f" · Points omitted because they have no source location: {report.unlocated_points}"
    first_miss = (f'<a class="action" href="{_escape_html(href + report.first_miss)}" target="_blank" '
                  'rel="noopener">First uncovered line ↗</a>') if report.first_miss else ""
    return (f'<div class="native-entry"><a class="action" href="{href}" target="_blank" rel="noopener">'
            f'Open Coverview ↗</a>{first_miss}</div><p class="muted">{details}</p>')


def _escape_html(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
    )


def _single_lcov(reports: Sequence[Mapping[str, Any]]) -> str:
    if not reports:
        return ""
    parts = ['<section id="lcov"><h2>LCOV line coverage</h2>']
    for index, report in enumerate(reports):
        rows = []
        files = sorted(report["files"], key=lambda file: (file["lines_hit"] == file["lines_found"], file["path"]))
        for file in files:
            path = file["path"]
            rows.append(("gap" if file["lines_hit"] < file["lines_found"] else "", path,
                         f'<th scope="row"><code>{_escape_html(path)}</code></th>'
                         f'<td>{file["line_coverage"]:.2f}%</td><td>{file["lines_hit"]} / {file["lines_found"]}</td>'
                         f'<td>{_escape_html(", ".join(file["uncovered_lines"]) or "—")}</td>'))
        parts.append(f'<details class="rtl-details"><summary>{_escape_html(report["name"])} · '
                     f'{report["line_coverage"]:.2f}%</summary>' + navigation.paged_table(
                         'Search source files', ('Source', 'Coverage', 'Hit / Found', 'Uncovered lines'),
                         rows, key=f'lcov-{index}') + '</details>')
    return ''.join(parts) + '</section>'


def _rtl_summary(datasets: Sequence[Mapping[str, Any]]) -> str:
    if not datasets:
        return ""
    sections = ['<section id="rtl-summary"><h2>RTL coverage summary</h2>'
                '<p>Source-line coverage counts distinct file and line locations. Statement and branch '
                'coverage count execution targets; several can share one source line. '
                'Counts and scopes are shown separately for each dataset.</p>']
    for data in datasets:
        native = data.get('native_summary', {})
        expand = ' open' if native else ''
        sections.append(f'<details class="rtl-details"{expand}><summary>{_escape_html(data["name"])} · '
                        f'{_escape_html(data["simulator"])}</summary><p>{_escape_html(data["scope"])}</p>')
        if native:
            sections.append('<h3>Verilator native points</h3><p>Matches <code>verilator_coverage --report summary</code> '
                            'for recorded types. Native line counts instrumentation points, not source lines.</p>')
            if 'point' in native:
                sections.append('<p class="warn">Untyped records appear as point. The breakdown below infers '
                                'legacy types from page names where available.</p>')
            sections.append('<div class="native-grid">')
            for key, value in native.items():
                covered, total = value['covered'], value['total']
                rate = covered * 100 / total
                sections.append(_metric(key, f'{rate:.1f}%', f'{covered} / {total} points', rate))
            sections.append('</div><h3>Source projection &amp; normalized metrics</h3>'
                            '<p>Coverview uses distinct source lines in line and branch spans. '
                            'The normalized block metric counts Verilator line points.</p>')
        sections.append('<div class="table-scroll">'
                        '<table><thead><tr><th>Metric</th><th>Unit</th><th>Covered / total</th>'
                        '<th>Coverage</th><th>Basis</th></tr></thead><tbody>')
        for kind, row in data["metrics"].items():
            if row["status"] == "measured":
                count = f'{row["covered"]} / {row["total"]}'
                rate = f'{_percentage(row["covered"], row["total"]):.2f}%'
            elif row["status"] == "no_targets":
                count, rate = "0 / 0", "No targets reported"
            else:
                count, rate = "—", "Not available in this input"
            cells = (kind, row["unit"], count, rate, row["basis"] or "—")
            sections.append("<tr>" + "".join(f"<td>{_escape_html(cell)}</td>" for cell in cells) + "</tr>")
        sections.append("</tbody></table></div></details>")
    return "".join(sections) + "</section>"


def _line_argument(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("expected NAME=PATH")
    name, path = value.split("=", 1)
    if not name.strip() or not path.strip():
        raise argparse.ArgumentTypeError("expected non-empty NAME=PATH")
    return name, Path(path)


def _native_argument(value: str) -> tuple[str, str]:
    simulator, separator, url = value.partition("=")
    if not separator or not simulator or not url:
        raise argparse.ArgumentTypeError("expected SIMULATOR=URL")
    return simulator, url


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Summarize simulator coverage data and render Toffee coverage reports"
    )
    parser.add_argument(
        "--functional",
        action="append",
        default=[],
        type=Path,
        help="one runner export, or repeat for raw coverage shards from the same execution",
    )
    parser.add_argument(
        "--line-coverage",
        action="append",
        default=[],
        type=_line_argument,
        metavar="NAME=PATH",
        help="LCOV tracefile labelled by simulator/run; repeat as needed",
    )
    adapters = (
        ("verilator-dat", rtl_data.from_verilator_dat, "Verilator coverage.dat (already merged if needed)"),
        ("vcs-json", rtl_data.from_vcs_json, "Picker VCS coverage query JSON (schema version 1)"),
        ("uvs-json", rtl_data.from_uvs_json, "uvcov dashboard data/coverage.json"),
    )
    for option, _, description in adapters:
        parser.add_argument(f"--{option}", type=_line_argument, action="append", default=[],
                            metavar="NAME=PATH", help=description)
    parser.add_argument("--rtl-data", type=Path, action="append", default=[], metavar="PATH",
                        help="read a Toffee RTL summary JSON or legacy per-metric report")
    parser.add_argument("--rtl-output", type=Path, metavar="FILE",
                        help="write all RTL coverage metrics to one new JSON file")
    parser.add_argument("--native-report", type=_native_argument, action="append", default=[], metavar="SIMULATOR=URL",
                        help="link to an existing VCS URG or UVS uvcov HTML report (vcs or uvs)")
    parser.add_argument("--native-viewer", type=_native_argument, action="append", default=[], metavar="SIMULATOR=URL",
                        help="link to a hosted Verdi or UVD browser page (vcs or uvs)")
    parser.add_argument(
        "--output",
        type=Path,
        help="legacy self-contained single HTML output",
    )
    parser.add_argument(
        "--site",
        type=Path,
        help="navigable multi-page output directory with annotated source",
    )
    parser.add_argument("--title", default="Toffee Verification Report")
    parser.add_argument('--verification-plan', type=Path, help='JSON requirements and check bindings')
    parser.add_argument("--template", type=Path)
    parser.add_argument("--coverview-source-root", type=Path, metavar="DIR",
                        help="read and embed covered source files under this local directory")
    parser.add_argument("--coverview-source-map", type=_line_argument, action="append", default=[],
                        metavar="BUILD_PREFIX=LOCAL_DIR", help="remap an absolute source path prefix; repeat as needed")
    args = parser.parse_args(argv)
    if args.output is None and args.site is None and args.rtl_output is None:
        parser.error("at least one of --output or --site or --rtl-output is required")
    if (args.coverview_source_root is not None or args.coverview_source_map) and (
        args.site is None or not (args.verilator_dat or args.line_coverage)
    ):
        parser.error("Coverview source options require --site with --verilator-dat or --line-coverage")
    reports, viewers = dict(args.native_report), dict(args.native_viewer)
    if len(reports) != len(args.native_report) or len(viewers) != len(args.native_viewer):
        parser.error("only one native report and one native viewer may be specified per simulator")
    if (reports or viewers) and args.output is None and args.site is None:
        parser.error("native coverage links require --output or --site")
    try:
        navigation.native_links(reports, viewers)
    except ValueError as error:
        parser.error(str(error))
    sources = [*args.functional, *args.rtl_data, *(path for _, path in args.line_coverage)]
    if args.verification_plan:
        if not (args.site or args.output):
            parser.error('verification plan requires --output or --site')
        sources.append(args.verification_plan)
        try:
            read_plan(args.verification_plan)
        except (OSError, ValueError) as error:
            parser.error(str(error))
    sources.extend(file for path in args.rtl_data if path.is_dir()
                   for file in rtl_data.metric_paths(path).values() if file.exists())
    for option, _, _ in adapters:
        sources.extend(path for _, path in getattr(args, option.replace("-", "_")))
    try:
        source_root, maps = _coverview.source_directories(
            args.coverview_source_root, args.coverview_source_map)
        source_files = (
            _coverview_source_files(args.verilator_dat, args.line_coverage, source_root, maps)
            if args.output is not None or args.rtl_output is not None else []
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    try:
        if args.output is not None:
            if args.site is not None:
                html, site = args.output.resolve(), args.site.resolve()
                if html == site or html.is_relative_to(site) or site.is_relative_to(html):
                    parser.error("--output must be outside the generated site directory")
            _validate_file_output(
                args.output, inputs=sources, template=args.template, source_files=source_files)
        if args.rtl_output is not None:
            _validate_file_output(
                args.rtl_output, inputs=sources, template=args.template, source_files=source_files)
            summary = args.rtl_output.resolve()
            if summary.exists() or args.rtl_output.is_symlink():
                parser.error("--rtl-output must be a new JSON file")
            if args.site:
                site = args.site.resolve()
                if summary.is_relative_to(site) or site.is_relative_to(summary):
                    parser.error("--rtl-output must be outside the generated site directory")
            if args.output:
                html = args.output.resolve()
                if html.is_relative_to(summary) or summary.is_relative_to(html):
                    parser.error("--output and --rtl-output must be separate files")
        if args.site is not None:
            _validate_site_output(
                args.site,
                inputs=(*sources, *_protected_report_files(args.template)),
                source_directories=(source_root, *(path for _, path in maps)),
            )
    except ValueError as error:
        parser.error(str(error))
    try:
        rtl_reports = [dataset for path in args.rtl_data for dataset in rtl_data.read_report(path)]
        for option, adapter, _ in adapters:
            rtl_reports.extend(adapter(path, name=name)
                               for name, path in getattr(args, option.replace("-", "_")))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.rtl_output and not rtl_reports:
        parser.error("--rtl-output requires --rtl-data or a simulator data input")
    if args.rtl_output is not None:
        try:
            rtl_data.write_report(args.rtl_output, rtl_reports)
        except (OSError, ValueError) as error:
            parser.error(str(error))
    try:
        if args.output is not None:
            generate_unified_coverage_report(
                functional_paths=args.functional,
                line_coverage=args.line_coverage,
                rtl_coverage=rtl_reports,
                native_reports=reports,
                native_viewers=viewers,
                output=args.output,
                verification_plan=args.verification_plan,
                title=args.title,
                template=args.template,
            )
        if args.site is not None:
            generate_unified_coverage_site(
                functional_paths=args.functional,
                line_coverage=args.line_coverage,
                rtl_coverage=rtl_reports,
                native_reports=reports,
                native_viewers=viewers,
                output_dir=args.site,
                verification_plan=args.verification_plan,
                title=args.title,
                coverview_inputs=args.verilator_dat,
                coverview_source_root=args.coverview_source_root,
                coverview_source_maps=args.coverview_source_map,
            )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
