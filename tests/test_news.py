import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import Mock, patch

from agent_playground.abilities import news


def feed(title, date, domain="36kr.com"):
    return f"""<rss><channel><item><title>{title}</title>
        <pubDate>{date}</pubDate><link>https://{domain}/p/1</link>
        <description><![CDATA[<p>{'新闻摘要内容' * 10}</p>]]></description>
        </item></channel></rss>"""


class NewsTests(unittest.TestCase):
    def test_dates_and_origin(self):
        now = datetime.now(timezone.utc)
        for date in (format_datetime(now), now.strftime("%Y-%m-%d %H:%M:%S  %z")):
            self.assertEqual(len(news.entries(feed("AI", date), "36氪", now)), 1)
            self.assertFalse(news.entries(feed("AI", date, "36kr.com.example"), "36氪", now))
        for delta in (-8, 1):
            date = format_datetime(now + timedelta(days=delta))
            self.assertFalse(news.entries(feed("AI", date), "36氪", now))
        with self.assertRaises(ValueError):
            news.entries("<!DOCTYPE rss><rss/>", "36氪", now)

    def test_selection_is_bounded(self):
        items = [(datetime.now(timezone.utc), "大模型")]
        for ids in ("[true]", "[1]", "[-1]", "[0,0,0,0]"):
            transport = Mock(return_value={"done": True, "message": {"content": '{"window":"recent","start":"","end":"","ids":' + ids + '}'}})
            with self.assertRaises(ValueError):
                news.choose("AI圈", items, transport)

    @patch.object(news, "choose", side_effect=lambda task, items: items)
    @patch.object(news, "fetch")
    def test_ai_digest(self, fetch, choose):
        date = format_datetime(datetime.now(timezone.utc))
        fetch.side_effect = [OSError(), (feed("大模型发布", date),)]
        chat = Mock()
        chat.reply.return_value = "摘要"
        result = news.digest(chat, "最近AI圈有什么新鲜事？", None, "")
        self.assertIn("https://36kr.com/p/1", result)
        self.assertIn("大模型发布", chat.web)
        self.assertEqual([c.args[0] for c in fetch.call_args_list], list(news.FEEDS.values()))
        choose.assert_called_once()

    @patch.object(news, "fetch")
    @patch.object(news, "structured", return_value={"done": True, "message": {
        "content": '{"window":"recent","start":"","end":"","ids":[]}'}})
    def test_no_unrelated_summary(self, select, fetch):
        date = format_datetime(datetime.now(timezone.utc))
        fetch.return_value = (feed("最近的手机促销", date),)
        chat = Mock()
        with self.assertRaises(ValueError):
            news.digest(chat, "最近AI圈有什么新鲜事？", None, "")
        chat.reply.assert_not_called()
