import unittest
from unittest.mock import Mock, patch

from agent_playground.agent.skills import registry
from agent_playground.runtime.browser import render


class BrowserTests(unittest.TestCase):
    def test_invalid_url_before_loader(self):
        loader = Mock()
        for url in ["file:///etc/passwd", "https://u:p@example.com", "http://example.org", "https://example.org:88"]:
            with self.assertRaises(ValueError):
                render(url, loader)
        loader.assert_not_called()

    @patch("agent_playground.abilities.web.render")
    @patch("agent_playground.abilities.web.web_sources.select")
    @patch("agent_playground.agent.web_sources.assess", return_value="answer")
    def test_search_browser_summary(self, assess, select, browser):
        select.return_value = "Example\nhttps://example.org"
        browser.return_value = "rendered"
        chat = Mock()
        chat.reply.return_value = "answer"
        plan = {"status":"ready", "reason":"", "steps":[
            {"name":"web_search", "argument":"example"},
            {"name":"browser_read", "argument":""}]}
        self.assertEqual(registry.execute(plan, chat, "example", None), "answer")
        browser.assert_called_once_with("https://example.org")
        chat.reply.assert_called_once_with("example", "rendered")
