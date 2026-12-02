# Execution reference

Import with `from toffee import Execution`. For setup, see
[Execution and Backend](../guides/execution-and-backend.md); for rationale, see
[scheduling and resource ownership](../explanation/execution-model.md).

## Constructor parameters

`backend` is required and accepts positional or keyword use. All other parameters are keyword-only.

| Parameter | Default | Meaning and constraints |
| --- | --- | --- |
| `backend` | Required | SimulationBackend with stable sampling and either half-step or combinational evaluation |
| `agents` | `()` | Iterable of distinct Agent instances; Agents cannot share components |
| `drivers` | `()` | Standalone Drivers entered and exited by Execution through the async context protocol |
| `monitors` | `()` | Standalone Monitors started and closed by Execution |
| `coverage` | `()` | Iterable of distinct CoverGroups whose sampling Execution starts/stops |
| `default_sample` | `None` | Default sampling phase: RisingEdge, FallingEdge, DriveStable, or CombStable |
| `max_batch_ticks` | `4096` | Maximum half ticks per Backend call; positive |
| `quantum_ms` | `10.0` | Wall-time budget for continuous advancement, in milliseconds; positive |
| `budget_check_interval` | `64` | Native executor's time-budget checking interval; positive |
| `max_settle_rounds` | `100_000` | Maximum asyncio yields while settling one phase; positive integer, not bool |

The three advancement budgets do not replace test timeouts or transaction response budgets.
`max_settle_rounds` is not a cycle count. Without `default_sample`, conditions requiring a sampling
phase must pass `sample` explicitly; see [triggers](../guides/triggers.md).

## Scope and methods

| Entry point | Contract |
| --- | --- |
| `async with Execution(...) as execution` | Acquire Backend control and start registered coverage, Drivers, Monitors, and Agents; clean current resources and release control on exit |
| `execution.paused()` | Async context manager freezing simulation while host asyncio runs; resume after all nested pauses exit |
| `execution.external_task(coro, *, name=None)` | Create an out-of-domain native Task in the active Execution; retain user ContextVars and clear the implicit Reactor binding |
| `execution.subscribe(spec)` | Register a bound specification in the active Execution and return a Subscription |

Register each component once: standalone Drivers and Monitors must be distinct from each other and
from Agent-owned components. Normal exit, test exceptions, and startup failure all clean resources.
Scoreboards registered by `Scoreboard.bind(execution, ...)` close before the components they consume.
Execution then stops advancement, synchronizes covergroups, and releases control. Creators own
`backend.close()`, DUT release, and external-task cleanup.

A Backend can belong to only one active Execution. Reusing it does not reset clock or DUT state.
Create fresh instances of closed Agents, AsyncDrivers, built-in Monitors, and Scoreboards.

## XClock ownership

| Period | Manual advancement |
| --- | --- |
| Backend constructed, before Execution entry | Control not acquired; `dut.Step(...)` can initialize the DUT |
| Inside Execution, including pauses | Native XEngine exclusively owns XClock; manual advancement, reset, and combinational refresh are prohibited |
| After Execution exits and releases control | Manual control resumes; release itself does not advance or reset the clock |

Inside the scope, `dut.Step`, `clock.Step`, `RawStep`, `StepHalf`, `Reset`, and
`clock.RefreshComb` / `RefreshCombT` / `eval` / `eval_t` raise errors.
Legacy `AStep`, `ANext`, `ACondition`, and `RunStep` also cannot be mixed in. Separate Backends
wrapping the same XClock cannot take control simultaneously.

`XCommClockBackend(dut)` obtains `dut.GetXClock()`; passing an XClock remains supported.
Current Picker wrappers route `dut.RefreshComb()` through native XClock ownership checks,
independently of which Backend constructor form is used. Regenerate and rebuild older DUT
packages that access the simulator directly. Toffee does not monkey-patch user DUT classes.
Do not bypass ownership through the underlying simulator or direct clock-pin writes.
Framework evaluation uses the owning engine. Use `await CombStable()`
for combinational evaluation; manual calls resume after Execution exits.

If exit occurs halfway through a cycle, finish the remaining half with `StepHalf` before calling
full-cycle `Step`. Calling Backend `arm` / `run_until` directly acquires control on first use and
retains it until `close()`. Remove directly registered watchers before entering Execution.

## Settling and concurrency limits

Exceeding `max_settle_rounds` raises `SimulationNotSettledError` with tick, phase, and unfinished
callbacks. It never skips ready work to advance. Do not await clock-dependent triggers inside a pause.
Pauses also freeze combinational evaluation; do not await `CombStable()` in a pause.
Successive zero-time requests at one tick also count against `max_settle_rounds`; clock
advancement resets this counter.

Backend, XClock, and DUT signals do not support concurrent cross-thread access. Multiple Executions
do not provide a shared timeline. See [semantics and limitations](semantics-and-limitations.md)
for event-loop compatibility and external-event boundaries.
