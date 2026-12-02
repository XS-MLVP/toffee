# 初始化和检查验证工程

## 新建工程

```shell
toffee init ./verification
toffee check ./verification
```

`init` 只建 `env/`、`tests/`、`dut/`，并在 `toffee.toml` 记录 `dut_package = "dut"`。
`dut/` 留给之后编译出的 DUT Python 包，不是 RTL 源码目录。已有 `env.py` 就保留它，
不另建 `env/`；反复执行也不覆盖文件。初始化不编译、复制或加载 DUT，不生成占位测试。

已有 DUT 包时，登记它的实际目录。相对路径以**被初始化的工程**为起点：

```shell
toffee init ./verification --dut-package ../build/MyDut
```

这只登记位置，不接管构建，也不修改 Python 导入路径。实际加载配置由项目的 fixture
负责。空的 `dut/` 可以通过布局检查，不表示已构建，更不表示可运行。

## 检查已有工程

已有工程可以直接 `toffee check <目录>`，不需要先初始化。组件复杂了，可以拆成同名
子包，例如将 `env/monitor.py` 改为 `env/monitor/`；不能同时保留两处。同一个套件
有多个 DUT 时，也可以检查有 `testbenches/<DUT>/` 的套件根，或只选其中一个 DUT。
不强制每个 DUT 都有 Driver、Monitor 和 Scoreboard；小工程可在一个 `env.py` 里组合组件。

| 位置 | 主要检查 |
| --- | --- |
| `env.py`、`env/` 的入口、`agent` | 可以组装组件；不能反过来依赖用例。普通的信号读取或时间辅助模块不因放在 `env/` 下就被当作组装代码。 |
| `driver`、`monitor` | 不相互依赖，也不依赖组装层或 `checker`。放错位置的 Toffee 组件会报错，例如在 `monitor/` 定义 Driver 子类。 |
| `checker` / `scoreboard` | 可以检查观察结果，不能反过来依赖 Driver 或 Env/Agent。可以直接使用 Toffee 的 `Scoreboard`，不必写子类。 |
| `model`、`bundle` / `ports`、`transactions` | 不反向导入运行时组件。共享的事务数据和字段定义不应放在 Driver 或 Monitor 中再被各层引用。 |
| `tests/` | 用例可以直接调用已有 Driver（如 `await driver.send(req)`），不必为了通过检查另包一层 Agent。组件不能反过来依赖用例。 |

检查可识别的导入、经辅助模块的间接依赖、重导出和继承链。实现 Toffee Driver 或 Monitor
完整接口的类，要继承相应框架基类，间接继承也算。仅解码或整理数据的普通类不受这条约束。
`monitor/` 的代码和能识别的 Monitor 子类不能写引脚。检查会指出已知的 Toffee 写信号接口，
也能在 `dut.<引脚>`、标注为 `XData` 的变量等位置识别直接写入；不会把任意对象的 `Set()` 当成写引脚。
仿真时，[同步采样回调](subscriptions.md)和内置 Ready/Valid Monitor 的解码也不允许通过 Toffee 接口写信号或提交驱动。
直接调用底层原生对象并不经过这道运行时检查，仍要靠清楚的接线边界和源码检查。
检查不执行工程代码、不沿源码符号链接读取外部文件、不启动仿真。动态导入、外部基类、
运行时接线和采样时机不能靠静态检查证明；仍要用 [回归测试](runner.md) 验证行为。

默认打印文件、行号和原因；加 `--json` 可用于自动化。有诊断时退出码为 1，
没有则为 0。上层插件也可直接使用同一套 Python 接口，不必解析终端文字：

```python
from toffee.project import check_project, init_project

layout = init_project("verification")
result = check_project(layout.root)
for diagnostic in result.diagnostics:
    print(diagnostic)
```
