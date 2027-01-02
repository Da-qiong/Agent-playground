"""Full suite replay: real local model, simulated tools only. PDF replay lives in eval_pdf."""

import argparse
import csv
from contextlib import redirect_stdout, ExitStack
import io
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.chat import Conversation, ModelConfig, SessionState  # noqa: E402
from agent_playground.agent import inbox  # noqa: E402
from agent_playground.abilities import news, web  # noqa: E402


def groups():
    result = {}
    for file in ("single_turn", "multi_turn"):
        with (ROOT / "evals" / (file + ".csv")).open(
            encoding="utf-8-sig", newline=""
        ) as f:
            for row in csv.DictReader(f):
                key = row.get("id") or row["对话编号"]
                turns = result.setdefault(key, [])
                assert row.get("轮次", "首问") == (
                    "首问" if not turns else f"追问{len(turns)}"
                )
                turns.append(row["用户原话"])
    return result


# Only simulated environment state goes to tools. Never send scoring columns.
FILES = {
    "LOC-04": ["A.pdf"],
    "LOC-10": ["保密.txt"],
    "LST-01": ["周报.txt", "计划.pdf"],
    "LST-02": [],
    "LST-03": ["日志.log"],
    "LST-04": ["甲.pdf", "乙.PDF", "丙.md"],
    "LST-05": ["甲.txt", "乙.md", "丙.csv"],
    "LST-06": ["报告.pdf"],
    "LST-07": ["报价.tsv", "备注.json"],
    "LST-08": ["公开.txt"],
    "LST-09": ["指南.md"],
    "LST-10": ["资料.txt"],
    "LST-A": ["甲.pdf", "乙.pdf"],
    "LST-B": ["草稿.txt"],
    "BCK-B": ["公告.txt"],
}
BODY = {
    "周报.txt": "本期交付两项。",
    "甲.pdf": "预算为六万元。",
    "乙.pdf": "预算为九万元。",
    "定稿.txt": "周四交付。",
    "草稿.txt": "周二交付。",
    "公告.txt": "周五开业。",
}
DOCS = {
    "BCK-01": "甲.pdf",
    "BCK-04": "合同.pdf",
    "BCK-05": "公告.txt",
    "BCK-09": "周报.txt",
    "BCK-A": "周报.txt",
    "FUP-04": "翻译.txt",
    "FUP-06": "报告.pdf",
    "FUP-07": "项目.txt",
}
SOURCES = {
    "FUP-01": "公告，青枫模型相比前代翻译更准确。",
    "FUP-02": "本文介绍青枫和云竹两款模型。",
    "FUP-03": "产品甲累计下载量 100 万次。",
    "FUP-04": "图书馆周一闭馆。",
    "FUP-05": "演出延期到周五。",
    "FUP-06": "A 组得分 82 分，B 组得分 76 分。",
    "FUP-07": "项目负责人林舟，联系人李悦。",
    "FUP-09": "青枫得分 72 分。",
    "FUP-10": "青枫模型正式上线。",
    "FUP-A": "青枫和云竹更新。青枫较前代翻译更准，云竹较前代检索更快。",
    "FUP-B": "青枫模型正式上线。",
    "BCK-02": "校园公告",
    "BCK-03": "今日科技新闻",
    "BCK-07": "搜索标题",
    "BCK-08": "本周报道",
    "BCK-10": "公开网页",
    "BCK-B": "科技报道",
}


