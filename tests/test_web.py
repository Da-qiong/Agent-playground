import unittest
from unittest.mock import patch

from agent_playground.runtime.web import fetch, read_web


class WebTests(unittest.TestCase):
    @patch("agent_playground.runtime.web.subprocess.run")
    @patch("agent_playground.runtime.web.socket.getaddrinfo")
    def test_block_before_request(self, resolve, run):
        for address in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "224.0.0.1"):
            resolve.return_value = [(None, None, None, None, (address, 443))]
            with self.assertRaises(ValueError):
                fetch("https://example.org/")
        for url in ("file:///x", "http://example.org", "https://user@example.org",
                    "https://example.org:9000", "https://[::1]"):
            with self.assertRaises(ValueError):
                fetch(url)
        run.assert_not_called()

    @patch("agent_playground.runtime.web.fetch")
    def test_page(self, get):
        get.return_value = ("<script>secret</script><p>title</p>" + "a"*5000, b"text/html")
        body = read_web("https://example.com")
        self.assertNotIn("secret", body)
        self.assertIn("title", body)
        self.assertIn("已截断", body)

    @patch("agent_playground.runtime.web.fetch")
    def test_search_does_not_open_links(self, get):
        get.return_value = ('<a class="result__a" href="/l/?uddg=https%3A%2F%2Fexample.org">X</a>', b"text/html")
        self.assertEqual(read_web("test", True), "X\nhttps://example.org")
        get.assert_called_once()
