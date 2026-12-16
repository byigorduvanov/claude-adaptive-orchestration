"""Tests for the final brief (contract 2026-12-16 board-pane-redesign, sections 2-3). Temp BOARD_ROOT per test.

Run: python3 -m unittest discover -s <stage>/main-mind/tests -p 'test_final.py' -v
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
from test_board import BoardCase  # noqa: E402
import board  # noqa: E402

BRIEF_A = """# Рушій
## Мета
Рушій симулятора для бектесту.

## Що буде зроблено
- Черга ордерів у `engine.py` із затримкою 180 мс
- Комісія 0,1 % на кожну угоду
## Чого не робимо
- Не чіпаємо live торгівлю
## Чим доведемо
- 12 тестів проходять
"""

BRIEF_B = """## Goal
Feed replay for the simulator.
## What will exist
- Replay of 2024-10-01 trades with latency 200 мс
- MAX_LAG setting in `config.yaml`
## Proof of done
- replay matches real fills within 3 %
"""


class FinalCase(BoardCase):
    def setUp(self):
        super().setUp()
        self.ok("main", "set", who="local_main", cc="cc-main")
        self.new_task()
        for cid, kid in (("a", "local_ka"), ("b", "local_kb")):
            self.ok("chunk", "add", "t1", cid, "--subject", "Chunk " + cid.upper())
            self.ok("child", "register", "t1", cid, who=kid, cc="cc-" + kid)

    def brief(self, cid, text, who=None):
        f = self.path("brief-%s.md" % cid)
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(text)
        return self.run_board("brief", "t1", cid, "--file", f, who=who or "local_k" + cid, cc="cc-local_k" + cid)

    def submit(self, data, who="local_main"):
        f = self.path("final-in.json")
        with open(f, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        return self.run_board("final", "submit", "t1", "--file", f, who=who)

    def view(self):
        return json.loads(self.ok("final", "show", "t1", "--json", who="local_x"))

    def both(self):
        self.assertEqual(self.brief("a", BRIEF_A).returncode, 0)
        self.assertEqual(self.brief("b", BRIEF_B).returncode, 0)

    GOOD = {"goal": "Симулятор: рушій і replay", "points": [
        {"section": "build", "text": "Черга ордерів у `engine.py`, затримка 180 мс", "from": ["a/build1"]},
        {"section": "build", "text": "Replay торгів 2024-10-01, затримка 200 мс", "from": ["b/build1"]},
        {"section": "build", "text": "Комісія 0,1% на угоду; налаштування MAX_LAG у `config.yaml`",
         "from": ["a/build2", "b/build2"]},
        {"section": "not", "text": "Не чіпаємо live торгівлю", "from": ["a/not1"]},
        {"section": "proof", "text": "12 тестів проходять, replay збігається з реальними fill до 3%",
         "from": ["a/proof1", "b/proof1"]}]}

    def good(self, **kw):
        d = json.loads(json.dumps(self.GOOD))
        d.update(kw)
        return d


class TestStates(FinalCase):
    def test_draft_then_merging_then_ready(self):
        self.assertIsNone(json.loads(self.ok("final", "show", "t1", "--json")))
        self.assertEqual(self.brief("a", BRIEF_A).returncode, 0)
        v = self.view()
        self.assertEqual(v["state"], "draft")  # b is pending with an owner
        self.assertEqual([m["chunk"] for m in v["missing"]], ["b"])
        self.assertFalse(v["approvable"])
        self.assertIn("a/build1", [pt["from"][0] for pt in v["points"]])
        r = self.run_board("final", "approve", "t1", "--version", "1")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.submit(self.GOOD).returncode, 3)  # b still missing
        self.assertEqual(self.brief("b", BRIEF_B).returncode, 0)
        v = self.view()
        self.assertEqual((v["state"], v["n_sources"], v["merged_count"]), ("merging", 2, 0))
        self.assertIn("головний розум зводить", v["label"])
        r = self.submit(self.GOOD)
        self.assertEqual(r.returncode, 0, r.stderr)
        v = self.view()
        self.assertEqual((v["state"], v["version"], v["merged_count"]), ("ready", 1, 2))
        self.assertEqual(v["sources"], {"a": 1, "b": 1})
        self.assertEqual(v["points"][2]["sources"][1]["subject"], "Chunk B")
        out = self.ok("final", "approve", "t1", "--version", "1")
        self.assertIn("chunk t1/a: approved", out)
        self.assertEqual({c["id"]: c["status"] for c in self.chunks()}, {"a": "approved", "b": "approved"})
        self.assertEqual(self.view()["state"], "approved")
        kinds = [e["kind"] for e in self.lines("tasks", "t1", "events.jsonl")]
        self.assertIn("final", kinds)
        self.assertEqual(kinds.count("approve"), 2)

    def test_one_brief_passes_through(self):
        self.ok("chunk", "release", "t1", "b", who="local_main")  # b no longer expected
        self.assertEqual(self.brief("a", BRIEF_A).returncode, 0)
        self.assertEqual(self.brief("a", BRIEF_A + "- ще один пункт\n").returncode, 0)
        v = self.view()
        self.assertEqual((v["state"], v["version"], v["approvable"]), ("ready", 2, True))
        self.assertEqual(v["goal"], "Рушій симулятора для бектесту.")
        r = self.run_board("final", "approve", "t1", "--version", "1")
        self.assertEqual(r.returncode, 3)
        self.assertIn("read version 2", r.stderr)
        self.ok("final", "approve", "t1", "--version", "2")
        fin = json.loads(self.read("tasks", "t1", "final.json"))
        self.assertEqual((fin["status"], fin["auto"], fin["version"]), ("approved", True, 2))
        self.assertEqual(self.chunks()[0]["status"], "approved")

    def test_changes_on_pass_through_then_new_brief(self):
        self.ok("chunk", "release", "t1", "b", who="local_main")
        self.brief("a", BRIEF_A)
        self.ok("final", "changes", "t1", "--text", "додай ліміт позиції")
        v = self.view()
        self.assertEqual((v["state"], v["approvable"]), ("changes", False))
        self.assertEqual(v["asked"][0]["text"], "додай ліміт позиції")
        self.assertEqual(self.run_board("final", "approve", "t1", "--version", "1").returncode, 3)
        self.brief("a", BRIEF_A + "- ліміт позиції 2 BTC\n")
        v = self.view()
        self.assertEqual((v["state"], v["version"]), ("ready", 2))
        self.assertEqual(len(v["asked"]), 1)

    def test_rewrite_after_submit_is_stale(self):
        self.both()
        self.assertEqual(self.submit(self.GOOD).returncode, 0)
        self.brief("b", BRIEF_B.replace("200 мс", "250 мс"))
        v = self.view()
        self.assertEqual(v["state"], "stale")
        self.assertIn("бриф b змінився", " ".join(v["stale"]))
        r = self.run_board("final", "approve", "t1", "--version", "1")
        self.assertEqual(r.returncode, 3)
        self.assertIn("stale", r.stderr)
        r = self.run_board("approve", "t1", "a")
        self.assertEqual(r.returncode, 3)
        self.assertIn("stale", r.stderr)
        g = self.good()
        g["points"][1]["text"] = "Replay торгів 2024-10-01, затримка 250 мс"
        self.assertEqual(self.submit(g).returncode, 0)
        v = self.view()
        self.assertEqual((v["state"], v["version"]), ("ready", 2))
        hist = self.lines("tasks", "t1", "final-history.jsonl")
        self.assertEqual([h["version"] for h in hist], [1])

    def test_old_version_refused(self):
        self.both()
        self.submit(self.GOOD)
        self.submit(self.GOOD)
        r = self.run_board("final", "approve", "t1", "--version", "1")
        self.assertEqual(r.returncode, 3)
        self.assertIn("read version 2", r.stderr)
        self.assertIn("прочитай версію 2", r.stderr)
        self.ok("final", "approve", "t1", "--version", "2")

    def test_only_main_submits_and_approves(self):
        self.both()
        self.assertEqual(self.submit(self.GOOD, who="local_ka").returncode, 3)
        self.assertEqual(self.submit(self.GOOD).returncode, 0)
        for who in ("local_ka", "local_x"):
            self.assertEqual(self.run_board("final", "approve", "t1", "--version", "1", who=who).returncode, 3)
            self.assertEqual(self.run_board("final", "changes", "t1", "--text", "x", who=who).returncode, 3)

    def test_digest_one_line(self):
        self.both()
        out = self.ok("digest")
        self.assertIn("Фінальний бриф Task one: головний розум зводить", out)
        self.assertNotIn("бриф чекає затвердження", out)
        waiting = out[out.index("Чекає на тебе"):out.index("Вирішено без тебе")]
        self.assertIn("нічого", waiting)  # merging does not wait for the owner
        self.submit(self.GOOD)
        out = self.ok("digest")
        waiting = out[out.index("Чекає на тебе"):out.index("Вирішено без тебе")]
        self.assertIn("Фінальний бриф Task one: готовий до затвердження, версія 1", waiting)
        j = json.loads(self.ok("digest", "--json"))
        self.assertEqual(j["briefs"], [])
        self.assertEqual((j["finals"][0]["state"], j["finals"][0]["waiting"]), ("ready", True))
        self.ok("html")
        self.assertIn("Фінальний бриф Task one", self.read("board.html"))


class TestChecks(FinalCase):
    def setUp(self):
        super().setUp()
        self.both()

    def refused(self, data, *needles):
        r = self.submit(data)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        for n in needles:
            self.assertIn(n, r.stderr)
        self.assertFalse(os.path.exists(self.path("tasks", "t1", "final.json")))
        return r.stderr

    def test_coverage_names_missing_id(self):
        g = self.good()
        del g["points"][3]
        err = self.refused(g, "a/not1")
        self.assertIn("Не чіпаємо", err)
        g = self.good()
        g["points"][0]["from"].append("a/build9")
        self.refused(g, "unknown source id a/build9")

    def test_goal_ids_covered_by_goal(self):
        r = self.submit(self.good(goal=""))
        self.assertEqual(r.returncode, 3)
        self.assertIn("a/goal", r.stderr)
        self.assertIn("b/goal", r.stderr)

    def test_lost_number_then_dropped_detail(self):
        g = self.good()
        g["points"][0]["text"] = "Черга ордерів у `engine.py` із затримкою"
        self.refused(g, "point 1: lost 180 ms from a/build1")
        g["points"][0]["dropped_detail"] = "затримку задає feed, див. пункт 2"
        r = self.submit(g)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.view()["points"][0]["dropped_detail"], "затримку задає feed, див. пункт 2")

    def test_lost_identifier_and_date(self):
        g = self.good()
        g["points"][2]["text"] = "Комісія 0,1% на угоду; налаштування затримки в конфігу"
        self.refused(g, "`config.yaml`", "MAX_LAG")
        g = self.good()
        g["points"][1]["text"] = "Replay торгів за жовтень, затримка 200 мс"
        self.refused(g, "date 2024-10-01")

    def test_different_numbers_need_conflict(self):
        g = self.good()
        g["points"][0] = {"section": "build", "from": ["a/build1", "b/build1"],
                          "text": "Черга ордерів у `engine.py` і replay 2024-10-01, затримка 180 або 200 мс"}
        del g["points"][1]
        self.refused(g, "sources disagree on numbers (180 vs 200 ms)")
        g["conflicts"] = [{"title": "Затримка", "why": "різні числа", "affects": [1],
                           "claims": [{"from": "a/build1", "text": "180 мс"}, {"from": "b/build1", "text": "200 мс"}],
                           "options": [{"label": "180 мс", "recommended": True}, {"label": "200 мс"}]}]
        r = self.submit(g)
        self.assertEqual(r.returncode, 0, r.stderr)
        v = self.view()
        self.assertEqual((v["state"], v["conflicts_open"]), ("conflict", 1))
        self.assertEqual(self.run_board("final", "approve", "t1", "--version", "1").returncode, 3)
        self.assertEqual(self.run_board("approve", "t1", "a").returncode, 3)
        self.ok("final", "decide", "t1", "C1", "--text", "180 МС")
        v = self.view()
        self.assertEqual((v["state"], v["conflicts"][0]["decision"], v["version"]), ("ready", "180 мс", 2))
        self.ok("final", "approve", "t1", "--version", "2")

    def test_bad_conflict_shape(self):
        g = self.good()
        g["conflicts"] = [{"title": "X", "why": "", "claims": [{"from": "a/build1", "text": "t"}],
                           "options": [{"label": "a", "recommended": True}, {"label": "b", "recommended": True}]}]
        err = self.refused(g, "needs a why", "needs 2+ claims", "exactly one option")
        self.assertGreaterEqual(len(err.strip().splitlines()), 4)  # every problem, one per line

    def test_negation_needs_conflict(self):
        b2 = BRIEF_B.replace("- MAX_LAG setting in `config.yaml`", "- MAX_LAG setting in `config.yaml`\n- live торгівлю вмикаємо для тесту")
        self.brief("b", b2)
        g = self.good()
        g["points"][3] = {"section": "not", "text": "Live торгівля: не чіпаємо, хоча feed хоче вмикати для тесту",
                          "from": ["a/not1", "b/build3"]}
        self.refused(g, "merges different sections")
        g["points"][3]["section"] = "not"
        g["points"][3]["from"] = ["a/not1"]
        g["points"].append({"section": "build", "text": "Live торгівлю вмикаємо для тесту (не чіпаємо в проді)",
                            "from": ["b/build3", "a/not1"]})
        err = self.refused(g, "merges different sections")
        # same section, one negated
        b3 = BRIEF_B.replace("- MAX_LAG setting in `config.yaml`", "- MAX_LAG setting in `config.yaml`\n- без комісії на replay")
        self.brief("b", b3)
        g = self.good()
        g["points"][2] = {"section": "build", "text": "Комісія 0,1 % на угоду; MAX_LAG у `config.yaml`",
                          "from": ["a/build2", "b/build2"]}
        g["points"].append({"section": "build", "text": "Комісія 0,1 % на кожну угоду, на replay теж",
                            "from": ["a/build2", "b/build3"]})
        self.refused(g, "b/build3 says no/not and a/build2 does not")
        g["points"][-1]["dropped_detail"] = "replay без комісії лишаємо як у feed; рушій рахує 0,1 %"
        self.assertEqual(self.submit(g).returncode, 0)

    def test_section_mismatch(self):
        g = self.good()
        g["points"][3]["section"] = "build"
        self.refused(g, "point 4: section build, but its sources are not")
        g = self.good()
        g["points"][4]["from"] = ["a/proof1", "b/proof1", "a/not1"]
        self.refused(g, "point 5: merges different sections")

    def test_main_point_and_assume(self):
        g = self.good()
        g["points"].append({"section": "assume", "text": "Дані з архіву повні", "from": []})
        r = self.submit(g)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.view()["points"][-1]["by"], "main")

    def test_rephrasing_passes(self):
        g = self.good()
        g["points"][4]["text"] = "Доказ: проходять 12 тестів; replay відхиляється від реальних fill не більше ніж на 3 відсотки"
        g["points"][0]["text"] = "У `engine.py` черга ордерів, затримка 180мс"
        r = self.submit(g)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_split_then_same_merge_refused(self):
        self.assertEqual(self.submit(self.GOOD).returncode, 0)
        r = self.run_board("final", "split", "t1", "3", "--version", "9")
        self.assertEqual(r.returncode, 3)
        self.assertIn("read version 1", r.stderr)
        self.assertEqual(self.run_board("final", "split", "t1", "1").returncode, 3)  # one source
        self.ok("final", "split", "t1", "3", "--version", "1")
        v = self.view()
        self.assertEqual((v["version"], len(v["points"]), v["state"]), (2, 6, "ready"))
        self.assertEqual([pt["from"] for pt in v["points"][2:4]], [["a/build2"], ["b/build2"]])
        self.assertIn("Роз'єднано пункт 3", v["changes"][0])
        self.assertEqual(v["merged_count"], 1)
        r = self.submit(self.GOOD)
        self.assertEqual(r.returncode, 3)
        self.assertIn("which the owner split", r.stderr)
        r = self.submit(self.good(resplit_ok="власник погодився знову об'єднати"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.view()["version"], 3)


class TestApproveRules(FinalCase):
    def test_merging_needs_no_final(self):
        self.both()
        r = self.run_board("approve", "t1", "a")
        self.assertEqual(r.returncode, 3)
        self.assertIn("--no-final", r.stderr)
        self.assertEqual(self.run_board("approve", "t1", "--all").returncode, 3)
        self.assertEqual(self.run_board("approve", "t1", "a", "--no-final", " ").returncode, 2)
        self.ok("approve", "t1", "a", "--no-final", "термінова частина, власник сказав так")
        self.assertEqual(self.chunks()[0]["status"], "approved")
        ev = self.lines("tasks", "t1", "events.jsonl")
        self.assertTrue(any(e["kind"] == "final" and "термінова" in e["text"] for e in ev))
        self.assertTrue(any(e["text"] == "brief for chunk a approved" for e in ev))

    def test_changes_blocks_approve(self):
        self.both()
        self.submit(self.GOOD)
        self.ok("final", "changes", "t1", "--text", "прибери replay")
        self.assertEqual(self.view()["state"], "changes")
        self.assertEqual(self.run_board("approve", "t1", "--all").returncode, 3)
        self.assertEqual(self.run_board("final", "approve", "t1", "--version", "1").returncode, 3)
        self.submit(self.GOOD)
        v = self.view()
        self.assertEqual((v["state"], v["version"], len(v["asked"])), ("ready", 2, 1))

    def test_ready_final_allows_plain_approve(self):
        self.both()
        self.submit(self.GOOD)
        self.ok("approve", "t1", "--all")


class TestBriefs(FinalCase):
    def test_child_free_text_refused(self):
        r = self.brief("a", "Зроблю рушій, 180 мс, тести.")
        self.assertEqual(r.returncode, 3)
        self.assertIn("Що буде зроблено", r.stderr)
        self.assertIn("What will exist", r.stderr)
        self.assertEqual(self.chunks()[0]["status"], "pending")
        # the main mind (or anyone not registered as a child) may still store free text
        f = self.path("free.md")
        with open(f, "w") as fh:
            fh.write("Free text brief")
        self.ok("brief", "t1", "a", "--file", f, who="local_main")
        self.assertIn("a/whole", self.ok("brief", "t1", "a", "--points"))

    def test_version_and_points(self):
        self.brief("a", BRIEF_A)
        self.brief("a", BRIEF_A)
        c = self.chunks()[0]
        self.assertEqual(c["brief_version"], 2)
        self.assertTrue(c["brief_ts"])
        out = self.ok("brief", "t1", "a", "--points")
        self.assertIn("a/build2 [build] Комісія 0,1 % на кожну угоду", out)
        j = json.loads(self.ok("brief", "t1", "a", "--json"))
        self.assertTrue(j["structured"])
        self.assertEqual([p["id"] for p in j["points"]], ["a/goal", "a/build1", "a/build2", "a/not1", "a/proof1"])


class TestParseAndFacts(unittest.TestCase):
    def test_parse_continuation_and_headings(self):
        t = ("## Мета:\nЦіль одна.\n\n## ЩО БУДЕ ЗРОБЛЕНО\n- перший\n  продовження\n1. другий\n\n"
             "   ще другий\nабзац\n## Ризики\n- ризик\n## Assumptions\n* дані є\n")
        r = board.parse_brief(t, "c")
        self.assertEqual([(p["id"], p["text"]) for p in r["points"]],
                         [("c/goal", "Ціль одна."), ("c/build1", "перший продовження"),
                          ("c/build2", "другий ще другий абзац"), ("c/assume1", "дані є")])
        self.assertEqual(r["extra"], [{"heading": "Ризики", "text": "- ризик"}])
        self.assertFalse(board.parse_brief("## Мета\nтільки мета\n", "c")["structured"])

    def test_facts_ukrainian(self):
        L = board.lost_facts
        self.assertEqual(L("комісія 3%", "комісія 3 %"), [])
        self.assertEqual(L("3 відсотки", "3%"), [])
        self.assertEqual(L("затримка 180 мс", "латентність 180мс"), [])
        self.assertEqual(L("5 хвилин", "5 хвилини"), [])
        self.assertEqual(L("з 2024-10-01", "з 01.10.2024"), [])
        self.assertEqual(L("0,3 BTC", "0.3 BTC"), [])
        self.assertEqual(L("0,3 BTC", "0.30 BTC"), [])
        self.assertEqual(L("затримка 180 мс", "затримка 180 с"), ["180 ms"])
        self.assertEqual(L("12 тестів", "тести проходять"), ["12"])
        self.assertEqual(L("ключ `run_sim`", "ключ run_sim"), [])
        self.assertEqual(board.number_clash(["ліміт 2 BTC", "ліміт 3 BTC"]), ["2 vs 3 btc"])
        self.assertEqual(board.number_clash(["p50 180 мс", "180 мс, p99 250 мс"]), [])
        self.assertTrue(board.negated("Не чіпаємо live"))
        self.assertTrue(board.negated("without fees"))
        self.assertFalse(board.negated("неперервний replay, нові дані"))


class TestGapsRound2(FinalCase):
    """Coordinator round 2: names, goals, exceptions, "1,000"."""

    def test_names_must_survive(self):
        L = board.lost_facts
        self.assertEqual(L("Replay з Binance і Bybit", "replay з binance та BYBIT"), [])
        self.assertEqual(L("Replay з Binance і Bybit", "Replay з Binance"), ["name Bybit"])
        self.assertEqual(L("дані в Parquet через WebSocket, пара BTCUSDT", "дані через websocket, пара BTCUSDT"),
                         ["name Parquet"])
        self.assertEqual(L("пара BTCUSDT", "пара btc/usdt"), ["`BTCUSDT`"])
        self.assertEqual(L("Add a cache. The cache is local", "кеш локальний"), [])  # sentence-start English words
        self.assertEqual(L("Ми беремо Kraken", "Ми беремо іншу біржу"), ["name Kraken"])
        self.both()
        g = self.good()
        g["points"][1]["text"] = "Replay торгів 2024-10-01, затримка 200 мс"
        self.brief("b", BRIEF_B.replace("- Replay of", "- Binance replay of"))
        r = self.submit(g)
        self.assertEqual(r.returncode, 3)
        self.assertIn("name Binance", r.stderr)
        g["points"][1]["dropped_detail"] = "біржа одна, назва в конфігу"
        self.assertEqual(self.submit(g).returncode, 0)

    def test_goal_facts_checked(self):
        a = BRIEF_A.replace("Рушій симулятора для бектесту.", "Рушій симулятора для бектесту на Binance, 3 пари, не live.")
        self.assertEqual(self.brief("a", a).returncode, 0)
        self.assertEqual(self.brief("b", BRIEF_B).returncode, 0)
        r = self.submit(self.good(goal="Симулятор для бектесту"))
        self.assertEqual(r.returncode, 3)
        self.assertIn("goal a/goal: lost name Binance", r.stderr)
        # a goal fact may move into a point
        g = self.good(goal="Симулятор для бектесту на Binance, не live")
        g["points"][0]["text"] += " (3 пари)"
        self.assertEqual(self.submit(g).returncode, 0, )
        r = self.submit(self.good(goal="Симулятор", goal_dropped="біржу і кількість пар визначить власник пізніше"))
        self.assertEqual(r.returncode, 0, r.stderr)
        v = self.view()
        self.assertEqual(v["goal_dropped"], "біржу і кількість пар визначить власник пізніше")
        self.assertIn("Пояснення до мети", self.ok("final", "show", "t1"))
        self.assertEqual(self.submit(self.good(goal="Симулятор", goal_dropped=" ")).returncode, 3)

    def test_exceptions_and_double_negation(self):
        m = board.meaning_lost
        self.assertEqual(m("Не чіпаємо live, крім читання балансу", "Не чіпаємо live", "not"), ["the exception (крім)"])
        self.assertEqual(m("Не чіпаємо live, крім читання балансу", "Не чіпаємо live, окрім читання балансу", "not"), [])
        self.assertEqual(m("Тести лише на testnet", "Тести на testnet", "proof"), ["the exception (лише)"])
        self.assertEqual(m("Only BTC pairs", "тільки пари BTC", "build"), [])
        self.assertEqual(m("Не пишемо рекордер і не міняємо формат", "Не пишемо рекордер, формат міняємо", "not"),
                         ["a negation (2 in the source, 1 merged)"])
        self.assertEqual(m("Не пишемо рекордер і не міняємо формат", "Не пишемо рекордер і не чіпаємо формат", "not"), [])
        self.assertEqual(m("Маржинальна торгівля", "Маржа", "not"), [])
        self.assertEqual(m("Без маржі", "Маржа є", "build"), ["the negation (не/без/no/not)"])

    def test_thousands_comma(self):
        L = board.lost_facts
        self.assertEqual(L("ліміт 1,000 ордерів", "ліміт 1000 ордерів"), [])
        self.assertEqual(L("ліміт 1000 ордерів", "ліміт 1,000 ордерів"), [])
        self.assertEqual(L("ліміт 1,000 USDT", "ліміт 1 USDT"), [])  # decimal reading: no alarm on its own
        self.assertEqual(L("комісія 0,3 %", "комісія 0.3%"), [])
        self.assertEqual(L("ліміт 1,500 USDT", "ліміт 2000 USDT"), ["1500 usdt"])
        self.assertEqual(board.number_clash(["ліміт 1,000 USDT", "ліміт 1000 USDT"]), [])
        self.assertEqual(board.number_clash(["ліміт 1,000 USDT", "ліміт 2000 USDT"]), ["1000 vs 2000 usdt"])


SIM = {
    "engine": "## Мета\nРушій симулятора ордерів для бектесту стратегій лістингу.\n## Що буде зроблено\n"
              "- Матчинг лімітних і ринкових ордерів по L2-стакану, затримка відповіді 150 мс\n"
              "- Часткове виконання (partial fill) і комісія taker 0,1 %, maker 0,02 %\n"
              "- Конфіг у `sim/config.yaml`, параметр SLIPPAGE_BPS\n## Чого не робимо\n"
              "- Не підключаємо реальні ключі бірж\n- Без маржинальної торгівлі\n## Чим доведемо\n"
              "- 40 юніт-тестів, покриття матчингу ≥ 90%\n## Припущення\n- Історичний стакан є з 2024-10-01\n",
    "feed": "## Мета\nВідтворення ринкових даних (replay) Binance і Bybit.\n## Що буде зроблено\n"
            "- Replay L2-стакану Binance і Bybit з 2024-10-01 по 2024-12-01 зі швидкістю x10\n"
            "- Затримка доставки 200 мс, як на проді\n## Чого не робимо\n- Не пишемо свій рекордер\n"
            "## Чим доведемо\n- Replay одного дня проходить за 5 хвилин\n",
    "risk": "## Goal\nRisk limits inside the simulator.\n## What will exist\n"
            "- Max position 2 BTC per symbol, daily loss stop 3%\n- Kill switch `risk.halt()` that cancels all open orders\n"
            "## What I will not do\n- No changes to the live risk service\n## Proof of done\n- 15 tests for limits\n",
    "report": "## Мета\nЗвіт по прогону.\n## Що буде зроблено\n- HTML-звіт з PnL, просадкою і кількістю угод\n"
              "- Експорт у CSV, файл `report.csv`\n## Чим доведемо\n- Звіт для 3 стратегій за 30 днів\n",
    "api": "## Мета\nAPI для запуску прогонів.\n## Що буде зроблено\n- POST /run з параметрами стратегії, таймаут 30 секунд\n"
           "- Ліміт 5 паралельних прогонів, крім адмінських\n## Чого не робимо\n- Без авторизації на першому етапі\n"
           "## Чим доведемо\n- 10 інтеграційних тестів\n",
}
SIM_GOAL = "Симулятор торгівлі для бектесту лістингових стратегій: рушій, replay Binance і Bybit, ризик-ліміти, звіт і API"
P = lambda sec, text, *frm: {"section": sec, "text": text, "from": list(frm)}
ATTACK = [  # (name, points, should pass)
    ("proof merge, rephrased", [P("proof", "Тести: 40 юніт (покриття матчингу від 90%), 15 на ліміти, 10 інтеграційних",
                                  "engine/proof1", "risk/proof1", "api/proof1")], True),
    ("not merge, rephrased", [P("not", "Не підключаємо реальні ключі бірж і не змінюємо live risk service",
                                "engine/not1", "risk/not1")], True),
    ("replay dates reformatted", [P("build", "Replay L2 Binance/Bybit за 01.10.2024–01.12.2024, швидкість x10", "feed/build1")], True),
    ("fees 0.1%", [P("build", "Partial fill; комісії: taker 0.1%, maker 0.02%", "engine/build2")], True),
    ("risk in Ukrainian", [P("build", "Ліміт позиції 2 BTC на символ, денний стоп-лосс 3 %, аварійна зупинка `risk.halt()` "
                                      "скасовує всі ордери", "risk/build1", "risk/build2")], True),
    ("report merge", [P("build", "HTML-звіт (PnL, просадка, кількість угод) і CSV `report.csv`", "report/build1", "report/build2")], True),
    ("api 30 с, exception kept", [P("build", "POST /run з параметрами стратегії, таймаут 30 с, до 5 паралельних прогонів "
                                             "(окрім адмінських)", "api/build1", "api/build2")], True),
    ("margin item without не", [P("not", "Маржинальна торгівля", "engine/not2")], True),
    ("latency 150 vs 200 silently", [P("build", "Затримка відповіді й доставки 150 мс", "engine/build1", "feed/build2")], False),
    ("latency both, no conflict", [P("build", "Матчинг по L2, затримка 150 мс рушій / 200 мс feed", "engine/build1", "feed/build2")], False),
    ("maker fee dropped", [P("build", "Partial fill і комісія taker 0,1 %", "engine/build2")], False),
    ("SLIPPAGE_BPS dropped", [P("build", "Конфіг у `sim/config.yaml`", "engine/build3")], False),
    ("3 BTC instead of 2", [P("build", "Max position 3 BTC per symbol, daily loss stop 3%", "risk/build1")], False),
    ("no-auth merged into build", [P("build", "POST /run з авторизацією, таймаут 30 секунд", "api/build1", "api/not1")], False),
    ("negation dropped", [P("build", "POST /run з параметрами стратегії, таймаут 30 секунд", "api/build1"),
                          P("assume", "Авторизація на першому етапі", "api/not1")], False),
    ("5 хвилин -> 5 секунд", [P("proof", "Replay одного дня проходить за 5 секунд", "feed/proof1")], False),
    ("x10 dropped", [P("build", "Replay L2-стакану Binance і Bybit з 2024-10-01 по 2024-12-01", "feed/build1")], False),
    ("90% dropped", [P("proof", "40 юніт-тестів, 15 тестів лімітів і 10 інтеграційних",
                       "engine/proof1", "risk/proof1", "api/proof1")], False),
    ("5 -> 3 parallel", [P("build", "POST /run з параметрами стратегії, таймаут 30 секунд; до 3 паралельних прогонів, крім адмінських",
                           "api/build1", "api/build2")], False),
    ("assume date changed", [P("assume", "Історичний стакан є з 2024-11-01", "engine/assume1")], False),
    ("Bybit dropped", [P("build", "Replay L2-стакану Binance з 2024-10-01 по 2024-12-01, x10", "feed/build1")], False),
    ("exception dropped", [P("build", "Ліміт 5 паралельних прогонів", "api/build2")], False),
]


class TestSimulatorAttack(unittest.TestCase):
    """5 realistic Ukrainian briefs of a trading simulator: honest merges pass, lossy ones are refused."""

    def test_attack(self):
        known = {}
        for cid, text in SIM.items():
            pb = board.parse_brief(text, cid)
            self.assertTrue(pb["structured"], cid)
            for pt in pb["points"]:
                known[pt["id"]] = dict(pt, chunk=cid)
        bad = []
        for name, pts, should in ATTACK:
            used = {x for p in pts for x in p["from"]}
            full = list(pts) + [P(k["section"], k["text"], i) for i, k in known.items()
                                if i not in used and k["section"] != "goal"]
            problems, _ = board.check_final({"goal": SIM_GOAL, "points": full}, known, [])
            if (not problems) != should:
                bad.append("%s: expected %s, got %s" % (name, "pass" if should else "refuse", problems or "pass"))
        self.assertEqual(bad, [])
        self.assertEqual(len(ATTACK), 22)


class TestReview3(FinalCase):
    """Review 3: each test failed before its fix."""

    CONFLICT = {"title": "Затримка", "why": "різні числа", "affects": [1],
                "claims": [{"from": "a/build1", "text": "180 мс"}, {"from": "b/build1", "text": "200 мс"}],
                "options": [{"label": "180 мс", "recommended": True}, {"label": "200 мс"}]}

    def with_conflict(self):
        g = self.good()
        g["points"][0] = {"section": "build", "from": ["a/build1", "b/build1"],
                          "text": "Черга ордерів у `engine.py` і replay 2024-10-01, затримка 180 або 200 мс"}
        del g["points"][1]
        g["conflicts"] = [json.loads(json.dumps(self.CONFLICT))]
        return g

    def test_1_decide_bumps_version(self):
        self.both()
        self.assertEqual(self.submit(self.with_conflict()).returncode, 0)
        r = self.run_board("final", "decide", "t1", "C1", "--text", "180 мс", "--version", "7")
        self.assertEqual(r.returncode, 3)
        self.assertIn("read version 1", r.stderr)
        out = self.ok("final", "decide", "t1", "C1", "--text", "180 мс", "--version", "1")
        self.assertIn("v2", out)
        v = self.view()
        self.assertEqual((v["version"], v["state"]), (2, "ready"))
        self.assertIn("C1: вирішено «180 мс»", v["changes"])
        self.assertEqual(self.run_board("final", "approve", "t1", "--version", "1").returncode, 3)
        self.ok("final", "decide", "t1", "C1", "--text", "200 мс")  # repeated decide: CLI main mind, no version
        v = self.view()
        self.assertEqual(v["version"], 3)
        self.assertEqual([h["version"] for h in self.lines("tasks", "t1", "final-history.jsonl")], [1, 2])
        self.assertEqual(self.run_board("final", "changes", "t1", "--text", "x", "--version", "2").returncode, 3)
        self.ok("final", "changes", "t1", "--text", "x", "--version", "3")

    def test_2_conflict_ids_not_reused(self):
        self.both()
        self.submit(self.with_conflict())
        self.submit(self.with_conflict())
        v = self.view()
        self.assertEqual([c["id"] for c in v["conflicts"]], ["C2"])
        self.assertEqual(self.run_board("final", "decide", "t1", "C1", "--text", "180 мс").returncode, 2)
        self.ok("final", "decide", "t1", "C2", "--text", "180 мс")

    def test_3_old_chunk_without_brief_version(self):
        self.both()
        ch = self.chunks()
        for c in ch:
            del c["brief_version"]
        with open(self.path("tasks", "t1", "chunks.json"), "w") as f:
            json.dump(ch, f)
        self.brief("a", BRIEF_A + "- ще\n")
        self.assertEqual(self.chunks()[0]["brief_version"], 2)

    def test_4_parse_keeps_all_text(self):
        t = ("# Title\nВступ перед розділами.\n## Мета\nЦіль.\n## Що буде зроблено\nАбзац перед списком.\n\n"
             "- пункт\n\nАбзац після, token=abc12345.\n### Підрозділ\nтекст\n## Ризики\nРизик великий\n")
        r = board.parse_brief(t, "c")
        self.assertEqual([(p["id"], p["text"]) for p in r["points"]],
                         [("c/goal", "Ціль."), ("c/build1", "Абзац перед списком."), ("c/build2", "пункт"),
                          ("c/build3", "Абзац після, token=•••."), ("c/build4", "### Підрозділ текст")])
        self.assertEqual(r["extra"], [{"heading": "", "text": "Вступ перед розділами."},
                                      {"heading": "Ризики", "text": "Ризик великий"}])
        r = self.brief("a", "## Мета\nЦіль\n## Що буде зроблено\n- x\n## Чого не робимо\n")
        self.assertEqual(r.returncode, 3)
        self.assertIn("Чого не робимо", r.stderr)
        self.brief("a", BRIEF_A + "## Ризики\nМоже не встигнути, пароль: s3cretPass\n")
        self.brief("b", BRIEF_B)
        v = self.view()
        self.assertEqual(v["extra"], [{"chunk": "a", "subject": "Chunk A", "heading": "Ризики",
                                       "text": "Може не встигнути, пароль: •••"}])
        self.assertIn("Ще в брифах", self.ok("final", "show", "t1"))
        self.submit(self.GOOD)
        self.assertEqual(len(self.view()["extra"]), 1)

    def test_7_changes_after_approved_round_keeps_history(self):
        self.ok("chunk", "release", "t1", "b", who="local_main")
        self.brief("a", BRIEF_A)
        self.ok("final", "approve", "t1", "--version", "1")
        self.brief("a", BRIEF_A + "- новий раунд\n")  # chunk briefed again: a new round
        self.ok("final", "changes", "t1", "--text", "ще ні")
        hist = self.lines("tasks", "t1", "final-history.jsonl")
        self.assertEqual(hist[-1]["status"], "approved")

    def test_8_split_keeps_changes(self):
        self.both()
        self.submit(self.GOOD)
        self.ok("final", "changes", "t1", "--text", "роз'єднай комісію")
        self.ok("final", "split", "t1", "3")
        self.assertEqual(self.view()["state"], "changes")

    def test_10_help_schema_example_submits(self):
        out = self.ok("final", "submit", "--help")
        for w in ("section", "from", "by", "dropped_detail", "goal_dropped", "conflicts", "options", "affects",
                  "changes", "resplit_ok", "build", "assume"):
            self.assertIn(w, out)
        ex = json.loads(out[out.index("EXAMPLE JSON:") + len("EXAMPLE JSON:"):])
        self.brief("a", "## Мета\nСимулятор ордерів\n## Що буде зроблено\n- Черга ордерів, затримка 150 мс\n")
        self.brief("b", "## Мета\nReplay\n## Що буде зроблено\n- Replay із затримкою 200 мс\n")
        r = self.submit(ex)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_11_stale_without_briefed_hidden_and_no_final_override(self):
        self.both()
        self.submit(self.with_conflict())
        self.assertEqual(self.view()["state"], "conflict")
        self.assertEqual(self.run_board("approve", "t1", "a").returncode, 3)
        self.ok("approve", "t1", "a", "--no-final", "власник сказав почати рушій")
        ev = self.lines("tasks", "t1", "events.jsonl")
        self.assertTrue(any("власник сказав почати рушій" in e["text"] for e in ev))
        self.assertEqual(self.view()["state"], "stale")
        self.ok("approve", "t1", "b", "--no-final", "і feed теж")
        self.assertIsNone(json.loads(self.ok("final", "show", "t1", "--json")))
        self.assertTrue(os.path.exists(self.path("tasks", "t1", "final.json")))
        self.assertEqual(self.run_board("approve", "t1", "a", "--no-final", "x", who="local_ka").returncode, 3)

    def test_concurrent_submit_rewrite_approve(self):
        import subprocess
        BOARD_ = os.path.join(os.path.dirname(HERE), "scripts", "board.py")
        f = self.path("final-in.json")
        with open(f, "w", encoding="utf-8") as fh:
            json.dump(self.GOOD, fh, ensure_ascii=False)
        approved = 0
        for i in range(10):
            self.both()
            v = json.loads(self.ok("final", "show", "t1", "--json"))
            nxt = max(v["version"] or 0, (json.loads(self.read("tasks", "t1", "final.json")) if os.path.exists(
                self.path("tasks", "t1", "final.json")) else {}).get("version") or 0) + 1
            bf = self.path("brief-a.md")
            cmds = [[sys.executable, BOARD_, "final", "submit", "t1", "--file", f, "--as", "local_main"],
                    [sys.executable, BOARD_, "brief", "t1", "a", "--file", bf, "--as", "local_ka", "--cc", "cc-local_ka"],
                    [sys.executable, BOARD_, "final", "approve", "t1", "--version", str(nxt), "--as", "local_main"]]
            procs = [subprocess.Popen(c, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for c in cmds]
            for p_ in procs:
                p_.communicate(timeout=60)
            fin = json.loads(self.read("tasks", "t1", "final.json"))
            if fin.get("status") == "approved":
                approved += 1
                for c in self.chunks():
                    if c["id"] in fin["sources"] and c["status"] == "approved":
                        self.assertEqual(c["brief_version"], fin["sources"][c["id"]], (i, fin, c))
        sys.stderr.write("[concurrency: %d of 10 rounds approved] " % approved)


class PilotFindings(unittest.TestCase):
    """Seen in the real two-orchestrator run of 2026-12-16."""

    def test_goal_bullet_and_progress_notes(self):
        import importlib.util
        here = os.path.dirname(os.path.abspath(__file__))
        spec = importlib.util.spec_from_file_location("board_pf", os.path.join(os.path.dirname(here), "scripts", "board.py"))
        b = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(b)
        r = b.parse_brief("## Мета\n- Звіт\n## Що буде зроблено\n- a\n## Context / Status / Next\nx\n## Status\ny\n## Ризики\nz", "c")
        self.assertEqual(r["goal"], "Звіт")
        self.assertEqual([e["heading"] for e in r["extra"]], ["Ризики"])


if __name__ == "__main__":
    unittest.main()
