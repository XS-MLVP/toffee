from __future__ import annotations

import json

import pytest

from .test_execution import run_cli


TESTS = '''
import pytest
from toffee import Bin, CoverGroupDef, CoverPointDef, Scoreboard

definition = CoverGroupDef('bus', (CoverPointDef('ready', {'yes': Bin.values(1, at_least=2)}),))

@pytest.mark.parametrize('value', [0, 1])
def test_data(value, toffee_assert):
    group = definition.instantiate('bus0')
    group.sample({'ready': 1})
    toffee_assert('ready on time', True)
    Scoreboard('read data').check(expected=0, actual=value)

def test_count(toffee_assert):
    toffee_assert('count limit', False, 'overflow <limit>')
'''


@pytest.mark.parametrize('workers', [1, 2])
def test_check_evidence_planned_and_observed_in_one_execution(tmp_path, workers):
    plan = tmp_path / 'plan.json'
    plan.write_text(json.dumps({'requirements': [dict(id='R1', tests=['test_user.py::test_data[0]'],
        coverage=[{'group': 'bus0', 'point': 'ready'}], checks=['ready on time', 'read data', 'count limit'])]}))
    output, _ = run_cli(tmp_path, TESTS, workers=workers, expected=1, options=(
        '--verification-plan', str(plan), '--export-coverage-json'))
    report = (output / 'coverage.html').read_text()
    assert '1/1 bins at threshold · PASS only 0' in report
    assert '3 passed · 2 failed' in report and '<summary>2 tests</summary>' in report
    assert 'overflow &lt;limit&gt;' in report and 'overflow <limit>' not in report
    data = json.loads((output / 'functional-coverage.json').read_text())
    checks = {row['nodeid']: row['checks'] for row in data['test_cases']}
    assert checks['test_user.py::test_count'] == [dict(name='count limit', passed=0, failed=1, message='overflow <limit>')]
    for i in range(2):
        ready, compare = checks[f'test_user.py::test_data[{i}]']
        assert ready['passed'] == 1 and ready['name'] == 'ready on time'
        assert compare['name'] == 'read data' and compare['passed'] == 1-i and compare['failed'] == i
    snapshot = json.loads((output / 'manifest.json').read_text())['verification']
    assert snapshot['observed'] == 100 and snapshot['passing'] == 0
    assert snapshot['tests'] == {'PASS': 1, 'FAIL': 2}
