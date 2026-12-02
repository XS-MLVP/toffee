# Initialize and check a verification project

## Start a project

```shell
toffee init ./verification
toffee check ./verification
```

`init` creates only `env/`, `tests/`, and `dut/`, with `dut_package = "dut"` in `toffee.toml`.
`dut/` is reserved for the built DUT Python package, not for RTL sources. An existing `env.py`
is kept instead of creating `env/`. Repeating the command does not overwrite files.
Initialization does not build, copy, or load the DUT, or generate placeholder tests.

To reuse a DUT package, record its existing directory. Relative paths are resolved from the
**project being initialized**:

```shell
toffee init ./verification --dut-package ../build/MyDut
```

This records the location only. It does not control builds or modify the Python import path.
The project fixture remains responsible for loading the DUT. An empty `dut/` can pass the
layout check; it does not mean a DUT has been built or can be run.

## Check an existing project

Use `toffee check <directory>` without running `init` first. A component may be a file or a
package of the same name (for example, `env/monitor.py` or `env/monitor/`), but not both.
With multiple DUTs, check the suite containing `testbenches/<DUT>/` or select a single DUT.
A DUT need not have a Driver, Monitor, and Scoreboard; a small environment can combine
components in one `env.py`.

| Location | What the check looks for |
| --- | --- |
| `env.py`, the `env/` entry point, and `agent` | May assemble components but must not depend on tests. A signal accessor or time helper under `env/` is not automatically treated as assembly code. |
| `driver`, `monitor` | Must not depend on each other, assembly, or `checker`. A proven Toffee component in the wrong role is reported, such as a Driver subclass in `monitor/`. |
| `checker` / `scoreboard` | Can consume observations but must not depend on Driver or Env/Agent. You can reuse `Scoreboard` directly without subclassing it. |
| `model`, `bundle` / `ports`, `transactions` | Must not import runtime components. Shared transaction data and field definitions should not live inside a Driver or Monitor. |
| `tests/` | Tests may call an existing Driver directly (for example, `await driver.send(req)`) without adding an Agent. Components must not import tests. |

The check resolves static imports, dependencies through helper modules, re-exports, and
inheritance. Classes implementing the complete Toffee Driver or Monitor interface must inherit the corresponding Toffee base,
directly or indirectly. Plain decoders and data helpers do not need a Toffee base.
Code in `monitor/` and recognized Monitor subclasses must not drive pins. The check recognizes
Toffee write APIs and direct writes through known receivers such as `dut.<pin>` and annotated
`XData` variables. It does not mistake every `Set()` method for a signal write.
During simulation, [synchronous captures](subscriptions.md) and the built-in Ready/Valid Monitor
decoder cannot write signals or enqueue input using Toffee APIs. Calls made directly on native
objects bypass this runtime check and still need clear ownership and source checks.
The check does not execute project code, follow source symlinks to external files, or run
simulation. It cannot prove dynamic imports, external inheritance, runtime wiring, or
sampling times; use [regression tests](runner.md) to verify behavior.

The default output reports the file, line, and reason for each problem. Use `--json` for
automation. The check exits with 1 when it finds problems, or 0 otherwise. Integrations can
also call the same Python API without parsing terminal output:

```python
from toffee.project import check_project, init_project

layout = init_project("verification")
result = check_project(layout.root)
for diagnostic in result.diagnostics:
    print(diagnostic)
```
