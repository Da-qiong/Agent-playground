import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent_playground.agent.capabilities import Registry
from agent_playground.agent.skills import registry
from agent_playground.agent.inbox import INBOX


def ready(*pairs):
    return {"status": "ready", "reason": "", "steps": [
        {"name": name, "argument": arg} for name, arg in pairs]}


class CapabilityTests(unittest.TestCase):
    @patch("agent_playground.agent.inbox.read_copy", return_value=("第八页结论", False))
    @patch("agent_playground.agent.inbox.catalog", return_value=[Path("a.pdf"), Path("b.txt")])
    def test_missing_list_is_supplied_and_summary_receives_text(self, catalog, read):
        chat = Mock()
        chat.model.next_action.return_value = {"type": "final", "text": "摘要"}
        result = registry.execute(ready(("document", "pdf"), ("follow_up", "")),
                                  chat, "只有一个PDF，总结一下", None)
        read.assert_called_once_with(Path("a.pdf"))
        self.assertEqual(result, "摘要")
        messages, tools = chat.model.next_action.call_args.args
        self.assertEqual(messages[1]["content"]["text"], "第八页结论")
        self.assertEqual(tools, [])

    @patch("agent_playground.agent.inbox.read_copy")
    @patch("agent_playground.agent.inbox.catalog", return_value=[Path("a.pdf"), Path("b.pdf")])
    def test_ambiguous_or_missing_does_not_use_stale_document(self, catalog, read):
        chat = Mock()
        for task in ("pdf", "missing.pdf"):
            with self.assertRaises(ValueError):
                registry.execute(ready(("inbox_list", ""), ("document", task)), chat, task, None)
        read.assert_not_called()
        chat.model.next_action.assert_not_called()

    @patch("agent_playground.abilities.web.read_web")
    @patch("agent_playground.agent.web_sources.rank", return_value=([0], ""))
    @patch("agent_playground.agent.web_sources.assess", return_value="answer")
    def test_search_read_answer_chain(self, assess, rank, fetch):
        fetch.side_effect = ["首页\nhttps://example.com", "正文"]
        chat = Mock()
        chat.reply.return_value = "结果"
        plan = ready(("web_search", "关键词"), ("web_read", ""), ("follow_up", ""))
        self.assertEqual(registry.execute(plan, chat, "搜关键词", None), "结果")
        fetch.assert_called_with("https://example.com")
        chat.reply.assert_called_once_with("搜关键词", "正文")

    @patch("agent_playground.agent.inbox.catalog")
    def test_bad_order_rejected_before_io(self, catalog):
        with self.assertRaises(ValueError):
            registry.execute(ready(("inbox_list", ""), ("follow_up", "")), Mock(), "总结", None)
        catalog.assert_not_called()

    def test_location_never_lists_or_reads(self):
        task = "你现在可见的文件夹在哪儿？我丢你一点东西你看看"
        with patch("agent_playground.agent.inbox.catalog") as catalog:
            result = registry.execute(ready(("inbox_location", "")), None, task, None)
            self.assertIn(str(INBOX), result)
            catalog.assert_not_called()

    def test_dynamic_registration_and_dispatch(self):
        table = Registry()
        handler = Mock(return_value="ok")
        table.register("test_action", "测试能力")(handler)
        transport = Mock(return_value={"done": True, "message": {
            "content": json.dumps(ready(("test_action", "")))}})
        plan = table.plan("test", "none", transport)
        payload = transport.call_args.args[1]
        self.assertIn("测试能力", payload["messages"][0]["content"])
        self.assertEqual(payload["format"]["properties"]["steps"]["items"]["properties"]["name"]["enum"],
                         ["test_action"])
        self.assertEqual(table.execute(plan, None, "test", None), "ok")
        handler.assert_called_once()

    def test_validate_entire_plan_before_execution(self):
        with patch("agent_playground.agent.inbox.catalog") as catalog:
            for plan in (ready(("inbox_list", ""), ("send_mail", "")),
                         ready(("inbox_list", ""), ("sandbox", "")),
                         ready(("inbox_list", ""), ("inbox_list", "")),
                         ready(("web_search", "invented")),
                         ready(("document", "../secret.txt")),
                         {"status": "unsupported", "steps": ready(("inbox_list", ""))["steps"], "reason": "邮件"}):
                with self.assertRaises(ValueError):
                    registry.execute(plan, None, "../secret.txt", None)
            catalog.assert_not_called()

    def test_missing_capability_explained_without_work(self):
        result = registry.execute({"status": "unsupported", "steps": [], "reason": "缺少邮件发送能力"},
                                  None, "总结并发送邮件", None)
        self.assertIn("邮件", result)
