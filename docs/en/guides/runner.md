# Run tests and aggregate coverage

This guide runs a project regression: select tests, collect coverage, read results, and investigate
collection failures. Tests should already run independently under pytest. Install runner dependencies
in the source checkout first:

```bash
python3 -m pip install -e '.[runner]'
toffee run tests/ --workers 8 --output output/regression-001
```

Replace `tests/` with your project's test directory and choose a new `--output` directory.
The terminal prints the artifact directory at completion. Each `coverage.html` summarizes one `toffee run`
across all its workers. Also check pytest's result and the command exit code. See [Runner reference](../reference/runner.md)
for all options and file definitions.

## Trace a test to its coverage or a point to its tests

- **Test results** counts each outcome. The pass rate is PASS divided by all cases with a verdict,
  including skipped and UNCERTAIN cases. The overview previews up to three examples, grouping cases
  with the same outcome and identical nonempty diagnostic. Select the outcome count for the full list,
  then select a case for its diagnostic, observed normal bins and hit counts.
- **By function** lists each instance's items, coverage, goals and linked case counts. Select a
  name for **Contributing test cases**, or expand **Test cases** on an individual bin. Select a test
  to see its other contributions. Hits below the bin threshold are included.
- Shared groups contribute only the increments observed in each test. Hits cleared by `reset()` are
  absent from the final report. A failing case can contribute hits; meeting a goal and passing a test
  are independent results.

**Observed** includes all collected hits. **PASS only** sums only PASS contributions before applying
normal-bin thresholds, item weights and the average across groups. Missing attribution, unknown verdicts
or incomplete collection can make a value unavailable (`—`). A bin needing three hits with one PASS hit
and two FAIL hits is **Non-PASS dependent**. A bin reaching its threshold exclusively in failed or
errored cases is **Failed only**. Select counts in **Needs attention** to filter the list.

**Coverage lookup** scopes the matrix to one test or coverage item:

- In **By test**, select **Items hit** to find the points and crosses hit by that test.
- In **By function**, select **Cases**, **PASS**, or **Fail / error** to find the tests that contributed hits.

Each cell counts distinct normal bins. Color indicates the test verdict. Select a cell for this test's
hits, the run total, the threshold and PASS hits. **Unique only** selects bins with all recorded hits
from one case in this run. **Coverage model** opens the covergroup directory.

## Connect plans and checks in this run

```bash
toffee run examples/transactions/test_pipeline_coverage.py --output output/pipe-a \
  --verification-plan examples/transactions/pipeline_plan.json --export-coverage-json
```

**Plan & checks** accepts a JSON `requirements` list with unique `id` values. Optional fields are
`title`, `description`, `tests` (exact pytest node IDs), `coverage` (`group` instance plus `point` or
`cross`, optionally restricted to normal `bins` by ID; use the exported `id` for crosses), and `checks`
(check names). Unbound requirements are unmeasured. Plans do not produce hits or alter verdicts.
Pass the same `--verification-plan` to `toffee-coverage-report` when rebuilding from this run's
exported functional database.

The runner records `Scoreboard.check()` comparisons by scoreboard name. Inject the `toffee_assert`
fixture and call `toffee_assert("ready", ready, "expected ready")` to record named assertions; failure
raises `AssertionError`. Ordinary pytest assertions only contribute uncaught failures. If a requirement
binds coverage or tests, its checks are scoped to planned or contributing cases, not individual transactions.

## Select tests and worker count

```bash
# 只运行名称中含有 prediction 的测试。
toffee run tests/ --workers 8 --output output/prediction-001 -k prediction

# 单进程诊断，仍然使用相同的收集和报告流程。
toffee run tests/ --workers 1 --output output/serial-001
```

Options such as `-k`, `-m`, `-q`, and `--tb=short` pass through to pytest. `--collect-only` lists tests
without creating a measurement directory. The `--output` path must not already exist, keeping runs separate.

## Run a case whose evidence is not yet sufficient

