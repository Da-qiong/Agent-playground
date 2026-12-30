"""Read-only workspace tools for trusted, sequential development tasks.

All filesystem work happens in the task container. Shell arguments are quoted;
file contents travel as base64, never as executable shell text.
"""

import base64
import binascii
import shlex

from .command import CommandTool, Executor
from .contracts import ErrorCode, ToolCall, ToolError, ToolResult

MAX_FILE_BYTES = 32768


class PathNotAllowed(ValueError):
    pass


def validate_path(value):
    if not isinstance(value, str) or not value:
        raise ValueError("path 必须是非空字符串")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ValueError("path 必须是有效 UTF-8 文本") from exc
    if size > 1024:
        raise ValueError("path 不能超过 1024 UTF-8 字节")
    if (value.startswith("/") or "\\" in value or ":" in value
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise PathNotAllowed("只允许 /workspace 内的相对路径，不允许控制字符")
    if value != "." and any(part in ("", ".", "..") for part in value.split("/")):
        raise PathNotAllowed("path 不允许空路径段、. 或 ..；工作区根目录请使用 .")
    return value


def integer(value, name, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} 必须是 {minimum} 到 {maximum} 的整数，不能是布尔值")
    return value


def path_checks(path):
    script = ("export LC_ALL=C\nset -o pipefail\n"
              "for tool in base64 stat head tr; do command -v \"$tool\" >/dev/null || exit 24; done\n"
              "target=/workspace\n[ ! -L \"$target\" ] || exit 21\n")
    for component in ([] if path == "." else path.split("/")):
        script += f'target="$target"/{shlex.quote(component)}\n'
        script += '[ ! -L "$target" ] || exit 21\n[ -e "$target" ] || exit 20\n'
    return script


class WorkspaceTools:
    def __init__(self, executor: Executor):
        self._command = CommandTool(executor)

    @staticmethod
    def failure(call, code, message, data=None):
        return ToolResult(call.call_id, call.name, False, data, ToolError(code, message))

    def _invoke(self, call, script):
        result = self._command.execute(ToolCall(call.call_id, call.name, {"command": script}))
        if not result.ok:
            codes = {
                20: (ErrorCode.FILE_NOT_FOUND, "路径不存在"),
                21: (ErrorCode.PATH_NOT_ALLOWED, "不允许访问符号链接或通过链接访问路径"),
                22: (ErrorCode.UNSUPPORTED_FILE_TYPE, "路径类型不适合当前工具"),
                23: (ErrorCode.FILE_TOO_LARGE, "首版只读取不超过 32 KiB 的文本文件"),
                24: (ErrorCode.FILE_ACCESS_ERROR, "无法读取路径或获取文件信息"),
            }
            if result.error.code == ErrorCode.COMMAND_FAILED:
                pair = codes.get(result.data.get("exit_code"))
                if pair:
                    return self.failure(call, *pair, result.data)
            return result
        if result.data.get("stdout_truncated") or result.data.get("stderr_truncated"):
            return self.failure(call, ErrorCode.OUTPUT_LIMIT_EXCEEDED,
                                "工具传输输出被截断，不能把不完整内容当成有效结果")
        return result

    def list_files(self, call):
        try:
            args = call.arguments
            if set(args) - {"path", "offset", "max_entries"}:
                raise ValueError("只允许 path、offset 和 max_entries")
            path = validate_path(args.get("path", "."))
            offset = integer(args.get("offset", 0), "offset", 0, 10000)
            limit = integer(args.get("max_entries", 50), "max_entries", 1, 100)
        except PathNotAllowed as exc:
            return self.failure(call, ErrorCode.PATH_NOT_ALLOWED, str(exc))
        except ValueError as exc:
            return self.failure(call, ErrorCode.INVALID_ARGUMENTS, str(exc))
        script = path_checks(path) + f'''
[ -d "$target" ] || exit 22
[ -r "$target" ] && [ -x "$target" ] || exit 24
seen=0
sent=0
for entry in "$target"/* "$target"/.[!.]* "$target"/..?*; do
    [ -e "$entry" ] || [ -L "$entry" ] || continue
    if [ "$seen" -lt {offset} ]; then seen=$((seen + 1)); continue; fi
    if [ "$sent" -ge {limit} ]; then printf 'MORE\\n'; break; fi
    size=-1
    if [ -L "$entry" ]; then kind=symlink
    elif [ -d "$entry" ]; then kind=directory
    elif [ -f "$entry" ]; then kind=file; size=$(stat -c %s "$entry") || exit 24
    else kind=other; fi
    encoded=$(printf '%s' "${{entry##*/}}" | base64 | tr -d '\\n') || exit 24
    printf '%s\\t%s\\t%s\\n' "$kind" "$size" "$encoded"
    sent=$((sent + 1))
done
'''
        result = self._invoke(call, script)
        if not result.ok:
            return result
        entries, has_more = [], False
        try:
            rows = result.data["stdout"].splitlines()
            for index, row in enumerate(rows):
                if row == "MORE" and index == len(rows) - 1:
                    has_more = True
                    continue
                kind, size, encoded = row.split("\t")
                if kind not in ("file", "directory", "symlink", "other"):
                    raise ValueError("invalid entry type")
                name = base64.b64decode(encoded, validate=True).decode("utf-8")
                entries.append({"name": name, "type": kind,
                                "size_bytes": int(size) if kind == "file" else None})
            if len(entries) > limit:
                raise ValueError("too many entries")
        except (ValueError, UnicodeError, binascii.Error):
            return self.failure(call, ErrorCode.EXECUTOR_ERROR, "目录输出格式错误或文件名不是 UTF-8")
        return ToolResult(call.call_id, call.name, True, {
            "path": path, "entries": entries, "has_more": has_more,
            "next_offset": offset + len(entries) if has_more else None,
            "execution": result.data["execution"],
        }, None)

    def read_file(self, call):
        try:
            args = call.arguments
            if set(args) - {"path", "start_line", "max_lines"}:
                raise ValueError("只允许 path、start_line 和 max_lines")
            path = validate_path(args.get("path"))
            start = integer(args.get("start_line", 1), "start_line", 1, 1000000)
            limit = integer(args.get("max_lines", 100), "max_lines", 1, 200)
        except PathNotAllowed as exc:
            return self.failure(call, ErrorCode.PATH_NOT_ALLOWED, str(exc))
        except ValueError as exc:
            return self.failure(call, ErrorCode.INVALID_ARGUMENTS, str(exc))
        script = path_checks(path) + f'''
[ -f "$target" ] || exit 22
[ -r "$target" ] || exit 24
size=$(stat -c %s "$target") || exit 24
[ "$size" -le {MAX_FILE_BYTES} ] || exit 23
set -o pipefail
head -c {MAX_FILE_BYTES + 1} "$target" | base64 || exit 24
'''
        result = self._invoke(call, script)
        if not result.ok:
            return result
        try:
            raw = base64.b64decode("".join(result.data["stdout"].split()), validate=True)
        except (ValueError, binascii.Error):
            return self.failure(call, ErrorCode.EXECUTOR_ERROR, "文件传输编码无效")
        if len(raw) > MAX_FILE_BYTES:
            return self.failure(call, ErrorCode.FILE_TOO_LARGE, "读取时文件超过 32 KiB")
        try:
            text = raw.decode("utf-8")
            if any(ord(c) < 32 and c not in "\n\r\t" for c in text):
                raise ValueError("binary control character")
        except (UnicodeError, ValueError):
            return self.failure(call, ErrorCode.NOT_TEXT, "当前仅支持 UTF-8 文本，不支持二进制或 OCR")
        lines = text.splitlines(keepends=True)
        selected = lines[start - 1:start - 1 + limit]
        has_more = start - 1 + len(selected) < len(lines)
        return ToolResult(call.call_id, call.name, True, {
            "path": path, "content": "".join(selected), "start_line": start,
            "lines_returned": len(selected), "has_more": has_more,
            "next_line": start + len(selected) if has_more else None,
            "execution": result.data["execution"],
        }, None)
