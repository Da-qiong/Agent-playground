import sys
import unittest
from unittest.mock import patch

from agent_playground.sandbox import CommandResult, OUTPUT_LIMIT, Sandbox, SandboxError, invoke, run_command


class SandboxTests(unittest.TestCase):
    def test_output_is_bounded_on_both_streams(self):
        result = invoke([sys.executable, "-c",
                         "import sys; sys.stdout.write('a'*100000); sys.stderr.write('b'*100000)"])
        self.assertEqual(len(result.stdout), OUTPUT_LIMIT)
        self.assertEqual(len(result.stderr), OUTPUT_LIMIT)
        self.assertTrue(result.stdout_truncated and result.stderr_truncated)

    def test_cli_timeout_is_reported(self):
        result = invoke([sys.executable, "-c", "import time; time.sleep(5)"], .1)
        self.assertTrue(result.timed_out)
        self.assertIsNone(result.exit_code)

    def test_invalid_input_does_not_start_docker(self):
        with patch("agent_playground.sandbox.Sandbox") as factory:
            for command, timeout in [("", 1), ("x" * 8193, 1), ("true", 0), ("true", 61), ("true", float("nan"))]:
                with self.assertRaises(ValueError):
                    run_command(command, timeout)
            factory.assert_not_called()

    def test_task_timeout_still_cleans_container(self):
        with patch("agent_playground.sandbox.Sandbox") as factory:
            box = factory.return_value
            box.task_id, box.name, box.cleaned = "test", "test", True
            box.cli.return_value = CommandResult(None, "", "", True, False, False, .1)
            report = run_command("sleep 5", .1)
            self.assertEqual(report["status"], "timeout")
            box.cleanup.assert_called_once()

    def test_partial_creation_failure_still_cleans(self):
        with patch("agent_playground.sandbox.Sandbox") as factory:
            box = factory.return_value
            box.task_id, box.name, box.cleaned = "test", "test", True
            box.create.side_effect = SandboxError("create timeout")
            report = run_command("true")
            self.assertEqual(report["status"], "error")
            box.cleanup.assert_called_once()

    def test_cleanup_failure_is_not_success(self):
        with patch("agent_playground.sandbox.Sandbox") as factory:
            box = factory.return_value
            box.task_id, box.name = "test", "test"
            box.cli.return_value = CommandResult(0, "", "", False, False, False, .1)
            box.inspect.return_value = {"State": {"Running": False, "ExitCode": 0}}
            box.cleanup.side_effect = SandboxError("daemon unreachable")
            report = run_command("true")
            self.assertEqual(report["status"], "error")
            self.assertFalse(report["cleanup_ok"])

    def test_cleanup_refuses_wrong_owner(self):
        with patch("agent_playground.sandbox.shutil.which", return_value="docker"):
            box = Sandbox()
        box.attempted_create = True
        with patch.object(box, "checked", return_value="other-id\n") as checked:
            with patch.object(box, "inspect", return_value={"Config": {"Labels": {}}}):
                with self.assertRaises(SandboxError):
                    box.cleanup()
            self.assertEqual(checked.call_count, 1)


if __name__ == "__main__":
    unittest.main()
