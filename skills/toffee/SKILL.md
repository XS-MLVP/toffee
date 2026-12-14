---
name: toffee
description: 使用 uc-toffee（Python 硬件验证框架）接入 Picker DUT，编写或排查 Bundle、Execution、Driver、Monitor、Ready/Valid、Scoreboard、参考模型、功能覆盖和 pytest 回归。适用于 Toffee 2 工程中的用例、环境和失败诊断。
license: MulanPSL-2.0
---

# 用 Toffee 验证 DUT

先读目标用例和 fixture，复用工程已有的驱动、采样和检查接口。从规格确认输入何时被接受、在哪个相位取第一份有效输出，以及如何独立计算期望值。先跑通一笔事务，遇到具体问题再查下表。

## 已有原生 fixture，纯组合 DUT

无时钟、无握手时，按下面的例子替换接口、位宽、期望和分桶。多个输出取同一份快照，先记录实际覆盖再比较。用独立测试核对规格位宽：`Bundle.bind(dut, {"equal": Field("equal", width=1)})` 在不符时立即报错。功能路径用 `Bundle(equal=dut.equal)`，避免一个宽度问题阻断全部事务。用 `snapshot["equal"].width` 核对实际可读范围，缺位单独报告，不能同步缩小规格要求。

```python
import pytest
from toffee import Bin, Bundle, CombStable, CoverGroupDef, CoverPointDef, Execution, Field, Scoreboard, XCommClockBackend

seen = CoverGroupDef("compare", (CoverPointDef("equal", {
    "different": Bin.values(0), "same": Bin.values(1),
}),)).instantiate("compare.output")

@pytest.mark.asyncio
@pytest.mark.parametrize("x,y", [(3, 5), (7, 7)])
async def test_equal(native_dut, x, y):
    dut = native_dut
    inputs = Bundle(x=dut.x, y=dut.y)
    outputs = Bundle(equal=dut.equal)
    for pin in inputs.values():
        pin.AsImmWrite()
    backend = XCommClockBackend(dut)
    try:
        async with Execution(backend):
            inputs.drive({"x": x, "y": y})
            await CombStable()
            snapshot = outputs.sample()
            actual = snapshot["equal"].as_int()
            seen.sample({"equal": actual})
            Scoreboard("equal").check(expected=int(x == y), actual=actual)
    finally:
        backend.close()
```

如果项目已提供活动的 `Execution`，直接复用，不嵌套创建或关闭它。正式覆盖组即使手工 `sample()`，也保留默认 `capture=True`，从本次报告核对真实命中。`capture=False` 只适用于无需汇总的辅助组。单例和清理阶段不要断言全套用例的覆盖目标，否则定向运行会误报。

## 按任务查阅原文

下表链接相对 `skills/toffee/`，在源码和 pip 安装目录中都可离线读取。若单独复制了本文件，先在测试环境用 `from importlib.resources import files` 获取 `files("toffee")`，以它为根目录读取去掉 `../../` 的路径。若安装版本没有这些文件，查阅 [Toffee 仓库](https://github.com/XS-MLVP/toffee) 对应版本的同名文件。

| 要做的事或遇到的问题 | 先读 | 关键判断 |
|---|---|---|
| 建工程、运行指定用例、定位失败 | [工程布局](../../docs/zh/guides/project-layout.md)、[运行](../../docs/zh/guides/runner.md) | 布局检查不运行 DUT；查看逐例结果，单看退出码不够。 |
| 映射引脚、位宽不符、数值比较失败 | [Bundle 和数据](../../docs/zh/guides/data.md) | `Bundle` 引用活信号；`sample()` 保存快照。对叶子调用 `as_int()`，不要把 X/Z 当零。 |
| 组合输入写入后读到旧值 | [组合求值示例](../../examples/triggers/combinational.py) | 输入立即写；驱动后在同一 `Execution` 内 `await CombStable()`。 |
| 建 fixture、选驱动沿、等待超时 | [执行环境](../../docs/zh/guides/execution-and-backend.md)、[触发器](../../docs/zh/guides/triggers.md) | `Execution` 独占推进。先退出作用域，再由创建者关闭 backend，最后释放 DUT。 |
| 选择 Driver、实现背压、排查重复采样 | [驱动](../../docs/zh/guides/drivers.md)、[握手](../../docs/zh/guides/protocols.md)、[监视器](../../docs/zh/guides/monitors.md) | 按协议判定接受；`send()` 返回不代表响应到达。监视器在有效事件同步捕获快照。 |
| 流水提交、丢响应或多响应 | [事务检查](../../docs/zh/guides/scoreboard.md)、[一拍流水示例](../../examples/transactions/scoreboard.py) | 直接比较用 `check`；跟踪响应时配对使用 `submit` 和 `finish`。一个响应流只交给一个消费者。 |
| 接有状态模型、乱序响应 | [Agent 与模型](../../docs/zh/guides/agents-and-reference-models.md)、[乱序示例](../../examples/transactions/reference_model.py) | 用 `agent.connect(model)` 接线，按接受事件更新独立模型，明确 tag 和取消规则。 |
| 定义 bin、覆盖为零、分离自检覆盖 | [覆盖指南](../../docs/zh/guides/coverage.md)、[采样示例](../../examples/coverage/functional_coverage.py) | 同一观察只采一次：手工采样或绑定到 `Execution`。命中不证明结果正确。 |

## 最小验证步骤

1. 用一笔合法输入验证真实驱动、采样、独立比较和收尾。示例中的 `MemoryBackend` 用于演示，不能作为真实 RTL 的结果。
2. 调试检查器时，在独立自检中只改一个字段，确认错误在预期比较点被识别。真实用例保留首次失败；不要等到输出恰好等于期望值再读。
3. 用项目指定的执行入口定向复验，再按影响范围合并回归。由宿主管理工程、测试或覆盖时，使用宿主提供的操作。独立工程用 `toffee check .` 检查布局，`toffee run tests/test_unit.py::test_one` 运行实际节点（替换路径和名称）。

只查签名时，用宿主的 API 查询工具批量查需要的符号，或在测试解释器中用 `inspect.signature(toffee.Bundle.bind)` 核对。无需新建探查用例或遍历全部 API。更多主题见[功能索引](../../docs/zh/reference/feature-map.md)。
