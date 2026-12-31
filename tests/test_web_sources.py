import unittest
from unittest.mock import Mock, patch
from agent_playground.agent.web_sources import read_candidates, select
from agent_playground.agent.skills import registry


class SourceTests(unittest.TestCase):
    def test_loading_shell_is_skipped(self):
        reader = Mock(side_effect=["数据加载中...", "正文"])
        self.assertEqual(read_candidates("A\nhttps://a.org\nB\nhttps://b.org", reader), "正文")

    def test_403_switches_domains(self):
        reader = Mock(side_effect=[ValueError("HTTP 403"), "正文"])
        result = read_candidates("A\nhttps://a.org/1\nB\nhttps://a.org/2\nC\nhttps://b.org", reader)
        self.assertEqual(result, "正文")
        self.assertEqual(reader.call_count, 2)
        reader.assert_called_with("https://b.org")

    def test_exhaustion_stops_before_summary(self):
        chat = Mock()
        steps = [{"name": name, "argument": arg} for name, arg in
                 [("web_search", "q"), ("web_read", ""), ("follow_up", "")]]
        results = "\n".join(f"title\nhttps://{i}.org" for i in range(5))
        with patch("agent_playground.abilities.web.web_sources.select", return_value=results), \
             patch("agent_playground.abilities.web.read_web", side_effect=ValueError("HTTP 403")) as read:
            with self.assertRaisesRegex(ValueError, "无法总结"):
                registry.execute(dict(status="ready", reason="", steps=steps), chat, "q", None)
            self.assertEqual(read.call_count, 3)
            chat.reply.assert_not_called()
            self.assertIsNone(chat.web)

    @patch("agent_playground.agent.web_sources.rank", side_effect=[([], "纳斯达克"), ([1], "")])
    def test_requery_and_rank(self, rank):
        search = Mock(side_effect=["歌\nhttps://a.org", "A\nhttps://a.org\nB\nhttps://b.org"])
        self.assertEqual(select("最近一周纳斯达克", search), "B\nhttps://b.org")
        search.assert_called_with("纳斯达克", search="bing")

    @patch("agent_playground.agent.web_sources.rank", return_value=([], "invented"))
    def test_untrusted_terms_are_not_sent(self, rank):
        search = Mock(return_value="歌\nhttps://a.org")
        with self.assertRaises(ValueError):
            select("最近一周纳斯达克", search)
        search.assert_called_once()

    @patch("agent_playground.agent.web_sources.assess", return_value="answer")
    def test_loading_replans_same_url_then_summarizes(self, assess):
        chat = Mock()
        chat.reply.return_value = "ok"
        steps = [{"name": name, "argument": arg} for name, arg in
                 [("web_search", "q"), ("web_read", ""), ("follow_up", "")]]
        with patch("agent_playground.abilities.web.web_sources.select", return_value="A\nhttps://a.org"), \
             patch("agent_playground.abilities.web.read_web", return_value="数据加载中"), \
             patch("agent_playground.abilities.web.render", return_value="完整正文") as browser:
            self.assertEqual(registry.execute(dict(status="ready", reason="", steps=steps), chat, "q", None), "ok")
        browser.assert_called_once_with("https://a.org")
        chat.reply.assert_called_once_with("q", "完整正文")

    def test_no_bypass_or_unbounded_browser_loop(self):
        reader = Mock(side_effect=[ValueError("HTTP 403"), "数据加载中", "正在加载数据"])
        browser = Mock(return_value="数据加载中")
        with self.assertRaisesRegex(ValueError, "无法总结"):
            read_candidates("A\nhttps://a.org\nB\nhttps://b.org\nC\nhttps://c.org", reader, browser=browser)
        browser.assert_called_once_with("https://b.org")

    @patch("agent_playground.agent.web_sources.assess", side_effect=["render", "next", "answer"])
    def test_inadequate_evidence_switches_sources(self, assess):
        reader = Mock(side_effect=["空壳", "可信正文"])
        browser = Mock(return_value="过期")
        self.assertEqual(read_candidates("A\nhttps://a.org\nB\nhttps://b.org", reader,
                                         browser=browser, task="最近怎样"), "可信正文")
        browser.assert_called_once_with("https://a.org")

    def test_invalid_decision_is_not_an_action(self):
        from agent_playground.agent.web_sources import assess
        transport = Mock(return_value={"done": True, "message":{"content":'{"action":"sandbox"}'}})
        with self.assertRaises(ValueError):
            assess("query", "page", transport)

    @patch("agent_playground.abilities.web.read_web")
    @patch("agent_playground.abilities.web.series_scope", return_value="latest_five")
    def test_closes_are_deduplicated_and_calculated(self, scope, read):
        from datetime import date, timedelta
        from agent_playground.abilities.web import index_closes
        today = date.today()
        lines = [f"{today-timedelta(days=4-i)}: {100+i}.00" for i in range(5)]
        read.return_value = "NASDAQ Composite " + " ".join(lines + lines)
        result = index_closes(Mock(), "纳指最近走势", None, "")
        self.assertIn("+4.00%", result)
        read.return_value = "NASDAQ Composite " + " ".join(lines[:2])
        with self.assertRaises(ValueError):
            index_closes(Mock(), "纳指最近走势", None, "")
        with self.assertRaises(ValueError):
            index_closes(Mock(), "纳斯达克100", None, "")

    @patch("agent_playground.abilities.web.web_sources.select")
    @patch("agent_playground.abilities.web.series_scope", return_value="latest_five")
    def test_replan_only_for_supported_series(self, scope, select):
        from agent_playground.agent.web_sources import SourcesExhausted
        select.side_effect = SourcesExhausted("无结果")
        plan = dict(status="ready", reason="", steps=[dict(name="web_search", argument="纳斯达克"),
                    dict(name="web_read", argument=""), dict(name="follow_up", argument="")])
        with patch("agent_playground.abilities.web.read_web", side_effect=ValueError("FRED")) as read:
            with self.assertRaisesRegex(ValueError, "FRED"):
                registry.execute(plan, Mock(), "最近一周纳斯达克综合指数的走势", None)
            read.assert_called_once_with("https://fred.stlouisfed.org/series/NASDAQCOM")
            with self.assertRaises(SourcesExhausted):
                registry.execute(plan, Mock(), "最近一周纳斯达克100走势", None)
            self.assertEqual(read.call_count, 1)