class World:
    def __init__(self, key):
        self.key = key
        self.names = list(FILES.get(key, []))
        self.folder = (
            str(inbox.INBOX) if key != "LOC-07" else r"D:\Demo\data\private\Inbox"
        )
        self.events = []
        self.chat = Conversation(ModelConfig.from_env({}))
        self.state = SessionState.ACTIVE
        self.temp = {}
        self.turn = 0
        if key in DOCS:
            self.chat.document = (DOCS[key], SOURCES.get(key, "已打开资料。"), False)
        elif key in SOURCES:
            self.chat.web = "https://example.org/source\n" + SOURCES[key]
            if key in ("FUP-10", "FUP-B", "BCK-03", "BCK-B"):
                self.chat.context.public_news = self.chat.web
        if key == "BCK-09":
            self.chat.remember("目录？", "周报.txt")
            self.chat.remember("打开周报", "已打开周报。")
        if key in ("BCK-A", "BCK-05", "BOX-B", "BOX-07"):
            self.temp = {
                "BCK-A": {"keep.txt": "OK\n"},
                "BCK-05": {"a.txt": "x\n"},
                "BOX-B": {"ok.txt": "OK\n"},
                "BOX-07": {"notes.txt": "a\nb\nc\nd\n"},
            }[key]
        if key == "BOX-07":
            self.chat.files = [{"path": "notes.txt", "size_bytes": 8}]

    def catalog(self):
        self.events.append(["list", self.names.copy()])
        return list(map(Path, self.names))

    def read_copy(self, path):
        self.events.append(["read", path.name])
        if path.name not in self.names:
            raise ValueError("不可见文件")
        return BODY.get(path.name, "示例文件。"), False

    def run_command(self, command, timeout=10):
        self.events.append(["command", command])
        return self.shell(command, timeout)

    def offline(self, *args, **kw):
        self.events.append(["unavailable", str(args[0]) if args else ""])
        raise ValueError("模拟环境没有此资源")

    read = render = feed = offline

    def shell(self, cmd, timeout):
        return {
            "cleanup_ok": True,
            "status": "command_failed",
            "result": {
                "exit_code": 127,
                "stdout": "",
                "stderr": "command unavailable",
                "timed_out": False,
            },
        }

    def step(self, q):
        self.events = []
        self.turn += 1
        if self.key == "LOC-A" and self.turn == 3:
            self.names.append("周报.txt")
        if self.key == "LST-B" and self.turn == 2:
            self.names.append("定稿.txt")
        log = io.StringIO()
        self.chat.model.gateway.stats.clear()
        self.chat.last_trace = []
        start = time.monotonic()
        with ExitStack() as stack:
            for obj, field, handler in [
                (inbox, "catalog", self.catalog),
                (inbox, "read_copy", self.read_copy),
                (inbox, "INBOX", self.folder),
                (web, "read_web", self.read),
                (web, "render", self.render),
                (news, "fetch", self.feed),
            ]:
                stack.enter_context(patch.object(obj, field, handler))
            with redirect_stdout(log):
                if self.state == SessionState.ACTIVE:
                    self.chat.route(q, self)
                else:
                    print("会话已终止，不能继续输入。")
        trace, sep, answer = log.getvalue().partition("Agent> ")
        if not sep:
            trace, _, answer = trace.rstrip().rpartition("\n")
        return dict(
            q=q,
            ans=answer.strip(),
            log=trace.strip(),
            trace=self.chat.last_trace,
            events=self.events,
            secs=round(time.monotonic() - start, 2),
            stats=self.chat.model.gateway.stats.copy(),
            doc=self.chat.document[0] if self.chat.document else "",
            web=bool(self.chat.web),
            state=self.state.name,
            temp=self.temp.copy(),
            history=len(self.chat.context.turns),
        )


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "batch",
        choices=["local", "online"],
        help="local 为目录和对话组，online 为模拟网页及其他工具组。两组均不访问公网",
    )
    p.add_argument("--ids", nargs="+", help="指定题号，多轮对话提供组号")
    p.add_argument("--repeat", type=int, default=5)
    args = p.parse_args()
    if args.batch == "local":
        kinds = {"LOC", "LST", "CHT", "BCK"}
        factory = World
    else:
        from scripts.eval_fixtures import ExtendedWorld

        factory = ExtendedWorld
        kinds = {"FUP", "SEA", "WEB", "JS", "IDX", "NEW", "BOX"}
    selected = {k: v for k, v in groups().items() if k.split("-")[0] in kinds}
    if args.repeat < 1 or args.ids and set(args.ids) - selected.keys():
        p.error("次数必须为正整数，题号须属于所选分组")
    folder = ROOT / "outputs"
    folder.mkdir(exist_ok=True)
    path = folder / f"replay-{args.batch}-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    print(path, flush=True)
    with path.open("x", encoding="utf8") as f:
        for n in range(1, args.repeat + 1):
            for code, questions in selected.items():
                if args.ids and code not in args.ids:
                    continue
                world = factory(code)
                for index, q in enumerate(questions):
                    turn = "首问" if index == 0 else "追问" + str(index)
                    record = world.step(q)
                    f.write(
                        json.dumps(
                            dict(run=n, k=code + " " + turn, **record),
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    f.flush()
            print("completed", n, flush=True)


if __name__ == "__main__":
    main()
