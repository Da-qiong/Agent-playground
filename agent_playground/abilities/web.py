from ..agent import web_sources
from ..agent.trace import progress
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


def series_scope(task, pending=None):
    """Resolve the fixed provider's coverage, never construct a URL from model output."""
    import json
    from ..agent.gateway import structured

    identity = structured("plan_reviewer", limit=90,
        schema={"type": "object", "properties": {
            "target": {"type": "string", "enum": ["company", "market", "unclear"]},
            "quote": {"type": "string"}}, "required": ["target", "quote"], "additionalProperties": False},
        messages=[{"role": "system", "content":
                   "识别股票归属关系。纳斯达克运营商 Nasdaq, Inc. 是上市公司，代码 NDAQ。"
                   "用户将市场名称当成股票发行人、特意强调归属时选 company。提取最短的归属词作为 quote。"
                   "例：港交所自己的股价→company，quote=自己的；港交所股票→unclear；恒生指数→market。"
                   "明确问指数选 market。没有归属信息、公司名不符或无法区分选 unclear。"},
                  {"role": "user", "content": task}])
    entity = json.loads(identity["message"]["content"])
    quote = entity.get("quote")
    if (entity.get("target") == "company" and isinstance(quote, str) and quote.strip()
            and quote in task and covers_closes(task)):
        return "issuer"
    fields = {"series": {"type": "string", "enum": ["composite", "ambiguous", "other"]},
              "period": {"type": "string", "enum": ["latest_five", "this_week", "other"]}}
    reply = structured("plan_reviewer", limit=100,
        schema={"type": "object", "properties": fields, "required": list(fields),
                "additionalProperties": False},
        messages=[{"role": "system", "content":
                    "判断固定数据源覆盖范围。已确认市场为纳斯达克。先看本轮：用户点明综合指数或明确问指数走势时选 composite，即使上轮有股票二字。"
                    "没有股票代码或公司名称且只说市场股票时为 ambiguous。明确的具体公司、其他指数、实时价、新闻、原因均为 other。"
                    "只有本自然周为 this_week，近期或最近五个交易日为 latest_five，其他时期为 other。"
                    "上轮仅用于理解本轮补充的对象和时间，切换话题则忽略。"},
                  {"role": "user", "content": json.dumps({"待澄清请求": pending, "本轮": task}, ensure_ascii=False)}])
    scope = json.loads(reply["message"]["content"])
    if scope.get("series") == "ambiguous":
        return "ambiguous"
    if scope.get("series") != "composite":
        return None
    return scope.get("period") if scope.get("period") in ("latest_five", "this_week") else None


def covers_closes(task):
    # Restrict fallback eligibility to the provider's identifiers; scope is checked before I/O.
    import re
    return bool(re.search(r"纳指|纳斯达克|NASDAQ", task, re.I)
                and not re.search(r"100|NDX|ETF", task, re.I))


def index_closes(chat, task, session, arg):
    """A fixed public data source. Never let the model invent dates or prices."""
    from datetime import date
    from decimal import Decimal
    import re

    chat.web = chat.document = None
    pending = getattr(getattr(chat, "context", None), "pending", None)
    pending = pending if isinstance(pending, str) else None
    if not covers_closes((pending or "") + " " + task):
        raise ValueError("该来源只覆盖纳斯达克综合指数，请明确要查的指数。")
    scope = series_scope(task, pending)
    if scope == "issuer":
        chat.document = chat.web = None
        # Fixed public identity from https://ir.nasdaq.com/resources/investor-faqs
        # No user text, conversation history or generated ticker leaves the process.
        return read_equity(chat, task, "Nasdaq, Inc.", "NDAQ")
    if scope == "ambiguous":
        from ..agent.context import ClarificationNeeded
        raise ClarificationNeeded("你指的是纳斯达克综合指数，还是某只具体股票？")
    if not scope:
        if pending:
            return "综合指数数据源无法覆盖你补充的查询。请提供目标证券代码或历史行情页面，以便核对。"
        from ..agent.context import ClarificationNeeded
        raise ClarificationNeeded("该来源仅覆盖纳斯达克综合指数近期收盘走势。你想查综合指数、其他指数，还是具体股票？请说明标的和时间。")
    chat.document = chat.web = None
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
    if scope == "this_week":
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


def read_equity(chat, task, issuer, symbol):
    """One bounded public lookup. Never fall back from a stock to its market index."""
    import re
    import subprocess

    query = f"{issuer} {symbol} historical daily closing prices"
    progress("  重规划 → 查询公司股票", issuer, symbol, flush=True)
    question = (f"目标仅为 {issuer}（股票代码 {symbol}）个股。{task}。"
                "须有覆盖所问时间的逐日日期和收盘价，不能用指数、其他股票或实时单点报价代替。")
    try:
        results = web_sources.select(query, read_web)
        page = web_sources.read_candidates(results, read_web, browser=render, task=question)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        page = ""
    body = page.partition("\n")[2] if page.startswith("https://") else page
    if not re.search(rf"\b{re.escape(symbol)}\b", body, re.I):
        return f"你问的是 {issuer}（{symbol}）的个股。我没有取得可核实的历史收盘数据，无法确认这段时间的走势。"
    chat.web = page
    return chat.reply(question, page)
