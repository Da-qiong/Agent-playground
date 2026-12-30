"""An explicit allowlist of tool handlers, not dynamic imports or eval."""

from .command import CommandTool, Executor
from .contracts import ErrorCode, ToolCall, ToolError, ToolResult
from .files import WorkspaceTools
from .documents import DocumentTool
from copy import deepcopy
from .specs import SPECS


class ToolRegistry:
    def __init__(self, executor: Executor | None = None, *, session=None):
        if executor is not None and session is not None:
            raise ValueError("executor 与 session 不能同时指定")
        if session is not None:
            executor = session.run_command
        command = CommandTool(executor)
        self._handlers = {command.name: command.execute}
        if session is not None:
            files = WorkspaceTools(executor)
            self._handlers.update(list_files=files.list_files, read_file=files.read_file)
            # Explicit application choice, not a model-controlled flag.
            from ..runtime.pdf_session import PdfTaskSession
            if isinstance(session, PdfTaskSession):
                self._handlers["read_document"] = DocumentTool(session).execute

    def definitions(self):
        return [deepcopy(SPECS[name]) for name in self._handlers]

    def dispatch(self, request: object) -> ToolResult:
        if isinstance(request, ToolCall):
            request = {"call_id": request.call_id, "name": request.name, "arguments": request.arguments}
        fields = request if isinstance(request, dict) else {}
        call_id = fields.get("call_id")
        name = fields.get("name")
        valid_id = isinstance(call_id, str) and bool(call_id.strip())
        valid_name = isinstance(name, str) and bool(name.strip())
        if (not isinstance(request, dict)
                or set(fields) != {"call_id", "name", "arguments"}
                or not valid_id or not valid_name
                or not isinstance(fields.get("arguments"), dict)):
            return ToolResult(
                call_id if valid_id else None, name if valid_name else None, False, None,
                ToolError(ErrorCode.INVALID_ARGUMENTS,
                          "请求必须且只能包含非空字符串 call_id、name，以及对象 arguments"),
            )
        handler = self._handlers.get(name)
        if handler is None:
            return ToolResult(call_id, name, False, None,
                              ToolError(ErrorCode.UNKNOWN_TOOL, f"未注册的工具：{name}"))
        return handler(ToolCall(call_id, name, fields["arguments"]))
