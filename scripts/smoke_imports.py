"""Opt-in import acceptance; only reads generated TemporaryDirectory fixtures."""

import hashlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_playground.runtime import SessionStateError, TaskSession
from agent_playground.runtime.imports import FileImportError
from agent_playground.tools import ErrorCode, ToolCall, ToolRegistry

checks = []


def record(name, passed):
    checks.append({"name": name, "passed": bool(passed)})


with tempfile.TemporaryDirectory(prefix="agent-import-fixture-") as folder:
    root = Path(folder)
    content = "中文\r\n$(touch INJECTED)\n".encode("utf-8")
    source = root / "user ' notes.txt"
    source.write_bytes(content)
    empty = root / "empty.md"
    empty.write_bytes(b"")
    full = root / "full.txt"
    full.write_bytes(b"x" * 32768)
    bad = root / "bad.txt"
    with TaskSession() as session:
        for label, raw in (("binary_rejected", b"\x00"), ("oversized_rejected", b"x" * 32769)):
            bad.write_bytes(raw)
            try:
                session.import_file(bad)
            except FileImportError:
                record(label, True)
            else:
                record(label, False)
        first = session.import_file(source)
        duplicate = session.import_file(source)
        empty_meta = session.import_file(empty)
        full_meta = session.import_file(full)
        record("same_name_unique_paths", first["path"] != duplicate["path"])
        record("digest_verified", first["sha256"] == hashlib.sha256(content).hexdigest())
        record("metadata_hides_host_path", folder not in json.dumps(session.imported_files))
        try:
            session.import_file(source)
        except FileImportError:
            record("four_file_limit", True)
        else:
            record("four_file_limit", False)

        tools = ToolRegistry(session=session)

        def read(meta):
            return tools.dispatch(ToolCall("read", "read_file", {"path": meta["path"]}))

        normal = read(first)
        blank = read(empty_meta)
        full_result = read(full_meta)
        record("unicode_and_crlf_preserved", normal.ok and normal.data["content"].encode("utf-8") == content)
        record("empty_import", blank.ok and blank.data["content"] == "")
        record("exact_size_import", full_result.ok and len(full_result.data["content"]) == 32768)
        record("content_not_executed", session.run_command("test ! -e /workspace/INJECTED")["status"] == "ok")
        try:
            session.import_file(source)
        except SessionStateError:
            record("late_import_rejected", True)
        else:
            record("late_import_rejected", False)
        denied = tools.dispatch(ToolCall("import", "import_file", {"source": str(source)}))
        record("not_a_model_tool", denied.error.code == ErrorCode.UNKNOWN_TOOL)
        changed = session.run_command(f"chmod 600 /workspace/{first['path']}; printf changed > /workspace/{first['path']}")
        record("copy_does_not_modify_source", changed["status"] == "ok" and source.read_bytes() == content)
    record("cleanup", session.close_report["cleanup_status"] == "succeeded")
print(json.dumps({"checks": checks, "cleanup": session.close_report}, ensure_ascii=False, indent=2))
sys.exit(0 if all(c["passed"] for c in checks) else 1)
