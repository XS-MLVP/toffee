# 运行测试与汇总覆盖率

本页完成一次项目回归：选择用例、收集覆盖率、查看结果，并定位收集失败。
前提是测试已能由 pytest 单独运行。先在源码仓库中安装运行依赖：

```bash
python3 -m pip install -e '.[runner]'
toffee run tests/ --workers 8 --output output/regression-001
```

把 `tests/` 换成项目的测试目录，`--output` 使用新目录。
结束时终端会显示产物目录。**一份 `coverage.html` 对应一次 `toffee run`**，汇总这一轮所有
worker 的用例结果和覆盖率。请同时检查 pytest 判定和命令退出码。全部选项与文件定义见[Runner 参考](../reference/runner.md)。

## 从失败用例查功能点，或从功能点查用例

- **Test results** 显示各状态的数量。通过率是 PASS 数除以有判定的用例总数，分母包括跳过和
  UNCERTAIN。首页最多预览 3 个异常示例；状态与非空诊断信息都相同的用例共用一个示例，
  点击状态数量可查看本轮全部对应记录。点击用例名查看原因、命中的普通 bin 和次数。
- **By function** 列出各实例的功能覆盖点、交叉项、覆盖率、目标和关联用例数。
  点击名称查看 **Contributing test cases**，或在某个 bin 的 **Test cases** 中查看贡献者。
  点击用例名即可反查它还命中了哪些点。未达命中阈值的贡献也会显示。
- 共享组按每条用例新增的命中计数，`reset()` 前已被清除的命中不会进入最终报告。
  用例失败仍保留命中；覆盖目标达标和测试通过是两个独立结论。

**Observed** 使用全部采样。**PASS only** 仅累计 PASS 用例的贡献，重新应用普通 bin 的
`at_least`、覆盖项权重和组间平均值。来源不全、判定未知或采集不完整时，无法可靠计算的值显示为
`—`。例如阈值为 3，PASS 命中一次、FAIL 命中两次时，bin 显示 **Non-PASS dependent**；
如果仅 FAIL/ERROR 命中且达到阈值，则为 **Failed only**。从首页 **Needs attention** 点击相应数量查看列表。

**Coverage lookup** 在选定用例或功能点后显示关联矩阵：

- 在 **By test** 点击 **Items hit** 数量，查询该用例命中的功能点和交叉项。
- 在 **By function** 点击 **Cases**、**PASS** 或 **Fail / error** 数量，查询给该项贡献命中的用例。

单元格数字为命中过的不同普通 bin 数，颜色是用例判定。点单元格查看该用例的命中次数、本轮总命中、
阈值和 PASS 命中。**Unique only** 只看本轮全部已记录命中来自同一个用例的 bin。
**Coverage model** 保留逐组查看原始覆盖的入口。

## 关联计划与本轮检查

```bash
toffee run examples/transactions/test_pipeline_coverage.py --output output/pipe-a \
  --verification-plan examples/transactions/pipeline_plan.json --export-coverage-json
```

**Plan & checks** 接受可选的 JSON `requirements` 列表。每项需要唯一 `id`；可给出 `title`、
`description`、`tests`（完整 pytest nodeid）、`coverage`（`group` 实例名加 `point` 或 `cross`，
可用 `bins` 指定普通 bin ID；cross 用导出 JSON 的 `id`）和 `checks`（检查名称）。未绑定的要求
显示为未测量。计划关联不产生实际命中，也不改变 pytest 的判定。
用 `toffee-coverage-report` 从本轮导出的功能数据库重建报告时，可传入相同的 `--verification-plan`。

Runner 自动汇总 `Scoreboard.check()` 的比较结果，按 Scoreboard 名称关联。测试还可注入
`toffee_assert` fixture，调用 `toffee_assert("ready", ready, "expected ready")` 记录具名断言，
失败时抛出 `AssertionError`。普通 pytest 断言仅在异常传出时记录失败。需求绑定了覆盖项或计划测试时，
检查证据限定在计划用例和实测贡献用例的并集中；它反映该次用例中的检查，不能推断每笔事务均经过检查。

## 选择用例和进程数

```bash
# 只运行名称中含有 prediction 的测试。
toffee run tests/ --workers 8 --output output/prediction-001 -k prediction

# 单进程诊断，仍然使用相同的收集和报告流程。
toffee run tests/ --workers 1 --output output/serial-001
```

