"""Explicit scripted-model integration tests; verifies plumbing, not intelligence."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent_playground.agent import ScriptedModel, run_agent

sys.stdout.reconfigure(encoding="utf-8")


def action(call_id, name="run_command", **arguments):
    return {"type": "tool_call", "call_id": call_id, "name": name, "arguments": arguments}


final = {"type": "final", "text": "Scripted test ended; inspect observations."}
scenarios = [
    ("create_read_finish", [action("1", command="printf hello > /workspace/note.txt"),
                            action("2", "read_file", path="note.txt"), final], {}, "completed"),
    ("error_then_correction", [action("1", "read_file", path="missing"),
                               action("2", command="printf repaired > /workspace/note.txt"),
                               action("3", "read_file", path="note.txt"), final], {}, "completed"),
    ("step_limit", [action("1", command="true"), final], {"max_steps": 1}, "step_limit"),
    ("timeout", [action("1", command="sleep 30 & wait", timeout_seconds=1), final], {}, "session_aborted"),
]
results = []
for name, actions, options, expected in scenarios:
    report = run_agent("Scripted plumbing test", ScriptedModel(actions), **options)
    passed = report["status"] == expected and report["cleanup"]["cleanup_status"] == "succeeded"
    if name == "create_read_finish":
        passed = passed and report["events"][1]["tool_result"]["data"]["content"] == "hello"
    if name == "error_then_correction":
        passed = passed and report["metrics"]["tool_failures"] == 1 and report["events"][2]["tool_result"]["data"]["content"] == "repaired"
    if name == "timeout":
        passed = passed and report["metrics"]["model_calls"] == 1
    results.append({"scenario": name, "passed": bool(passed), "report": report})
print(json.dumps(results, ensure_ascii=False, indent=2))
sys.exit(0 if all(r["passed"] for r in results) else 1)
