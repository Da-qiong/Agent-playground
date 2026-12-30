"""PDF tool receives only imported file IDs; host paths are never accepted."""

import json
import re
import shlex

from .command import CommandTool
from .contracts import ErrorCode, ToolCall, ToolError, ToolResult
from .files import integer


class DocumentTool:
    def __init__(self, session):
        self.session = session
        self.command = CommandTool(session.run_command)

    def execute(self, call):
        def fail(code, message, data=None):
            return ToolResult(call.call_id, call.name, False, data, ToolError(code, message))

        try:
            args = call.arguments
            if set(args) - {"file_id", "start_page", "max_pages"}:
                raise ValueError("只接受 file_id、start_page 和 max_pages")
            file_id = args.get("file_id")
            if not isinstance(file_id, str) or not re.fullmatch(r"file_[0-9a-f]{32}", file_id):
                raise ValueError("file_id 必须来自本任务的导入结果")
            start = integer(args.get("start_page", 1), "start_page", 1, 100)
            count = integer(args.get("max_pages", 3), "max_pages", 1, 3)
        except ValueError as exc:
            return fail(ErrorCode.INVALID_ARGUMENTS, str(exc))
        imported = next((f for f in self.session.imported_files if f["file_id"] == file_id), None)
        if imported is None:
            return fail(ErrorCode.FILE_NOT_FOUND, "文件未导入当前任务")
        if imported.get("media_type") != "application/pdf":
            return fail(ErrorCode.UNSUPPORTED_FILE_TYPE, "当前 read_document 仅支持 PDF")
        command = shlex.join(["python", "/opt/agent_pdf/reader.py", file_id,
                              imported["sha256"], str(start), str(count)])
        executed = self.command.execute(ToolCall(call.call_id, call.name, {"command": command, "timeout_seconds": 10}))
        if not executed.ok:
            return executed
        if executed.data.get("stdout_truncated") or executed.data.get("stderr_truncated"):
            return fail(ErrorCode.OUTPUT_LIMIT_EXCEEDED, "PDF 工具输出截断")
        try:
            parsed = json.loads(executed.data["stdout"])
            if type(parsed.get("ok")) is not bool:
                raise ValueError("invalid status")
            data = parsed.get("data")
            if data is not None and not isinstance(data, dict):
                raise ValueError("invalid data")
            if parsed["ok"]:
                if data is None or not isinstance(data.get("pages"), list):
                    raise ValueError("missing pages")
                return ToolResult(call.call_id, call.name, True, {
                    **data, "execution": executed.data["execution"]}, None)
            code = ErrorCode(parsed["error"]["code"])
            return fail(code, parsed["error"]["message"], {
                **(data or {}), "execution": executed.data["execution"]})
        except (ValueError, TypeError, KeyError, AttributeError):
            return fail(ErrorCode.EXECUTOR_ERROR, "PDF 解析器未返回有效的结构化结果")