`-k`、`-m`、`-q` 和 `--tb=short` 等参数会传给 pytest。
`--collect-only` 只列出测试，不创建测量目录。
`--output` 指定的目录必须尚不存在，避免不同运行的结果混在一起。

## 用例能运行，但证据还不充分

用 `@pytest.mark.uncertain(reason="...")` 声明。已有激励和断言照常执行，只有原本会
成功的用例才记作 UNCERTAIN；真实错误仍失败。运行进度显示 `U`，结束时可看到
`1 passed, 2 uncertain` 这样的摘要，并逐条列出原因。需要关联项目条目时可附上
`reference="..."`，Toffee 不规定其格式。

这种状态不计为 PASS，但默认不改变退出码，也不妨碍覆盖率提交；所以退出码 0 不能
替代阅读结果摘要。标记规则、manifest 字段以及直接 pytest 的加载方式见
[Runner 参考](../reference/runner.md#uncertain-outcome)。

## 功能覆盖率怎样收集

按[功能覆盖率指南](coverage.md)创建 covergroup，在观察到事件时采样。
Runner 自动保存每个覆盖组最新的完整报告，在汇总时每个组只合并一次。共享组保留已有
计数，直至显式 `reset()`，或由采用默认 `accumulate=False` 的新 Execution 启动。
需要保存最终功能覆盖率数据库时，添加：

```bash
toffee run tests/ --workers 8 --output output/export-001 --export-coverage-json
```

如果旧测试中仍调用 `write_json()`，那些文件还会照常生成。
迁移到自动收集后，可以删掉仅用于跨用例汇总的手动导出，避免一份数据保存多次。

### 不把模型自测算成 DUT 覆盖率

用以下标记暂停测试及其 fixture 中的自动功能覆盖采样：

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

标记对该测试的 fixture 初始化、测试执行和清理都生效，共享组也会暂停。暂停保留已完成的
计数、清掉未完成的时序匹配，原生 RTL 覆盖照常收集。

`capture=False` 用于独立于 Runner 收集设置的辅助组：照常采样、断言和手动导出。

### 在合并后增加项目检查

项目需要检查合并后的覆盖目标时，在项目插件中实现 `pytest_toffee_coverage`。
在 hook 内读取合并结果并检查目标；失败时抛出异常，Runner 会保留可用输入并报告失败。
完整签名和调用时机见[Runner 参考](../reference/runner.md)。普通回归无需实现这个 hook。

## 原生 DUT 覆盖率怎样收集

让 fixture 管理 Picker/Verilator DUT 的初始化和 `Finish()`，并返回 DUT、带 `dut`
的 Agent，或用 `_instances` 保存实例的工厂。确认生成包提供
[自动发现所需接口](../reference/runner.md)。

如果工厂会在测试中提前关闭并释放 DUT，在创建时通过 `toffee_register_dut` fixture
提供的回调登记对象，避免清理时已经找不到它。独立时钟对象不足以定位 DUT 的导出文件。

运行时会按 DUT 构建身份合并原生计数。需要使用特定覆盖率处理器时显式指定：

```bash
toffee run tests/ --output output/native-001 \
  --native-coverage-tool /path/to/verilator_coverage
```

Runner 不接管仿真时钟，也不关闭 Backend；沿用项目 fixture 的资源清理流程。

## 结果在哪里，失败时保留什么

先查看 pytest 错误输出，再读取本次目录的 `manifest.json`。

| 现象 | 下一步 |
| --- | --- |
| 提示输出目录已存在 | 为新一轮选择另一个目录，不覆盖上一轮证据 |
| manifest 为 `committed`，但有测试 FAIL | 保留首错，对照规格、激励和采样相位核实断言或 Scoreboard 差异。只修复已证实的测试问题；DUT 违约应保留失败 |
| manifest 为 `incomplete` | 阅读 `errors` 和 worker 日志，检查崩溃、收集不完整或覆盖模型不兼容；保留现有输入 |
| 有 `cleanup_error` | 检查目录权限和文件占用；已经提交的最终产物仍有效 |
| 报告只有用例结果 | 检查是否实际创建并采样了覆盖组，或是否成功发现原生 DUT |

需要保留成功运行的各进程中间结果以便比较时，在新一轮加上 `--keep-coverage-inputs`。
汇总失败本身会保留可用输入，不需要先重跑才能获取这些文件。
文件与状态的完整定义见[Runner 参考](../reference/runner.md)。

报告是否完整和 DUT 是否通过检查需要分别判断，原因见
[检查、覆盖率与回归结果](../explanation/coverage-results.md)。
