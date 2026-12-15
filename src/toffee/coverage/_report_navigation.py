"""Presentation helpers shared by single-file and multi-page coverage reports."""
from __future__ import annotations

from hashlib import sha256
from html import escape
import json
import re
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit


_NATIVE_TOOLS = {"vcs": ("VCS", "URG", "Verdi"), "uvs": ("UVS", "uvcov", "UVD")}
PAGE_SIZE = 50


def slug(value: str) -> str:
    readable = re.sub(r"[^A-Za-z0-9_.-]+", "-", value).strip("-.") or "item"
    return f"{readable[:48]}-{sha256(value.encode('utf-8')).hexdigest()[:8]}"


def header(section='overview', prefix=None):
    def link(key, path, text, current):
        href = f'#{key}' if prefix is None else prefix + path
        active = ' aria-current="page"' if current else ''
        return f'<a href="{href}" data-view="{key}"{active}>{text}</a>'

    inside = section not in ('overview', 'rtl')
    top = (link('overview', 'index.html', 'Overview', section == 'overview')
           + link('points', 'functional/points.html', 'Functional verification', inside)
           + link('line', 'line/index.html', 'RTL coverage', section == 'rtl'))
    tabs = ''.join(link(key, path, label, section == key) for key, path, label in (
        ('points', 'functional/points.html', 'By function'), ('cases', 'cases/index.html', 'By test'),
        ('gaps', 'functional/gaps.html', 'Bin gaps'),
        ('functional', 'functional/index.html', 'Coverage model'), ('plan', 'functional/plan.html', 'Plan & checks')))
    hidden = '' if inside else ' hidden'
    return (f'<header><nav aria-label="Verification sections">{top}</nav>'
            f'<nav class="subnav" aria-label="Functional views"{hidden}>{tabs}</nav></header>')


def script_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e")


def native_links(reports: Mapping[str, str] | None, viewers: Mapping[str, str] | None) -> dict[str, dict[str, str]]:
    links: dict[str, dict[str, str]] = {}
    for kind, entries in (("report", reports), ("viewer", viewers)):
        for simulator, url in (entries or {}).items():
            if simulator not in _NATIVE_TOOLS:
                raise ValueError(f"unknown native coverage simulator: {simulator!r}; expected vcs or uvs")
            if not isinstance(url, str) or not url or re.search(r"[\s\x00-\x1f\x7f\\]", url):
                raise ValueError("native coverage links must be HTTP(S) URLs or relative paths")
            parsed = urlsplit(url)
            if parsed.scheme:
                if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None:
                    raise ValueError("native coverage links must be HTTP(S) URLs without credentials or relative paths")
                _ = parsed.port  # reject invalid ports during generation, not on click
            elif parsed.netloc or url.startswith("//") or not parsed.path:
                raise ValueError("native coverage links must be HTTP(S) URLs or relative paths")
            links.setdefault(simulator, {})[kind] = url
    return links


def native_actions(simulator: str, links: Mapping[str, str], *, prefix: str) -> str:
    _, report, viewer = _NATIVE_TOOLS[simulator]
    actions = []
    for kind, label in (("report", f"Open {report} report"), ("viewer", f"Open {viewer} in browser")):
        if href := links.get(kind):
            # Relative URLs are configured relative to the report homepage.
            if not href.startswith("/") and not urlsplit(href).scheme:
                href = prefix + href
            actions.append(f'<a class="action" href="{escape(href)}" target="_blank" '
                           f'rel="noopener noreferrer">{label} <span aria-hidden="true">↗</span></a>')
    return '<div class="actions">' + "".join(actions) + '</div>' if actions else ""


def functional_bins(item: Mapping[str, Any], definition: Mapping[str, Any], kind: str):
    """Yield name, category, hits, threshold, matcher/tuple, and evidence key."""
    if kind == "point":
        for bin_ in definition["bins"]:
            name = bin_["name"]
            category = "excluded" if name in item.get("excluded_bins", {}) else bin_["kind"]
            yield name, category, item["counts"].get(name, 0), bin_["at_least"], bin_["matcher"], name
    else:
        for bin_ in item.get("bins", ()):
            yield (bin_["label"], bin_["kind"], item["counts"].get(bin_["id"], 0),
                   definition["at_least"], bin_["tuple"], bin_["id"])


def group_gaps(group: Mapping[str, Any]) -> int:
    count = 0
    for key, kind in (("points", "point"), ("crosses", "cross")):
        definitions = {item["name"]: item for item in group["schema"].get(key, ())}
        for item in group.get(key, ()):
            count += item_attention(item, definitions[item["name"]], kind)[0]
    return count


def item_attention(item: Mapping[str, Any], definition: Mapping[str, Any], kind: str) -> tuple[int, bool]:
    gaps = 0
    illegal = False
    for _, category, hits, threshold, _, _ in functional_bins(item, definition, kind):
        gaps += category == "normal" and hits < threshold
        illegal |= category == "illegal" and hits > 0
    return gaps, illegal


