# 受控文本导入

本轮目标：把用户明确选择的一个本地文本文件复制进任务沙箱，再交给已有文件工具读取。导入不是模型工具，不提供任意宿主文件读取能力。

## 使用方式

```python
from pathlib import Path
from agent_playground.runtime import TaskSession
from agent_playground.tools import ToolCall, ToolRegistry

# 此路径必须来自用户明确选择。不要从模型输出获取宿主路径。
selected = Path(r"C:\path\chosen-by-user\notes.txt")
with TaskSession() as session:
    imported = session.import_file(selected)
    tools = ToolRegistry(session=session)
    result = tools.dispatch(ToolCall("read-1", "read_file", {"path": imported["path"]}))
    print(result.to_dict())
print(session.close_report)
```

示例中的路径为占位符，未访问它。API 本身不能证明用户授权；未来 UI 必须从文件选择器传入路径，并与模型输出通道隔离。

## 明确边界

- 仅接受本地绝对路径的普通文件；拒绝 UNC、备用数据流、目录、符号链接、目录联接及其他 reparse point。
- 支持 `.txt`、`.md`、`.csv`、`.tsv`、`.json`、`.log`，内容须为 UTF-8 文本。扩展名只是允许列表，不代表已经解析或验证 JSON/CSV 格式。
- 每个文件最多 32768 字节，每任务最多 4 个文件。读取上限之外多取 1 字节检测增长，不加载无限文件。
- 只允许活动会话首次工具执行前导入。首次实际命令开始后禁止导入，不与模型命令并行传输。
- 只生成副本，不挂载宿主目录，不修改源文件。返回随机 `file_id`、沙箱相对路径、原文件名、大小和 SHA-256，不返回宿主路径。
- 使用分块 base64 传输，文件内容不作为 shell 代码；校验沙箱副本 SHA-256 后才返回成功。副本默认 0400，但拥有者仍可通过命令修改权限，它不是不可变证据。
- 输入校验失败不消耗文件额度、不终止会话；传输失败、超时或校验和不一致终止并清理整个会话。不自动重试，清理失败沿用 SessionCleanupError。
- 原文件检查与打开之间仍不是全套 Windows 原子路径安全机制。当前面向受信任本地环境和串行开发，不承诺抵御有宿主写权限的恶意进程并发替换目录。
- 普通 TaskSession 仍仅支持文本；PDF 导入及解析通过显式的 [PdfTaskSession](pdf-reading.md) 提供。图片、OCR、用户文件选择 UI 和大文件流式导入尚未实现。

## 职责与任务 prompt

`runtime/imports.py` 检查用户选择的宿主文件，生成有界字节快照；`TaskSession.import_file` 负责导入时机、数量限制、容器内传输和校验；工具注册表保持不变。

> 实现宿主程序控制的 TaskSession.import_file(source)，不得注册成模型工具。只允许明确选择的本地绝对路径，拒绝链接、目录和网络路径；只读最多 32 KiB 的 UTF-8 文本，每任务最多 4 份。必须在首次任务命令前完成导入，模型不得提供宿主路径或目标容器参数。生成随机目标路径，传输文件副本并校验 SHA-256，不挂载宿主目录、不修改源文件、不自动重试。返回文件 ID、沙箱相对路径和摘要，不返回宿主路径。输入校验失败保留会话，传输失败终止并清理。先用假沙箱验证拒绝条件，再用自动生成的文本验证中文、换行、大小边界、同名文件、工具读取和清理。

## 验收命令

```powershell
python -m unittest discover -s tests -v
python scripts/smoke_imports.py
```

真实测试只在系统临时目录生成文本样例，测试后清理临时目录和任务容器，不读取个人文件。

2026-11-15 验收：62 项单元测试通过，新增导入真实验收 14 项全部通过。Docker 未启动时预检明确失败；启动后重跑通过，测试容器及样例已清理。
