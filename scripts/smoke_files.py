"""Real tests using only generated files inside one restricted task sandbox."""

import json
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_playground.runtime import TaskSession
from agent_playground.tools import ErrorCode, ToolCall, ToolRegistry

checks = []


def record(name, passed):
    checks.append({"name": name, "passed": bool(passed)})


with TaskSession() as session:
    tools = ToolRegistry(session=session)

    def call(name, **arguments):
        return tools.dispatch(ToolCall("files", name, arguments))

    odd = "odd ' $(touch INJECTED).txt"
    setup = session.run_command(
        "mkdir /workspace/docs; "
        "printf 'line1\\nline2\\nline3' > /workspace/docs/notes.txt; "
        "printf '' > /workspace/empty.txt; "
        "printf '\\000' > /workspace/binary; "
        "head -c 32769 /dev/zero > /workspace/large; "
        "ln -s /etc/passwd /workspace/link; "
        "ln -s /etc /workspace/linkdir; "
        "mkfifo /workspace/pipe; "
        f"printf safe > {shlex.quote('/workspace/' + odd)}"
    )
    if setup["status"] != "ok":
        raise RuntimeError(f"Fixture creation failed: {setup}")
    listed = call("list_files")
    record("list_workspace", listed.ok and any(e["name"] == "docs" and e["type"] == "directory"
                                               for e in listed.data["entries"]))
    links = [e for e in listed.data["entries"] if e["name"] == "link"] if listed.ok else []
    record("list_symlink_without_following", links and links[0]["type"] == "symlink")
    first = call("read_file", path="docs/notes.txt", max_lines=2)
    record("read_first_page", first.ok and first.data["content"] == "line1\nline2\n"
           and first.data["next_line"] == 3)
    second = call("read_file", path="docs/notes.txt", start_line=3)
    record("read_last_page", second.ok and second.data["content"] == "line3" and not second.data["has_more"])
    empty = call("read_file", path="empty.txt")
    record("empty_text", empty.ok and empty.data["content"] == "")
    odd_read = call("read_file", path=odd)
    record("literal_shell_metacharacters", odd_read.ok and odd_read.data["content"] == "safe"
           and session.run_command("test ! -e /workspace/INJECTED")["status"] == "ok")
    for label, path, expected in [
        ("traversal_rejected", "../etc/passwd", ErrorCode.PATH_NOT_ALLOWED),
        ("absolute_rejected", "/etc/passwd", ErrorCode.PATH_NOT_ALLOWED),
        ("symlink_rejected", "link", ErrorCode.PATH_NOT_ALLOWED),
        ("ancestor_symlink_rejected", "linkdir/passwd", ErrorCode.PATH_NOT_ALLOWED),
        ("missing_file", "missing", ErrorCode.FILE_NOT_FOUND),
        ("fifo_rejected", "pipe", ErrorCode.UNSUPPORTED_FILE_TYPE),
        ("directory_rejected", "docs", ErrorCode.UNSUPPORTED_FILE_TYPE),
        ("binary_rejected", "binary", ErrorCode.NOT_TEXT),
        ("large_file_rejected", "large", ErrorCode.FILE_TOO_LARGE),
    ]:
        result = call("read_file", path=path)
        record(label, not result.ok and result.error.code == expected)
    page1 = call("list_files", max_entries=1)
    page2 = call("list_files", max_entries=1, offset=1)
    record("directory_pagination", page1.ok and page2.ok and page1.data["has_more"]
           and page1.data["entries"] != page2.data["entries"])
record("cleanup", session.close_report["cleanup_status"] == "succeeded")
print(json.dumps({"checks": checks, "cleanup": session.close_report}, ensure_ascii=False, indent=2))
sys.exit(0 if all(c["passed"] for c in checks) else 1)
