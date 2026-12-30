# 任务级沙箱会话

`runtime/session.py` 的 `TaskSession` 管理一个任务的资源；工具层负责请求校验和结果转换，`sandbox.py` 保持原有 Docker 配置不变。

```python
from agent_playground.runtime import TaskSession
from agent_playground.tools import ToolCall, ToolRegistry

session = TaskSession()
with session:
    tools = ToolRegistry(executor=session.run_command)
    created = tools.dispatch(ToolCall("1", "run_command", {
        "command": "printf hello > /workspace/note.txt",
    }))
    read = tools.dispatch(ToolCall("2", "run_command", {
        "command": "cat /workspace/note.txt",
    }))
    print(read.to_dict())

print(session.close_report)
```

## 状态与责任

| 状态 | 含义 | 能否执行 |
| --- | --- | --- |
| `new` | 尚未进入 `with` | 否 |
| `active` | 启动成功，任务可继续 | 是 |
| `closed` | 正常结束 | 否 |
| `aborted` | 超时、异常或清理失败，终止使用 | 否 |

会话不能重新进入，不接受外部容器 ID、镜像或 Docker 参数。每次创建唯一容器，由原执行器检查归属标签并清理。普通非零退出只表示这条命令失败，不结束会话。

命令超时后立即移除整个容器，避免遗留子进程继续修改工作区。取消、任务异常、启动失败会尝试清理，异常不会被吞掉。清理失败抛出 `SessionCleanupError`；`close_report` 保留失败原因，不自动重试。若任务本身同时抛异常，Python 异常链保留原始异常。

## 两种返回结构兼容

原一次性执行器的 `cleanup_ok` 保持不变，命令结束即清理。

会话内每次调用使用新的字段：

```json
{
  "lifecycle": "session",
  "session_state": "active",
  "cleanup_status": "pending",
  "status": "ok",
  "result": {"exit_code": 0, "stdout": "hello"}
}
```

上例省略其余命令结果字段。工具层把这些生命周期字段保存在 `data.execution`，输出仍在 `data.stdout` 等字段。`pending` 表示资源有意保留，不是清理失败，也不是已清理；不会同时返回 `cleanup_ok: true`。

离开 `with` 后读取 `session.close_report`，其中 `cleanup_status` 为 `succeeded` 或 `failed`。之前的调用报告是当时的快照，不会被悄悄改成“清理完成”。会话内若超时/异常终止，会在当前调用报告中包含实际清理结果。清理失败在工具层仍优先映射为 `CLEANUP_FAILED`，保留已捕获的输出。

## 验收命令

```powershell
# 假沙箱状态转换测试及所有原单元测试，不使用 Docker。
python -m unittest discover -s tests -v

# 显式运行真实 Docker 会话验收；创建后定向清理。
python scripts/smoke_session.py
```

真实验收覆盖：同任务文件共享、不同任务文件隔离、pending 语义、普通失败后继续、正常清理、任务异常清理、带子进程超时清理，以及超时和关闭后拒绝执行。

## 当前限制

- 仅支持串行调用；会话不提供线程安全或并发任务调度。
- 固定容器保活命令为 `sleep 3600`，最多保活一小时；容器提前退出时下一次调用拒绝复用并清理。它不是完整的任务预算控制系统。
- 不自动取消成功命令主动留下的后台进程；它们受容器资源限制，任务结束时一起清理。当前用于受信任开发测试，不是恶意代码审计结果。
- 每条命令仍有超时；预检、创建与清理单独限时，不是端到端任务总时限。
- Python 被强制杀死、断电或 Docker 无法访问时不能保证清理完成；保留唯一容器名用于人工核对，不进行全局清理。
- 任务结束清理失败需要调用方处理 `SessionCleanupError`，不能只查看最后一条工具调用是否成功。
