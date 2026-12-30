"""Bounded public HTTPS requests for search and page reading."""
import ipaddress
import re
import socket
import subprocess
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote, urlencode, urlsplit

LIMIT = 1024 * 1024


class NeedsBrowser(ValueError):
    """Static response has no usable text."""


def fetch(url, *, resource=False, feed=False):
    if len(url) > 2048 or any(c.isspace() or ord(c) < 32 or c == "\\" for c in url):
        raise ValueError("网址无效，请复制完整 HTTPS 链接")
    u = urlsplit(url)
    host = (u.hostname or "").encode("idna").decode()
    if (u.scheme != "https" or u.port not in (None, 443) or "@" in u.netloc
            or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", host)):
        raise ValueError("只接受公开 HTTPS 网址，端口 443，不含账号信息")
    addresses = [ipaddress.IPv4Address(row[4][0]) for row in
                 socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)]
    if not addresses or any(not ip.is_global or ip.is_multicast or ip.is_reserved
                            or ip in ipaddress.ip_network("192.0.0.0/24") for ip in addresses):
        raise ValueError("拒绝本机、内网或特殊地址")
    target = "https://" + host + quote(u.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if u.query:
        target += "?" + quote(u.query, safe="/%:@!$&'()*+,;=-._~?")
    # Pin the checked address while preserving TLS hostname verification.
    proc = subprocess.run([r"C:\Windows\System32\curl.exe", "--disable", "--silent",
        "--globoff", "--noproxy", "*", "--proto", "=https", "--max-time", "15",
        "--max-filesize", str(LIMIT), "--resolve", f"{host}:443:{addresses[0]}",
        "--write-out", "\n%{http_code} %{content_type}", "--url", target],
        capture_output=True, timeout=18)
    raw, _, meta = proc.stdout.rpartition(b"\n")
    if proc.returncode == 28:
        raise ValueError("网页请求超时")
    if proc.returncode or len(raw) > LIMIT:
        raise ValueError(f"请求失败或超过 1 MiB，curl 错误码 {proc.returncode}")
    status, _, mime = meta.partition(b" ")
    if status == b"403":
        raise ValueError(f"{host} HTTP 403，网站拒绝访问")
    if status != b"200":
        raise ValueError(f"HTTP {status.decode('ascii', 'replace')}，请使用最终页面地址或稍后再试")
    kind = mime.split(b";")[0].strip().lower()
    allowed = {b"text/html", b"text/plain", b"application/xhtml+xml"}
    if feed:
        allowed = {b"text/xml", b"application/xml", b"application/rss+xml", b"application/atom+xml"}
    if resource:
        allowed.update({b"application/javascript", b"text/javascript", b"application/json", b"text/css"})
    if kind not in allowed:
        raise ValueError("仅支持 HTML 和纯文本")
    if raw.startswith(b"\x1f\x8b") or b"\x00" in raw:
        raise ValueError("页面为压缩或二进制数据，无法读取正文")
    text = raw.decode("utf-8", "replace")
    if text.count("\ufffd") > max(2, len(text) // 100):
        raise ValueError("页面编码无法识别")
    return text, kind


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.links = [], []
        self.skip = 0
        self.heading = False
        self.link = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg", "template"):
            self.skip += 1
        attrs = dict(attrs)
        if tag == "h2":
            self.heading = True
        if tag == "a" and (self.heading or "result__a" in (attrs.get("class") or "").split()):
            self.link = (attrs.get("href") or "", [])

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)
            if self.link:
                self.link[1].append(data)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg", "template"):
            self.skip = max(0, self.skip - 1)
        if tag == "h2":
            self.heading = False
        if tag == "a" and self.link:
            href, title = self.link
            self.link = None
            url = parse_qs(urlsplit(href).query).get("uddg", [href])[0]
            if url.startswith("https://") and len(url) <= 2048:
                self.links.append((" ".join("".join(title).split())[:160], url))


def read_web(value, search=False):
    if search and not 1 <= len(value) <= 200:
        raise ValueError("搜索词限 1 到 200 字")
    endpoint = "https://cn.bing.com/search?" if search == "bing" else "https://html.duckduckgo.com/html/?"
    url = endpoint + urlencode({"q": value}) if search else value
    raw, kind = fetch(url)
    page = Page()
    if kind != b"text/plain":
        page.feed(raw)
        page.close()
    if search:
        if not page.links:
            raise ValueError("搜索站点没有可用结果，可能限流或要求验证。可以改用 /web")
        return "\n".join(f"{title}\n{link}" for title, link in page.links[:5])
    body = " ".join((raw if kind == b"text/plain" else " ".join(page.parts)).split())
    if not body:
        raise NeedsBrowser("没有可读正文，可能需要 JavaScript")
    return url + "\n" + body[:4500] + (" [已截断]" if len(body) > 4500 else "")
