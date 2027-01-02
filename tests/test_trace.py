import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from agent_playground.agent.chat_model import ModelTransportError
from agent_playground.agent.trace import observe, record
from scripts.eval_fixtures import ExtendedWorld


def response(content):
    return {"done": True, "message": {"content": content, "thinking": "hidden-internals"}}


def ready(*steps):
    return response(json.dumps({"status": "ready", "reason": "",
                                "steps": [dict(name=n, argument=a) for n, a in steps]}))


def command(cmd):
    fn = {"name": "run_command", "arguments": {"command": cmd}}
    return {"done": True, "message": {"tool_calls": [{"function": fn}]}}


class TraceTests(unittest.TestCase):
    def test_first_draft_survives_normalization_and_review(self):
        world = ExtendedWorld("BOX-01")
        send = Mock(side_effect=[ready(("sandbox", ""), ("follow_up", "Agent> do not split")),
                                 response(json.dumps(dict(status="unsupported", steps=[], reason="no")))])
        world.chat.model.gateway.transport = send
        row = world.step("pwd")
        trace = row["trace"]
        self.assertEqual(row["ans"], "当前能力不足，no")
        self.assertEqual(row["events"], [])
        self.assertEqual(send.call_count, 2)
        decisions = [r["decision"] for r in trace if "decision" in r]
        self.assertEqual(decisions[0]["steps"][1]["argument"], "Agent> do not split")
        self.assertEqual(decisions[1]["status"], "unsupported")
        self.assertTrue(any(r["path"] == "validate.planner" and "error" in r for r in trace))
        self.assertEqual(trace[-1]["executor_calls"], 0)
        self.assertNotIn("hidden-internals", str(trace))
        self.assertNotIn("do not split", str(send.call_args.args[1]))

    def test_terminal_and_tool_observations(self):
        world = ExtendedWorld("BOX-01")
        world.chat.show_log = True
        send = Mock(side_effect=[ready(("sandbox", "")), command("pwd"), response("/work")])
        world.chat.model.gateway.transport = send
        out = io.StringIO()
        with redirect_stdout(out):
            world.chat.route("pwd", world)
        trace = world.chat.last_trace
        self.assertEqual([r["seq"] for r in trace], list(range(1, len(trace) + 1)))
        self.assertEqual(trace[-1]["executor_calls"], 2)
        self.assertEqual(trace[-1]["tool_results"], 1)
        tool = next(r for r in trace if r["path"] == "sandbox.tool")
        self.assertEqual(tool["result"]["stdout"], "/work\n")
        self.assertEqual(tool["execution"], "ok")
        self.assertEqual(world.chat.context.turns[-1]["答"], "/work")
        self.assertEqual(out.getvalue().count("[LOG]"), len(trace))
        self.assertIn("========== 最终回答 ==========\n/work", out.getvalue())
        self.assertNotIn("[LOG]", str(send.call_args_list))

    def test_tool_rejected_without_executing(self):
        world = ExtendedWorld("BOX-01")
        world.chat.model.gateway.transport = Mock(side_effect=[
            ready(("sandbox", "")), command(""), response("invalid")])
        row = world.step("pwd")
        tool = next(r for r in row["trace"] if r["path"] == "sandbox.tool")
        self.assertEqual(tool["error"], "INVALID_ARGUMENTS")
        self.assertIsNone(tool["execution"])
        self.assertEqual(row["events"], [])

    def test_timeout_no_next_model_and_no_stale_trace(self):
        world = ExtendedWorld("BOX-06")
        world.chat.model.gateway.transport = Mock(side_effect=[
            ready(("sandbox", "")), command("sleep 30")])
        row = world.step("timeout")
        self.assertIn("session_aborted", row["ans"])
        self.assertEqual(row["trace"][-1]["executor_calls"], 1)
        self.assertIn("EXECUTION_TIMEOUT", str(row["trace"]))
        self.assertEqual(world.step("again")["trace"], [])

    def test_errors_redaction_and_scope(self):
        world = ExtendedWorld("BOX-01")
        world.chat.model.gateway.transport = Mock(side_effect=ModelTransportError("private-error"))
        row = world.step("private-question")
        self.assertIn("ModelTransportError", str(row["trace"]))
        self.assertNotIn("private-", str(row["trace"]))
        events = []
        with observe(events, True), patch("builtins.print", side_effect=OSError):
            record("test", "preview", data={"api_key": "secret-key", "cmd": "Bearer abc",
                                            "stdout": "x" * 500, "foo": "line\x1b"})
        record("test", "outside")
        self.assertEqual(len(events), 1)
        self.assertNotIn("secret-key", str(events))
        self.assertNotIn("abc", str(events))
        self.assertIn("截断", events[0]["data"]["stdout"])
        self.assertEqual(events[0]["data"]["foo"], "line")