def group_status(group: Mapping[str, Any]) -> str:
    if group.get("collection_complete") is False:
        return "Collection incomplete"
    if group.get("illegal_hits"):
        return "Illegal hits recorded"
    return "Goals met" if group["covered"] else "Goals not met"


def filter_controls(label: str, *, default: str = "gaps", bins: bool = False,
                    outcomes: Sequence[str] = ()) -> str:
    first = ' selected' if default == "gaps" else ''
    second = ' selected' if default == "all" else ''
    extra = ('<option value="zero">Zero hits</option><option value="partial">Below threshold (hit)</option>'
             '<option value="illegal">Illegal hits</option>') if bins else ''
    extra += ''.join(f'<option value="{escape(status)}">{escape(status)}</option>' for status in outcomes)
    attention = '' if outcomes else f'<option value="gaps"{first}>Needs attention</option>'
    return (f'<div class="filter-bar" data-filter-controls hidden><label>{escape(label)} '
             '<input type="search" data-filter-query></label>'
             '<label>Show <select data-filter-mode>'
            f'{attention}<option value="all"{second}>All</option>'
             f'{extra}</select></label><p class="muted" role="status" data-filter-count></p></div>')


def paged_table(label: str, columns: Sequence[str], rows: Sequence[tuple[str, str, str]], *, bins: bool = False,
                key: str = "table", outcomes: Sequence[str] = (), show_all: bool = False, static: bool = False) -> str:
    """Render a bounded first page; overflow rows stay inert until selected in the browser.

    Rows are (filter status, plain search text, escaped cell markup). The DOM size
    does not grow with the number of rows, and small tables remain readable without JS.
    """
    attention = any(status for status, _, _ in rows)
    default = "gaps" if attention and not (outcomes or show_all) else "all"
    first = "".join(f'<tr data-filter-row data-attention="{int(bool(status))}" data-status="{status}" '
                    f'data-search="{escape(search)}">{cells}</tr>' for status, search, cells in rows[:PAGE_SIZE])
    tail = rows[PAGE_SIZE:]
    data = (f'<script type="application/json" data-filter-tail>{script_json(tail)}</script>'
            f'<noscript><p>Showing the first {PAGE_SIZE} of {len(rows)} rows. Enable JavaScript to browse all rows.</p></noscript>'
            if tail else '')
    head = "".join(f'<th scope="col">{escape(column)}</th>' for column in columns)
    if static:
        return f'<div class="table-scroll"><table><thead><tr>{head}</tr></thead><tbody>{first}</tbody></table></div>'
    return (f'<div data-coverage-filter="{escape(key)}">{filter_controls(label, default=default, bins=bins, outcomes=outcomes)}'
            f'<div class="table-scroll"><table><thead><tr>{head}</tr></thead><tbody>{first}</tbody></table></div>'
            f'{data}</div>')


def group_directory(functional: Mapping[str, Any] | None, href: Callable[[str], str]) -> str:
    if not functional or not functional["groups"]:
        return '<p class="muted">No functional coverage input.</p>'
    groups = sorted(((group, group_gaps(group)) for group in functional["groups"]),
                    key=lambda entry: (entry[0]["covered"] and not entry[1], -entry[1], entry[0]["instance"]))
    rows = []
    for group, gaps in groups:
        attention = not group["covered"] or bool(gaps)
        status = group_status(group)
        meaning = group["schema"].get("description", "")
        rows.append(("gap" if attention else "", f'{group["instance"]} {meaning} {status}',
                     f'<th scope="row"><a href="{escape(href(group["instance"]))}">{escape(group["instance"])}</a>'
                     f'<div class="muted">{escape(meaning)}</div></th><td>{status}</td>'
                     f'<td>{group["coverage"]:.2f}% / {group["goal"]:.2f}%</td><td>{gaps}</td>'))
    return paged_table("Search covergroups", ("Covergroup", "Status", "Coverage / goal", "Bins below threshold"), rows,
                       key="groups")


def ring(label: str, value: float, detail: str, *, precision: int = 1) -> str:
    """The graphic is decorative: both the rate and its basis remain visible as text."""
    percent = f'{value:.{precision}f}%'
    return (f'<div class="kpi" title="{escape(label)}: {percent} · {escape(detail)}">'
            f'<span class="ring" style="--fill:{value:.4f}%"><b>{percent}</b></span>'
            f'<div><strong>{escape(label)}</strong><span>{escape(detail)}</span></div></div>')


def progress(value: float | None) -> str:
    if value is None:
        return ''
    return f'<div class="track" aria-hidden="true"><i style="width:{value:.4f}%"></i></div>'


def measure(label: str, detail: str, value: float | None) -> str:
    return (f'<div class="measure"><strong>{escape(label)}</strong><span>{escape(detail)}</span></div>'
            + progress(value))


