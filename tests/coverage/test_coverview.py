from base64 import b64decode
from io import BytesIO
import json
import re
from zipfile import ZipFile

import pytest

from toffee.coverage_report import main


def _dat(path, points):
    with path.open('w', encoding='utf-8') as stream:
        stream.write('# SystemC::Coverage-3\n')
        for fields, hits in points:
            key = ''.join(f'\x01{name}\x02{value}' for name, value in fields.items())
            stream.write(f"C '{key}' {hits}\n")
    return path


def _bundle(path):
    payload = re.search(r'let embeddedZipArchive = "([^"]+)";', path.read_text())[1]
    return ZipFile(BytesIO(b64decode(payload)))


def test_cli_builds_coverview_from_dat_without_genhtml(tmp_path):
    source = tmp_path / 'checkout'
    source.mkdir()
    (source / 'rtl').mkdir()
    (source / 'rtl' / 'unit file.sv').write_text('module unit;\nlogic ready;\nlogic enabled;\nendmodule\n')
    file = '/ci/work/rtl/unit file.sv'
    dat = _dat(tmp_path / 'coverage.dat', [
        ({'f': file, 'l': 1, 'S': '1-2', 'page': 'v_line/unit'}, 4),
        ({'f': file, 'l': 2, 'S': '2-3', 't': 'line'}, 0),
        ({'f': file, 'l': 2, 'page': 'v_toggle/unit', 'o': 'ready,1->0', 'n': 1}, 0),
        ({'f': file, 'l': 2, 'page': 'v_toggle/unit', 'o': 'ready,1->0', 'n': 2}, 3),
        ({'f': file, 'l': 2, 'S': '4', 't': 'branch', 'o': 'else'}, 1),
        ({'f': file, 'l': 2, 't': 'fsm_state', 'o': 'IDLE'}, 0),
        ({'f': file, 'l': 2, 't': 'fsm_arc', 'o': 'RESET->IDLE'}, 1),
        ({'f': '/ci/work/missing.sv', 'l': 4, 't': 'line'}, 0),
        ({'t': 'toggle', 'o': 'unmapped'}, 1),
    ])
    site, summary = tmp_path / 'site', tmp_path / 'rtl.json'
    assert main(['--verilator-dat', f'Unit={dat}', '--rtl-output', str(summary), '--site', str(site),
                 '--coverview-source-map', f'/ci/work={source}']) == 0
    point, = (site / 'line/coverview').glob('*.html')
    index = (site / 'line/index.html').read_text()
    assert f'coverview/{point.name}#/rtl%2Funit%20file.sv?L=3' in index
    assert '1 of 2 files with source text' in index
    assert 'Points omitted because they have no source location: 1' in index
    metrics = json.loads(summary.read_text())['datasets'][0]['metrics']
    assert (metrics['line']['covered'], metrics['line']['total']) == (3, 5)
    viewer = point.read_text()
    assert 'Toffee modified this HTML' in viewer and '← Back to Toffee RTL coverage' in viewer
    assert 'Apache License' in viewer and 'Stanford Javascript Crypto Library' in viewer
    with _bundle(point) as bundle:
        files = json.loads(bundle.read('config.json'))['datasets']['Verilator']
        assert files == {kind: [f'{kind}.info'] for kind in ('line', 'branch', 'toggle', 'fsm_state', 'fsm_arc')}
        data = bundle.read('line.info').decode()
        assert 'SF:rtl/unit file.sv\nDA:1,4\nDA:2,4\nDA:3,0\nDA:4,1\nend_of_record\n' in data
        assert 'SF:missing.sv\nDA:4,0\n' in data and 'BRDA:' not in data
        assert 'BRDA:2,0,ready，1->0,0\nBRDA:2,1,ready，1->0,3' in bundle.read('toggle.info').decode()
        assert b'BRDA:2,0,else,1\n' in bundle.read('branch.info')
        assert b'DA:' not in bundle.read('branch.info').replace(b'BRDA:', b'')
        assert b'### FILE: rtl/unit file.sv\nmodule unit;' in bundle.read('sources.txt')
        assert b'### FILE: missing.sv' not in bundle.read('sources.txt')


def test_coverview_source_root_does_not_follow_links_outside_it(tmp_path):
    source = tmp_path / 'src'
    source.mkdir()
    outside = tmp_path / 'other.sv'
    outside.write_text('module outside; endmodule\n')
    (source / 'alias.sv').symlink_to(outside)
    dat = _dat(tmp_path / 'coverage.dat', [({'f': 'alias.sv', 'l': 1, 't': 'line'}, 0)])
    site = tmp_path / 'report'
    assert main(['--verilator-dat', f'Unit={dat}', '--site', str(site),
                 '--coverview-source-root', str(source)]) == 0
    page, = (site / 'line/coverview').glob('*.html')
    with _bundle(page) as bundle:
        assert b'module outside' not in bundle.read('sources.txt')
        assert b'SF:alias.sv\nDA:1,0' in bundle.read('line.info')
    assert '0 of 1 files with source text' in (site / 'line/index.html').read_text()


def test_coverview_rejects_source_inside_site_before_replacing_it(tmp_path, capsys):
    dat = _dat(tmp_path / 'coverage.dat', [({'f': 'dut.sv', 'l': 1, 't': 'line'}, 0)])
    site = tmp_path / 'report'
    base = ['--verilator-dat', f'Unit={dat}', '--site', str(site)]
    assert main(base) == 0
    index = site / 'index.html'
    old = index.read_text()
    with pytest.raises(SystemExit) as caught:
        main([*base, '--coverview-source-root', str(site)])
    assert caught.value.code == 2 and 'outside the generated site directory' in capsys.readouterr().err
    assert index.read_text() == old


def test_lcov_coverview_import_uses_only_line_records(tmp_path):
    (tmp_path / 'a.sv').write_text('module a;\nendmodule\n')
    trace = tmp_path / 'trace.info'
    trace.write_text('SF:a.sv\nDA:1,2\nDA:2,0\nBRDA:1,0,else,7\nend_of_record\n'
                     'SF:counts-only.sv\nLH:1\nLF:2\nend_of_record\n')
    site = tmp_path / 'site'
    assert main(['--line-coverage', f'Legacy={trace}', '--site', str(site),
                 '--coverview-source-root', str(tmp_path)]) == 0
    page, = (site / 'line').glob('*/source.html')
    assert 'source.html#/a.sv?L=2' in (page.parent / 'index.html').read_text()
    assert 'Files with summary counts only: 1' in (page.parent / 'index.html').read_text()
    with _bundle(page) as bundle:
        assert json.loads(bundle.read('config.json'))['datasets'] == {'LCOV': {'line': ['line.info']}}
        assert b'SF:a.sv\nDA:1,2\nDA:2,0' in bundle.read('line.info')
        assert b'BRDA:' not in bundle.read('line.info')
