"""Real PDF parsing of repository-owned generated fixtures; no personal input."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_playground.runtime.pdf_session import PdfTaskSession
from agent_playground.tools import ErrorCode, ToolCall, ToolRegistry

root = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "pdf"
checks = []


def record(name, passed):
    checks.append({"name": name, "passed": bool(passed)})


with PdfTaskSession() as session:
    imported = {name: session.import_file(root / name) for name in ("text.pdf", "blank.pdf", "encrypted.pdf", "damaged.pdf")}
    tools = ToolRegistry(session=session)

    def read(name, **kwargs):
        return tools.dispatch(ToolCall("pdf", "read_document", {"file_id": imported[name]["file_id"], **kwargs}))

    first = read("text.pdf", max_pages=1)
    record("text_and_page_reference", first.ok and first.data["pages"][0]["page"] == 1
           and "page one" in first.data["pages"][0]["text"])
    record("pagination", first.ok and first.data["next_page"] == 2)
    second = read("text.pdf", start_page=2)
    record("second_page", second.ok and "Second page" in second.data["pages"][0]["text"] and not second.data["has_more"])
    record("out_of_range", read("text.pdf", start_page=3).error.code == ErrorCode.INVALID_ARGUMENTS)
    blank = read("blank.pdf")
    record("empty_text_not_success", blank.error.code == ErrorCode.NO_EXTRACTABLE_TEXT and blank.data["pages"][0]["warnings"])
    record("encrypted_rejected", read("encrypted.pdf").error.code == ErrorCode.ENCRYPTED_DOCUMENT)
    record("damaged_rejected", read("damaged.pdf").error.code == ErrorCode.INVALID_DOCUMENT)
    target = "/workspace/" + imported["text.pdf"]["path"]
    session.run_command(f"chmod 600 {target}; printf changed > {target}")
    record("modified_copy_rejected", read("text.pdf").error.code == ErrorCode.DOCUMENT_CHANGED)
record("cleanup_first_session", session.close_report["cleanup_status"] == "succeeded")

with PdfTaskSession() as long_session:
    item = long_session.import_file(root / "long.pdf")
    tool = ToolRegistry(session=long_session)
    result = tool.dispatch(ToolCall("long", "read_document", {"file_id": item["file_id"]}))
    record("explicit_text_truncation", result.ok and result.data["pages"][0]["text_truncated"]
           and len(result.data["pages"][0]["text"]) == 4096)
    security = long_session.run_command("id -u; grep Seccomp: /proc/self/status; ip route")
    record("nonroot_seccomp", security["status"] == "ok" and "65534" in security["result"]["stdout"]
           and "Seccomp:\t2" in security["result"]["stdout"])
record("cleanup_second_session", long_session.close_report["cleanup_status"] == "succeeded")
print(json.dumps({"checks": checks, "cleanup": [session.close_report, long_session.close_report]}, ensure_ascii=False, indent=2))
sys.exit(0 if all(c["passed"] for c in checks) else 1)
