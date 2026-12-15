"""Derive verification evidence without changing the coverage database or pytest verdicts."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from ._report_navigation import functional_bins


@dataclass(frozen=True)
class BinEvidence:
    name: str
    count: int
    required: int
    passed: int | None
    state: str


@dataclass(frozen=True)
class ItemEvidence:
    bins: dict[str, BinEvidence]
    passing: float | None
    status: str
    illegal: bool
    unhit: int

    @property
    def needs_attention(self) -> bool:
        return self.status != 'PASS-supported' or any(b.count < b.required for b in self.bins.values())


def analyze(trace):
    """Reapply thresholds per bin, then item weights per group and equal group weights."""
    results = {}
    unique = Counter()
    groups = []
    has_verdicts = any(case['status'] != 'UNKNOWN' for case in trace.cases)
    for g, group in enumerate(trace.groups):
        weighted = weight = 0
        complete = group.get('collection_complete', True) and has_verdicts
        for kind in ('points', 'crosses'):
            for definition in group['schema'].get(kind, ()):
                key = g, kind, definition['name']
                _, item = trace.items[key]
                bins = {}
                illegal = False
                for label, category, hits, threshold, _, identity in functional_bins(
                        item, definition, 'point' if kind == 'points' else 'cross'):
                    if category != 'normal':
                        illegal |= category == 'illegal' and hits > 0
                        continue
                    sources = trace.by_bin.get((key, identity), {})
                    known = sum(sources.values()) == hits
                    if known and len(sources) == 1:
                        unique[next(iter(sources))] += 1
                    known &= has_verdicts and all(trace.cases[i]['status'] != 'UNKNOWN' for i in sources)
                    passed = sum(n for i, n in sources.items() if trace.cases[i]['status'] == 'PASS') if known else None
                    if not hits:
                        state = 'Unhit'
                    elif hits < threshold:
                        state = 'Partial'
                    elif passed is None:
                        state = 'Unknown'
                    elif passed >= threshold:
                        state = 'PASS-supported'
                    elif all(trace.cases[i]['status'] in ('FAIL', 'ERROR') for i in sources):
                        state = 'Failed only'
                    else:
                        state = 'Non-PASS dependent'
                    bins[identity] = BinEvidence(label, hits, threshold, passed, state)
                passing = None
                if (group.get('collection_complete', True) and bins
                        and all(b.passed is not None for b in bins.values())):
                    passing = 100 * sum(b.passed >= b.required for b in bins.values()) / len(bins)
                if definition['weight']:
                    weight += definition['weight']
                    if passing is None:
                        complete = False
                    else:
                        weighted += definition['weight'] * passing
                if illegal:
                    state = 'Illegal hits'
                elif not group.get('collection_complete', True):
                    state = 'Incomplete'
                elif not item['goal_met']:
                    state = 'Goal not met'
                elif passing is None:
                    state = 'Unknown'
                elif passing + 1e-12 < item['goal']:
                    state = 'Non-PASS dependent'
                else:
                    state = 'PASS-supported'
                results[key] = ItemEvidence(bins, passing, state, illegal, sum(not b.count for b in bins.values()))
        groups.append(weighted / weight if complete and weight else None)
    overall = sum(groups) / len(groups) if groups and None not in groups else None
    return results, unique, overall


def summary(trace):
    """Describe the current execution and the coverage model it measured."""
    schema = sorted((g['instance'], g['schema_digest'], g.get('sampling_contract')) for g in trace.groups)
    return dict(scope=sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest(),
                tests=dict(Counter(case['status'] for case in trace.cases)),
                observed=trace.functional['coverage'] if schema else None,
                passing=trace.passing, unhit=sum(row.unhit for row in trace.analysis.values()) if schema else None,
                complete=all(g.get('collection_complete', True) for g in trace.groups))


def read_plan(path):
    if path is None:
        return None
    plan = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(plan, dict) or not isinstance(plan.get('requirements'), list):
        raise ValueError('verification plan requires a requirements list')
    seen = set()
    for req in plan['requirements']:
        if (not isinstance(req, dict) or not isinstance(req.get('id'), str) or not req['id'].strip()
                or req['id'] in seen):
            raise ValueError('verification requirements need unique nonempty IDs')
        seen.add(req['id'])
        for field in ('tests', 'checks'):
            entries = req.get(field, [])
            if not isinstance(entries, list) or not all(isinstance(s, str) and s for s in entries):
                raise ValueError(f'expected a list of {field} for {req["id"]}')
        if not isinstance(req.get('coverage', []), list):
            raise ValueError(f'expected a list of coverage bindings for {req["id"]}')
        for ref in req.get('coverage', []):
            if (not isinstance(ref, dict) or not isinstance(ref.get('group'), str)
                    or ('point' in ref) == ('cross' in ref)
                    or not isinstance(ref.get('point', ref.get('cross')), str)
                    or not isinstance(ref.get('bins', []), list)
                    or not all(isinstance(b, str) for b in ref.get('bins', []))):
                raise ValueError(f'invalid coverage binding for {req["id"]}')
    return plan
