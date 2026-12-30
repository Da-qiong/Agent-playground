# 隔离 PDF 文字读取（小文件原型）

## 本轮任务 prompt

> 增加应用显式选择的 PDF 专用会话，普通 TaskSession 仍使用原 BusyBox 镜像。PDF 依赖只安装到专用容器镜像，构建时联网，运行时继续非 root、断网、只读根目录、禁止提权并保留资源限制。PDF 导入复用已有 32 KiB 和每任务 4 文件限制，宿主只做有界读取和文件头检查，不解析 PDF。新工具 read_document 只接受本任务导入的 file_id，支持页码分页，返回提取方式、文字、警告及截断标记。拒绝加密、损坏、超过页数限制和摘要不匹配的文件。没有文字时明确说明可能为空白或需要 OCR，不能声称读懂了图片。不要实现 OCR、联网或模型调用。用假执行器测试参数与协议，再用自生成样例验证分页、失败分类和清理。

## 构建与使用

在项目根目录执行（构建会访问官方镜像源和 PyPI）：

```powershell
docker build --tag agent-playground-pdf:0.2 docker/pdf
python -m unittest discover -s tests -v
python scripts/smoke_pdf.py
```

基础 Python 镜像在 Dockerfile 中按 digest 固定，pypdf 固定为 7.1.0。构建上下文由 `.dockerignore` 限定为 Dockerfile 和解析脚本，不包含项目其他文件、密钥或个人文档。运行时不会自动构建或拉取；缺少镜像即报错。专用沙箱在预检后将本地标签解析为 image ID，本次任务按该 ID 创建容器。

```python
from pathlib import Path
from agent_playground.runtime.pdf_session import PdfTaskSession
from agent_playground.tools import ToolCall, ToolRegistry

with PdfTaskSession() as session:
    # 必须来自用户明确选择。此处为占位路径，不从模型输出获取。
    imported = session.import_file(Path(r"C:\selected\example.pdf"))
    tools = ToolRegistry(session=session)
    result = tools.dispatch(ToolCall("page-1", "read_document", {
        "file_id": imported["file_id"], "start_page": 1, "max_pages": 3,
    }))
    print(result.to_dict())
print(session.close_report)
```

仅 `PdfTaskSession` 注册 `read_document`。现有 `TaskSession` 和一次性执行路径继续工作，不向模型开放镜像或宿主路径选择。PDF 会话也支持原文本导入和工作区工具。

## 文件职责

- `runtime/pdf_session.py`：显式选择 PDF 镜像和 PDF 导入方式。
- `tools/documents.py`：校验 file_id 与页码，核对当前任务导入清单，转换工具结果。
- `docker/pdf/reader.py`：仅在容器中解析。以禁止跟随链接、非阻塞方式打开普通文件，读取有界字节快照，验证 SHA-256 后在内存中解析。
- `scripts/smoke_pdf.py`、`tests/fixtures/pdf/`：真实验收与自生成测试样例，不使用个人文件。
- `scripts/make_pdf_fixtures.py`：开发时重建样例，需要 reportlab；不是运行依赖。损坏 PDF 样例是故意构造的失败测试。

## 输出与限制

- PDF 单文件最多 2 MiB、最多 100 页；每次最多读取 3 页，每页最多返回 4096 字符，聊天最多汇总 16000 字符、24 页，超限会提示。
- `pages` 保留 1 起始页码、`method=text_extraction`、`text`、`warnings`、`text_truncated`。
- `has_more/next_page` 表示后面还有页，不表示当前页被截掉的文字可以用页码分页取回。`text_truncated=true` 必须向使用者说明本页不完整。
- 本次请求所有页均无可提取文字时返回 `NO_EXTRACTABLE_TEXT`，同时保留页码和警告；混合文档中的空页保留警告。空页不一定是扫描件。
- 其他错误包括 `ENCRYPTED_DOCUMENT`、`INVALID_DOCUMENT`、`DOCUMENT_CHANGED`、`DOCUMENT_LIMIT_EXCEEDED`。模型不能从其他任务读取 file_id。
- 解析期限为 10 秒；仍使用 256 MiB 内存和 1 CPU 等原隔离参数。压缩内容解析可能耗尽内存或时间，此时按执行器失败/超时处理，不会在宿主解析或自动重试。
- 尚无 OCR、图片理解、复杂表格结构恢复、中文/多栏版式质量评测或大文件支持；当前返回文字顺序不等于准确的视觉布局。
- 这是受限原型，不能将容器和 pypdf 视为绝对安全保证。任务仍按受信任串行开发模式使用。

## 验收记录

2026-11-15：70 项单元测试通过；12 项真实 PDF 检查通过，两个任务容器均已清理。对正常文字页和长文字测试页做了渲染检查。空白、加密、损坏样例仅用于验证对应错误行为。

测试通过证明当前样例及边界符合预期，不代表已经覆盖任意真实 PDF。镜像保留供后续运行，测试容器不会保留。

参考：[pypdf 官方文字提取说明](https://pypdf.readthedocs.io/en/stable/user/extract-text.html)说明了文字提取、扫描页和解析内存的限制。
