"""Validate a tool call and adapt the existing sandbox report."""

from copy import deepcopy
from typing import Any, Callable

from .. import sandbox
from .contracts import ErrorCode, ToolCall, ToolError, ToolResult

Executor = Callable[..., dict[str, Any]]


def validate_arguments(arguments: object) -> tuple[str, int | float]:
    if not isinstance(arguments, dict):
        raise ValueError("arguments 必须是对象")
    if set(arguments) - {"command", "timeout_seconds"}:
        raise ValueError("只允许 command 和 timeout_seconds 参数")
    command = arguments.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command 必须是非空字符串")
    try:
        size = len(command.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ValueError("command 必须是有效的 UTF-8 文本") from exc
    if size > 8192:
        raise ValueError("command 不能超过 8192 UTF-8 字节")
    if "\x00" in command:
        raise ValueError("command 不能包含 NUL 字符")
    timeout = arguments.get("timeout_seconds", 10)
    # Exact types reject bool. The range comparison also rejects NaN/Infinity.
    if type(timeout) not in (int, float) or not 0 < timeout <= 60:
        raise ValueError("timeout_seconds 必须是大于 0 且不超过 60 的数值，不能是布尔值")
    return command, timeout


class CommandTool:
    name = "run_command"
    description = (
        "在程序管理的断网 Linux 沙箱中执行 shell 命令，返回退出码与有界输出。"
        "默认每次独立；注入任务会话时共享工作区，由会话结束时清理。不能指定 Docker 参数。"
    )

    def __init__(self, executor: Executor | None = None):
        self._executor = executor if executor is not None else sandbox.run_command

    def execute(self, call: ToolCall) -> ToolResult:
        def failed(code, message, data=None):
            return ToolResult(call.call_id, call.name, False, data, ToolError(code, message))

        try:
            command, timeout = validate_arguments(call.arguments)
        except ValueError as exc:
            return failed(ErrorCode.INVALID_ARGUMENTS, str(exc))
        try:
            report = self._executor(command, timeout=timeout)
        except Exception as exc:
            # An error after validation belongs to the executor, even if ValueError.
            # Do not swallow KeyboardInterrupt/SystemExit or infer cleanup success.
            return failed(ErrorCode.EXECUTOR_ERROR, f"执行器异常：{type(exc).__name__}: {exc}")
        if not isinstance(report, dict):
            return failed(ErrorCode.EXECUTOR_ERROR, "执行器返回的报告不是对象")

        result = report.get("result")
        data = deepcopy(result) if isinstance(result, dict) else {}
        # Keep cleanup diagnostics, task identity, and original status alongside output.
        data["execution"] = deepcopy({k: v for k, v in report.items() if k != "result"})
        if ("cleanup_error" in report or report.get("cleanup_ok") is False
                or report.get("cleanup_status") == "failed"):
            return failed(ErrorCode.CLEANUP_FAILED,
                          str(report.get("cleanup_error") or "未能确认任务容器清理完成"), data)
        session_report = report.get("lifecycle") == "session"
        if session_report:
            cleanup = report.get("cleanup_status")
            state = report.get("session_state")
            valid = (
                cleanup == "pending" and state == "active" and report.get("status") in ("ok", "command_failed")
                or cleanup == "succeeded" and state == "aborted" and report.get("status") in ("error", "timeout")
            )
            if not valid or "cleanup_ok" in report:
                return failed(ErrorCode.EXECUTOR_ERROR, "会话状态与清理状态不一致", data)
        elif report.get("cleanup_ok") is not True:
            return failed(ErrorCode.EXECUTOR_ERROR, "执行器报告缺少明确的清理结果", data)

        status = report.get("status")
        if status == "error":
            return failed(ErrorCode.EXECUTOR_ERROR, str(report.get("error") or "执行器失败"), data)
        if not isinstance(result, dict):
            return failed(ErrorCode.EXECUTOR_ERROR, "执行器报告缺少命令结果", data)
        if status == "timeout" and result.get("timed_out") is True:
            return failed(ErrorCode.EXECUTION_TIMEOUT, "命令执行超时", data)
        code = result.get("exit_code")
        if type(code) is int and result.get("timed_out") is False:
            if status == "command_failed" and code != 0:
                return failed(ErrorCode.COMMAND_FAILED, f"命令以非零退出码 {code} 结束", data)
            if status == "ok" and code == 0:
                return ToolResult(call.call_id, call.name, True, data, None)
        return failed(ErrorCode.EXECUTOR_ERROR, "执行器报告状态与命令结果不一致", data)
