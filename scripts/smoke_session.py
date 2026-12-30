"""Opt-in real Docker acceptance: task sharing, isolation, failure and timeout."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_playground.runtime import SessionStateError, TaskSession
from agent_playground.tools import ErrorCode, ToolCall, ToolRegistry

checks = []


def record(name, passed):
    checks.append({"name": name, "passed": bool(passed)})


def call(registry, command, timeout=10):
    return registry.dispatch(ToolCall("smoke", "run_command", {"command": command, "timeout_seconds": timeout}))


with TaskSession() as first:
    registry = ToolRegistry(first.run_command)
    write = call(registry, "printf shared > /workspace/task.txt")
    read = call(registry, "cat /workspace/task.txt")
    record("same_task_shares_files", write.ok and read.ok and read.data["stdout"] == "shared")
    record("active_cleanup_pending", read.data["execution"]["cleanup_status"] == "pending"
           and "cleanup_ok" not in read.data["execution"])
    failed = call(registry, "exit 7")
    record("nonzero_exit_keeps_session", failed.error.code == ErrorCode.COMMAND_FAILED
           and call(registry, "cat /workspace/task.txt").ok)
    with TaskSession() as second:
        isolated = second.run_command("test ! -e /workspace/task.txt")
        record("different_tasks_isolated", isolated["status"] == "ok"
               and isolated["container"] != read.data["execution"]["container"])
record("normal_cleanup", first.close_report["cleanup_status"] == "succeeded"
       and second.close_report["cleanup_status"] == "succeeded")

abnormal = TaskSession()
try:
    with abnormal:
        raise ValueError("intentional task exception")
except ValueError:
    record("exception_cleanup", abnormal.close_report["cleanup_status"] == "succeeded")

with TaskSession() as timed:
    registry = ToolRegistry(timed.run_command)
    result = call(registry, "printf started; sleep 30 & wait", 1)
    record("timeout_cleans_children", result.error.code == ErrorCode.EXECUTION_TIMEOUT
           and result.data["stdout"] == "started"
           and timed.close_report["cleanup_status"] == "succeeded")
    refused = call(registry, "printf should-not-run")
    record("timeout_refuses_next_call", refused.error.code == ErrorCode.EXECUTOR_ERROR
           and refused.data is None)
try:
    first.run_command("true")
except SessionStateError:
    record("closed_session_refuses_call", True)
else:
    record("closed_session_refuses_call", False)

print(json.dumps({"checks": checks, "cleanup_reports": [
    s.close_report for s in (first, second, abnormal, timed)]}, ensure_ascii=False, indent=2))
sys.exit(0 if all(c["passed"] for c in checks) else 1)
