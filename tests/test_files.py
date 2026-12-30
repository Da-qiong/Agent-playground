import base64
import unittest
from unittest.mock import Mock

from agent_playground.tools import ErrorCode, ToolCall, ToolRegistry


def report(stdout="", code=0, truncated=False):
    return {"lifecycle": "session", "session_state": "active", "cleanup_status": "pending",
            "status": "ok" if code == 0 else "command_failed",
            "result": {"stdout": stdout, "stderr": "", "exit_code": code,
                       "timed_out": False, "stdout_truncated": truncated, "stderr_truncated": False}}


class FileToolTests(unittest.TestCase):
    def setUp(self):
        self.executor = Mock(return_value=report())
        self.registry = ToolRegistry(session=Mock(run_command=self.executor))

    def call(self, name, arguments):
        return self.registry.dispatch(ToolCall("files", name, arguments))

    def text(self, text):
        self.executor.return_value = report(base64.b64encode(text.encode()).decode())

    def test_registered_only_with_explicit_session(self):
        result = ToolRegistry(executor=self.executor).dispatch(ToolCall("id", "read_file", {"path": "a"}))
        self.assertEqual(result.error.code, ErrorCode.UNKNOWN_TOOL)
        self.executor.assert_not_called()
        with self.assertRaises(ValueError):
            ToolRegistry(executor=self.executor, session=Mock())

    def test_traversal_and_absolute_paths_never_execute(self):
        for name in ("list_files", "read_file"):
            for path in ("../a", "a/../b", "/etc/passwd", "C:/users/a", "a\\b", "a//b", "a/./b", "a\x00b", "a\nb"):
                with self.subTest(name=name, path=path):
                    result = self.call(name, {"path": path})
                    self.assertEqual(result.error.code, ErrorCode.PATH_NOT_ALLOWED)
        self.executor.assert_not_called()

    def test_bad_arguments_do_not_execute(self):
        cases = [("read_file", {}), ("read_file", {"path": None}),
                 ("read_file", {"path": "a", "start_line": 0}),
                 ("read_file", {"path": "a", "max_lines": True}),
                 ("read_file", {"path": "a", "max_lines": 201}),
                 ("read_file", {"path": "a", "mount": "/"}),
                 ("list_files", {"offset": -1}), ("list_files", {"offset": True}),
                 ("list_files", {"max_entries": 101}), ("list_files", {"max_entries": "1"})]
        for name, args in cases:
            with self.subTest(name=name, args=args):
                self.assertEqual(self.call(name, args).error.code, ErrorCode.INVALID_ARGUMENTS)
        self.executor.assert_not_called()

    def test_text_pagination_keeps_unicode_and_line_endings(self):
        self.text("第一行\r\n第二行\n第三行")
        first = self.call("read_file", {"path": "notes.txt", "max_lines": 2})
        self.assertEqual(first.data["content"], "第一行\r\n第二行\n")
        self.assertEqual(first.data["next_line"], 3)
        self.assertTrue(first.data["has_more"])
        second = self.call("read_file", {"path": "notes.txt", "start_line": 3})
        self.assertEqual(second.data["content"], "第三行")
        self.assertFalse(second.data["has_more"])
        past = self.call("read_file", {"path": "notes.txt", "start_line": 100})
        self.assertEqual(past.data["lines_returned"], 0)
        self.assertFalse(past.data["has_more"])

    def test_empty_text_is_valid(self):
        result = self.call("read_file", {"path": "empty.txt"})
        self.assertTrue(result.ok)
        self.assertEqual(result.data["content"], "")

    def test_binary_and_invalid_utf8_are_rejected(self):
        for raw in (b"\xff", b"a\x00b"):
            self.executor.return_value = report(base64.b64encode(raw).decode())
            self.assertEqual(self.call("read_file", {"path": "binary"}).error.code, ErrorCode.NOT_TEXT)

    def test_read_growth_and_truncation_are_not_success(self):
        self.text("x" * 32769)
        self.assertEqual(self.call("read_file", {"path": "a"}).error.code, ErrorCode.FILE_TOO_LARGE)
        self.executor.return_value = report("YWJj", truncated=True)
        self.assertEqual(self.call("read_file", {"path": "a"}).error.code, ErrorCode.OUTPUT_LIMIT_EXCEEDED)

    def test_expected_file_error_codes(self):
        for exit_code, expected in [(20, ErrorCode.FILE_NOT_FOUND), (21, ErrorCode.PATH_NOT_ALLOWED),
                                    (22, ErrorCode.UNSUPPORTED_FILE_TYPE), (23, ErrorCode.FILE_TOO_LARGE),
                                    (24, ErrorCode.FILE_ACCESS_ERROR)]:
            self.executor.return_value = report(code=exit_code)
            self.assertEqual(self.call("read_file", {"path": "a"}).error.code, expected)

    def test_directory_protocol_handles_spaces_quotes_and_more(self):
        filename = "odd ' name.txt"
        encoded = base64.b64encode(filename.encode()).decode()
        self.executor.return_value = report(f"file\t12\t{encoded}\nMORE\n")
        result = self.call("list_files", {"max_entries": 1, "offset": 2})
        self.assertEqual(result.data["entries"], [{"name": filename, "type": "file", "size_bytes": 12}])
        self.assertEqual(result.data["next_offset"], 3)

    def test_invalid_protocol_fails_closed(self):
        self.executor.return_value = report("not-base64!")
        self.assertEqual(self.call("read_file", {"path": "a"}).error.code, ErrorCode.EXECUTOR_ERROR)
        self.assertEqual(self.call("list_files", {}).error.code, ErrorCode.EXECUTOR_ERROR)

    def test_session_failure_not_mapped_to_file_error(self):
        self.executor.return_value = {"lifecycle": "session", "session_state": "aborted",
                                      "cleanup_status": "failed", "cleanup_error": "cannot clean",
                                      "status": "error"}
        self.assertEqual(self.call("read_file", {"path": "a"}).error.code, ErrorCode.CLEANUP_FAILED)
