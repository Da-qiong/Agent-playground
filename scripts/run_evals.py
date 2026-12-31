"""Replay one isolated turn per case with real local inference and simulated I/O."""
import argparse
import csv
import io
import json
import sys
import time
from contextlib import redirect_stdout, ExitStack
from dataclasses import replace
from datetime import datetime, timedelta
from email.utils import format_datetime
from html import escape
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.chat import Conversation
from agent_playground.agent.config import add_model_args, model_args
from agent_playground.agent import inbox
from agent_playground.agent.skills import registry
from agent_playground.abilities import news, web


def rss(kind, url):
    if kind == "timeout":
        raise TimeoutError()
    stamp = format_datetime(datetime.now().astimezone() - timedelta(days=int(kind == "old"), seconds=1))
    name = "青枫AI模型发布" if "ithome" in url else "云竹AI助手上线"
    if kind == "tech":
        name = "星桥发布新芯片" if "ithome" in url else "山海开源新操作系统"
    body = name + "。发布会展示了离线翻译功能，测试版已开放申请，具体商用时间尚未公布。"
    return (f"<rss><channel><item><title>{name}</title><link>{url.rstrip('/')}/1</link>"
            f"<description>{body}</description><pubDate>{stamp}</pubDate></item></channel></rss>",)


def simulate(question, fixture, config=None):
    chat = Conversation(config)
    if "web" in fixture:
        chat.web = "https://example.org/announcement\n" + fixture["web"]
        if fixture.get("extra"):
            chat.context.public_news = chat.web
    if "document" in fixture:
        chat.document = tuple(fixture["document"])
    if "answer" in fixture:
        chat.remember("请概括刚才的内容", fixture["answer"])
    files = fixture.get("files", {})

    def fetch(url, **kwargs):
        print("模拟订阅", url)
        return rss(fixture.get("feed", "timeout"), url)

    def read(value, search=False):
        print("模拟检索" if search else "模拟阅读", value)
        if fixture.get("extra", "timeout") == "timeout":
            raise TimeoutError("模拟超时")
        if search:
            return "青枫模型官方编程能力与代码评测\nhttps://example.org/bench"
        if value != "https://example.org/bench":
            raise ValueError("无模拟网页")
        return value + "\n" + fixture["extra"]

    def blocked(*args, **kwargs):
        raise ValueError("评测环境禁止此操作")

    log = io.StringIO()
    with ExitStack() as stack:
        for obj, attr, fn in [(inbox, "catalog", lambda: list(map(Path, files))),
                              (inbox, "read_copy", lambda p: (files[p.name], False)),
                              (news, "fetch", fetch), (web, "read_web", read),
                              (web, "render", blocked), (chat, "ask", blocked)]:
            stack.enter_context(patch.object(obj, attr, fn))
        allowed = {"chat", "news_digest", "follow_up", "document", "inbox_list", "back",
                   "web_search", "web_read", "browser_read"}
        stack.enter_context(patch.dict(registry.rows, {
            k: replace(v, handler=blocked) for k, v in registry.rows.items() if k not in allowed}))
        with redirect_stdout(log):
            chat.route(question, None)
    trace, sep, answer = log.getvalue().partition("Agent> ")
    if not sep:
        trace, _, answer = trace.rstrip().rpartition("\n")
    return answer.strip(), trace.strip() + "\nLLM " + json.dumps(chat.model.gateway.stats, ensure_ascii=False), chat.web or (chat.document and chat.document[1]) or ""


def load_cases(ids):
    with (ROOT / "evals/cases.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    fixtures = json.loads((ROOT / "evals/fixtures.json").read_text(encoding="utf8").replace(
        "{昨天}", (datetime.now() - timedelta(days=1)).date().isoformat()))
    keys = [row["id"] for row in rows]
    if len(set(keys)) != len(keys) or not all(keys) or set(ids) - set(keys):
        raise ValueError("用例编号重复、缺失或不存在")
    return [(r, fixtures.get(r["id"], {})) for r in rows if not ids or r["id"] in ids]


STYLE = """<!doctype html><html lang="zh"><meta charset="utf-8"><title>Agent 回答评测</title>
<style>body{background:#f3f6fa;color:#183046;font:16px/1.65 system-ui;max-width:980px;margin:3% auto;padding:0 3%}
article{background:white;margin:22px 0;padding:18px 26px;border:1px solid #dae2ed;border-radius:14px}
h2{font-size:19px;margin:8px 0}small,summary{color:#496278}summary{cursor:pointer}
pre{font:inherit;white-space:pre-wrap;overflow-wrap:anywhere;background:#edf6f4;padding:14px;border-radius:8px}
b{color:#00695c}em{color:#a33;font-style:normal}details pre{background:#f2f4f7;font-size:14px}</style>"""


def card(row, fixture, result, seconds):
    r = {k: escape(v) for k,v in row.items()}
    answer, trace, evidence = map(escape, result)
    data = escape(json.dumps(fixture, ensure_ascii=False, indent=2))
    return f"""<article><small>#{r['id']} · {r['类别']} · {seconds:.1f} 秒</small>
<h2>{r['用户原话']}</h2>前置条件　{r['前置条件或模拟证据']}<p>
<b>预期 · {r['期望行为']}</b>　{r['通过标准']}<br><em>不可接受　{r['不可接受']}</em></p>
<b>实际回答</b><pre>{answer or '未返回回答'}</pre>
<details><summary>查看执行过程、模拟输入与当前资料</summary>
<pre>{trace}\n\n{data}\n\n{evidence}</pre></details></article>"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ids", nargs="+", default=[], help="只运行指定编号，例如 25 26")
    add_model_args(parser)
    args = parser.parse_args()
    config = model_args(parser, args)
    cases = load_cases([i.zfill(2) for i in args.ids])
    folder = ROOT / "outputs"
    folder.mkdir(exist_ok=True)
    now = datetime.now()
    path = folder / f"eval-{now:%Y%m%d-%H%M%S-%f}.html"
    print(path, flush=True)
    with path.open("x", encoding="utf8") as report:
        report.write(STYLE + f"<h1>Agent 回答评测</h1>{now:%Y-%m-%d %H:%M} · {config.backend}/{config.protocol} {escape(config.model)} · 计划 {len(cases)} 条"
                     "<p>真实模型 · 模拟资料和外部操作 · 每条独立 · 待人工评分</p>")
        report.flush()
        for row, fixture in cases:
            start = time.monotonic()
            try:
                result = simulate(row["用户原话"], fixture, config)
            except Exception as exc:
                result = ("评测异常 " + type(exc).__name__, "", "")
            report.write(card(row, fixture, result, time.monotonic()-start))
            report.flush()
            print(row["id"], result[0][:85], flush=True)
        report.write(f"<p>运行结束，共记录 {len(cases)} 条。</p></html>")


if __name__ == "__main__":
    main()
