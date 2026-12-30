import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock

from agent_playground.tools import ErrorCode, ToolCall, ToolRegistry
from agent_playground.tools.documents import DocumentTool
from agent_playground.runtime.imports import FileImportError, read_selected_pdf, read_selected_text

FILE_ID = "file_" + "a" * 32


class DocumentTests(unittest.TestCase):
    def test_pdf_snapshot_and_text_default_boundaries(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "example.pdf"
            source.write_bytes(b"%PDF-1.7\nfixture")
            self.assertEqual(read_selected_pdf(source).suffix, ".pdf")
            with self.assertRaises(FileImportError):
                read_selected_text(source)
            source.write_bytes(b"not a pdf")
            with self.assertRaises(FileImportError):
                read_selected_pdf(source)

    def setUp(self):
        self.session = Mock()
        self.session.imported_files = [{"file_id": FILE_ID, "media_type": "application/pdf", "sha256": "b" * 64}]
        self.tool = DocumentTool(self.session)

    def call(self, arguments):
        return self.tool.execute(ToolCall("pdf", "read_document", arguments))

    def response(self, parsed, truncated=False):
        self.session.run_command.return_value = {
            "lifecycle": "session", "session_state": "active", "cleanup_status": "pending", "status": "ok",
            "result": {"stdout": json.dumps(parsed), "stderr": "", "exit_code": 0,
                       "timed_out": False, "stdout_truncated": truncated, "stderr_truncated": False}}

    def test_invalid_ids_parameters_do_not_execute(self):
        for args in [{}, {"file_id": "/etc/passwd"}, {"file_id": FILE_ID, "path": "a"},
                     {"file_id": FILE_ID, "max_pages": True}, {"file_id": FILE_ID, "start_page": 0},
                     {"file_id": FILE_ID, "max_pages": 4}]:
            self.assertEqual(self.call(args).error.code, ErrorCode.INVALID_ARGUMENTS)
        self.session.run_command.assert_not_called()

    def test_other_tasks_file_is_rejected(self):
        self.assertEqual(self.call({"file_id": "file_" + "c" * 32}).error.code, ErrorCode.FILE_NOT_FOUND)
        self.session.run_command.assert_not_called()

    def test_non_pdf_is_rejected(self):
        self.session.imported_files[0]["media_type"] = "text/plain"
        self.assertEqual(self.call({"file_id": FILE_ID}).error.code, ErrorCode.UNSUPPORTED_FILE_TYPE)
        self.session.run_command.assert_not_called()

    def test_success_retains_page_reference_and_warning(self):
        page = {"page": 2, "text": "hello", "warnings": ["example"]}
        self.response({"ok": True, "data": {"pages": [page]}, "error": None})
        result = self.call({"file_id": FILE_ID, "start_page": 2})
        self.assertTrue(result.ok)
        self.assertEqual(result.data["pages"], [page])
        self.assertEqual(result.data["execution"]["cleanup_status"], "pending")

    def test_no_text_returns_pages_with_explicit_error(self):
        self.response({"ok": False, "data": {"pages": [{"page": 1, "text": ""}]},
                       "error": {"code": "NO_EXTRACTABLE_TEXT", "message": "OCR may be needed"}})
        result = self.call({"file_id": FILE_ID})
        self.assertEqual(result.error.code, ErrorCode.NO_EXTRACTABLE_TEXT)
        self.assertEqual(result.data["pages"][0]["page"], 1)

    def test_invalid_and_truncated_outputs_fail(self):
        self.response([])
        self.assertEqual(self.call({"file_id": FILE_ID}).error.code, ErrorCode.EXECUTOR_ERROR)
        self.response({}, truncated=True)
        self.assertEqual(self.call({"file_id": FILE_ID}).error.code, ErrorCode.OUTPUT_LIMIT_EXCEEDED)

    def test_normal_registry_has_no_pdf_tool(self):
        result = ToolRegistry(executor=Mock()).dispatch(ToolCall("pdf", "read_document", {"file_id": FILE_ID}))
        self.assertEqual(result.error.code, ErrorCode.UNKNOWN_TOOL)