def overview(functional: Mapping[str, Any] | None, line_reports: Sequence[Mapping[str, Any]],
             rtl_reports: Sequence[Mapping[str, Any]], links: Mapping[str, Mapping[str, str]], *, site: bool,
             has_coverview: bool = False, results: str = '', point_summary: str = '') -> str:
    functional_href = 'functional/index.html' if site else '#functional'
    rtl_href = 'line/index.html' if site else '#line'
    groups = functional["groups"] if functional else ()
    pending = sum(not group["covered"] for group in groups)
    gaps = sum(group_gaps(group) for group in groups)
    if groups:
        illegal = sum(len(group.get("illegal_hits", ())) for group in groups)
        incomplete = sum(group.get("collection_complete") is False for group in groups)
        issues = []
        if illegal:
            issues.append(f'{illegal} illegal {"hit" if illegal == 1 else "hits"}')
        if incomplete:
            issues.append(f'{incomplete} {"group" if incomplete == 1 else "groups"} with incomplete collection')
        diagnostics = f'<p>{" · ".join(issues)}</p>' if issues else ''
        accepted = len(groups) - pending
        func = (ring('Weighted coverage', functional['coverage'],
                     f'{gaps} {"bin" if gaps == 1 else "bins"} below threshold', precision=2)
                + diagnostics + measure('Covergroups', f'{accepted} / {len(groups)} groups accepted',
                                        100 * accepted / len(groups)) + point_summary
                + f'<a class="action primary" href="{functional_href}">{"Review functional gaps" if pending or gaps else "Browse functional coverage"}</a>')
    else:
        func = ''
    rtl = []
    for data in rtl_reports[:4]:
        native = data.get('native_summary', {})
        row = data['metrics'].get('line')
        label = 'Source projection' if native else data['name']
        if row and row['status'] == 'measured':
            rtl.append(ring(label, 100 * row['covered'] / row['total'],
                            f'{row["covered"]} / {row["total"]} source lines'))
        else:
            summary = ('No source-line targets reported' if row and row['status'] == 'no_targets'
                       else 'Source-line coverage unavailable in this input')
            rtl.append(f'<p><strong>{escape(label)}</strong> · {summary}</p>')
        if native:
            rtl.append(f'<strong class="dataset">{escape(data["name"])} · Verilator points</strong>')
            for kind in ('line', 'branch', 'expr', 'toggle', 'fsm_state', 'fsm_arc', 'point'):
                if kind in native:
                    hit, total = native[kind]['covered'], native[kind]['total']
                    rtl.append(measure(kind, f'{hit} / {total} · {hit / total:.1%}', 100 * hit / total))
    limit = max(0, 4 - len(rtl_reports))
    for data in line_reports[:limit]:
        label = f'{data["name"]} (LCOV)'
        if data['lines_found']:
            rtl.append(ring(label, data['line_coverage'],
                            f'{data["lines_hit"]} / {data["lines_found"]} source lines', precision=2))
        else:
            rtl.append(f'<p><strong>{escape(label)}</strong> · No source-line targets reported</p>')
    remaining = len(rtl_reports) + len(line_reports) - 4
    if remaining > 0:
        rtl.append(f'<p class="muted">{remaining} more datasets in RTL coverage</p>')
    if links:
        rtl.append('<p>Native simulator reports and viewers available.</p>')
    if has_coverview:
        href = 'line/index.html#coverview' if site else '#coverview'
        rtl.append(f'<a class="action" href="{href}">View Verilator source coverage in Coverview</a>')
    if rtl or line_reports:
        rtl.append(f'<a class="action primary" href="{rtl_href}">Browse RTL coverage</a>')
    cards = []
    missing = []
    for key, label, title, body in (('cases', 'Tests', 'Test results', results),
                                    ('functional', 'Functional', 'Functional coverage', func),
                                    ('rtl', 'RTL', 'RTL &amp; line coverage', ''.join(rtl))):
        if body:
            cards.append(f'<article class="card {key}-card"><p class="eyebrow">0{len(cards)+1} / {label}</p>'
                         f'<h2>{title}</h2>{body}</article>')
        else:
            missing.append(title)
    note = f'<p class="muted">No data provided: {" · ".join(missing)}.</p>' if missing else ''
    return ('<section aria-label="Coverage overview" class="coverage-overview">'
            f'<div class="grid">{"".join(cards)}</div>{note}'
            '<p class="muted">Observed includes all collected hits. PASS only reapplies bin thresholds to passing tests. '
            'A dash indicates unavailable evidence. Coverage does not indicate whether tests passed.</p></section>')


def native_section(rtl_reports: Sequence[Mapping[str, Any]], links: Mapping[str, Mapping[str, str]], *,
                   prefix: str) -> str:
    entries = []
    for simulator, (title, _, _) in _NATIVE_TOOLS.items():
        if actions := links.get(simulator):
            entries.append(f'<div class="native-entry"><strong>{title}</strong>'
                           f'{native_actions(simulator, actions, prefix=prefix)}</div>')
        elif any(data["simulator"] == simulator for data in rtl_reports):
            entries.append(f'<p class="muted">{title}: no native detail link configured</p>')
    if not entries:
        return ''
    return ('<section><h2>Native RTL details</h2>' + ''.join(entries) +
            ('<p class="muted">Native tools open in a new tab and may use a different coverage scope.</p>'
             if links else '') + '</section>')
