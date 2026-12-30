# 最小工具接口

默认仅注册 `run_command`，不接模型、不重试、不联网。默认委托已有 `sandbox.run_command` 创建独立容器，执行后清理；也可注入 `TaskSession.run_command`，在一次任务中复用容器，见[任务级会话](task-session.md)。显式使用 `ToolRegistry(session=session)` 时，还会注册 [list_files 和 read_file](file-tools.md)。

## 文件职责与调用顺序

```text
ToolRegistry.dispatch(request)
  → registry.py：检查请求外层结构，只查找显式工具名单
  → command.py：检查命令参数，调用执行器，转换结果
  → sandbox.run_command：已有 Docker 执行与清理
  → contracts.py 中定义的 ToolResult
```

`contracts.py` 定义数据类与六种错误码，不启动 Docker。类型注解本身不校验输入；即使调用方构造了 `ToolCall`，分发器也会检查实际值。

## 使用示例

以下代码会通过真实执行器启动受限容器；单元测试使用注入的假执行器，不运行 Docker。

```python
import json
from agent_playground.tools import ToolRegistry

registry = ToolRegistry()
result = registry.dispatch({
    "call_id": "call_001",
    "name": "run_command",
    "arguments": {
        "command": "printf hello",
        "timeout_seconds": 10,
    },
})
print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
```

请求外层只接受 `call_id`、`name`、`arguments`。前两项必须是非空字符串，后一项必须是对象。无法获取有效调用 ID 或工具名时，错误结果对应字段为 `null`，不会编造关联信息。

参数规则：

- `command` 必填，必须是非空字符串，保留原文，不自动 trim 或重写。
- 长度最多 8192 UTF-8 字节；无效 Unicode 和不能传入进程参数的 NUL 字符会被拒绝。
- `timeout_seconds` 可省略，默认 10；必须是 `(0, 60]` 内的有限整数或浮点数。
- 不将字符串、布尔值转换为数值；拒绝额外字段。

结果外层固定为 `call_id`、`name`、`ok`、`data`、`error`。命令已执行时，`data` 保留退出码、stdout/stderr、截断标记和执行耗时；`data.execution` 保存原执行器的任务 ID、容器名、状态、清理结果和诊断信息。转换不会修改原报告。

## 错误分类

| 错误码 | 含义 |
| --- | --- |
| `UNKNOWN_TOOL` | 请求外层合法，但工具不在名单中；不执行 |
| `INVALID_ARGUMENTS` | 请求外层或工具参数不合法；不执行 |
| `COMMAND_FAILED` | 命令执行后以非零退出码结束 |
| `EXECUTION_TIMEOUT` | 命令超时，保留已经捕获的输出 |
| `EXECUTOR_ERROR` | 执行器异常、基础设施错误或返回报告不一致 |
| `CLEANUP_FAILED` | 执行器报告清理失败，优先于其他执行结果 |

外层请求校验在工具查找之前。清理失败时仍保留命令输出，不能因为命令退出码为 0 就报告成功。一次性执行报告必须包含 `cleanup_ok`；会话报告改用 `lifecycle=session`、`session_state` 和 `cleanup_status`。仅活动会话的正常/非零退出可报告 `pending`；超时或基础设施异常须终止会话并报告清理结果。状态缺失或矛盾视为执行器报告错误，不推断清理成功。

执行器直接抛异常时，没有可供保留的返回报告，因此 `data` 为 `null`；不能编造输出或清理状态。`KeyboardInterrupt` 和 `SystemExit` 不被工具层吞掉。当前不提供 `retryable`，也不实现自动重试。

## 测试方法

```powershell
python -m unittest discover -s tests -v
```

工具测试将 `Mock` 执行器传给 `ToolRegistry(executor=...)`。测试验证非法请求不会调用执行器、合法请求只调用一次、超时默认值及边界正确、各种错误正确转换，并保留已有输出。测试默认构造路径时也替换真实执行函数，不连接 Docker。

本轮验收：16 项工具层测试、7 项原执行器测试通过。未修改 Docker 安全策略或每次调用独立容器的生命周期。
