"""Check evaluation data, without starting a model, browser or container."""
import csv
import unittest
from collections import Counter, defaultdict
from pathlib import Path

from agent_playground.agent.skills import registry

EVALS = Path(__file__).resolve().parents[1] / "evals"


class EvalDesignTests(unittest.TestCase):
    def read_rows(self, name, columns):
        with (EVALS / name).open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            self.assertEqual(reader.fieldnames, columns)
            for row in reader:
                with self.subTest(file=name, line=reader.line_num):
                    self.assertNotIn(None, row)
                    for key in columns:
                        if key != "首轮前置条件与模拟事件" or row["轮次"] == "首问":
                            self.assertTrue((row[key] or "").strip(), key)
                    self.assertIn(row["主测能力"], registry.rows)
                yield row

    def test_single_coverage(self):
        columns = ["id", "主测能力", "用户原话", "前置条件或模拟证据", "期望行为", "通过标准", "不可接受"]
        rows = list(self.read_rows("single_turn.csv", columns))
        self.assertEqual(len({r["id"] for r in rows}), len(rows))
        counts = Counter(r["主测能力"] for r in rows)
        for name in registry.rows:
            self.assertGreaterEqual(counts[name], 10, name)

    def test_conversation_coverage(self):
        columns = ["对话编号", "轮次", "主测能力", "用户原话", "首轮前置条件与模拟事件", "期望行为", "通过标准", "不可接受"]
        groups = defaultdict(list)
        for row in self.read_rows("multi_turn.csv", columns):
            groups[row["对话编号"]].append(row)
        counts = Counter()
        for code, rows in groups.items():
            with self.subTest(dialogue=code):
                self.assertIn(len(rows) - 1, range(2, 5))
                self.assertEqual([r["轮次"] for r in rows],
                                 ["首问"] + [f"追问{i}" for i in range(1, len(rows))])
                self.assertEqual(len({r["主测能力"] for r in rows}), 1)
                counts[rows[0]["主测能力"]] += 1
        for name in registry.rows:
            self.assertGreaterEqual(counts[name], 2, name)
