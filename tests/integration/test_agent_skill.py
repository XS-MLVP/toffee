"""Check offline discovery, synchronization and runnable examples from the actual skill."""

import asyncio
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest
import toffee

from scripts.sync_skill import SKILL, TOPICS, render
from toffee.cli import main


def test_skill_matches_guides_and_example_sources():
    """Guide changes must reach the standalone copy shipped to coding assistants."""
    for topic in TOPICS:
        assert (SKILL / 'references' / f'{topic}.md').read_text(encoding='utf-8') == render(topic), (
            f'Refresh {topic} with python3 scripts/sync_skill.py')


def test_skill_command_exposes_a_portable_directory(tmp_path, monkeypatch, capsys):
    """The command only locates the installed skill; all topic links survive copying."""
    monkeypatch.chdir(tmp_path)
    assert main(['skill']) == 0
    source = Path(capsys.readouterr().out.strip())
    assert source.is_absolute() and not list(tmp_path.iterdir())
    copy = shutil.copytree(source, tmp_path / 'toffee')
    text = (copy / 'SKILL.md').read_text(encoding='utf-8')
    assert text.startswith('---\nname: toffee\ndescription: ')
    links = set(re.findall(r'\]\((references/[a-z-]+\.md)\)', text))
    assert links == {f'references/{topic}.md' for topic in TOPICS}
    assert links == {p.relative_to(copy).as_posix() for p in (copy / 'references').glob('*.md')}
    with pytest.raises(SystemExit, match='2'):
        main(['skill', '--unexpected'])


@pytest.mark.parametrize(('topic', 'result'), [
    ('combinational', 'tick=0 delta=3'), ('pipeline', 'checked=8, passed=8, completed=8'),
])
def test_bundled_runnable_example(topic, result):
    """Execute the exact standalone block offered by each recipe."""
    page = (SKILL / 'references' / f'{topic}.md').read_text(encoding='utf-8')
    code = page.split('## 可独立运行：')[1].split('```python\n')[1].split('```')[0]
    run = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=15)
    assert run.returncode == 0, run.stderr
    assert result in run.stdout


def test_skill_combination_checks_real_snapshot_and_closes_after_mismatch():
    """The first recipe must sample after driving, detect a wrong value and always close."""
    code = re.findall(r'```python\n(.*?)\n```', (SKILL / 'SKILL.md').read_text(encoding='utf-8'), re.S)[0]
    ns = {}
    exec(code, ns)
    dut = SimpleNamespace(x=SimpleNamespace(value=0, width=8, AsImmWrite=lambda: None),
                          y=SimpleNamespace(value=0, width=8, AsImmWrite=lambda: None),
                          equal=SimpleNamespace(value=0, width=1))
    corrupt = False
    released = []

    class Backend(toffee.MemoryBackend):
        def close(self):
            super().close()
            released.append(True)

    def evaluate():
        dut.equal.value = int(dut.x.value == dut.y.value) ^ corrupt

    ns['XCommClockBackend'] = lambda dut: Backend(on_comb=evaluate)
    asyncio.run(ns['test_equal'](dut, 3, 5))
    asyncio.run(ns['test_equal'](dut, 7, 7))
    corrupt = True
    with pytest.raises(toffee.ScoreboardMismatch):
        asyncio.run(ns['test_equal'](dut, 7, 7))
    assert ns['seen'].report()['points'][0]['counts'] == {'different': 2, 'same': 1}
    assert len(released) == 3


def test_skill_coverage_selftest_is_independent_of_the_previous_definition(tmp_path):
    """The local self-test must use its own fields, and check an actual bin hit."""
    body = (SKILL / 'references/coverage.md').read_text(encoding='utf-8')
    blocks = re.findall(r'```python\n(.*?)\n```', body, re.S)
    ns = {}
    exec(blocks[0], ns)
    assert ns['coverage'].covered
    (tmp_path / 'test_local.py').write_text(blocks[-1], encoding='utf-8')
    run = subprocess.run([sys.executable, '-m', 'toffee', 'run', 'test_local.py', '--output', 'result',
                          '--export-coverage-json', '-q'], cwd=tmp_path, capture_output=True, text=True, timeout=20)
    assert run.returncode == 0 and '1 passed' in run.stdout, run.stdout + run.stderr
    report = tmp_path / 'result/functional-coverage.json'
    assert not report.exists() or not json.loads(report.read_text())['groups']


@pytest.mark.parametrize('ready', [0, 1])
def test_skill_timeout_uses_protocol_readiness(ready):
    """Missing readiness must time out; readiness itself is independent of the expected result."""
    text = (SKILL / 'references/clock.md').read_text(encoding='utf-8')
    example = text.split('## 超时')[1].split('```python\n')[1].split('```')[0]
    ns = {}
    exec('async def wait(dut, clock):\n' + '\n'.join('    ' + line for line in example.splitlines()), ns)

    async def run():
        clock = object()
        backend = toffee.MemoryBackend(clock)
        try:
            async with toffee.Execution(backend):
                await ns['wait'](SimpleNamespace(ready=SimpleNamespace(value=ready, width=1)), clock)
        finally:
            backend.close()

    if ready:
        asyncio.run(run())
    else:
        with pytest.raises(TimeoutError, match='ready was not observed'):
            asyncio.run(run())
