"""Explicit opt-in integration tests: creates five restricted local containers."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_playground.sandbox import OUTPUT_LIMIT, run_command

cases = [
    ("success", "printf hello", 10, "ok", 0),
    ("command_failure", "printf problem >&2; exit 7", 10, "command_failed", 7),
    ("timeout_with_child", "sleep 30 & wait", 1, "timeout", None),
    ("bounded_output", "head -c 100000 /dev/zero | tr '\\000' x", 10, "ok", 0),
    ("readonly_rejection", "touch /tmp/ap-executor-probe", 10, "command_failed", 1),
]
results = []
for name, command, timeout, status, code in cases:
    report = run_command(command, timeout)
    result = report.get("result", {})
    passed = report["status"] == status and result.get("exit_code") == code and report["cleanup_ok"]
    if name == "success":
        passed = passed and result.get("stdout") == "hello"
    if name == "command_failure":
        passed = passed and result.get("stderr") == "problem"
    if name == "readonly_rejection":
        passed = passed and "Read-only file system" in result.get("stderr", "")
    if name == "bounded_output":
        passed = passed and result.get("stdout_truncated") and len(result.get("stdout", "")) == OUTPUT_LIMIT
    # Keep logs compact while retaining verification and errors.
    if "result" in report:
        report["result"]["stdout"] = result["stdout"][:120]
    results.append({"case": name, "passed": bool(passed), "report": report})
print(json.dumps(results, ensure_ascii=False, indent=2))
sys.exit(0 if all(r["passed"] for r in results) else 1)