Declare `@pytest.mark.uncertain(reason="...")`. Existing stimulus and assertions still run.
Only a case that would otherwise succeed becomes UNCERTAIN; real errors still fail. Progress
shows `U`, the final summary separates counts such as `1 passed, 2 uncertain`, and reasons are
listed individually. Add an optional `reference="..."` for a project entry; Toffee imposes no format.

UNCERTAIN does not count as PASS, but by default it neither changes the exit code nor prevents
coverage commit. An exit code of zero cannot replace reading the summary. See
[Runner reference](../reference/runner.md#uncertain-outcome) for declaration rules, manifest fields,
and explicit plugin loading with direct pytest.

## Collect functional coverage

Create covergroups following the [coverage guide](coverage.md), and sample observed events.
The Runner records the latest complete state of each automatically captured group and merges
each group's report once. A shared group retains its counters until explicitly reset or until a new
Execution starts it with the default `accumulate=False`.
To save the final functional coverage database, add:

```bash
toffee run tests/ --workers 8 --output output/export-001 --export-coverage-json
```

Existing calls to `write_json()` still write their files. After adopting automatic collection,
remove manual exports used solely for cross-case aggregation to avoid redundant copies.

### Exclude model self-tests from DUT coverage

Pause automatic functional sampling for a test and its fixtures with:

```python
import pytest
from toffee import Bin, CoverGroupDef, CoverPointDef


@pytest.mark.toffee_functional_coverage(False)
def test_coverage_definition():
    definition = CoverGroupDef("control", (CoverPointDef("state", {"idle": Bin.values(0)}),))
    helper = definition.instantiate("helper", capture=False)
    helper.sample({"state": 0})
    assert helper.report()["points"][0]["counts"]["idle"] == 1
```

The marker covers fixture setup, the test body, and teardown, including shared groups. Pausing
keeps completed counts and clears pending temporal matches; native RTL coverage stays enabled.

Use `capture=False` for a helper group that should keep sampling for local assertions and manual
export independently of the Runner's collection settings.

### Add a project check after merging

Implement `pytest_toffee_coverage` in a project plugin to check aggregate coverage goals. Read the
merged results in the hook and raise on failure; the Runner retains available inputs and reports
failure. See [Runner reference](../reference/runner.md) for its signature and timing. Ordinary
regressions do not require this hook.

## Collect native DUT coverage

Let fixtures initialize and call `Finish()` on Picker/Verilator DUTs. Return the DUT, an Agent with
a `dut` attribute, or a factory retaining objects in `_instances`. Ensure the generated package
provides the [discovery interfaces](../reference/runner.md).

If a factory closes and releases DUTs during the test, register them at creation through the
`toffee_register_dut` fixture callback so teardown can still locate them. A standalone clock
object cannot locate DUT export files.

Native counts merge by DUT build identity. To select a particular coverage processor:

```bash
toffee run tests/ --output output/native-001 \
  --native-coverage-tool /path/to/verilator_coverage
```

The Runner does not drive simulation clocks or close Backends. Retain project fixture cleanup.

## Locate results and diagnose failures

Start with pytest's errors, then inspect this run's `manifest.json`.

| Symptom | Next step |
| --- | --- |
| Output directory already exists | Choose a new directory; preserve the earlier evidence |
| Manifest is `committed`, but tests FAIL | Preserve the first failure. Check the assertion or Scoreboard difference against the spec, stimulus and sample phase. Fix confirmed test errors; keep DUT violations failing. |
| Manifest is `incomplete` | Read `errors` and worker logs; check crashes, incomplete collection, or incompatible models; preserve inputs |
| `cleanup_error` exists | Check permissions and open files; committed final artifacts remain valid |
| The report shows only test results | Check that groups were created and sampled, or that native DUT discovery succeeded |

To retain successful runs' per-process intermediate data for comparison, add `--keep-coverage-inputs`
to a new run. Aggregation failures already preserve available inputs without requiring a rerun.
See [Runner reference](../reference/runner.md) for file and state definitions.

Report completeness and DUT checking success are separate questions; see
[checking, coverage, and regression results](../explanation/coverage-results.md).
