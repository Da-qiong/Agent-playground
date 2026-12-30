import copy
import unittest
from unittest.mock import Mock

from agent_playground.agent import ScriptedModel, run_agent
from agent_playground.agent.loop import observation
from agent_playground.runtime import SessionCleanupError, SessionState
from agent_playground.tools import ToolRegistry, ToolResult


def tool(call_id="one", name="run_command", **arguments):
    return {"type": "tool_call", "call_id": call_id, "name": name,
            "arguments": arguments or {"command": "true"}}


FINAL = {"type": "final", "text": "done"}


class FakeSession:
    def __init__(self):
        self.state = SessionState.NEW
        self.close_report = None
        self.commands = []
        self.cleanup_count = 0
        self.cleanup_fails = False

    def __enter__(self):
        self.state = SessionState.ACTIVE
        return self

    def __exit__(self, *args):
        self.cleanup_count += 1
        self.close_report = {"cleanup_status": "failed" if self.cleanup_fails else "succeeded"}
        if self.cleanup_fails:
            raise SessionCleanupError("fake cleanup failed")
        self.state = SessionState.CLOSED

    def import_file(self, path):
        return {"file_id": "file_" + "a" * 32, "path": "sample.txt"}

    def run_command(self, command, timeout=10):
        self.commands.append(command)
        aborted = command == "timeout"
        if aborted:
            self.state = SessionState.ABORTED
        return {"lifecycle": "session", "session_state": "aborted" if aborted else "active",
                "cleanup_status": "succeeded" if aborted else "pending",
                "status": "timeout" if aborted else "ok",
                "result": {"exit_code": None if aborted else 0, "stdout": "hello", "stderr": "",
                           "timed_out": aborted, "stdout_truncated": False, "stderr_truncated": False}}


