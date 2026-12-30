import copy
import json
import unittest
from unittest.mock import Mock, patch

from agent_playground.tools import ErrorCode, ToolCall, ToolRegistry


def report(status="ok", code=0, timed_out=False):
    return {
        "task_id": "task-1", "container": "test-container", "status": status,
        "cleanup_ok": True,
        "result": {
            "exit_code": code, "stdout": "partial output", "stderr": "diagnostic",
            "timed_out": timed_out, "stdout_truncated": True,
            "stderr_truncated": False, "duration_seconds": .1,
        },
    }


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.executor = Mock(return_value=report())
        self.registry = ToolRegistry(executor=self.executor)

    def dispatch(self, arguments=None):
        return self.registry.dispatch({"call_id": "call-1", "name": "run_command",
                                       "arguments": arguments if arguments is not None else {"command": "printf hello"}})

    def test_success_default_timeout_and_serialization(self):
        result = self.dispatch()
        self.executor.assert_called_once_with("printf hello", timeout=10)
        self.assertTrue(result.ok)
        self.assertIsNone(result.error)
        payload = json.loads(json.dumps(result.to_dict()))
        self.assertEqual(set(payload), {"call_id", "name", "ok", "data", "error"})
        self.assertEqual(payload["call_id"], "call-1")
        self.assertEqual(payload["name"], "run_command")
        self.assertEqual(payload["data"]["stdout"], "partial output")
        self.assertTrue(payload["data"]["stdout_truncated"])

    def test_valid_boundaries_and_command_not_rewritten(self):
        for command, timeout in [("  printf hello  ", .25), ("x" * 8192, 60), ("中" * 2730, 1)]:
            with self.subTest(timeout=timeout, size=len(command)):
                self.executor.reset_mock()
                result = self.dispatch({"command": command, "timeout_seconds": timeout})
                self.assertTrue(result.ok)
                self.executor.assert_called_once_with(command, timeout=timeout)

    def test_invalid_arguments_never_execute(self):
        invalid = [{}, {"command": None}, {"command": True}, {"command": 42},
                   {"command": []}, {"command": ""}, {"command": " \n\t"},
                   {"command": "x" * 8193}, {"command": "中" * 2731},
                   {"command": "echo\x00bad"}, {"command": "\ud800"},
                   {"command": "true", "mount": "/"},
                   {"command": "true", "timeout": 10}]
        invalid += [{"command": "true", "timeout_seconds": value} for value in
                    [True, False, "10", None, [], {}, 0, -1, 60.1,
                     float("nan"), float("inf"), float("-inf"), 10**1000]]
        for arguments in invalid:
            with self.subTest(arguments=repr(arguments)[:100]):
                result = self.dispatch(arguments)
                self.assertFalse(result.ok)
                self.assertEqual(result.error.code, ErrorCode.INVALID_ARGUMENTS)
                self.assertIsNone(result.data)
        self.executor.assert_not_called()

    def test_invalid_request_envelopes_never_execute(self):
        base = {"call_id": "call-1", "name": "run_command", "arguments": {"command": "true"}}
        invalid = [None, [], "{}", {}, {**base, "extra": 1}]
        invalid += [{k: v for k, v in base.items() if k != missing} for missing in base]
        for key, values in [("call_id", [None, 4, "", "  "]),
                            ("name", [None, 4, "", "  "]),
                            ("arguments", [None, "{}", []])]:
            invalid += [{**base, key: value} for value in values]
        for request in invalid:
            with self.subTest(request=request):
                result = self.registry.dispatch(request)
                self.assertEqual(result.error.code, ErrorCode.INVALID_ARGUMENTS)
        self.executor.assert_not_called()

    def test_unknown_tool_never_executes(self):
        result = self.registry.dispatch(ToolCall("call-1", "shell_on_host", {}))
        self.assertEqual(result.error.code, ErrorCode.UNKNOWN_TOOL)
        self.executor.assert_not_called()

    def test_dataclass_is_also_validated(self):
        result = self.registry.dispatch(ToolCall("call-1", "run_command", []))
        self.assertEqual(result.error.code, ErrorCode.INVALID_ARGUMENTS)
        self.executor.assert_not_called()

    def test_command_failure_preserves_output(self):
        self.executor.return_value = report("command_failed", 7)
        result = self.dispatch()
        self.assertFalse(result.ok)
        self.assertEqual(result.error.code, ErrorCode.COMMAND_FAILED)
        self.assertEqual(result.data["exit_code"], 7)
        self.assertEqual(result.data["stderr"], "diagnostic")
        self.assertEqual(result.data["stdout"], "partial output")

    def test_timeout_preserves_output(self):
        self.executor.return_value = report("timeout", None, True)
        result = self.dispatch()
        self.assertEqual(result.error.code, ErrorCode.EXECUTION_TIMEOUT)
        self.assertTrue(result.data["timed_out"])
        self.assertEqual(result.data["stdout"], "partial output")

    def test_executor_error_report_preserves_output(self):
        self.executor.return_value = {**report("error"), "error": "inspect failed"}
        result = self.dispatch()
        self.assertEqual(result.error.code, ErrorCode.EXECUTOR_ERROR)
        self.assertEqual(result.data["stdout"], "partial output")
        self.assertEqual(result.data["execution"]["error"], "inspect failed")

    def test_cleanup_failure_has_priority_over_other_outcomes(self):
        for status, code, timeout in [("ok", 0, False), ("command_failed", 7, False),
                                      ("timeout", None, True), ("error", 0, False)]:
            with self.subTest(status=status):
                source = report(status, code, timeout)
                source.update(cleanup_ok=False, cleanup_error="cannot remove container")
                self.executor.return_value = source
                result = self.dispatch()
                self.assertFalse(result.ok)
                self.assertEqual(result.error.code, ErrorCode.CLEANUP_FAILED)
                self.assertEqual(result.data["stdout"], "partial output")
                self.assertEqual(result.data["execution"]["status"], status)

    def test_cleanup_false_without_message(self):
        self.executor.return_value = {**report(), "cleanup_ok": False}
        self.assertEqual(self.dispatch().error.code, ErrorCode.CLEANUP_FAILED)

    def test_executor_exceptions_are_not_parameter_errors(self):
        for error in [RuntimeError("broken"), ValueError("bad executor metadata")]:
            with self.subTest(error=error):
                self.executor.side_effect = error
                result = self.dispatch()
                self.assertEqual(result.error.code, ErrorCode.EXECUTOR_ERROR)
                self.assertIsNone(result.data)

    def test_interrupt_is_not_swallowed(self):
        self.executor.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.dispatch()

    def test_malformed_executor_reports_do_not_succeed(self):
        for value in [None, [], {}, {"status": "ok", "cleanup_ok": True},
                      {**report(), "cleanup_ok": "true"}, report("unknown"),
                      report("ok", 7), report("ok", True), report("timeout", 0, False)]:
            with self.subTest(report=value):
                self.executor.return_value = value
                self.assertEqual(self.dispatch().error.code, ErrorCode.EXECUTOR_ERROR)

    def test_result_conversion_does_not_mutate_executor_report(self):
        source = report()
        original = copy.deepcopy(source)
        self.executor.return_value = source
        result = self.dispatch()
        result.data["execution"]["status"] = "changed"
        result.data["stdout"] = "changed"
        self.assertEqual(source, original)

    def test_default_executor_reuses_existing_function(self):
        with patch("agent_playground.tools.command.sandbox.run_command", return_value=report()) as fake:
            result = ToolRegistry().dispatch(ToolCall("call-1", "run_command", {"command": "true"}))
            self.assertTrue(result.ok)
            fake.assert_called_once_with("true", timeout=10)


if __name__ == "__main__":
    unittest.main()
