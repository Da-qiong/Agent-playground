import base64
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent_playground.runtime import SessionState, SessionStateError, TaskSession
from agent_playground.runtime.imports import FileImportError, TextSnapshot, read_selected_text
from agent_playground.sandbox import CommandResult, SandboxError
from agent_playground.tools import ErrorCode, ToolCall, ToolRegistry


def result(stdout="", code=0, timed_out=False):
    return CommandResult(code, stdout, "", timed_out, False, False, .01)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "notes.txt"

    def test_snapshot_preserves_bytes_and_digest(self):
        raw = "中文\r\nhello".encode()
        self.path.write_bytes(raw)
        snapshot = read_selected_text(self.path)
        self.assertEqual(snapshot.content, raw)
        self.assertEqual(snapshot.sha256, hashlib.sha256(raw).hexdigest())
        self.assertEqual(self.path.read_bytes(), raw)

    def test_reject_bad_content_and_size(self):
        for raw in (b"x" * 32769, b"\xff", b"\x00"):
            self.path.write_bytes(raw)
            with self.assertRaises(FileImportError):
                read_selected_text(self.path)

    def test_empty_and_exact_limit(self):
        for raw in (b"", b"x" * 32768):
            self.path.write_bytes(raw)
            self.assertEqual(read_selected_text(self.path).content, raw)

    def test_reject_invalid_paths_types_and_missing_files(self):
        for path in ("relative.txt", 5, self.path.with_suffix(".exe"), self.path):
            with self.subTest(path=path), self.assertRaises(FileImportError):
                read_selected_text(path)
        self.path.mkdir()
        with self.assertRaises(FileImportError):
            read_selected_text(self.path)

    def test_reparse_point_rejected_before_open(self):
        meta = Mock(st_mode=0o100644, st_file_attributes=0x400)
        with patch.object(Path, "lstat", return_value=meta), patch.object(Path, "open") as opened:
            with self.assertRaises(FileImportError):
                read_selected_text(self.path)
            opened.assert_not_called()


class ImportSessionTests(unittest.TestCase):
    def setUp(self):
        self.content = ("$(touch HACKED)\n" * 500).encode()
        self.digest = hashlib.sha256(self.content).hexdigest()
        self.snapshot = TextSnapshot("user notes.txt", self.content, self.digest)
        self.box = Mock(task_id="test", name="test-container", cleaned=True)
        self.box.inspect.return_value = {"State": {"Running": True}}
        self.box.execute.side_effect = lambda command, timeout: result(
            self.digest + "  file.txt\n" if command.startswith("sha256sum") else "")
        self.patch_box = patch("agent_playground.runtime.session.Sandbox", return_value=self.box)
        self.patch_box.start()
        self.addCleanup(self.patch_box.stop)
        self.patch_read = patch("agent_playground.runtime.session.read_selected_text", return_value=self.snapshot)
        self.read = self.patch_read.start()
        self.addCleanup(self.patch_read.stop)

    def test_transfer_is_chunked_encoded_and_metadata_hides_host_path(self):
        with TaskSession() as session:
            metadata = session.import_file("C:/private/user notes.txt")
            commands = [c.args[0] for c in self.box.execute.call_args_list]
            chunks = [c.split("'")[1] for c in commands if "base64 -d" in c]
            self.assertEqual(b"".join(base64.b64decode(c) for c in chunks), self.content)
            self.assertTrue(all(len(c.encode()) <= 8192 for c in commands))
            self.assertTrue(all("touch HACKED" not in c and "private" not in c for c in commands))
            self.assertNotIn("source", metadata)
            self.assertEqual(metadata["sha256"], self.digest)
            metadata["path"] = "changed"
            self.assertNotEqual(session.imported_files[0]["path"], "changed")

    def test_only_before_first_command(self):
        session = TaskSession()
        with self.assertRaises(SessionStateError):
            session.import_file("x")
        with session:
            session.run_command("true")
            with self.assertRaises(SessionStateError):
                session.import_file("x")
        with self.assertRaises(SessionStateError):
            session.import_file("x")
        self.read.assert_not_called()

    def test_import_is_not_registered_as_model_tool(self):
        with TaskSession() as session:
            response = ToolRegistry(session=session).dispatch(ToolCall("id", "import_file", {"source": "x"}))
            self.assertEqual(response.error.code, ErrorCode.UNKNOWN_TOOL)
            self.read.assert_not_called()

    def test_invalid_file_does_not_abort_or_transfer(self):
        self.read.side_effect = FileImportError("bad input")
        with TaskSession() as session:
            with self.assertRaises(FileImportError):
                session.import_file("x")
            self.assertEqual(session.state, SessionState.ACTIVE)
            self.box.execute.assert_not_called()

    def test_failure_and_timeout_abort_whole_session(self):
        for value in (result(code=1), result(timed_out=True)):
            self.box.reset_mock()
            self.box.execute.side_effect = None
            self.box.execute.return_value = value
            with TaskSession() as session:
                with self.assertRaises(SandboxError):
                    session.import_file("x")
                self.assertEqual(session.state, SessionState.ABORTED)
                self.assertEqual(session.close_report["cleanup_status"], "succeeded")
            self.box.cleanup.assert_called_once()

    def test_digest_mismatch_aborts(self):
        self.box.execute.side_effect = lambda command, timeout: result("wrong")
        with TaskSession() as session:
            with self.assertRaises(SandboxError):
                session.import_file("x")
            self.assertEqual(session.state, SessionState.ABORTED)

    def test_four_files_limit_and_unique_paths(self):
        with TaskSession() as session:
            paths = {session.import_file("x")["path"] for _ in range(4)}
            self.assertEqual(len(paths), 4)
            with self.assertRaises(FileImportError):
                session.import_file("x")
            self.assertEqual(self.read.call_count, 4)
