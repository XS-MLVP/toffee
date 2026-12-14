---
name: toffee
description: 使用 uc-toffee（Python 硬件验证框架）接入 Picker DUT，编写或排查 Bundle、Execution、Driver、Monitor、Ready/Valid、Scoreboard、参考模型、功能覆盖和 pytest 回归。适用于 Toffee 2 工程中的用例、环境和失败诊断。
license: MulanPSL-2.0
---

# 用 Toffee 验证 DUT

先读当前工程的 fixture、已有事务接口和目标用例。确认谁驱动、何时接受、在哪个相位取第一份有效输出、期望值来自哪里。已有环境能完成时直接复用。首次运行前只看当前接口需要的一页；已有调用形式能用就直接验证，无需枚举全部签名或遍历目录。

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

如果项目已提供活动的 `Execution`，直接复用，不嵌套创建或关闭它。正式覆盖组即使手工 `sample()`，也保留默认 `capture=True`，从本次报告核对真实命中。`capture=False` 只适用于无需汇总的辅助组。单例和清理阶段不要断言全套用例的覆盖目标，否则定向运行会误报。已有运行命令时先执行，遇到具体问题再按下表补读，路径相对本 Skill。

## 按需查询

| 要做的事或遇到的问题 | 先读 | 关键判断 |
|---|---|---|
| 创建工程、运行指定用例、定位失败 | [运行](references/runner.md) | 布局检查不运行 DUT；查看逐例结果，单看退出码不够。 |
| 映射引脚、位宽不符、数值相同却比较失败 | [端口](references/ports.md) | `Bundle` 是活信号；`sample()` 保存快照。与整数比较前对叶子调用 `as_int()`，不要把 X/Z 当零。 |
| 纯组合输入写入后读到旧值、等待卡住 | [组合求值](references/combinational.md) | 输入立即写；在同一个 `Execution` 内驱动后 `await CombStable()`，无需虚构时钟。 |
| 建 fixture、选驱动沿、等时钟或超时 | [时序](references/clock.md) | `Execution` 独占推进。先退出作用域，再由创建者关闭 backend，最后释放 DUT。 |
| 选择 Driver、实现背压或排查重复采样 | [握手](references/handshake.md) | 经过一拍不等于接受；`await driver.send(req)` 只等接受。监视器同步捕获快照。 |
| 比较响应、流水提交、丢响应或多响应 | [事务检查](references/scoreboard.md) | 直接比较用 `check`；需要跟踪响应才绑定 `submit` 和 `finish`。一个响应流只交给一个消费者。 |
| 需要完整的异步提交和收尾代码 | [可运行流水示例](references/pipeline.md) | 例中延迟固定为一拍，不能直接套用到可变延迟协议。 |
| 接有状态模型、乱序响应、预测时机 | [模型](references/model.md) | 按接受事件更新独立模型，明确 tag 和取消规则。 |
| 定义 bin、覆盖为零、分离自检覆盖 | [覆盖](references/coverage.md) | 从同一有效观察手工采样或绑定到 Execution，二选一。命中不证明结果正确。 |

## 最小验证步骤

1. 用一笔合法输入验证真实驱动、采样、独立比较和收尾。示例中的 `MemoryBackend` 用于演示，不能作为真实 RTL 的结果。
2. 调试检查器时，在独立自检中只改一个字段，确认错误在预期比较点被识别。真实用例保留首次失败；不要等到输出恰好等于期望值再读。
3. 用项目指定的执行入口定向复验，再按影响范围合并回归。由宿主管理工程、测试或覆盖时，使用宿主提供的操作。独立工程用 `toffee check .` 检查布局，`toffee run tests/test_unit.py::test_one` 运行实际节点（替换路径和名称）。

只查签名时优先用宿主提供的版本查询；独立环境可在测试解释器运行 `python -c 'import inspect, toffee; print(inspect.signature(toffee.Bundle.bind))'`，无需新建探查用例。切换 Toffee 版本后从 `toffee skill` 显示的位置重新加载。更多主题见[功能索引](https://github.com/XS-MLVP/toffee/blob/main/docs/zh/reference/feature-map.md)，接口以本次安装版本为准。
