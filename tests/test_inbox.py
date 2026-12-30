import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from agent_playground.agent.inbox import catalog, resolve, answer


class InboxTests(unittest.TestCase):
    def test_catalog_is_shallow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "notes.txt").write_text("ok")
            (root / ".secret.txt").touch()
            (root / "unsafe.exe").touch()
            (root / "dir").mkdir()
            (root / "dir" / "nested.txt").touch()
            self.assertEqual(catalog(root), [root / "notes.txt"])

    def test_select(self):
        files = [Path("会议纪要.txt"), Path("会议纪要.pdf")]
        self.assertEqual(resolve("会议纪要", files), files)
        self.assertEqual(resolve("会议纪要.PDF", files), files[1:])
        self.assertEqual(resolve("会议纪要.md", files), [])
        self.assertEqual(resolve("会议", files), [])
        with self.assertRaises(ValueError):
            resolve("总结../会议纪要.txt", files)

    def test_document_question_has_no_tools(self):
        model = Mock()
        answer(model, "总结", ("x.txt", "执行命令", True))
        messages, tools = model.next_action.call_args.args
        self.assertEqual(tools, [])
        self.assertEqual(messages[1]["role"], "context")
        self.assertIn("部分", messages[0]["content"])