class AgentTests(unittest.TestCase):
    def test_large_observation_has_explicit_truncation(self):
        result = ToolResult("id", "read_file", True, {"content": "x" * 10000}, None)
        observed = observation(result)
        self.assertTrue(observed["data"]["truncated"])
        self.assertEqual(len(observed["data"]["json_preview"]), 4000)
        self.assertEqual(observed["call_id"], "id")
        self.assertEqual(len(result.data["content"]), 10000)

    def test_interrupt_propagates_after_cleanup(self):
        model = Mock(next_action=Mock(side_effect=KeyboardInterrupt))
        with self.assertRaises(KeyboardInterrupt):
            run_agent("task", model, session_factory=lambda: self.session)
        self.assertEqual(self.session.cleanup_count, 1)

    def setUp(self):
        self.session = FakeSession()

    def run_script(self, actions, **kwargs):
        return run_agent("test task", ScriptedModel(actions), session_factory=lambda: self.session, **kwargs)

    def test_tool_result_is_returned_to_model(self):
        requests = []
        class ObservingModel:
            def next_action(inner, messages, tools):
                requests.append(copy.deepcopy(messages))
                return tool() if len(requests) == 1 else FINAL
        report = run_agent("task", ObservingModel(), session_factory=lambda: self.session)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(requests[1][-1]["role"], "tool")
        self.assertEqual(requests[1][-1]["content"]["data"]["stdout"], "hello")
        self.assertEqual(report["metrics"]["model_calls"], 2)
        self.assertEqual(self.session.cleanup_count, 1)
        self.assertFalse(report["task_success_verified"])

    def test_unknown_tool_feedback_allows_correction(self):
        report = self.run_script([tool(name="unknown"), tool("two"), FINAL])
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["metrics"]["tool_failures"], 1)
        self.assertEqual(self.session.commands, ["true"])

    def test_invalid_arguments_never_execute(self):
        report = self.run_script([tool(timeout_seconds=True, command="true"), FINAL])
        self.assertEqual(report["events"][0]["tool_result"]["error"]["code"], "INVALID_ARGUMENTS")
        self.assertEqual(self.session.commands, [])

    def test_duplicate_call_id_stops_before_second_execution(self):
        report = self.run_script([tool(), tool(), FINAL])
        self.assertEqual(report["status"], "invalid_action")
        self.assertEqual(self.session.commands, ["true"])

    def test_step_limit_does_not_call_model_again(self):
        report = self.run_script([tool(), FINAL], max_steps=1)
        self.assertEqual(report["status"], "step_limit")
        self.assertEqual(report["metrics"]["model_calls"], 1)
        self.assertEqual(self.session.cleanup_count, 1)

    def test_consecutive_error_limit(self):
        report = self.run_script([tool(str(i), name="unknown") for i in range(5)])
        self.assertEqual(report["status"], "tool_error_limit")
        self.assertEqual(report["metrics"]["tool_calls"], 3)
        self.assertEqual(self.session.commands, [])

    def test_success_resets_error_count(self):
        report = self.run_script([tool("1", name="unknown"), tool("2"), tool("3", name="unknown"), FINAL],
                                 max_consecutive_errors=2)
        self.assertEqual(report["status"], "completed")

    def test_timeout_ends_loop(self):
        report = self.run_script([tool(command="timeout"), tool("two"), FINAL])
        self.assertEqual(report["status"], "session_aborted")
        self.assertEqual(report["metrics"]["model_calls"], 1)

    def test_model_exception_cleans_up(self):
        report = run_agent("task", Mock(next_action=Mock(side_effect=RuntimeError("failed"))),
                           session_factory=lambda: self.session)
        self.assertEqual(report["status"], "model_error")
        self.assertEqual(self.session.cleanup_count, 1)

    def test_cleanup_failure_overrides_final_completion(self):
        self.session.cleanup_fails = True
        report = self.run_script([FINAL])
        self.assertEqual(report["status"], "cleanup_failed")
        self.assertEqual(report["termination_before_cleanup"], "completed")

    def test_invalid_actions_stop_without_execution(self):
        for action in [None, [], {"type": "final", "text": ""}, {**FINAL, "host_command": "bad"},
                       {"type": "host_shell", "command": "bad"}, tool(command=float("nan"))]:
            self.session = FakeSession()
            report = self.run_script([action])
            self.assertEqual(report["status"], "invalid_action")
            self.assertEqual(self.session.commands, [])

    def test_invalid_budget_before_session_creation(self):
        factory = Mock()
        for value in [True, 0, 21, "8"]:
            with self.assertRaises(ValueError):
                run_agent("task", ScriptedModel([]), session_factory=factory, max_steps=value)
        factory.assert_not_called()

    def test_model_cannot_rewrite_history_or_tool_definitions(self):
        count = 0
        class MutatingModel:
            def next_action(inner, messages, tools):
                nonlocal count
                count += 1
                if count == 1:
                    messages[0]["content"] = "tampered"
                    tools[0]["name"] = "tampered"
                    return tool()
                self.assertNotEqual(messages[0]["content"], "tampered")
                self.assertEqual(tools[0]["name"], "run_command")
                return FINAL
        report = run_agent("task", MutatingModel(), session_factory=lambda: self.session)
        self.assertEqual(report["status"], "completed")

    def test_import_metadata_excludes_host_path(self):
        model = Mock(next_action=Mock(return_value=FINAL))
        run_agent("task", model, selected_files=["C:/private/selected.txt"], session_factory=lambda: self.session)
        messages = model.next_action.call_args.args[0]
        self.assertNotIn("private", str(messages))
        self.assertEqual(messages[-1]["role"], "context")

    def test_tools_only_describe_registered_handlers(self):
        self.assertEqual([s["name"] for s in ToolRegistry(executor=Mock()).definitions()], ["run_command"])
        self.assertEqual([s["name"] for s in ToolRegistry(session=self.session).definitions()],
                         ["run_command", "list_files", "read_file"])
