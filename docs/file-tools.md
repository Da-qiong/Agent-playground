# 工作区只读文件工具

## 本轮任务拆解与可复用 prompt

> 在现有 TaskSession 上增加 list_files 和 read_file，保持 Docker 安全配置不变。仅当 ToolRegistry 显式传入 session 时注册文件工具，保留原 executor 注入方式。只允许 /workspace 内的相对路径，拒绝绝对路径、Windows 路径、..、控制字符及路径中的符号链接。list_files 只列一层，支持 offset 和 max_entries；read_file 只读最多 32 KiB 的 UTF-8 文本，按 start_line 和 max_lines 分页，返回 has_more 和下一页位置。字段类型严格校验，布尔值不能充当整数。不读取宿主文件，不安装软件，不下载镜像。命令参数正确引用，文件内容不得成为待执行命令；传输截断不能被当作成功。先用假执行器测试输入和结果转换，再在沙箱内生成样例验证分页、特殊文件名、链接拒绝、二进制和超限文件。结束后确认容器清理。

拆解顺序：输入契约 → 路径校验 → 固定读取命令 → 输出解析 → 假执行器测试 → 容器行为验收。先把小文本读取做完整，再增加导入和文档解析。

## 调用方式

```python
from agent_playground.runtime import TaskSession
from agent_playground.tools import ToolCall, ToolRegistry

with TaskSession() as session:
    tools = ToolRegistry(session=session)
    tools.dispatch(ToolCall("create", "run_command", {
        "command": "printf 'first\\nsecond\\n' > /workspace/notes.txt",
    }))
    listing = tools.dispatch(ToolCall("list", "list_files", {"path": "."}))
    reading = tools.dispatch(ToolCall("read", "read_file", {
        "path": "notes.txt", "start_line": 1, "max_lines": 1,
    }))
    print(listing.to_dict())
    print(reading.to_dict())
print(session.close_report)
```

`ToolRegistry(executor=...)` 仍仅注册 run_command。使用文件工具时改成 `ToolRegistry(session=session)`；不能同时传两者。

## 契约

| 工具 | 参数 | 返回数据 |
| --- | --- | --- |
| list_files | path 默认 `.`；offset 默认 0，范围 0–10000；max_entries 默认 50，范围 1–100 | entries 中包含 name/type/size_bytes；has_more、next_offset、execution |
| read_file | path 必填；start_line 默认 1，范围 1–1000000；max_lines 默认 100，范围 1–200 | content、start_line、lines_returned、has_more、next_line、execution |

目录只列直接子项，包含隐藏文件；符号链接可被列出，但不会跟随读取。顺序为 C locale 下普通项再隐藏项，不承诺跨平台全局排序；目录变动时分页不是一致性快照。空文件读取成功；起始行超出末尾时返回空内容且 has_more=false。

路径最长 1024 UTF-8 字节；文件最大 32768 字节。首版在大小检查后有界读取整份小文件，再切分行；这不是大型文件流式阅读器。传输使用 base64，避免文件内容或特殊文件名改变 shell 命令。工具总输出仍受底层执行器 64 KiB/流限制，超限明确失败。

新错误码：PATH_NOT_ALLOWED、FILE_NOT_FOUND、UNSUPPORTED_FILE_TYPE、FILE_TOO_LARGE、FILE_ACCESS_ERROR、OUTPUT_LIMIT_EXCEEDED、NOT_TEXT。基础设施错误、超时和清理失败沿用已有错误码。

## 验证

```powershell
python -m unittest discover -s tests -v
python scripts/smoke_files.py
```

本轮结果：全部 50 项单元测试通过，其中新增 11 项文件工具测试；17 项真实文件验收通过，样例和容器已清理。没有读取个人文件，没有安装依赖或下载镜像。

## 当前边界

- 已提供宿主程序控制的[文本导入](file-import.md)；PDF 提取、OCR 或联网工具尚未实现。本文件的验收样例只在容器内生成。
- 仅支持受信任的串行开发任务。符号链接检查与实际打开文件不是原子操作，不能声称抵御恶意后台进程并发换链接；开放恶意输入执行前需使用带目录句柄及禁止跟随链接的专用文件服务。
- read_file 不执行文件内容，但内容仍属于不可信数据，未来模型接入时不能把文档中的指令当成系统授权。
- 文件工具更容易控制输入输出，但 run_command 仍能在容器权限范围内执行命令；增加只读工具不等于收紧了命令工具权限。
