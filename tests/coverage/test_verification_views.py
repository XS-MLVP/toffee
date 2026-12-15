"""Verification views keep run attribution, thresholds and independent checks intact."""
import json
import re
import shutil
import subprocess

import pytest

from toffee import Bin, CoverGroupDef, CoverPointDef, CrossDef, CoverageDatabase
from toffee.coverage._report_cases import Trace
from toffee.coverage.rtl import from_verilator_dat
from toffee.coverage_report import main


def make_data():
    definition = CoverGroupDef('sample', (
        CoverPointDef('op', {'read': Bin.values(0), 'write': Bin.values(1), 'skip': Bin.ignore(Bin.values(2))}, weight=3),
        CoverPointDef('slot', {'low': Bin.values(0), 'high': Bin.values(1, at_least=3)}, weight=1),
    ), (CrossDef('pair', ('op', 'slot'), weight=0),))
    group = definition.instantiate('dut')
    origin = group.report()['active_origin']
    cases = []
    for verdict, op, slot, n in [('PASS', 0, 0, 1), ('PASS', 0, 1, 1), ('FAIL', 1, 1, 2)]:
        for _ in range(n):
            group.sample(dict(op=op, slot=slot))
        case = dict(nodeid=f'case<&{len(cases)}', status=verdict, hits=[])
        for kind in ['points', 'crosses']:
            for item in group.report()[kind]:
                name = ['read', 'write'][op] if item['name'] == 'op' else ['low', 'high'][slot]
                if kind == 'crosses':
                    name = next(b['id'] for b in item['bins'] if b['tuple'] == [['read','write'][op], ['low','high'][slot]])
                case['hits'].append([origin, kind, item['name'], name, n])
        cases.append(case)
    return CoverageDatabase([group]).report(), cases


def test_pass_only_recomputes_thresholds_weights_and_cross_coverage():
    data, cases = make_data()
    trace = Trace(data, cases)
    assert trace.snapshot['observed'] == 100 and trace.passing == 50
    assert trace.analysis[0, 'points', 'slot'].bins['high'].state == 'Non-PASS dependent'
    assert trace.analysis[0, 'points', 'op'].bins['write'].state == 'Failed only'
    assert trace.analysis[0, 'crosses', 'pair'].passing == 50
    assert trace.snapshot['unhit'] == 1 and trace.unique == {0: 2, 1: 1, 2: 2}
    cases[1]['status'] = 'FAIL'
    cases[2]['status'] = 'PASS'
    assert Trace(data, cases).passing == 87.5  # op contributes 3/4, slot contributes 1/8.
    cases[1]['status'] = 'PASS'
    cases[2]['status'] = 'PASS'
    assert Trace(data, cases).passing == 100
    cases[2]['status'] = 'UNKNOWN'
    assert Trace(data, cases).passing is None
    assert Trace(data, cases[:2]).passing is None
    with pytest.raises(ValueError, match='exceeds coverage evidence'):
        Trace(data, cases + cases[:1])


