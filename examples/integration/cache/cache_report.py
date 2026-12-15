"""Run explicitly with `toffee run` and the generated CacheSignalCFG package."""

import json

import pytest

from cache_functional_toffee import main


@pytest.mark.asyncio
@pytest.mark.parametrize('seed', range(64), ids=lambda seed: f'seed-{seed:02d}')
async def test_cache_traffic(seed, tmp_path, toffee_register_dut, toffee_assert):
    # Each random operation is either a read or a masked write followed by a read.
    operations = 128
    await main(seed, operations, artifacts=tmp_path, allow_known_bugs=False,
               register_dut=toffee_register_dut)
    summary = json.loads((tmp_path / 'summary.json').read_text())
    toffee_assert('cache.checked-reads', summary['checked_reads'] >= operations,
                  'fewer checked reads than randomized operations')
    probes = json.loads((tmp_path / 'coherence-transactions.json').read_text())
    toffee_assert('cache.probe-lengths',
                  [len(probe['responses']) for probe in probes] == [1] * 2 + [9] * 16,
                  'expected two miss headers followed by sixteen full-line releases')
