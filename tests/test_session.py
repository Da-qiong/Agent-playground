import unittest
from unittest.mock import Mock, patch

from agent_playground.runtime import SessionCleanupError, SessionState, SessionStateError, TaskSession
from agent_playground.sandbox import CommandResult, SandboxError
from agent_playground.tools import ErrorCode, ToolCall, ToolRegistry


def output(code=0, timed_out=False):
    return CommandResult(code, "partial", "diagnostic", timed_out, False, False, .1)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.box = Mock(task_id="task", name="container", cleaned=True)
        self.box.inspect.return_value = {"State": {"Running": True}}
        self.box.execute.return_value = output()
        self.factory = patch("agent_playground.runtime.session.Sandbox", return_value=self.box)
        self.factory.start()
        self.addCleanup(self.factory.stop)

    def test_reuse_then_close(self):
        session = TaskSession()
        with session:
            first = session.run_command("echo one")
            second = session.run_command("echo two")
            self.assertEqual(first["container"], second["container"])
            self.assertEqual(first["cleanup_status"], "pending")
            self.assertNotIn("cleanup_ok", first)
            self.assertIsNone(session.close_report)
            self.box.cleanup.assert_not_called()
        self.assertEqual(session.state, SessionState.CLOSED)
        self.assertEqual(session.close_report["cleanup_status"], "succeeded")
        self.box.create.assert_called_once()
        self.box.cleanup.assert_called_once()
        # Earlier call reports remain snapshots, not falsely rewritten to cleaned.
        self.assertEqual(first["cleanup_status"], "pending")

    def test_reject_new_closed_and_reentry(self):
        session = TaskSession()
        with self.assertRaises(SessionStateError):
            session.run_command("true")
        with session:
            with self.assertRaises(SessionStateError):
                session.__enter__()
        with self.assertRaises(SessionStateError):
            session.run_command("true")
        with self.assertRaises(SessionStateError):
            session.__enter__()
        self.box.execute.assert_not_called()

    def test_nonzero_exit_allows_next_call(self):
        self.box.execute.side_effect = [output(7), output(0)]
        with TaskSession() as session:
            self.assertEqual(session.run_command("exit 7")["status"], "command_failed")
            self.assertEqual(session.state, SessionState.ACTIVE)
            self.assertEqual(session.run_command("true")["status"], "ok")

    def test_timeout_aborts_and_refuses_further_execution(self):
        self.box.execute.return_value = output(None, True)
        with TaskSession() as session:
            result = session.run_command("sleep 10", .1)
            self.assertEqual(result["status"], "timeout")
            self.assertEqual(result["cleanup_status"], "succeeded")
            self.assertEqual(result["result"]["stdout"], "partial")
            self.assertEqual(session.state, SessionState.ABORTED)
            with self.assertRaises(SessionStateError):
                session.run_command("true")
        self.box.execute.assert_called_once()
        self.box.cleanup.assert_called_once()

    def test_body_exception_not_swallowed(self):
        session = TaskSession()
        with self.assertRaisesRegex(ValueError, "task failed"):
            with session:
                raise ValueError("task failed")
        self.assertEqual(session.state, SessionState.ABORTED)
        self.box.cleanup.assert_called_once()

    def test_start_failure_cleans_partial_container(self):
        self.box.start.side_effect = SandboxError("start failed")
        session = TaskSession()
        with self.assertRaisesRegex(SandboxError, "start failed"):
            session.__enter__()
        self.assertEqual(session.state, SessionState.ABORTED)
        self.box.cleanup.assert_called_once()

    def test_executor_exception_aborts(self):
        self.box.execute.side_effect = SandboxError("daemon disconnected")
        with TaskSession() as session:
            result = session.run_command("true")
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["cleanup_status"], "succeeded")
            self.assertEqual(session.state, SessionState.ABORTED)

    def test_cleanup_failure_is_raised_and_not_retried(self):
        self.box.cleanup.side_effect = SandboxError("cleanup denied")
        session = TaskSession()
        with self.assertRaises(SessionCleanupError):
            with session:
                session.run_command("true")
        self.assertEqual(session.close_report["cleanup_status"], "failed")
        with self.assertRaises(SessionCleanupError):
            session.close()
        self.box.cleanup.assert_called_once()

    def test_body_exception_retained_as_context_when_cleanup_fails(self):
        self.box.cleanup.side_effect = SandboxError("cleanup denied")
        with self.assertRaises(SessionCleanupError) as raised:
            with TaskSession():
                raise ValueError("original task failure")
        self.assertIsInstance(raised.exception.__cause__.__context__, ValueError)

    def test_timeout_cleanup_failure_preserves_output_at_tool_boundary(self):
        self.box.execute.return_value = output(None, True)
        self.box.cleanup.side_effect = SandboxError("cleanup denied")
        with self.assertRaises(SessionCleanupError):
            with TaskSession() as session:
                result = ToolRegistry(session.run_command).dispatch(
                    ToolCall("id", "run_command", {"command": "sleep 10"}))
                self.assertEqual(result.error.code, ErrorCode.CLEANUP_FAILED)
                self.assertEqual(result.data["stdout"], "partial")
                self.assertTrue(result.data["timed_out"])

    def test_tool_adapter_accepts_pending_and_timeout(self):
        self.box.execute.side_effect = [output(), output(7), output(None, True)]
        with TaskSession() as session:
            registry = ToolRegistry(session.run_command)
            call = ToolCall("id", "run_command", {"command": "true"})
            first = registry.dispatch(call)
            self.assertTrue(first.ok)
            self.assertEqual(first.data["execution"]["cleanup_status"], "pending")
            self.assertEqual(registry.dispatch(call).error.code, ErrorCode.COMMAND_FAILED)
            self.assertEqual(registry.dispatch(call).error.code, ErrorCode.EXECUTION_TIMEOUT)
            self.assertEqual(registry.dispatch(call).error.code, ErrorCode.EXECUTOR_ERROR)
        self.assertEqual(self.box.execute.call_count, 3)

    def test_invalid_direct_arguments_do_not_execute_or_abort(self):
        with TaskSession() as session:
            with self.assertRaises(ValueError):
                session.run_command("true", True)
            self.assertEqual(session.state, SessionState.ACTIVE)
            self.box.execute.assert_not_called()

    def test_close_is_idempotent_and_report_is_copy(self):
        session = TaskSession()
        with session:
            pass
        session.close()["cleanup_status"] = "changed"
        self.assertEqual(session.close_report["cleanup_status"], "succeeded")
        self.box.cleanup.assert_called_once()

    def test_interrupt_cleans_and_propagates(self):
        self.box.execute.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            with TaskSession() as session:
                session.run_command("true")
        self.box.cleanup.assert_called_once()

    def test_container_stops_mid_command_preserves_result(self):
        self.box.inspect.side_effect = [{"State": {"Running": True}},
                                       {"State": {"Running": True}},
                                       {"State": {"Running": False}}]
        with TaskSession() as session:
            result = session.run_command("true")
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["result"]["stdout"], "partial")


class SessionReportValidationTests(unittest.TestCase):
    def test_invalid_lifecycle_reports_are_rejected(self):
        for cleanup, state, status in [("pending", "closed", "ok"),
                                       ("pending", "active", "timeout"),
                                       ("succeeded", "active", "ok"),
                                       (None, "active", "ok")]:
            with self.subTest(cleanup=cleanup, state=state):
                fake = Mock(return_value={"lifecycle": "session", "cleanup_status": cleanup,
                                          "session_state": state, "status": status})
                result = ToolRegistry(fake).dispatch(ToolCall("id", "run_command", {"command": "true"}))
                self.assertEqual(result.error.code, ErrorCode.EXECUTOR_ERROR)
