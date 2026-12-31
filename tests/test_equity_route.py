import json
import unittest
from unittest.mock import Mock, patch

from agent_playground.abilities import web
from scripts.chat import Conversation


def response(**fields):
    return {"message": {"content": json.dumps(fields)}}


class EquityRoutingTests(unittest.TestCase):
    @patch("agent_playground.agent.gateway.structured")
    def test_unverified_identity_never_selects_issuer(self, decide):
        for task, quote in [("纳斯达克近期行情", "本身"), ("苹果公司的股价", "苹果")]:
            decide.side_effect = [response(target="company", quote=quote),
                                  response(series="other", period="other")]
            self.assertIsNone(web.series_scope(task, "纳斯达克股票"))

    @patch("agent_playground.abilities.web.read_web")
    @patch("agent_playground.abilities.web.web_sources.read_candidates")
    @patch("agent_playground.abilities.web.web_sources.select")
    @patch("agent_playground.agent.gateway.structured")
    @patch("scripts.chat.registry.plan")
    def test_clarification_switches_instrument(self, plan, decide, select, read, fetch):
        plan.return_value = {"status":"ready","reason":"","steps":[{"name":"index_closes","argument":""}]}
        decide.side_effect = [response(target="unclear", quote=""),
                              response(series="other", period="latest_five"),
                              response(target="company", quote="自己")]
        chat = Conversation()
        chat.reply = Mock(return_value="个股摘要")
        chat.route("最近纳斯达克股票怎么样", None)
        select.assert_not_called()
        read.return_value = "https://example.org/prices\nNDAQ historical closing prices"
        chat.route("最近一周纳斯达克自己股票的走势", None)
        self.assertIn("NDAQ", select.call_args.args[0])
        self.assertNotIn("最近", select.call_args.args[0])
        fetch.assert_not_called()
        self.assertEqual(chat.context.turns[-1]["答"], "个股摘要")
        self.assertIsNone(chat.context.pending)

    @patch("agent_playground.abilities.web.web_sources.select")
    @patch("agent_playground.abilities.web.web_sources.read_candidates")
    def test_wrong_symbol_or_timeout_stops(self, read, select):
        chat = Mock()
        read.side_effect = ["https://example.org/NDAQ\nNASDAQ Composite only", TimeoutError()]
        for _ in range(2):
            answer = web.read_equity(chat, "一周走势", "Nasdaq, Inc.", "NDAQ")
            self.assertIn("无法确认", answer)
        chat.reply.assert_not_called()
