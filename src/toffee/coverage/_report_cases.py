"""Join final test verdicts to observed bin hits, never to planned test labels."""
from __future__ import annotations

from collections import Counter, defaultdict
from html import escape
from typing import Any, Mapping, Sequence
from urllib.parse import quote

from . import _report_navigation as nav
from ._verification import analyze, summary


_OUTCOMES = ('ERROR', 'FAIL', 'XPASS', 'UNCERTAIN', 'SKIP', 'XFAIL', 'PASS', 'UNKNOWN')


def pct(value):
    return f'{value:.2f}%' if value is not None else '—'


def check_details(case):
    checks = case.get('checks', ())
    if not checks:
        return ''
    lines = [f'<li><strong>{escape(c["name"])}</strong> · {c["passed"]} passed · {c["failed"]} failed '
             f'{escape(c.get("message", ""))}</li>' for c in checks]
    return '<h2>Checks</h2><ul>' + ''.join(lines) + '</ul>'


def cases_from_metadata(functional: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Plain databases can identify test runs, but do not contain pytest verdicts."""
    cases = {}
    for group in functional['groups']:
        sources = {}
        for origin, source in group.get('origins', {}).items():
            meta = source.get('metadata', {})
            name = meta.get('nodeid') or meta.get('test')
            if not isinstance(name, str) or not name:
                continue
            seed = f"Seed {meta['seed']}" if 'seed' in meta else ''
            run = source['run_id'] if source.get('explicit_run_id') else ''
            detail = ' · '.join(filter(None, (seed, run)))
            sources[origin] = cases.setdefault((name, detail), dict(nodeid=name, status='UNKNOWN',
                                                                    detail=detail, hits=[]))
        for kind in ('points', 'crosses'):
            for item in group.get(kind, ()):
                for bin_id, records in item.get('provenance', {}).items():
                    for origin, record in records.items():
                        if origin in sources:
                            sources[origin]['hits'].append([origin, kind, item['name'], bin_id, record['count']])
    return list(cases.values())


def _tone(status: str) -> str:
    if status == 'PASS':
        return 'good'
    if status in ('FAIL', 'ERROR'):
        return 'bad'
    return 'muted' if status in ('SKIP', 'XFAIL', 'UNKNOWN') else 'warn'


def badge(status: str) -> str:
    return f'<span class="verdict {_tone(status)}">{escape(status)}</span>'


def _bar(parts: Sequence[tuple[int, str]]) -> str:
    return '<div class="distribution" aria-hidden="true">' + ''.join(
        f'<i class="{tone}" style="flex:{count}"></i>' for count, tone in parts if count) + '</div>'


class Trace:
    """Sparse case ↔ item index. Cross identities are tuple IDs, never display labels."""

    def __init__(self, functional: Mapping[str, Any] | None, cases: Sequence[Mapping[str, Any]]):
        self.functional = functional
        self.cases = cases
        self.groups = functional['groups'] if functional else []
        self.items = {}
        self.by_case = defaultdict(Counter)
        self.by_item = defaultdict(lambda: defaultdict(Counter))
        self.by_bin = defaultdict(Counter)
        self.totals = Counter()
        self.met = Counter()
        origins = {}
        for g, group in enumerate(self.groups):
            origins.update(dict.fromkeys(group.get('origins', {}), g))
            for kind in ('points', 'crosses'):
                for i, item in enumerate(group.get(kind, ())):
                    self.items[g, kind, item['name']] = (i, item)
                    self.totals[kind] += 1
                    self.met[kind] += bool(item['goal_met'])
        self.item_ids = {key: i for i, key in enumerate(self.items)}
        attributed = Counter()
        for index, case in enumerate(cases):
            if (not isinstance(case, Mapping) or case.get('status') not in _OUTCOMES
                    or not isinstance(case.get('nodeid'), str) or not isinstance(case.get('hits'), (tuple, list))
                    or not isinstance(case.get('checks', ()), (tuple, list))):
                raise ValueError('invalid test case result')
            for check in case.get('checks', ()):
                if (not isinstance(check, dict) or not isinstance(check.get('name'), str)
                        or not isinstance(check.get('message', ''), str)
                        or any(type(check.get(field)) is not int or check[field] < 0 for field in ('passed', 'failed'))):
                    raise ValueError('invalid test check evidence')
            for hit in case['hits']:
                if (not isinstance(hit, (tuple, list)) or len(hit) != 5
                        or not all(isinstance(value, str) for value in hit[:4])):
                    raise ValueError('invalid test case contribution')
                origin, kind, name, bin_id, count = hit
                key = (origins.get(origin), kind, name)
                if key not in self.items or type(count) is not int or count <= 0:
                    raise ValueError('invalid test case contribution')
                _, item = self.items[key]
                evidence = item['provenance'].get(bin_id, {}).get(origin)
                attributed[origin, key, bin_id] += count
                if not evidence or attributed[origin, key, bin_id] > evidence['count']:
                    raise ValueError('test case contribution exceeds coverage evidence')
                self.by_case[index][key, bin_id] += count
                self.by_item[key][index][bin_id] += count
                self.by_bin[key, bin_id][index] += count
        self.analysis, self.unique, self.passing = analyze(self)
        self.snapshot = summary(self)

    def item_href(self, key, prefix=None):
        g, kind, name = key
        if prefix is None:
            return f'#group-{g}/{kind}/{self.items[key][0]}'
        return f'{prefix}functional/groups/{nav.slug(self.groups[g]["instance"])}/{kind}/{nav.slug(name)}.html'

    def results(self, site: bool) -> str:
        counts = Counter(self.snapshot['tests'])
        total = len(self.cases)
        target = 'cases/index.html' if site else '#cases'
        if not total:
            return ''
        passed = counts['PASS']
        known = total - counts['UNKNOWN']
        metric = (nav.ring('Pass rate', 100 * passed / known, f'{passed} / {known} passed')
                  if known else '<p class="metric">Outcomes unavailable</p>')
        # Show one example per identical diagnostic, never infer a shared root cause.
        examples = {}
        occurrences = Counter()
        for i, case in enumerate(self.cases):
            status = case['status']
            if status in ('ERROR', 'FAIL', 'UNCERTAIN', 'XPASS'):
                key = (status, str(case.get('detail') or '') or i)
                examples.setdefault(key, i)
                occurrences[key] += 1
        issues = []
        for key in sorted(examples, key=lambda k: (_OUTCOMES.index(k[0]), -occurrences[k]))[:3]:
            i = examples[key]
            href = f'cases/{i}.html' if site else f'#case-{i}'
            nodeid = escape(self.cases[i]['nodeid'])
            if occurrences[key] > 1:
                message = escape(key[1])
                issues.append(f'<li>{badge(key[0])} · {occurrences[key]} cases with the same message'
                              f'<div class="diagnostic" title="{message}">{message}</div>'
                              f'<a href="{href}" title="{nodeid}">View example</a></li>')
            else:
                issues.append(f'<li>{badge(key[0])} <a href="{href}">{nodeid}</a></li>')
        highlights = '<ul class="highlights">' + ''.join(issues) + '</ul>' if issues else ''
        base = target + ('#' if site else '?')
        legend = ''.join(f'<a href="{base}status={s}">{badge(s)} {counts[s]}</a>' for s in _OUTCOMES if counts[s])
        bars = _bar([(counts[s], _tone(s)) for s in _OUTCOMES])
        passed_checks = sum(c['passed'] for case in self.cases for c in case.get('checks', ()))
        failed_checks = sum(c['failed'] for case in self.cases for c in case.get('checks', ()))
        plan = 'functional/plan.html' if site else '#plan'
        checks = ''
        if passed_checks or failed_checks:
            checks = (f'<div class="measure"><a href="{plan}">Recorded checks</a>'
                      f'<span>{passed_checks:,} passed · {failed_checks:,} failed</span></div>'
                      + _bar([(passed_checks, 'good'), (failed_checks, 'bad')]))
        return (f'{metric}<strong>Test outcomes</strong>{bars}<div class="legend">{legend}</div>{highlights}{checks}'
                f'<a class="action primary" href="{target}">Browse test cases</a>')

    def point_summary(self, site: bool) -> str:
        target = 'functional/points.html' if site else '#points'
        rows = [nav.measure('Passing-only coverage', pct(self.passing), self.passing)]
        for kind, title in (('points', 'Coverpoints'), ('crosses', 'Crosses')):
            met, total = self.met[kind], self.totals[kind]
            if total:
                rows.append(nav.measure(title, f'{met} / {total} goals met', 100 * met / total))
        return ''.join(rows) + f'<a class="action" href="{target}">By function</a>' if self.items else ''

    def directory(self, site: bool) -> str:
        if not self.cases:
            return '<p>No test cases identified. Run with <code>toffee run</code> to collect results.</p>'
        rows = []
        statuses = set()
        lookup = '../functional/matrix.html#' if site else '#matrix?'
        for index, case in enumerate(self.cases):
            status = case['status']
            statuses.add(status)
            detail = str(case.get('detail', ''))
            duration = f"{float(case['duration']):.3f} s" if 'duration' in case else '—'
            points = len({key for key, _ in self.by_case[index]})
            covered = f'<a href="{lookup}case={index}" title="Look up covered items">{points}</a>' if points else '0'
            href = f'{index}.html' if site else f'#case-{index}'
            rows.append((status, f"{case['nodeid']} {status} {detail}",
                         f'<th scope="row"><a href="{href}">{escape(case["nodeid"])}</a></th>'
                         f'<td>{badge(status)}</td><td>{duration}</td><td>{covered}</td>'
                         f'<td>{len(self.by_case[index])}</td><td>{self.unique[index]}</td><td>{escape(detail)}</td>'))
        rows.sort(key=lambda row: (_OUTCOMES.index(row[0]), row[1]))
        note = ('<p class="muted">UNKNOWN: no pytest outcome was recorded for this source.</p>'
                if 'UNKNOWN' in statuses else '')
        return note + nav.paged_table('Search test cases', ('Case', 'Result', 'Duration', 'Items hit', 'Bins hit', 'Unique bins', 'Details'),
                                      rows, key='cases', outcomes=[s for s in _OUTCOMES if s in statuses])

    def points(self, site: bool, *, preview=False) -> str:
        rows = []
        prefix = ('' if preview else '../') if site else None
        matrix = 'matrix.html#' if site else '#matrix?'
        for key, (_, item) in self.items.items():
            g, kind, name = key
            instance = self.groups[g]['instance']
            href = self.item_href(key, prefix)
            label = 'Point' if kind == 'points' else 'Cross'
            evidence = self.analysis[key]
            state = evidence.status
            attention = evidence.needs_attention
            tone = 'bad' if state in ('Illegal hits', 'Goal not met', 'Incomplete') else (
                'good' if state == 'PASS-supported' else 'warn')
            counts = Counter(self.cases[i]['status'] for i in self.by_item[key])
            cells = []
            for status, n in (('all', sum(counts.values())), ('PASS', counts['PASS']),
                              ('failed', counts['FAIL'] + counts['ERROR'])):
                if n and not preview:
                    cells.append(f'<td><a href="{matrix}item={self.item_ids[key]}&amp;status={status}" '
                                 f'title="Look up contributing tests">{n}</a></td>')
                else:
                    cells.append(f'<td>{n}</td>')
            rows.append(('gap' if attention else '', f'{instance} {name} {label} {state}',
                         f'<th scope="row"><a href="{href}">{escape(name)}</a>'
                         f'<div class="muted">{escape(instance)} · {label}</div></th>'
                         f'<td>{pct(item["coverage"])} / {pct(item["goal"])}{nav.progress(item["coverage"])}</td>'
                         f'<td>{pct(evidence.passing)}{nav.progress(evidence.passing)}</td>'
                         + ''.join(cells) + f'<td>{evidence.unhit}</td><td class="{tone}">{state}</td>'))
        rows.sort(key=lambda row: (not row[0], row[1]))
        if not rows:
            return '' if preview else '<p>No functional coverage input.</p>'
        heading = '<h2>Functional verification</h2>' if preview else ''
        if preview:
            rows = rows[:6]
        return heading + nav.paged_table('Search points & crosses', ('Function / item', 'Observed / goal', 'PASS only',
            'Cases', 'PASS', 'Fail / error', 'Unhit', 'Evidence'), rows, key='preview' if preview else 'all-points', show_all=True,
            static=preview)

    def case_page(self, index: int) -> str:
        case = self.cases[index]
        parts = ['<p><a href="index.html">← All test cases</a></p>', badge(case['status']),
                 f'<p>{escape(str(case.get("detail", "")))}</p>', check_details(case)]
        if self.by_case[index]:
            parts.append(f'<p><a href="../functional/matrix.html#case={index}">Look up covered items</a> · '
                         f'{self.unique[index]} unique bins</p>')
        parts.append('<h2>Observed bins</h2>')
        rows = []
        for ((g, kind, name), bin_id), count in self.by_case[index].items():
            instance = self.groups[g]['instance']
            href = self.item_href((g, kind, name), '../')
            unique = 'Unique' if self.analysis[g, kind, name].bins[bin_id].count == count else ''
            label = 'Point' if kind == 'points' else 'Cross'
            rows.append(('', f'{instance} {name} {bin_id}',
                         f'<th scope="row"><a href="{href}">{escape(name)}</a></th><td>{escape(instance)}</td>'
                         f'<td>{label}</td><td><a href="{href}#bin={quote(bin_id, safe="")}">{escape(bin_id)}</a></td>'
                         f'<td>{count}</td><td>{unique}</td>'))
        parts.append(nav.paged_table('Search contributions', ('Name', 'Covergroup', 'Type', 'Bin', 'Hits', 'Contribution'), rows)
                     if rows else '<p>No linked normal-bin hits.</p>')
        return ''.join(parts)

    def case_link(self, index: int) -> str:
        case = self.cases[index]
        return f'<a href="../../../../cases/{index}.html">{escape(case["nodeid"])}</a> {badge(case["status"])}'

    def contributors(self, key) -> str:
        rows = []
        for index, bins in self.by_item[key].items():
            case = self.cases[index]
            names = ', '.join(bins)
            preview = names if len(bins) <= 5 else ', '.join(list(bins)[:5]) + f' … (+{len(bins) - 5})'
            rows.append((case['status'], f'{case["nodeid"]} {case["status"]} {names}',
                         f'<th scope="row">{self.case_link(index)}</th><td>{escape(preview)}</td><td>{sum(bins.values())}</td>'))
        statuses = {row[0] for row in rows}
        body = nav.paged_table('Search cases or bins', ('Test case', 'Bins hit', 'Hits'), rows, key='contributors',
                               outcomes=[s for s in _OUTCOMES if s in statuses]) if rows else (
                                   '<p class="muted">No linked normal-bin hits.</p>')
        lookup = (f'<p><a href="../../../../functional/matrix.html#item={self.item_ids[key]}">'
                  'Look up contributing tests</a></p>') if rows else ''
        return f'<h2>Contributing test cases</h2>{lookup}{body}<h2>Bins</h2>'

    def detail_evidence(self):
        rows = []
        for key, (index, _) in self.items.items():
            g, kind, _ = key
            result = self.analysis[key]
            bins = {identity: [row.passed, row.state, row.required, row.name] for identity, row in result.bins.items()}
            rows.append(dict(group=g, kind=kind, index=index, passing=result.passing,
                             gap=result.needs_attention, bins=bins))
        return rows

    def issues(self, site):
        rows = []
        counts = Counter()
        for key, result in self.analysis.items():
            g, kind, name = key
            label = f'{self.groups[g]["instance"]} · {name}'
            href = self.item_href(key, '../' if site else None)
            for identity, b in result.bins.items():
                if b.state == 'PASS-supported':
                    continue
                counts[b.state] += 1
                passed = str(b.passed) if b.passed is not None else '—'
                target = href + ('#' if site else '?') + 'bin=' + quote(identity, safe='')
                rows.append((b.state, f'{label} {b.name} {identity} {b.state}',
                             f'<th scope="row"><a href="{href}">{escape(label)}</a></th>'
                             f'<td><a href="{target}">{escape(b.name)}</a></td><td>{b.count}</td><td>{passed}</td>'
                             f'<td>{b.required}</td><td>{b.state}</td>'))
        base = 'functional/gaps.html#' if site else '#gaps?'
        tests = 'cases/index.html#' if site else '#cases?'
        links = []
        for status in _OUTCOMES:
            n = self.snapshot['tests'].get(status, 0)
            if status in ('FAIL', 'ERROR', 'UNCERTAIN', 'XPASS') and n:
                links.append(f'<a href="{tests}status={status}">{n} {status}</a>')
        for status in ('Failed only', 'Non-PASS dependent', 'Partial', 'Unhit', 'Unknown'):
            if counts[status]:
                value = status.replace(' ', '%20')
                unit = 'bin' if counts[status] == 1 else 'bins'
                links.append(f'<a href="{base}status={value}">{counts[status]} {unit} · {status}</a>')
        if any(not group['covered'] for group in self.groups):
            target = 'functional/index.html' if site else '#functional'
            links.append(f'<a href="{target}">Review covergroups</a>')
        queue = ('<section class="attention"><h2>Needs attention</h2>' + ''.join(links) + '</section>') if links else ''
        detail = nav.paged_table('Search bins', ('Function / item', 'Bin', 'Observed', 'PASS hits', 'Required', 'Evidence'),
                                 rows, key='issues', outcomes=sorted(counts)) if rows else '<p>No bin gaps recorded.</p>'
        return queue, detail

    def _site_matrix_data(self):
        tests = [[case['nodeid'], case['status'], f'../cases/{i}.html']
                 for i, case in enumerate(self.cases)]
        rows = []
        # Deep links from points() use the report's item order. Schema order
        # is canonicalized for hashing and can differ from declaration order.
        for key in self.items:
            result = self.analysis[key]
            g, kind, name = key
            cells = {}
            for i, bins in self.by_item[key].items():
                values = []
                for identity, n in bins.items():
                    b = result.bins[identity]
                    unique = len(self.by_bin[key, identity]) == 1 and b.count == n
                    values.append([b.name, n, b.count, b.required, unique, b.state, b.passed, identity])
                cells[i] = values
            rows.append(dict(group=self.groups[g]['instance'], name=name, kind=kind, gap=result.needs_attention,
                             href=self.item_href(key, '../'), cells=cells))
        return nav.script_json([tests, rows])

    def matrix(self, site):
        # The single-file report already holds the test and bin evidence. Only
        # the separate lookup page in a static site needs its own input data.
        data = (f'<script type="application/json" data-cells>{self._site_matrix_data()}</script>' if site else '')
        cases = '../cases/index.html' if site else '#cases'
        points = 'points.html' if site else '#points'
        return (f'<div data-matrix><p data-prompt>Choose an item count in <a href="{cases}">By test</a> '
                f'or a test count in <a href="{points}">By function</a> to look up contributions in this run.</p>'
                '<div data-lookup hidden><p data-selection></p>'
                '<p>Cells count distinct normal bins hit. Select a cell for thresholds and evidence. '
                'Color indicates the test verdict.</p>'
                '<div class="filter-bar"><label>Function <input type="search" data-function></label>'
                '<label>Test <input type="search" data-test></label><label>Result <select data-result>'
                '<option value="all">All</option><option value="failed">Fail / error</option>'
                + ''.join(f'<option>{s}</option>' for s in _OUTCOMES if s in self.snapshot['tests']) +
                '</select></label><label><input type="checkbox" data-gap> Needs attention</label>'
                '<label><input type="checkbox" data-unique> Unique only</label>'
                '<label><input type="checkbox" data-groups> Group by covergroup</label>'
                '<label><input type="checkbox" data-files> Group by test file</label>'
                '<button type="button" data-clear>Reset filters</button></div>'
                '<div class="pager" data-matrix-pages></div><div class="table-scroll"><table></table></div>'
                '<dialog class="drawer" aria-label="Hit evidence"><form method="dialog"><button>Close</button></form><div></div></dialog>'
                f'{data}</div><noscript>Enable JavaScript for coverage lookup.</noscript></div>')

    def plan(self, plan, site):
        items = {(self.groups[g]['instance'], kind, name): (g, kind, name) for g, kind, name in self.items}
        test_ids = defaultdict(list)
        checks = defaultdict(list)
        for i, case in enumerate(self.cases):
            test_ids[case['nodeid']].append(i)
            for check in case.get('checks', ()):
                checks[check['name']].append((i, check))

        def test_link(i):
            href = f'../cases/{i}.html' if site else f'#case-{i}'
            return f'<a href="{href}">{escape(self.cases[i]["nodeid"])}</a> {badge(self.cases[i]["status"])}'

        def check_totals(entries):
            passed = sum(c['passed'] for _, c in entries)
            failed = sum(c['failed'] for _, c in entries)
            return f'{passed} passed / {failed} failed'

        def test_list(links):
            if len(links) <= 1:
                return links[0] if links else '—'
            return (f'<details><summary>{len(links)} tests</summary>'
                    f'<div class="plan-list">{"<br>".join(links)}</div></details>')

        check_rows = []
        for name, entries in checks.items():
            for i, check in entries:
                check_rows.append(('gap' if check['failed'] else '', f'{name} {self.cases[i]["nodeid"]}',
                                   f'<th scope="row">{escape(name)}</th><td>{test_link(i)}</td>'
                                   f'<td>{check["passed"]}</td><td>{check["failed"]}</td>'
                                   f'<td>{escape(check.get("message", ""))}</td>'))
        check_table = ('<h2>Recorded checks</h2>' + nav.paged_table('Search checks',
            ('Name', 'Case', 'Passed', 'Failed', 'First failure'), check_rows, key='checks')) if check_rows else ''
        if not plan:
            return '<p>No verification plan supplied. Use <code>--verification-plan</code> to link requirements.</p>' + check_table

        rows = []
        for req in plan['requirements']:
            refs = []
            planned = []
            observed = set()
            evidence = []
            issue = not req.get('coverage')
            for ref in req.get('coverage', []):
                kind = 'points' if 'point' in ref else 'crosses'
                name = ref.get('point', ref.get('cross'))
                label = escape(f'{ref["group"]} · {name}')
                key = items.get((ref['group'], kind, name))
                if key is None:
                    refs.append(f'{label} · Unmeasured')
                    issue = True
                    continue
                bins = self.analysis[key].bins
                selected = set(ref.get('bins') or bins)
                matched = selected.intersection(bins)
                met = sum(bins[b].count >= bins[b].required for b in matched)
                unknown = len(selected) - len(matched)
                missing = f' · {unknown} unmeasured' if unknown else ''
                supported = sum(bins[b].state == 'PASS-supported' for b in matched)
                issue |= bool(unknown or supported != len(matched) or not self.groups[key[0]].get('collection_complete', True))
                href = self.item_href(key, '../' if site else None)
                passed = '—' if any(bins[b].passed is None for b in matched) else str(supported)
                refs.append(f'<a href="{href}">{label}</a> · {met}/{len(matched)} bins at threshold · PASS only {passed}{missing}')
                for b in matched:
                    observed.update(self.by_bin.get((key, b), {}))
            for name in req.get('tests', []):
                if not test_ids[name]:
                    planned.append(f'{escape(name)} · Not run')
                    issue = True
                for i in test_ids[name]:
                    planned.append(test_link(i))
                    issue |= self.cases[i]['status'] != 'PASS'
            related = observed | {i for name in req.get('tests', []) for i in test_ids[name]}
            for name in req.get('checks', []):
                entries = [(i, c) for i, c in checks[name] if not (req.get('coverage') or req.get('tests')) or i in related]
                if not entries:
                    evidence.append(f'<div>{escape(name)} · No evidence</div>')
                    issue = True
                    continue
                detail = '<br>'.join(f'{test_link(i)} · {check_totals([(i, c)])}' for i, c in entries)
                evidence.append(f'<details><summary>{escape(name)} · {check_totals(entries)}</summary>'
                                f'<div class="plan-list">{detail}</div></details>')
                issue |= any(c['failed'] for _, c in entries)
            title = str(req.get('title', ''))
            desc = str(req.get('description', ''))
            cells = ['<br>'.join(refs) or 'Unmeasured', test_list(planned),
                     test_list([test_link(i) for i in sorted(observed)]), ''.join(evidence) or '—']
            rows.append(('gap' if issue else '', f'{req["id"]} {title} {desc}',
                         f'<th scope="row">{escape(req["id"])} · {escape(title)}<div class="muted">{escape(desc)}</div></th>'
                         + ''.join(f'<td>{cell}</td>' for cell in cells)))
        return ('<p>Planned tests express intent. Observed tests contributed hits. Check results are independent.</p>'
                + nav.paged_table('Search requirements', ('Requirement', 'Coverage model', 'Planned tests',
                                  'Observed tests', 'Checks'), rows, key='plan', show_all=True) + check_table)
