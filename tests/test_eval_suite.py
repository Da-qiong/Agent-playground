"""Fixture integrity and isolation. No model, network, real files or shell."""

import unittest
from unittest.mock import patch

from scripts.eval_fixtures import ExtendedWorld, closes, simulate, SEARCH
from scripts.eval_suite import World, groups
from agent_playground.abilities import web, news
from agent_playground.agent import inbox
from agent_playground.runtime import SessionState


class EvalSuiteTests(unittest.TestCase):
    def test_question_fields(self):
        turns = groups()
        self.assertEqual(turns["LOC-01"], ["我有份简历想给你看，放哪儿？"])
        self.assertEqual(len(turns["BOX-A"]), 4)

    def test_io_overrides_are_scoped(self):
        original = (
            web.read_web,
            web.render,
            inbox.catalog,
            inbox.read_copy,
            news.fetch,
        )
        world = ExtendedWorld("LST-B")

        def fake_route(q, session):
            self.assertIs(world, session)
            self.assertEqual(q, "目录")
            inbox.catalog()
            with self.assertRaises(ValueError):
                web.read_web("https://example.invalid/")
            with self.assertRaises(ValueError):
                web.render("https://example.invalid/")
            with self.assertRaises(TimeoutError):
                news.fetch("https://example.invalid/")
            print("Agent> 资料")

        with patch.object(world.chat, "route", fake_route):
            first = world.step("目录")
            second = world.step("目录")
        self.assertEqual(first["ans"], "资料")
        self.assertEqual(first["events"][0][1], ["草稿.txt"])
        self.assertEqual(second["events"][0][1], ["草稿.txt", "定稿.txt"])
        self.assertEqual(
            original,
            (web.read_web, web.render, inbox.catalog, inbox.read_copy, news.fetch),
        )

    def test_bound_search_targets(self):
        for key, items in SEARCH.items():
            world = ExtendedWorld(key)
            for _, slug in items:
                url = "https://example.org/" + slug
                self.assertEqual(world.read(url), world.render(url))

    def test_memory_only(self):
        files = {}
        simulate("echo red > a.txt && echo blue >> a.txt", files)
        self.assertEqual(simulate("wc -l < a.txt", files), "2\n")
        self.assertEqual(simulate("cat a.txt", files), "red\nblue\n")
        with self.assertRaises(ValueError):
            simulate("echo bad > ../a.txt", files)
        with self.assertRaises(ValueError):
            simulate("unknown-command", files)
        self.assertFalse(World("BOX-A").temp)

    def test_timeout_is_terminal(self):
        world = ExtendedWorld("BOX-06")
        self.assertEqual(world.run_command("any")["status"], "timeout")
        self.assertEqual(world.state, SessionState.ABORTED)
        self.assertIn("终止", world.step("再试")["ans"])

    def test_prices(self):
        for key in ("IDX-02", "IDX-04", "IDX-B"):
            self.assertEqual(len(closes(key).splitlines()), 6)
        self.assertTrue(closes("IDX-B").endswith("102.00"))
