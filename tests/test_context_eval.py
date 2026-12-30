import json
import unittest
from unittest.mock import Mock, patch

from agent_playground.agent.context import Context, grounded_links
from scripts.chat import Conversation
from scripts.run_evals import load_cases, simulate, card


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.ctx = Context()
        self.ctx.web = self.ctx.public_news = "青枫和云竹今日发布。"
        self.reply = Mock(return_value="已回答")
        self.decision = {"action": "answer", "subjects": ["青枫"], "evidence": "",
                         "comparison": False, "baseline": "", "keyword": "编程", "question": ""}
        self.ctx.decide = Mock(return_value=self.decision)

    def test_bounded_and_separate(self):
        a, b = Conversation(), Conversation()
        for n in range(6):
            a.remember(str(n), "错误历史")
        a.web = "公告内容"
        self.assertEqual(a.context.turns[0]["问"], "2")
        self.assertEqual(len(a.context.turns), 4)
        self.assertEqual(b.context.turns, [])
        self.assertNotIn("错误历史", a.context.snapshot()["资料预览"])
        self.assertIsNone(b.web)

    def test_ambiguous(self):
        self.decision.update(action="clarify", subjects=["青枫", "云竹"])
        answer = self.ctx.follow("它呢？", self.reply)
        self.assertIn("云竹", answer)
        self.assertIn("青枫", answer)
        self.reply.assert_not_called()

    def test_unresolved_pronoun_never_counts_as_a_name(self):
        self.decision.update(subjects=["它"], action="limited", question="是指甲还是乙？")
        self.assertEqual(self.ctx.follow("它发布了吗？", self.reply), "是指甲还是乙？")
        self.reply.assert_not_called()

    @patch("agent_playground.agent.web_sources.select")
    def test_news_then_pronoun_uses_quoted_comparison(self, search):
        from scripts.run_evals import rss
        feed = rss("ai", "https://www.ithome.com/rss/")[0].replace(
            "发布会展示了离线翻译功能", "青枫模型相比前代的长文本理解能力更强")
        chat = Conversation()
        def plan(name):
            return {"status": "ready", "reason": "", "steps": [{"name": name, "argument": ""}]}
        self.decision.update(action="search", subjects=["青枫AI模型"], comparison=True, baseline="前代",
                             keyword="长文本理解能力", evidence="青枫模型相比前代的长文本理解能力更强")
        with patch("scripts.chat.registry.plan", side_effect=[plan("news_digest"), plan("follow_up")]) as planner, \
                patch("agent_playground.abilities.news.fetch", side_effect=[(feed,), TimeoutError()]), \
                patch("agent_playground.abilities.news.choose", side_effect=lambda q, rows: rows), \
                patch.object(chat.context, "decide", return_value=self.decision), \
                patch.object(chat, "reply", side_effect=["青枫刚发布", "长文本理解"]):
            chat.route("最近AI圈有什么新鲜事？", None)
            chat.route("它在什么方面的能力更强？", None)
        self.assertIn("青枫刚发布", str(planner.call_args))
        self.assertEqual(chat.context.turns[-1]["答"], "长文本理解")
        search.assert_not_called()

    def test_baseline(self):
        self.decision.update(comparison=True, baseline="前代")
        self.assertIn("比较", self.ctx.follow("它哪方面更强？", self.reply))
        self.assertEqual(self.ctx.follow("比前代强在哪里？", self.reply), "已回答")

    @patch("agent_playground.agent.web_sources.read_candidates", return_value="测试得分72")
    @patch("agent_playground.agent.web_sources.select", return_value="搜索结果")
    def test_public_supplement(self, select, read):
        self.decision.update(action="search")
        self.ctx.remember("秘密", "错误结论")
        self.ctx.follow("它的编程如何？", self.reply)
        self.assertEqual(select.call_args.args[0], "青枫 编程")
        read.assert_called_once()
        self.assertIn("测试得分72", self.reply.call_args.args[1])
        self.assertNotIn("错误结论", self.reply.call_args.args[1])

    @patch("agent_playground.agent.web_sources.select", side_effect=TimeoutError)
    def test_failed_search(self, select):
        self.decision.update(action="search")
        self.assertIn("无法判断", self.ctx.follow("编程如何？", self.reply))
        self.reply.assert_not_called()
        self.assertEqual(self.ctx.web, self.ctx.public_news)

    @patch("agent_playground.agent.web_sources.select")
    def test_no_outbound_private_or_unverified(self, select):
        for subject, keyword, task in [
            ("私有文档", "编程", "编程"), ("青枫", "虚构", "编程"),
            ("青枫", "编程", "不要联网，编程怎么样"), ("", "编程", "编程")]:
            self.assertFalse(self.ctx.supplement(subject, keyword, task))
        self.ctx.document = ("file", "青枫", False)
        self.assertFalse(self.ctx.supplement("青枫", "编程", "编程"))
        chat = Conversation()
        chat.context.public_news = "青枫"
        chat.web = "其他网站"
        self.assertFalse(chat.context.public_news)
        select.assert_not_called()

    def test_invalid_decision(self):
        transport = Mock(return_value={"done": True, "message": {"content": json.dumps({})}})
        with self.assertRaises(ValueError):
            Context.decide(self.ctx, "追问", transport)

    def test_links(self):
        answer = grounded_links("详见 https://wrong.example/a", "https://ok.example/b\n正文")
        self.assertNotIn("wrong", answer)
        self.assertIn("https://ok.example/b", answer)


class ReplayTests(unittest.TestCase):
    def test_cases_and_escape(self):
        rows = load_cases([])
        self.assertGreaterEqual(len(rows), 30)
        row, fixture = load_cases(["26"])[0]
        html = card(row, fixture, ("<script>", "日志", "证据"), 1)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn(row["通过标准"], html)

    @patch("scripts.chat.registry.plan")
    @patch("agent_playground.agent.inbox.read_copy")
    def test_eval_does_not_use_real_files(self, read, plan):
        plan.return_value = {"status": "ready", "reason": "", "steps": [{"name": "document", "argument": "pdf"}]}
        row, fixture = load_cases(["13"])[0]
        answer, _, _ = simulate(row["用户原话"], fixture)
        self.assertIn("乙.pdf", answer)
        self.assertNotIn(row["通过标准"], str(plan.call_args))
        read.assert_not_called()
