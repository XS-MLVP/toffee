# 运行测试与汇总覆盖率

本页完成一次项目回归：选择用例、收集覆盖率、查看结果，并定位收集失败。
前提是测试已能由 pytest 单独运行。先在源码仓库中安装运行依赖：

```bash
python3 -m pip install -e '.[runner]'
toffee run tests/ --workers 8 --output output/regression-001
```

把 `tests/` 换成项目的测试目录，`--output` 使用新目录。
结束时终端会显示产物目录；有覆盖数据时打开其中的 `coverage.html`，
同时检查 pytest 判定和命令退出码。全部选项与文件定义见[Runner 参考](../reference/runner.md)。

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
| 测试通过但没有 `coverage.html` | 检查是否实际创建并采样了覆盖组，或是否成功发现原生 DUT |

需要保留成功运行的各进程中间结果以便比较时，在新一轮加上 `--keep-coverage-inputs`。
汇总失败本身会保留可用输入，不需要先重跑才能获取这些文件。
文件与状态的完整定义见[Runner 参考](../reference/runner.md)。

报告是否完整和 DUT 是否通过检查需要分别判断，原因见
[检查、覆盖率与回归结果](../explanation/coverage-results.md)。
