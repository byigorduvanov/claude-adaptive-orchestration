"""Tests for board.py. Each test runs on its own temp BOARD_ROOT.

Run: python3 -m unittest discover -s ~/.claude/skills/main-mind/tests -p 'test_board.py' -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BOARD = os.path.join(os.path.dirname(HERE), "scripts", "board.py")


class BoardCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="board-test-")
        self.env = dict(os.environ)
        self.env["BOARD_ROOT"] = self.root
        self.greg = os.path.join(self.root, "goals-registry.json")  # absent unless a test writes it
        self.env["GOALS_REGISTRY"] = self.greg
        self.env.pop("CLAUDE_CODE_HOST_SESSION_ID", None)
        self.env.pop("CLAUDE_CODE_SESSION_ID", None)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_board(self, *args, who="local_main", cc=None, env=None):
        cmd = [sys.executable, BOARD] + list(args)
        if who:
            cmd += ["--as", who]
        if cc:
            cmd += ["--cc", cc]
        r = subprocess.run(cmd, env=env or self.env, capture_output=True, text=True, timeout=30)
        return r

    def ok(self, *args, **kw):
        r = self.run_board(*args, **kw)
        self.assertEqual(r.returncode, 0, "args=%r stdout=%r stderr=%r" % (args, r.stdout, r.stderr))
        return r.stdout

    def new_task(self, slug="t1", title="Task one"):
        self.ok("task", "new", slug, "--title", title, "--folder", "/tmp/x", "--words", "зроби це")

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def decisions(self, slug="t1"):
        with open(self.path("tasks", slug, "decisions.jsonl")) as f:
            return [json.loads(l) for l in f if l.strip()]

    def read(self, *parts):
        with open(self.path(*parts), encoding="utf-8") as f:
            return f.read()

    def lines(self, *parts):
        return [json.loads(l) for l in self.read(*parts).splitlines() if l.strip()]

    def chunks(self, slug="t1"):
        with open(self.path("tasks", slug, "chunks.json")) as f:
            return json.load(f)


class TestTasksAndChunks(BoardCase):
    def test_task_new_and_duplicate_refused(self):
        self.new_task()
        t = json.loads(self.read("tasks", "t1", "task.json"))
        self.assertEqual(t["status"], "open")
        self.assertEqual(t["owner_words"], "зроби це")
        r = self.run_board("task", "new", "t1", "--title", "x", "--folder", "/tmp", "--words", "w")
        self.assertEqual(r.returncode, 3)

    def test_bad_slug_rejected(self):
        r = self.run_board("task", "new", "../evil", "--title", "x", "--folder", "/tmp", "--words", "w")
        self.assertEqual(r.returncode, 2)

    def test_file_overlap_refused(self):
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A", "--files", "a.go,b.go")
        r = self.run_board("chunk", "add", "t1", "c2", "--subject", "B", "--files", "c.go,b.go")
        self.assertEqual(r.returncode, 3)
        self.assertIn("c1", r.stderr)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)
        # a closed chunk no longer holds its files
        self.ok("chunk", "status", "t1", "c1", "done", "--proof", "tests pass")
        self.ok("chunk", "add", "t1", "c2", "--subject", "B", "--files", "c.go,b.go")

    def test_claim_refused_and_idempotent(self):
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A")
        out = self.ok("chunk", "claim", "t1", "c1", who="local_a")
        self.assertIn("claimed", out)
        out = self.ok("chunk", "claim", "t1", "c1", who="local_a")
        self.assertIn("already yours", out)
        r = self.run_board("chunk", "claim", "t1", "c1", who="local_b")
        self.assertEqual(r.returncode, 3)
        self.assertIn("local_a", r.stderr)
        self.assertEqual(self.chunks()[0]["owner"], "local_a")
        # release by the non-owner is refused, by the owner works
        self.assertEqual(self.run_board("chunk", "release", "t1", "c1", who="local_b").returncode, 3)
        self.ok("chunk", "release", "t1", "c1", who="local_a")
        self.ok("chunk", "claim", "t1", "c1", who="local_b")

    def test_two_processes_claim_exactly_one_wins(self):
        self.new_task()
        for i in range(5):
            cid = "race%d" % i
            self.ok("chunk", "add", "t1", cid, "--subject", "race")
            procs = []
            for w in ("local_p1", "local_p2"):
                cmd = [sys.executable, BOARD, "chunk", "claim", "t1", cid, "--as", w]
                procs.append(subprocess.Popen(cmd, env=self.env, stdout=subprocess.PIPE,
                                              stderr=subprocess.PIPE, text=True))
            codes = sorted(p.wait(timeout=30) for p in procs)
            for p in procs:
                p.stdout.close()
                p.stderr.close()
            self.assertEqual(codes, [0, 3], "round %d" % i)
            owner = [c for c in self.chunks() if c["id"] == cid][0]["owner"]
            self.assertIn(owner, ("local_p1", "local_p2"))
            claims = [e for e in self.lines("tasks", "t1", "events.jsonl")
                      if e["kind"] == "claim" and cid in e["text"]]
            self.assertEqual(len(claims), 1)

    def test_invalid_status_rejected(self):
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A")
        r = self.run_board("chunk", "status", "t1", "c1", "finished")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.chunks()[0]["status"], "pending")
        r = self.run_board("report", "t1", "c1", "--status", "review", "--result", "x")
        self.assertEqual(r.returncode, 2)

    def test_done_without_proof_rejected(self):
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A")
        r = self.run_board("chunk", "status", "t1", "c1", "done")
        self.assertEqual(r.returncode, 2)
        self.ok("chunk", "status", "t1", "c1", "done", "--proof", "pytest 12 passed")
        self.assertEqual(self.chunks()[0]["proof"], "pytest 12 passed")

    def test_brief_approve_report(self):
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A")
        bf = self.path("brief-src.md")
        with open(bf, "w") as f:
            f.write("# Brief\nDo A.\n")
        self.ok("brief", "t1", "c1", "--file", bf)
        self.assertEqual(self.chunks()[0]["status"], "briefed")
        self.assertIn("Do A.", self.ok("brief", "t1", "c1", "--show"))
        self.ok("approve", "t1", "--all")
        self.assertEqual(self.chunks()[0]["status"], "approved")
        self.assertEqual(self.run_board("approve", "t1", "c1").returncode, 3)
        self.ok("report", "t1", "c1", "--status", "done", "--result", "ok", "--proof", "p")
        self.assertEqual(self.chunks()[0]["status"], "review")
        self.ok("report", "t1", "c1", "--status", "blocked", "--result", "need key")
        self.assertEqual(self.chunks()[0]["status"], "blocked")


class TestDecisions(BoardCase):
    def setUp(self):
        super().setUp()
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A")

    def test_auto_close_rule(self):
        out = self.ok("ask", "t1", "c1", "--question", "Which lib?", "--recommended", "stdlib",
                      "--why", "no deps")
        self.assertIn("Q1", out)
        out = self.ok("ask", "t1", "c1", "--question", "Which port?", "--options", "80|8080")
        self.assertIn("Q2", out)
        out = self.ok("ask", "t1", "c1", "--question", "Pay 10 USD?", "--recommended", "yes",
                      "--why", "cheap", "--gate")
        self.assertIn("Q3", out)
        d = {r["id"]: r for r in self.decisions()}
        self.assertEqual(d["Q1"]["status"], "auto-closed")
        self.assertEqual(d["Q1"]["answer"], "stdlib")
        self.assertEqual(d["Q2"]["status"], "waiting-owner")
        self.assertIsNone(d["Q2"]["answer"])
        self.assertEqual(d["Q2"]["options"], ["80", "8080"])
        self.assertEqual(d["Q3"]["status"], "waiting-owner")
        self.assertTrue(d["Q3"]["gate"])
        self.assertIsNone(d["Q3"]["answer"])
        waiting = self.ok("decisions", "t1", "--waiting")
        self.assertIn("Q2", waiting)
        self.assertIn("Q3", waiting)
        self.assertNotIn("Q1", waiting)

    def test_answer_and_overturn(self):
        self.ok("ask", "t1", "c1", "--question", "Lib?", "--recommended", "a", "--why", "w")
        self.ok("ask", "t1", "c1", "--question", "Port?")
        self.ok("answer", "t1", "Q2", "--text", "8080, як завжди")
        self.ok("overturn", "t1", "Q1", "--text", "b")
        d = {r["id"]: r for r in self.decisions()}
        self.assertEqual(d["Q2"]["status"], "answered")
        self.assertEqual(d["Q2"]["answer"], "8080, як завжди")
        self.assertTrue(d["Q2"]["answered_ts"])
        self.assertEqual(d["Q1"]["status"], "overturned")
        self.assertEqual(d["Q1"]["answer"], "b")
        # overturn of a non-auto-closed one and answer of an auto-closed one are refused
        self.assertEqual(self.run_board("overturn", "t1", "Q2", "--text", "x").returncode, 3)
        self.ok("ask", "t1", "c1", "--question", "Third?", "--recommended", "r", "--why", "w")
        self.assertEqual(self.run_board("answer", "t1", "Q3", "--text", "x").returncode, 3)
        self.assertEqual(self.run_board("answer", "t1", "Q99", "--text", "x").returncode, 2)

    def test_reviewed(self):
        self.ok("ask", "t1", "c1", "--question", "Lib?", "--recommended", "a", "--why", "w")
        self.assertIn("Q1", self.ok("decisions", "t1", "--unreviewed"))
        self.ok("reviewed", "t1", "--all")
        self.assertNotIn("Q1", self.ok("decisions", "t1", "--unreviewed"))
        rows = json.loads(self.ok("decisions", "t1", "--json"))
        self.assertTrue(rows[0]["reviewed"])

    def test_blank_recommended_or_why_rejected(self):
        # review 2026-12-15 item 3: --recommended "" was auto-closed with an empty answer
        for rec, why in (("", "w"), ("   ", "w"), ("a", ""), ("a", "  ")):
            r = self.run_board("ask", "t1", "c1", "--question", "Q?", "--recommended", rec, "--why", why)
            self.assertEqual(r.returncode, 2, (rec, why))
        self.assertFalse(os.path.exists(self.path("tasks", "t1", "decisions.jsonl")))

    def test_reviewed_without_id_prints_usage(self):
        # review 2026-12-15 item 10
        r = self.run_board("reviewed", "t1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("board reviewed <slug> <qid>|--all", r.stderr)

    def test_torn_jsonl_line(self):
        # review 2026-12-15 item 6: a torn last line glued the next record to it; a rewrite dropped it
        self.ok("ask", "t1", "c1", "--question", "Lib?", "--recommended", "a", "--why", "w")
        torn = '{"id": "Q9", "question": "Пла'.encode("utf-8")[:-1]  # cut inside a multibyte char, no newline
        with open(self.path("tasks", "t1", "decisions.jsonl"), "ab") as f:
            f.write(torn)
        out = self.ok("ask", "t1", "c1", "--question", "Port?")
        self.assertIn("Q2", out)
        with open(self.path("tasks", "t1", "decisions.jsonl"), "rb") as f:
            raw = f.read()
        self.assertIn(torn + b"\n{", raw)
        self.assertIn("Port?", self.ok("decisions", "t1"))
        self.assertIn("Q2", self.ok("decisions", "t1", "--waiting"))
        self.ok("reviewed", "t1", "--all")  # rewrite keeps the torn line verbatim
        self.ok("answer", "t1", "Q2", "--text", "80")
        with open(self.path("tasks", "t1", "decisions.jsonl"), "rb") as f:
            raw = f.read()
        self.assertIn(torn + b"\n", raw)
        self.assertEqual({r["id"]: r["status"] for r in json.loads(self.ok("decisions", "t1", "--json"))},
                         {"Q1": "auto-closed", "Q2": "answered"})
        # inbox: same for a rewrite on read
        os.makedirs(self.path("inbox"), exist_ok=True)
        with open(self.path("inbox", "local_kid.jsonl"), "wb") as f:
            f.write(b'[1, 2]\n{"id": 1, "te')
        self.assertIn("board: inbox 1 unread", self.ok("send", "local_kid", "--text", "hi"))
        self.assertIn("hi", self.ok("inbox", who="local_kid"))
        with open(self.path("inbox", "local_kid.jsonl"), "rb") as f:
            raw = f.read()
        self.assertTrue(raw.startswith(b'[1, 2]\n{"id": 1, "te\n'), raw)

    def test_global_flag_as_value(self):
        # review 2026-12-15 item 7: --question "--as" swallowed the value as the global flag
        out = self.ok("ask", "t1", "c1", "--question", "--as", "--recommended", "--cc", "--why", "w", who="local_kid")
        self.assertIn("Q1", out)
        d = self.decisions()[0]
        self.assertEqual((d["question"], d["recommended"], d["from"]), ("--as", "--cc", "local_kid"))
        self.ok("send", "local_x", "--text", "--as", who="local_main")
        self.assertEqual(json.loads(self.ok("inbox", "--json", who="local_x"))[0]["text"], "--as")
        # in flag position they still work, also after a value-less flag
        self.assertIn("Q1", self.ok("decisions", "t1", "--json", "--as", "local_kid", who=None))


class TestInboxChildDigestHtml(BoardCase):
    def test_send_inbox_read(self):
        out = self.ok("send", "local_kid", "--text", "go on", "--task", "none", who="local_main")
        self.assertIn("board: inbox 1 unread", out)
        out = self.ok("send", "local_kid", "--text", "and this", who="local_main")
        self.assertIn("board: inbox 2 unread", out)
        peek = self.ok("inbox", "--peek", who="local_kid")
        self.assertIn("go on", peek)
        rows = json.loads(self.ok("inbox", "--json", who="local_kid"))
        self.assertEqual([r["text"] for r in rows], ["go on", "and this"])
        self.assertIn("empty", self.ok("inbox", who="local_kid"))
        self.assertIn("board: inbox 1 unread", self.ok("send", "local_kid", "--text", "3rd"))

    def test_child_register_and_is(self):
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A")
        uuid = "11111111-2222-3333-4444-555555555555"
        self.assertEqual(self.run_board("child", "is", uuid).returncode, 1)
        self.ok("child", "register", "t1", "c1", who="local_kid", cc=uuid)
        self.assertEqual(self.run_board("child", "is", uuid).returncode, 0)
        self.assertEqual(self.chunks()[0]["owner"], "local_kid")
        kids = json.loads(self.read("children.json"))
        self.assertEqual(kids[uuid]["session"], "local_kid")
        self.assertEqual(kids[uuid]["task"], "t1")
        out = self.ok("child", "whoami", who="local_kid", cc=uuid)
        self.assertIn("task: t1", out)
        self.assertIn("chunk: c1", out)
        self.assertEqual(self.run_board("child", "whoami", cc="other").returncode, 1)
        # another child cannot register on an owned chunk
        r = self.run_board("child", "register", "t1", "c1", who="local_kid2", cc="uuid-2")
        self.assertEqual(r.returncode, 3)

    def test_identity_from_env(self):
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A")
        env = dict(self.env, CLAUDE_CODE_HOST_SESSION_ID="local_env", CLAUDE_CODE_SESSION_ID="uuid-env")
        self.ok("main", "set", who=None, env=env)
        m = json.loads(self.read("main.json"))
        self.assertEqual((m["session"], m["cc_session"]), ("local_env", "uuid-env"))
        self.ok("chunk", "claim", "t1", "c1", who=None, env=env)
        self.assertEqual(self.chunks()[0]["owner"], "local_env")
        self.assertEqual(self.run_board("chunk", "claim", "t1", "c1", who=None).returncode, 2)

    def test_digest(self):
        r = self.run_board("digest", "--hook")
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "Parser")
        self.ok("ask", "t1", "c1", "--question", "Which port?", "--options", "80|8080")
        self.ok("ask", "t1", "c1", "--question", "Which lib?", "--recommended", "stdlib", "--why", "no deps")
        self.assertTrue(json.loads(self.ok("digest", "--json"))["work"][0]["updated"])
        out = self.ok("digest")
        titles = ["Чекає на тебе", "Вирішено без тебе", "Хто що робить", "Довгі цілі", "Зупинились", "Останні події"]
        pos = [out.index(t) for t in titles]
        self.assertEqual(pos, sorted(pos))
        waiting_block = out[pos[0]:pos[1]]
        auto_block = out[pos[1]:pos[2]]
        self.assertIn("Which port?", waiting_block)
        self.assertIn("Q1: <відповідь>", waiting_block)
        self.assertIn("Which lib?", auto_block)
        self.assertIn("stdlib", auto_block)
        hook = json.loads(self.ok("digest", "--hook"))
        self.assertEqual(hook["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("Which port?", hook["hookSpecificOutput"]["additionalContext"])
        self.ok("reviewed", "t1", "--all")
        out = self.ok("digest")
        self.assertIn("нічого", out[out.index("Вирішено без тебе"):out.index("Хто що робить")])
        self.ok("task", "close", "t1")
        r = self.run_board("digest", "--hook")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    # ---- long goals from the registry
    def put_goals(self, reg):
        with open(self.greg, "w", encoding="utf-8") as f:
            f.write(reg if isinstance(reg, str) else json.dumps(reg, ensure_ascii=False))

    def block(self, text, a, b):
        return text[text.index(a):text.index(b)]

    GOALS = {
        "vid": {"folder": "/tmp/vid", "goal_file": "/tmp/vid/.plans/goals/vid.md", "status": "running",
                "stage": "2/4", "progress": "50/100", "cadence": "nightly", "updated": "2026-12-15 01:00",
                "note": "рендер <b>"},
        "shop": {"folder": "/tmp/c", "goal_file": "/tmp/c/goal.md", "status": "waiting-owner",
                   "stage": "1/3", "note": "який провайдер?"},
        "old": {"folder": "/tmp/o", "goal_file": "/tmp/o/g.md", "status": "done", "note": "ZZDONE"},
        "dead": {"folder": "/tmp/d", "goal_file": "/tmp/d/g.md", "status": "stopped", "note": "ZZSTOP"},
    }

    def test_goals_no_registry(self):
        self.new_task()
        out = self.ok("digest")
        self.assertIn("нічого", self.block(out, "Довгі цілі", "Зупинились"))
        self.assertEqual(json.loads(self.ok("digest", "--json"))["goals"], [])
        self.ok("html")
        page = self.read("board.html")
        self.assertIn("Довгі цілі", page)
        self.assertEqual(self.run_board("digest", "--hook").returncode, 0)

    def test_goals_running_and_waiting(self):
        self.put_goals(self.GOALS)
        self.new_task()
        out = self.ok("digest")
        goals = self.block(out, "Довгі цілі", "Зупинились")
        self.assertIn("vid", goals)
        self.assertIn("50/100", goals)
        self.assertIn("nightly", goals)
        self.assertIn("іде", goals)
        self.assertIn("shop", goals)
        self.assertNotIn("ZZDONE", out)
        self.assertNotIn("ZZSTOP", out)
        waiting = self.block(out, "Чекає на тебе", "Вирішено без тебе")
        self.assertIn("ціль shop: який провайдер?", waiting)
        self.assertIn("/tmp/c/goal.md", waiting)
        self.assertNotIn("ціль vid", waiting)
        j = json.loads(self.ok("digest", "--json"))
        self.assertEqual(sorted(g["slug"] for g in j["goals"]), ["shop", "vid"])
        self.assertEqual([g["slug"] for g in j["goals_waiting"]], ["shop"])
        self.ok("html")
        page = self.read("board.html")
        goals_h = self.block(page, "Довгі цілі</h2>", "Зупинились</h2>")
        self.assertIn("vid", goals_h)
        self.assertIn("рендер &lt;b&gt;", goals_h)
        self.assertNotIn("<b>", goals_h)
        self.assertNotIn("ZZDONE", page)
        self.assertIn("ціль shop", self.block(page, "Чекає на тебе</h2>", "Вирішено без тебе</h2>"))
        hook = json.loads(self.ok("digest", "--hook"))
        self.assertIn("Довгі цілі", hook["hookSpecificOutput"]["additionalContext"])

    def test_goals_waiting_after_board_questions(self):
        self.put_goals({"g": {"folder": "/f", "goal_file": "/f/g.md", "status": "gate", "stage": "3/3"}})
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A")
        self.ok("ask", "t1", "c1", "--question", "Which port?", "--options", "80|8080")
        waiting = self.block(self.ok("digest"), "Чекає на тебе", "Вирішено без тебе")
        self.assertLess(waiting.index("Which port?"), waiting.index("ціль g:"))

    def test_goals_done_only_and_hook_trigger(self):
        self.put_goals({"old": self.GOALS["old"]})
        out = self.ok("digest")  # no open tasks, no live goals
        self.assertIn("Відкритих задач немає", out)
        self.assertEqual(self.run_board("digest", "--hook").stdout, "")  # goals alone never trigger the hook
        self.put_goals(self.GOALS)
        self.assertEqual(self.run_board("digest", "--hook").stdout, "")
        self.new_task()
        self.ok("html")
        self.assertNotIn("ZZDONE", self.read("board.html"))

    def test_goals_unparsable_registry(self):
        for bad in ("{not json", "", "[1,2]", '{"a": 5}'):
            self.put_goals(bad)
            self.new_task(slug="t%d" % len(bad), title="x")
            self.assertIn("нічого", self.block(self.ok("digest"), "Довгі цілі", "Зупинились"))
            self.ok("html")

    def test_stalled(self):
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A")
        self.ok("chunk", "claim", "t1", "c1", who="local_kid")
        # work starts only after approval: a child is refused on a pending chunk, then allowed once approved
        self.ok("main", "set", "--cc", "cc-mainmind", who="local_mainmind")
        self.ok("chunk", "status", "t1", "c1", "approved", who="local_mainmind")
        self.ok("chunk", "status", "t1", "c1", "in_progress", who="local_kid")
        self.assertIn("nothing stalled", self.ok("stalled"))
        # age every timestamp by two hours
        old = "2020-01-01T00:00:00+00:00"
        ch = self.chunks()
        ch[0]["updated"] = old
        with open(self.path("tasks", "t1", "chunks.json"), "w") as f:
            json.dump(ch, f)
        evs = self.lines("tasks", "t1", "events.jsonl")
        with open(self.path("tasks", "t1", "events.jsonl"), "w") as f:
            for e in evs:
                e["ts"] = old
                f.write(json.dumps(e) + "\n")
        self.assertIn("t1 / c1 / local_kid", self.ok("stalled"))
        self.assertIn("Зупинились", self.ok("digest"))
        self.ok("event", "t1", "--kind", "note", "--text", "still here", who="local_kid")
        self.assertIn("nothing stalled", self.ok("stalled"))

    def test_html(self):
        self.new_task(title="<script>alert(1)</script>")
        self.ok("chunk", "add", "t1", "c1", "--subject", "A & B")
        self.ok("ask", "t1", "c1", "--question", "Is 1<2?", "--context", "\"quoted\"")
        self.ok("html")
        page = self.read("board.html")
        titles = ["Чекає на тебе", "Вирішено без тебе", "Хто що робить", "Довгі цілі", "Зупинились", "Хронологія"]
        pos = [page.index(t) for t in titles]
        self.assertEqual(pos, sorted(pos))
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("A &amp; B", page)
        self.assertIn("Is 1&lt;2?", page)
        self.assertIn("&quot;quoted&quot;", page)
        self.assertIn('http-equiv="refresh" content="10"', page)
        self.assertIn("prefers-color-scheme", page)
        self.assertIn("Q1: &lt;відповідь&gt;", page)
        self.assertIn("нічого", page)

    def test_mutation_regenerates_html(self):
        self.new_task()
        self.assertTrue(os.path.exists(self.path("board.html")))
        before = os.path.getmtime(self.path("board.html"))
        time.sleep(0.05)
        self.ok("chunk", "add", "t1", "c1", "--subject", "Новий шматок")
        self.assertIn("Новий шматок", self.read("board.html"))
        self.assertGreaterEqual(os.path.getmtime(self.path("board.html")), before)

    def test_main_mind_releases_any_chunk(self):
        # review 2026-12-15 item 9 (skill main-mind section 7): the main mind frees a chunk of a dead child
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A")
        self.ok("main", "set", who="local_main", cc="uuid-main")
        self.ok("chunk", "claim", "t1", "c1", who="local_kid")
        self.assertEqual(self.run_board("chunk", "release", "t1", "c1", who="local_other").returncode, 3)
        self.assertEqual(self.chunks()[0]["owner"], "local_kid")
        self.ok("chunk", "release", "t1", "c1", who="local_main")
        self.assertIsNone(self.chunks()[0]["owner"])
        ev = self.lines("tasks", "t1", "events.jsonl")[-1]
        self.assertEqual((ev["kind"], ev["who"]), ("release", "local_main"))
        self.assertIn("previous owner local_kid", ev["text"])
        # no main.json session: still refused
        os.remove(self.path("main.json"))
        self.ok("chunk", "claim", "t1", "c1", who="local_kid")
        self.assertEqual(self.run_board("chunk", "release", "t1", "c1", who="local_main").returncode, 3)

    def test_html_written_under_lock(self):
        # review 2026-12-15 item 5: board.html was written after the lock was released
        self.new_task()
        code = ("import sys, fcntl; sys.path.insert(0, %r); import board\n"
                "seen = []\n"
                "orig = board.atomic_write\n"
                "def aw(path, text):\n"
                "    if path.endswith('board.html'):\n"
                "        f = open(board.p('.lock'), 'a+')\n"
                "        try:\n"
                "            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB); seen.append('free')\n"
                "        except OSError:\n"
                "            seen.append('held')\n"
                "        f.close()\n"
                "    return orig(path, text)\n"
                "board.atomic_write = aw\n"
                "rc = board.main(['chunk', 'add', 't1', 'c1', '--subject', 'x', '--as', 'local_main'])\n"
                "print(rc, seen)\n"
                "board.render_html = lambda v: 1 / 0\n"
                "print(board.main(['chunk', 'add', 't1', 'c2', '--subject', 'y', '--as', 'local_main']))\n"
                % os.path.dirname(BOARD))
        r = subprocess.run([sys.executable, "-c", code], env=self.env, capture_output=True, text=True, timeout=30)
        lines = [l for l in r.stdout.splitlines() if not l.startswith("chunk ")]
        self.assertEqual(lines, ["0 ['held']", "0"], r.stderr)
        self.assertEqual([c["id"] for c in self.chunks()], ["c1", "c2"])

    def test_lock_busy_refused(self):
        import fcntl
        self.new_task()
        f = open(self.path(".lock"), "a+")
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            env = dict(self.env)
            # shorten the wait by patching the timeout through a tiny wrapper
            code = ("import sys; sys.path.insert(0, %r); import board; board.LOCK_TIMEOUT = 0.3; "
                    "sys.exit(board.main(['chunk', 'add', 't1', 'c9', '--subject', 'x']))"
                    % os.path.dirname(BOARD))
            r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 3)
            self.assertIn("lock busy", r.stderr)
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            f.close()


class TestFolderMains(BoardCase):
    """One main mind per work folder, several folders in parallel (owner 2026-12-15)."""

    def setUp(self):
        super().setUp()
        self.hft = os.path.join(self.root, "w", "hft")
        self.shop = os.path.join(self.root, "w", "shop")
        os.makedirs(os.path.join(self.hft, "sub"))
        os.makedirs(self.shop)
        self.ok("main", "set", "--folder", self.hft, who="local_A", cc="cc-A")
        self.ok("main", "set", "--folder", self.shop, who="local_B", cc="cc-B")
        self.ok("task", "new", "h1", "--title", "Sim", "--folder", os.path.join(self.hft, "sub"), "--words", "w", who="local_A")
        self.ok("task", "new", "s1", "--title", "Pay", "--folder", self.shop, "--words", "w", who="local_B")
        self.ok("chunk", "add", "h1", "a", "--subject", "A", who="local_A")
        self.ok("chunk", "add", "s1", "p", "--subject", "P", who="local_B")

    def test_two_mains_side_by_side(self):
        f = json.loads(self.read("mains.json"))["folders"]
        self.assertEqual(sorted(v["session"] for v in f.values()), ["local_A", "local_B"])
        self.assertFalse(os.path.exists(self.path("main.json")))
        self.assertEqual(json.loads(self.read("tasks", "h1", "task.json"))["main_session"], "local_A")  # a sub-folder
        self.assertEqual(json.loads(self.read("tasks", "s1", "task.json"))["main_session"], "local_B")

    def test_second_chat_on_a_folder_is_refused_without_takeover(self):
        r = self.run_board("main", "set", "--folder", self.hft, who="local_C", cc="cc-C")
        self.assertEqual(r.returncode, 3)
        self.assertIn("local_A", r.stdout + r.stderr)
        self.ok("main", "set", "--folder", self.hft, who="local_A", cc="cc-A2")  # the same chat again: fine
        self.ok("main", "set", "--folder", self.hft.upper(), "--takeover", who="local_C", cc="cc-C")
        f = json.loads(self.read("mains.json"))["folders"]
        self.assertEqual(sorted(v["session"] for v in f.values()), ["local_B", "local_C"])  # replaced, not doubled

    def test_rights_follow_the_task_folder(self):
        self.ok("child", "register", "h1", "a", who="local_kid", cc="cc-kid")
        self.assertEqual(self.run_board("chunk", "release", "h1", "a", who="local_B").returncode, 3)
        self.assertEqual(self.run_board("chunk", "status", "h1", "a", "approved", who="local_B").returncode, 3)
        self.ok("chunk", "status", "h1", "a", "approved", who="local_A")
        self.ok("chunk", "release", "h1", "a", who="local_A")
        self.assertIsNone(self.chunks("h1")[0]["owner"])

    def test_child_finds_its_own_main(self):
        self.ok("child", "register", "h1", "a", who="local_kid", cc="cc-kid")
        self.assertIn("main: local_A", self.ok("main", "show", who="local_kid", cc="cc-kid"))
        self.assertIn("main: local_B", self.ok("main", "show", "--task", "s1", who="local_kid", cc="cc-kid"))
        both = self.ok("main", "show", who="local_x")
        self.assertIn("main: local_A", both)
        self.assertIn("main: local_B", both)

    def test_digest_is_per_folder(self):
        a = self.ok("digest", who="local_A")
        self.assertIn("h1/a", a)
        self.assertNotIn("s1/p", a)
        b = self.ok("digest", who="local_B")
        self.assertIn("s1/p", b)
        self.assertNotIn("h1/a", b)
        for out in (self.ok("digest", "--all", who="local_A"), self.ok("digest", who="local_other"),
                    self.ok("digest", "--hook", who="local_A")):
            self.assertIn("h1/a", out)
            self.assertIn("s1/p", out)

    def test_default_main_covers_folders_without_their_own(self):
        self.ok("main", "set", who="local_D", cc="cc-D")  # the old single main
        self.ok("task", "new", "o1", "--title", "Other", "--folder", os.path.join(self.root, "w", "other"), "--words", "w", who="local_D")
        self.assertEqual(json.loads(self.read("tasks", "o1", "task.json"))["main_session"], "local_D")
        self.ok("chunk", "add", "o1", "x", "--subject", "X", who="local_D")
        self.ok("chunk", "status", "o1", "x", "approved", who="local_D")
        self.assertEqual(self.run_board("chunk", "status", "h1", "a", "approved", who="local_D").returncode, 3)  # hft has its own
        d = self.ok("digest", who="local_D")
        self.assertIn("h1/a", d)
        self.assertIn("o1/x", d)

    def test_approve_belongs_to_the_folder_main(self):
        brief = os.path.join(self.root, "b.md")
        with open(brief, "w") as f:
            f.write("brief")
        self.ok("brief", "h1", "a", "--file", brief, who="local_kid")
        for who in ("local_B", "local_kid", "local_other"):
            self.assertEqual(self.run_board("approve", "h1", "a", who=who).returncode, 3, who)
            self.assertEqual(self.run_board("approve", "h1", "--all", who=who).returncode, 3, who)
        self.assertEqual(self.chunks("h1")[0]["status"], "briefed")
        self.ok("approve", "h1", "a", who="local_A")
        self.assertEqual(self.chunks("h1")[0]["status"], "approved")

    def test_show_says_when_a_folder_has_no_main_of_its_own(self):
        other = os.path.join(self.root, "w", "other")
        os.makedirs(other)
        self.assertIn("main: not set", self.ok("main", "show", "--folder", other, who="local_x"))
        self.ok("main", "set", who="local_D", cc="cc-D")
        o = self.ok("main", "show", "--folder", other, who="local_x")
        self.assertIn("no main of its own", o)
        self.assertIn("main: local_D", o)
        self.assertTrue(json.loads(self.ok("main", "show", "--folder", other, "--json", who="local_x"))["default"])
        own = self.ok("main", "show", "--folder", self.hft, who="local_x")
        self.assertNotIn("no main of its own", own)
        self.assertIn("main: local_A", own)
        both = self.ok("main", "show", who="local_x")
        for sid in ("local_A", "local_B", "local_D"):
            self.assertIn("main: " + sid, both)
        j = json.loads(self.ok("main", "show", "--json", who="local_x"))
        self.assertEqual((j["session"], len(j["folders"])), ("local_D", 2))
        self.ok("main", "clear", "--default", who="local_D")
        self.assertFalse(os.path.exists(self.path("main.json")))

    def test_nested_folder_main_owns_its_tasks(self):
        sub_ = os.path.join(self.hft, "sub")
        self.ok("main", "set", "--folder", sub_, who="local_S", cc="cc-S")
        self.assertEqual(self.run_board("chunk", "status", "h1", "a", "approved", who="local_A").returncode, 3)
        self.assertNotIn("h1/a", self.ok("digest", who="local_A"))  # the parent main no longer lists what it cannot approve
        self.assertIn("h1/a", self.ok("digest", who="local_S"))

    def test_set_needs_a_real_folder(self):
        r = self.run_board("main", "set", "--folder", os.path.join(self.root, "w", "nope"), who="local_N", cc="cc-N")
        self.assertEqual(r.returncode, 2)

    def test_stalled_is_per_folder(self):
        self.ok("child", "register", "h1", "a", who="local_kid", cc="cc-kid")
        self.ok("chunk", "status", "h1", "a", "approved", who="local_A")
        self.ok("chunk", "status", "h1", "a", "in_progress", who="local_kid")
        self.assertIn("h1 / a", self.ok("stalled", "--minutes", "0", who="local_A"))
        self.assertIn("nothing stalled", self.ok("stalled", "--minutes", "0", who="local_B"))
        self.assertIn("h1 / a", self.ok("stalled", "--minutes", "0", "--all", who="local_B"))

    def test_broken_mains_json_is_no_main(self):
        with open(self.path("mains.json"), "w") as f:
            f.write("[1, 2")
        self.assertIn("main: not set", self.ok("main", "show", who="local_x"))
        self.ok("digest", who="local_A")

    def test_clear(self):
        self.ok("main", "clear", "--folder", self.shop, who="local_B")
        self.assertIn("main: not set", self.ok("main", "show", "--folder", self.shop, who="local_x"))
        self.assertEqual(self.run_board("main", "clear", "--folder", self.shop, who="local_B").returncode, 3)
        self.assertEqual(self.run_board("main", "clear", who="local_B").returncode, 2)


class TestPointsAndStages(BoardCase):
    """Key points and stages (contract 2026-12-16 board-pane-redesign, section 1)."""

    def setUp(self):
        super().setUp()
        self.ok("main", "set", who="local_main", cc="cc-main")
        self.new_task()
        self.ok("chunk", "add", "t1", "c1", "--subject", "A")
        self.ok("child", "register", "t1", "c1", who="local_kid", cc="cc-kid")

    def points(self):
        p = self.path("tasks", "t1", "points.jsonl")
        return self.lines("tasks", "t1", "points.jsonl") if os.path.exists(p) else []

    def test_point_append_dedupe_and_limits(self):
        before = len(self.lines("tasks", "t1", "events.jsonl"))
        out = self.ok("point", "t1", "c1", "--kind", "found", "--text", "  знайшов   баг\nу feed  ", who="local_kid")
        self.assertIn("point t1/c1: found", out)
        rows = self.points()
        self.assertEqual((rows[0]["text"], rows[0]["who"], rows[0]["chunk"]), ("знайшов баг у feed", "local_kid", "c1"))
        self.assertIn("already there", self.ok("point", "t1", "c1", "--kind", "found", "--text", "знайшов баг у feed",
                                               who="local_kid"))
        self.ok("point", "t1", "c1", "--kind", "checked", "--text", "знайшов баг у feed", who="local_kid")
        self.assertEqual(len(self.points()), 2)
        self.assertEqual(len(self.lines("tasks", "t1", "events.jsonl")), before)  # not an event
        self.assertEqual(self.run_board("point", "t1", "c1", "--kind", "found", "--text", "x" * 221,
                                        who="local_kid").returncode, 2)
        self.ok("point", "t1", "c1", "--kind", "found", "--text", "я" * 220, who="local_kid")
        self.assertEqual(self.run_board("point", "t1", "c1", "--kind", "found", "--text", "   ", who="local_kid").returncode, 2)
        self.assertEqual(self.run_board("point", "t1", "c1", "--kind", "idea", "--text", "x", who="local_kid").returncode, 2)

    def test_point_refreshes_updated_and_owner_rules(self):
        old = "2020-01-01T00:00:00+00:00"
        ch = self.chunks()
        ch[0]["updated"] = old
        with open(self.path("tasks", "t1", "chunks.json"), "w") as f:
            json.dump(ch, f)
        self.ok("point", "t1", "c1", "--kind", "decided", "--text", "беру stdlib", who="local_kid")
        self.assertNotEqual(self.chunks()[0]["updated"], old)
        r = self.run_board("point", "t1", "c1", "--kind", "found", "--text", "чуже", who="local_other")
        self.assertEqual(r.returncode, 3)
        self.assertIn("owned by local_kid", r.stderr)
        self.assertEqual(self.run_board("stages", "t1", "c1", "--set", "a|b", who="local_other").returncode, 3)
        self.ok("point", "t1", "c1", "--kind", "found", "--text", "головний розум пише", who="local_main")

    def test_point_masking(self):
        sha = "3f2a9c1b7e4d5a6b8c9d0e1f2a3b4c5d6e7f8a9b"
        txt = "token=abcd1234efgh5678 і ключ sk-ABCDEFGHIJKLMNOPQRSTUV, commit %s" % sha
        self.ok("point", "t1", "c1", "--kind", "changed", "--text", txt, who="local_kid")
        t = self.points()[0]["text"]
        self.assertNotIn("abcd1234efgh5678", t)
        self.assertNotIn("sk-ABCDEF", t)
        self.assertIn("token=•••", t)
        self.assertIn(sha, t)

    def test_mask_cases(self):
        sys.path.insert(0, os.path.dirname(BOARD))
        import board
        m = board.mask
        self.assertEqual(m("password: hunter22"), "password: •••")
        self.assertEqual(m("API_KEY=\"x9Yz8Kq\""), "API_KEY=\"•••\"")
        self.assertNotIn("ghp_", m("use ghp_abcdefghijklmnopqrstuvwxyz0123 now"))
        self.assertEqual(m("AKIAABCDEFGHIJKLMNOP"), "•••")
        self.assertEqual(m("xoxb-1234567890-abcdef"), "•••")
        self.assertEqual(m("jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.sig_abc"), "jwt •••")
        self.assertEqual(m("k -----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY----- end"), "k ••• end")
        self.assertEqual(m("addr 0x" + "ab12" * 16), "addr •••")
        self.assertEqual(m("blob 9f8e7d6c5b4a39281706f5e4d3c2b1a0ffeeddcc11"), "blob •••")
        self.assertEqual(m("Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MGFiY2RlZg=="), "•••")
        sha = "3f2a9c1b7e4d5a6b8c9d0e1f2a3b4c5d6e7f8a9b"
        for keep in ("commit %s" % sha, "sha: %s" % sha, "repo@%s" % sha, "SHA %s" % sha[:12],
                     "/Users/someone/work/.plans/2026-12-15-board-pane-redesign/live", "session 11111111-2222-4333-8444-555555555555",
                     "затримка 180 мс, 2024-10-01, 3 %", "max_tokens 4096 і token budget", "the key is in Keychain"):
            self.assertEqual(m(keep), keep, keep)
        self.assertEqual(m(None), None)


    def test_mask_review3(self):
        sys.path.insert(0, os.path.dirname(BOARD))
        import board
        m = board.mask
        self.assertEqual(m("db postgres://admin:S3cr3t@host/db"), "db postgres://•••@host/db")
        self.assertEqual(m("Authorization: Bearer abcdEFGH1234xyz"), "Authorization: Bearer •••")
        self.assertEqual(m("run --password hunter2 --token qwertyUIOP"), "run --password ••• --token •••")
        self.assertEqual(m("пароль — Kx9mmQ"), "пароль — •••")
        self.assertEqual(m("the key is Abcdefgh!"), "the key is •••!")
        self.assertEqual(m("ключ: 12345"), "ключ: •••")
        for keep in ("ключ збігу ламається", "токен протух", "key points", "пароль — від банку", "the key is simple"):
            self.assertEqual(m(keep), keep, keep)

    def test_points_from_20_processes(self):
        procs = []
        for i in range(20):
            cmd = [sys.executable, BOARD, "point", "t1", "c1", "--kind", "found", "--text", "паралельно %d" % i,
                   "--as", "local_kid"]
            procs.append(subprocess.Popen(cmd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
        codes = [p.wait(timeout=60) for p in procs]
        for p in procs:
            p.stdout.close()
            p.stderr.close()
        self.assertEqual(codes, [0] * 20)
        rows = self.points()
        self.assertEqual(sorted(r["text"] for r in rows), sorted("паралельно %d" % i for i in range(20)))

    def test_stages(self):
        st = lambda: self.chunks()[0]["stages"]
        self.assertEqual(self.run_board("stages", "t1", "c1", "--next", who="local_kid").returncode, 3)
        self.assertEqual(self.run_board("stages", "t1", "c1", "--set", "one", who="local_kid").returncode, 2)
        self.assertEqual(self.run_board("stages", "t1", "c1", "--set", "|".join("s%d" % i for i in range(10)),
                                        who="local_kid").returncode, 2)
        self.assertEqual(self.run_board("stages", "t1", "c1", "--set", "a|" + "b" * 61, who="local_kid").returncode, 2)
        self.assertEqual(self.run_board("stages", "t1", "c1", "--set", "a|b", "--next", who="local_kid").returncode, 2)
        out = self.ok("stages", "t1", "c1", "--set", "читаю код | пишу | тести", who="local_kid")
        self.assertIn("1/3 читаю код", out)
        s = st()
        self.assertEqual([x["name"] for x in s], ["читаю код", "пишу", "тести"])
        self.assertTrue(s[0]["started"])
        self.assertIsNone(s[1]["started"])
        self.ok("stages", "t1", "c1", "--next", who="local_kid")
        s = st()
        self.assertTrue(s[0]["done"] and s[1]["started"] and not s[1]["done"])
        # a re-set keeps done stages with the same name
        self.ok("stages", "t1", "c1", "--set", "читаю код|пишу код|тести|звіт", who="local_kid")
        s = st()
        self.assertEqual(s[0]["done"], self.chunks()[0]["stages"][0]["done"])
        self.assertTrue(s[0]["done"])
        self.assertTrue(s[1]["started"] and not s[1]["done"])
        self.ok("stages", "t1", "c1", "--at", "4", who="local_kid")
        s = st()
        self.assertTrue(all(x["done"] for x in s[:3]) and not s[3]["done"] and s[3]["started"])
        self.ok("stages", "t1", "c1", "--at", "2", who="local_kid")
        s = st()
        self.assertTrue(s[0]["done"] and not s[1]["done"] and s[2]["started"] is None)
        self.assertEqual(self.run_board("stages", "t1", "c1", "--at", "9", who="local_kid").returncode, 2)
        self.assertIn("all done", self.ok("stages", "t1", "c1", "--done", who="local_kid"))
        self.assertEqual(self.run_board("stages", "t1", "c1", "--next", who="local_kid").returncode, 3)
        self.ok("report", "t1", "c1", "--status", "done", "--result", "ok", "--proof", "p", who="local_kid")
        self.assertEqual(len(st()), 4)  # review/done leaves the stages as they are


if __name__ == "__main__":
    unittest.main()
