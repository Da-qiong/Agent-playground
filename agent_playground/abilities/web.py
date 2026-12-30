from ..agent import web_sources
from ..runtime.web import read_web
from ..runtime.browser import render


def search(chat, task, session, arg):
    chat.document = chat.web = None
    chat.web = web_sources.select(arg, read_web)
    return chat.web


def web(chat, task, session, arg, results):
    chat.web = chat.document = None
    if results and not arg:
        return web_sources.read_candidates(results, read_web, browser=render, task=task)
    if not arg:
        raise ValueError("缺少可读取的公开 HTTPS 链接")
    return web_sources.read_candidates("URL\n" + arg, read_web, browser=render, direct=True)


def browser_read(chat, task, session, arg, results):
    chat.web = chat.document = None
    if results and not arg:
        return web_sources.read_candidates(results, render, task=task)
    if not arg:
        raise ValueError("缺少可读取的公开 HTTPS 链接")
    return web_sources.read_candidates("URL\n" + arg, render, direct=True)


def covers_closes(task):
    import re
    return bool(re.search(r"纳指|纳斯达克|NASDAQ", task, re.I)
                and re.search(r"本周|这周|最近一周|近一周|过去一周|近五个交易日", task)
                and not re.search(r"100|NDX|个股|ETF|新闻|成分股|期货|实时|原因|为什么", task, re.I))


def index_closes(chat, task, session, arg):
    """A fixed public data source. Never let the model invent dates or prices."""
    from datetime import date
    from decimal import Decimal
    import re

    chat.web = chat.document = None
    if not re.search(r"纳指|纳斯达克|NASDAQ", task, re.I) or re.search(r"100|NDX|个股|ETF", task, re.I):
        raise ValueError("该来源只覆盖纳斯达克综合指数，请明确要查的指数。")
    url = "https://fred.stlouisfed.org/series/NASDAQCOM"
    page = read_web(url)
    rows = {}
    for day, value in re.findall(r"(\d{4}-\d{2}-\d{2}):\s*([\d,]+\.\d+)", page):
        rows[date.fromisoformat(day)] = Decimal(value.replace(",", ""))
    dates = sorted(rows)[-5:]
    if ("NASDAQ Composite" not in page or len(dates) < 5 or
            not 0 <= (date.today() - dates[-1]).days <= 5 or
            (dates[-1] - dates[0]).days > 10 or any(rows[d] <= 0 for d in dates)):
        raise ValueError("没有足够的新鲜收盘数据，无法判断最近走势。")
    start = dates[0]
    period = "最近五个已公布交易日"
    if "这周" in task or "本周" in task:
        dates = [d for d in dates if d.isocalendar()[:2] == date.today().isocalendar()[:2]]
        if not dates:
            raise ValueError("本周尚无已核实的收盘数据。")
        period = "本周已公布交易日"
        start = dates[0]
    points = "、".join(f"{d} {rows[d]:,.2f}" for d in dates)
    if len(dates) == 1:
        summary = "只有一个收盘点，暂时无法判断本周趋势。"
    else:
        change = (rows[dates[-1]] / rows[start] - 1) * 100
        summary = f"从首日收盘到末日收盘变化 {change:+.2f}%。"
    chat.web = f"按纳斯达克综合指数（非纳斯达克100）计算，{period}。{summary}\n{points}\n来源 {url}"
    return chat.web