def test_lookup_and_verification_plan_link_only_observed_contributions(tmp_path):
    data, cases = make_data()
    data['test_cases'] = cases
    source = tmp_path / 'coverage.json'
    source.write_text(json.dumps(data))
    plan = tmp_path / 'plan.json'
    plan.write_text(json.dumps(dict(requirements=[dict(id='RW<script>', tests=['future'],
        coverage=[dict(group='dut', point='op', bins=['write'])]), dict(id='unplanned')])))
    site, single = tmp_path / 'site', tmp_path / 'report.html'
    main(['--functional', str(source), '--verification-plan', str(plan), '--output', str(single), '--site', str(site)])
    lookup = (site / 'functional/matrix.html').read_text()
    tests, rows = json.loads(re.search(r'data-cells>(.*?)</script>', lookup)[1])
    assert tests[2][:2] == ['case<&2', 'FAIL']
    assert rows[0]['cells']['2'] == [['write', 2, 2, 1, True, 'Failed only', 0, 'write']]
    assert 'case<&2' not in lookup
    assert 'matrix.html#item=0&amp;status=failed' in (site / 'functional/points.html').read_text()
    assert 'matrix.html#case=2' in (site / 'cases/index.html').read_text()
    html = single.read_text()
    assert '#matrix?case=2' in html and '#matrix?item=0&amp;status=failed' in html
    assert 'data-cells>' not in html and 'case<&2' not in html
    for path in (single, site / 'index.html'):
        text = path.read_text()
        assert 'data-view="matrix"' not in text and 'Coverage matrix' not in text
        assert 'Passing-only coverage' in text and '50.00%' in text
        assert 'status=Failed%20only' in text and 'status=Non-PASS%20dependent' in text
    view = (site / 'functional/plan.html').read_text()
    assert 'RW&lt;script&gt;' in view and 'future · Not run' in view and 'Unmeasured' in view
    assert 'cases/2.html' in view and 'cases/0.html' not in view
    with pytest.raises(SystemExit):
        main(['--functional', str(source), '--verification-plan', str(plan), '--output', str(plan)])


def test_report_does_not_pool_verdicts_from_separate_executions(tmp_path, capsys):
    args = []
    for i in range(2):
        data, cases = make_data()
        source = tmp_path / f'run-{i}.json'
        source.write_text(json.dumps(dict(data, test_cases=cases)))
        args.extend(['--functional', str(source)])
    output = tmp_path / 'report.html'
    with pytest.raises(SystemExit) as error:
        main([*args, '--output', str(output)])
    assert error.value.code == 2 and 'one execution' in capsys.readouterr().err
    assert not output.exists()


def test_overview_repeated_diagnostics_do_not_hide_other_failures():
    cases = [dict(nodeid=f'reset[{i}]', status='FAIL', detail='timeout <reset>', hits=[]) for i in range(60)]
    cases += [dict(nodeid='other', status='FAIL', detail='missing data', hits=[]),
              dict(nodeid='setup', status='ERROR', detail='timeout <reset>', hits=[])]
    trace = Trace(None, cases)
    overview = trace.results(False)
    assert '60 cases with the same message' in overview and 'timeout &lt;reset&gt;' in overview
    assert 'timeout <reset>' not in overview and 'other' in overview and 'setup' in overview
    assert trace.snapshot['tests'] == {'FAIL': 61, 'ERROR': 1}


def test_verilator_native_summary_keeps_raw_types_separate_from_source_spans(tmp_path):
    path = tmp_path / 'native.dat'
    path.write_bytes(b"# SystemC::Coverage-3\n"
                     b"C '\x01f\x02a.sv\x01l\x021\x01t\x02line\x01S\x021-4' 1\n"
                     b"C '\x01f\x02a.sv\x01l\x025\x01t\x02line' 0\n"
                     b"C '\x01f\x02a.sv\x01l\x022\x01page\x02v_toggle/Foo' 3\n"
                     b"C '\x01f\x02a.sv\x01l\x022\x01t\x02branch' 1\n")
    data = from_verilator_dat(path, name='native')
    assert data['native_summary'] == {'line': {'covered': 1, 'total': 2}, 'branch': {'covered': 1, 'total': 1},
                                      'point': {'covered': 1, 'total': 1}}
    assert data['metrics']['line']['covered'] == 4 and data['metrics']['line']['total'] == 5
    assert data['metrics']['toggle']['covered'] == 1
    if tool := shutil.which('verilator_coverage'):
        proc = subprocess.run([tool, '--report', 'summary', str(path)], capture_output=True, text=True)
        if not proc.returncode and 'Coverage Summary:' in proc.stdout:
            counts = {k: dict(covered=int(c), total=int(n)) for k, c, n in re.findall(
                r'(\w+)\s*:\s*[\d.]+%\s*\(\s*(\d+)/\s*(\d+)\)', proc.stdout) if int(n)}
            assert counts == data['native_summary']
