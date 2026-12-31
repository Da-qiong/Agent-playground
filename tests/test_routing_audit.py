import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from agent_playground.agent.capabilities import Registry
from agent_playground.agent.skills import registry
from agent_playground.agent.web_sources import read_candidates, rank
from agent_playground.abilities import news, web
from scripts.chat import Conversation


def reply(data):
    return {"done": True, "message": {"content": json.dumps(data)}}


def ready(name, arg=""):
    return {"status": "ready", "steps": [{"name": name, "argument": arg}], "reason": ""}


STOP = {"status": "unsupported", "steps": [], "reason": "缺少能力"}


class RoutingTests(unittest.TestCase):
    def test_review_uses_current_table_without_document(self):
        table = Registry()
        handler = Mock()
        table.register("read_catalog", "查看目录", reviewable=True)(handler)
        result = ready("read_catalog")
        send = Mock(side_effect=[reply(STOP), reply(result)])
        self.assertEqual(table.plan("看看目录", {}, send), result)
        self.assertEqual(send.call_count, 2)
        handler.assert_not_called()

    def test_reviewer_cannot_expand_access_or_invent_arguments(self):
        for plan in [ready("sandbox"), ready("web_read", "https://example.org"),
                     ready("unregistered"), ready("document", "../a")]:
            send = Mock(side_effect=[reply(STOP), reply(plan)])
            self.assertEqual(registry.plan("你好", {}, send), STOP)
            self.assertEqual(send.call_count, 2)

    def test_no_unsupported_downgrade_after_clarification(self):
        clarify = {"status": "clarify", "reason": "哪家企业？", "steps": []}
        send = Mock(side_effect=[reply(clarify), reply(STOP)])
        self.assertEqual(registry.plan("查一下这家公司", {}, send), clarify)

    def test_missing_link_asks_before_io(self):
        from agent_playground.agent.context import ClarificationNeeded
        with patch.object(web, "read_web") as read, self.assertRaises(ClarificationNeeded):
            registry.execute(ready("web_read"), Mock(), "看看这个网页", None)
        read.assert_not_called()

    def test_ignored_text_is_never_passed_as_an_argument(self):
        send = Mock(return_value=reply(ready("follow_up", "an invented question")))
        self.assertEqual(registry.plan("原问题", {"类型":"web"}, send), ready("follow_up"))
        with self.assertRaises(ValueError):
            registry.validate_plan(ready("sandbox", "rm"), "rm")

    def test_loading_discussion_not_placeholder(self):
        text = "教程介绍如何处理数据加载中状态"
        self.assertEqual(read_candidates("标题\nhttps://example.org", lambda url: text), text)

    @patch("agent_playground.agent.web_sources.structured")
    def test_time_only_rewrite_not_sent(self, ask):
        ask.return_value = reply({"indices": [], "kind": "time", "keyword": "前阵子"})
        self.assertEqual(rank("前阵子新能源", ["无关"]), ([], ""))

    def test_dates_and_topics(self):
        now = datetime.now().astimezone()
        items = [(now, "新实验室发布视觉推理系统"), (now - timedelta(days=1), "旧报道")]
        send = Mock(return_value=reply({"window":"today","start":"","end":"","ids":[1,0]}))
        self.assertEqual(news.choose("当日的智能技术进展", items, send), items[:1])

    @patch("agent_playground.abilities.web.read_web")
    @patch("agent_playground.abilities.web.series_scope", side_effect=["ambiguous", "latest_five"])
    @patch("scripts.chat.registry.plan", return_value=ready("index_closes"))
    def test_clarification_is_one_turn_and_no_fetch_before_choice(self, plan, scope, read):
        today = datetime.now().date()
        read.return_value = "NASDAQ Composite " + " ".join(
            f"{today-timedelta(days=i)}: {105-i}.00" for i in range(5))
        chat = Conversation()
        q = "最近纳斯达克股票怎么样"
        chat.route(q, None)
        read.assert_not_called()
        self.assertEqual(chat.context.pending, q)
        chat.route("综合指数", None)
        scope.assert_called_with("综合指数", q)
        self.assertIsNone(chat.context.pending)
        read.assert_called_once()
        self.assertIn("NASDAQCOM", chat.context.turns[-1]["答"])
