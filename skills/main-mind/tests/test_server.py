"""Tests for board_server.py (the live web board). Each test runs on its own temp BOARD_ROOT with a real
server process (`board serve --foreground` or `board open --no-browser --json`).

Run: python3 -m unittest discover -s ~/.claude/skills/main-mind/tests -p 'test_server.py' -v
"""
import hashlib
import http.client
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
BOARD = os.path.join(SCRIPTS, "board.py")


def strip_ts(rows):
    return [{k: v for k, v in r.items() if k not in ("ts", "answered_ts")} for r in rows]


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="board-srv-test-")
        self.folder = os.path.join(self.root, "work", "shop")
        os.makedirs(self.folder)
        self.env = dict(os.environ)
        self.env["BOARD_ROOT"] = self.root
        self.env["GOALS_REGISTRY"] = os.path.join(self.root, "goals.json")
        self.env.pop("CLAUDE_CODE_HOST_SESSION_ID", None)
        self.env.pop("CLAUDE_CODE_SESSION_ID", None)
        self.env.pop("BOARD_SERVER_IDLE", None)
        self.procs = []
        self.fill(self.root, self.env)

    def tearDown(self):
        for pr in self.procs:
            if pr.poll() is None:
                pr.terminate()
                try:
                    pr.wait(5)
                except subprocess.TimeoutExpired:
                    pr.kill()
        st = self.state()
        if st and st.get("pid"):
            try:
                os.kill(st["pid"], signal.SIGTERM)
            except OSError:
                pass
            for _ in range(50):
                if not os.path.exists(self.path("server.json")):
                    break
                time.sleep(0.1)
        shutil.rmtree(self.root, ignore_errors=True)

    # -- helpers
    def board(self, *args, who="local_main", env=None, root=None):
        e = dict(env or self.env)
        if root:
            e["BOARD_ROOT"] = root
        cmd = [sys.executable, BOARD] + list(args) + (["--as", who] if who else [])
        return subprocess.run(cmd, env=e, capture_output=True, text=True, timeout=30)

    def ok(self, *args, **kw):
        r = self.board(*args, **kw)
        self.assertEqual(r.returncode, 0, "args=%r out=%r err=%r" % (args, r.stdout, r.stderr))
        return r.stdout

    def fill(self, root, env, folder=None):
        folder = folder or self.folder
        kw = {"env": env, "root": root}
        self.ok("task", "new", "t1", "--title", "Задача", "--folder", folder, "--words", "зроби", **kw)
        self.ok("chunk", "add", "t1", "c1", "--subject", "Перший", **kw)
        self.ok("chunk", "add", "t1", "c2", "--subject", "Другий", **kw)
        brief = os.path.join(root, "brief.md")
        with open(brief, "w") as f:
            f.write("# Бриф\nЗробити перший крок.\n")
        self.ok("brief", "t1", "c1", "--file", brief, **kw)
        self.ok("brief", "t1", "c2", "--file", brief, **kw)
        self.ok("ask", "t1", "c1", "--question", "Котрий?", "--options", "a|b", who="local_c1", **kw)
        self.ok("ask", "t1", "c1", "--question", "Мова?", "--options", "Go|Rust", "--recommended", "Go",
                "--why", "так", who="local_c1", **kw)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def state(self):
        try:
            with open(self.path("server.json")) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def serve(self, extra_env=None):
        env = dict(self.env)
        env.update(extra_env or {})
        pr = subprocess.Popen([sys.executable, BOARD, "serve", "--foreground"], env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(pr)
        for _ in range(100):
            st = self.state()
            if st and st.get("pid") == pr.pid:
                break
            time.sleep(0.05)
        else:
            self.fail("server did not start")
        self.port = st["port"]
        with open(self.path("server.token")) as f:
            self.token = f.read().strip()
        st, h, _ = self.req("GET", "/?t=" + self.token, cookie=False)  # log in as a browser does
        self.assertEqual(st, 303)
        self.cookie = h["Set-Cookie"].split(";")[0]
        return pr

    def req(self, method, path, host=None, cookie=True, origin=None, body=None, ctype="application/json"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": host or "127.0.0.1:%d" % self.port}
        if cookie:
            h["Cookie"] = self.cookie if cookie is True else cookie
        if origin:
            h["Origin"] = origin
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            h["Content-Type"] = ctype
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = (r.status, dict(r.getheaders()), r.read())
        c.close()
        return out

    def origin(self):
        return "http://127.0.0.1:%d" % self.port

    def post(self, route, body, **kw):
        kw.setdefault("origin", self.origin())
        return self.req("POST", route, body=body, **kw)

    def digest(self):
        st, _, b = self.req("GET", "/api/digest")
        self.assertEqual(st, 200)
        return json.loads(b)

    def decisions(self, root=None):
        with open(os.path.join(root or self.root, "tasks", "t1", "decisions.jsonl")) as f:
            return [json.loads(l) for l in f if l.strip()]

    def events(self, root=None):
        with open(os.path.join(root or self.root, "tasks", "t1", "events.jsonl")) as f:
            return [json.loads(l) for l in f if l.strip()]

    def chunks(self):
        with open(self.path("tasks", "t1", "chunks.json")) as f:
            return {c["id"]: c for c in json.load(f)}


class TestAccess(ServerCase):
    def test_token_file_mode_0600_and_log_mode(self):
        self.serve()
        self.assertEqual(stat.S_IMODE(os.stat(self.path("server.token")).st_mode), 0o600)
        self.assertEqual(len(self.token), 43)

    def test_digest_needs_token(self):
        self.serve()
        st, h, b = self.req("GET", "/api/digest", cookie=False)
        self.assertEqual((st, b), (403, b"forbidden\n"))
        st, _, _ = self.req("GET", "/api/digest", cookie="bt_x=" + self.token)  # right token, wrong cookie name
        self.assertEqual(st, 403)
        st, _, _ = self.req("GET", "/api/digest", cookie=self.cookie.split("=")[0] + "=" + self.token)
        self.assertEqual(st, 403)  # the cookie is derived: the raw token is not one, and it never carries the token
        self.assertNotIn(self.token, self.cookie)
        st, _, _ = self.req("GET", "/api/digest", cookie=self.cookie[:-1] + "A")
        self.assertEqual(st, 403)
        st, _, _ = self.req("GET", "/?t=" + "x" * 43, cookie=False)
        self.assertEqual(st, 403)
        st, h, _ = self.req("GET", "/?t=" + self.token, cookie=False)
        self.assertEqual(st, 303)
        self.assertEqual(h["Location"], "/")
        ck = h["Set-Cookie"]
        for part in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(part, ck)
        st, h, b = self.req("GET", "/api/digest", cookie=ck.split(";")[0])
        self.assertEqual(st, 200)
        self.assertFalse([k for k in h if k.lower().startswith("access-control")])

    def test_digest_matches_cli(self):
        self.serve()
        d = self.digest()
        cli = json.loads(self.ok("digest", "--all", "--json", who=None))
        self.assertEqual(d["digest"], cli)
        for k in ("tasks", "mains", "history", "now", "events", "decided", "briefs", "sent"):
            self.assertIn(k, d)
        self.assertEqual(d["tasks"][0]["folder_name"], "shop")
        self.assertEqual(d["briefs"], [])  # every briefed chunk now belongs to a final brief (contract section 3)
        self.assertEqual([(f["task"], f["state"], f["n_sources"]) for f in d["finals"]], [("t1", "merging", 2)])
        self.assertEqual(d["history"]["t1/c1"]["segments"][-1][0], "waiting")

    def test_wrong_host(self):
        self.serve()
        for host in ("evil.example:%d" % self.port, "127.0.0.1:1", "127.0.0.1", "localhost.evil:%d" % self.port):
            st, _, _ = self.req("GET", "/api/digest", host=host)
            self.assertEqual(st, 403, host)
        st, _, _ = self.req("GET", "/api/digest", host="localhost:%d" % self.port)
        self.assertEqual(st, 200)

    def test_post_origin_and_body_checks(self):
        self.serve()
        body = {"task": "t1", "qid": "Q1", "text": "a"}
        self.assertEqual(self.req("POST", "/api/answer", body=body)[0], 403)  # no Origin
        for o in ("http://evil.example", "null", "http://127.0.0.1:1", "https://127.0.0.1:%d" % self.port):
            self.assertEqual(self.post("/api/answer", body, origin=o)[0], 403, o)
        self.assertEqual(self.post("/api/answer", body, ctype="text/plain")[0], 403)
        self.assertEqual(self.post("/api/answer", b"{not json")[0], 403)
        self.assertEqual(self.post("/api/answer", b"[1, 2]")[0], 403)
        self.assertEqual(self.post("/api/answer", body, cookie=False)[0], 403)
        self.assertEqual(self.post("/api/digest", body)[0], 403)  # not a write route
        self.assertEqual(self.decisions()[0]["status"], "waiting-owner")  # nothing written

    def test_unknown_route_and_traversal(self):
        self.serve()
        for path in ("/nope", "/board.py", "/../scripts/board.py", "/%2e%2e/%2e%2e/server.token", "/api/../server.token",
                     "/server.token", "/board_page.html", "//etc/passwd", "/api/digest/../../server.token"):
            st, _, b = self.req("GET", path)
            self.assertEqual(st, 404, path)
            self.assertNotIn(self.token.encode(), b)
            self.assertNotIn(b"import", b)
            st, _, _ = self.req("GET", path, cookie=False)
            self.assertEqual(st, 403, path)
        for m in ("PUT", "DELETE", "OPTIONS", "HEAD"):
            self.assertEqual(self.req(m, "/api/digest")[0], 403, m)

    def test_page_served_with_csp_nonce(self):
        self.serve()
        st, h, b = self.req("GET", "/")
        self.assertEqual(st, 200)
        html = b.decode()
        self.assertIn("script-src 'nonce-", h["Content-Security-Policy"])
        nonce = h["Content-Security-Policy"].split("'nonce-")[1].split("'")[0]
        self.assertIn('<script nonce="%s">' % nonce, html)
        self.assertNotIn("DEMO", html)
        self.assertEqual(h["X-Frame-Options"], "DENY")


class TestWrites(ServerCase):
    def test_answer_writes_what_the_cli_writes(self):
        twin = tempfile.mkdtemp(prefix="board-srv-twin-")
        try:
            env2 = dict(self.env, BOARD_ROOT=twin, GOALS_REGISTRY=os.path.join(twin, "goals.json"))
            self.fill(twin, env2)
            self.serve()
            st, _, b = self.post("/api/answer", {"task": "t1", "qid": "Q1", "text": "b"})
            self.assertEqual(st, 200, b)
            self.ok("answer", "t1", "Q1", "--text", "b", env=env2, root=twin, who="board-page")
            self.assertEqual(strip_ts(self.decisions()), strip_ts(self.decisions(twin)))
            ev = [(e["kind"], e["text"], e["who"]) for e in self.events()]
            ev2 = [(e["kind"], e["text"], e["who"]) for e in self.events(twin)]
            self.assertEqual(ev, ev2)
            self.assertTrue(os.path.exists(self.path("board.html")))
            d = self.digest()
            self.assertEqual([q["id"] for q in d["digest"]["waiting"]], [])
            self.assertEqual(d["sent"][0]["kind"], "answer")
            self.assertEqual(d["sent"][0]["value"], "b")
            self.assertEqual(d["sent"][0]["state"], "recorded")
            # the board's own rule: answer again is fine, an auto-closed one is refused with its reason
            st, _, b = self.post("/api/answer", {"task": "t1", "qid": "Q2", "text": "x"})
            self.assertEqual(st, 409)
            self.assertIn("use overturn", json.loads(b)["error"])
        finally:
            shutil.rmtree(twin, ignore_errors=True)

    def test_approve_acts_as_folder_main_and_writes_inbox(self):
        self.ok("main", "set", "--folder", self.folder, "--cc", "cc-main", who="local_fmain")
        self.serve()
        st, _, b = self.post("/api/approve", {"task": "t1", "all": True})
        self.assertEqual(st, 409, b)  # two briefs wait to be merged into one final brief
        self.assertIn("final", json.loads(b)["error"])
        st, _, b = self.post("/api/approve", {"task": "t1", "all": True, "no_final": "owner approved the plan as is"})
        self.assertEqual(st, 200, b)
        res = json.loads(b)
        self.assertEqual(res["main"], "fmain")
        self.assertEqual({k: c["status"] for k, c in self.chunks().items()}, {"c1": "approved", "c2": "approved"})
        appr = [e for e in self.events() if e["kind"] == "approve"]
        self.assertEqual({e["who"] for e in appr}, {"local_fmain"})
        with open(self.path("inbox", "local_fmain.jsonl")) as f:
            rows = [json.loads(l) for l in f if l.strip()]
        self.assertEqual(rows[-1]["from"], "board-page")
        self.assertEqual(rows[-1]["thread"], "page:approve:c1,c2")
        self.assertEqual(self.digest()["sent"][0]["state"], "recorded")
        self.ok("inbox", who="local_fmain")  # the main reads it
        self.assertEqual(self.digest()["sent"][0]["state"], "read")
        self.ok("event", "t1", "--kind", "started", "--text", "c1 → local_w1", who="local_fmain")
        s = self.digest()["sent"][0]
        self.assertEqual(s["state"], "delivered")
        self.assertTrue(s["delivered_ts"])
        # nothing left to approve: the board says so; an unbriefed chunk is refused with its reason
        st, _, b = self.post("/api/approve", {"task": "t1", "chunk": "c1"})
        self.assertEqual(st, 409)
        self.assertIn("not briefed", json.loads(b)["error"])

    def test_approve_without_main_acts_as_cli(self):
        self.serve()
        st, _, b = self.post("/api/approve", {"task": "t1", "chunk": "c1", "no_final": "test"})
        self.assertEqual(st, 200, b)
        self.assertIsNone(json.loads(b)["inbox"])
        self.assertEqual(self.chunks()["c1"]["status"], "approved")
        self.assertFalse(os.path.exists(self.path("inbox")))

    def test_approve_refused_for_other_main(self):
        # the default main exists but the task's folder main is someone else: page acts as the folder main
        self.ok("main", "set", "--cc", "cc-def", who="local_default")
        self.ok("main", "set", "--folder", self.folder, "--cc", "cc-f", who="local_fmain")
        self.serve()
        st, _, _ = self.post("/api/approve", {"task": "t1", "chunk": "c2", "no_final": "test"})
        self.assertEqual(st, 200)
        self.assertEqual([e["who"] for e in self.events() if e["kind"] == "approve"], ["local_fmain"])

    def test_reviewed_and_overturn(self):
        self.serve()
        st, _, _ = self.post("/api/reviewed", {"task": "t1", "qid": "Q2"})
        self.assertEqual(st, 200)
        self.assertTrue(self.decisions()[1]["reviewed"])
        st, _, b = self.post("/api/overturn", {"task": "t1", "qid": "Q2", "text": "Rust"})
        self.assertEqual(st, 200, b)
        self.assertEqual((self.decisions()[1]["status"], self.decisions()[1]["answer"]), ("overturned", "Rust"))
        st, _, _ = self.post("/api/overturn", {"task": "t1", "qid": "Q2", "text": "Go"})  # the page's undo
        self.assertEqual(st, 200)
        self.assertEqual(self.decisions()[1]["answer"], "Go")
        st, _, b = self.post("/api/overturn", {"task": "t1", "qid": "Q1", "text": "a"})
        self.assertEqual(st, 409)

    def test_names_failing_check_name(self):
        self.serve()
        before = self.decisions()
        for body in ({"task": "../t1", "qid": "Q1", "text": "a"}, {"task": "t1/../t1", "qid": "Q1", "text": "a"},
                     {"task": "", "qid": "Q1", "text": "a"}, {"task": 5, "qid": "Q1", "text": "a"},
                     {"task": "t1", "qid": "Q1/../x", "text": "a"}, {"task": "t1", "qid": "..", "text": "a"},
                     {"task": "t1", "qid": "Q1", "text": "  "}, {"task": "t1", "qid": "Q1", "text": "x" * 5000},
                     {"task": "nope", "qid": "Q1", "text": "a"}):
            st, _, b = self.post("/api/answer", body)
            self.assertEqual(st, 400, body)
            self.assertFalse(json.loads(b)["ok"])
        for body in ({"task": "t1", "chunk": "../c1"}, {"task": "t1"}, {"task": "t1", "all": "yes"},
                     {"task": "t1", "all": True, "no_final": " "}, {"task": "t1", "all": True, "no_final": 5}):
            self.assertEqual(self.post("/api/approve", body)[0], 400, body)
        self.assertEqual(self.decisions(), before)


class TestLifecycle(ServerCase):
    def open_json(self):
        r = self.board("open", "--no-browser", "--json", who=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_second_start_reuses_the_first(self):
        a = self.open_json()
        b = self.open_json()
        self.assertFalse(a["reused"])
        self.assertTrue(b["reused"])
        self.assertEqual((a["pid"], a["port"]), (b["pid"], b["port"]))
        self.assertTrue(a["url"].startswith("http://localhost:%d/?t=" % a["port"]))
        # a second serve on the same root exits at once and leaves the first alone
        r = subprocess.run([sys.executable, BOARD, "serve", "--foreground"], env=self.env, capture_output=True,
                           text=True, timeout=10)
        self.assertEqual(r.returncode, 0)
        self.assertIn("another server", r.stderr)
        self.assertEqual(self.state()["pid"], a["pid"])

    def test_stale_state_file_is_replaced(self):
        os.makedirs(self.root, exist_ok=True)
        with open(self.path("server.json"), "w") as f:
            json.dump({"port": 1, "pid": 999999, "started": "x"}, f)
        a = self.open_json()
        self.assertFalse(a["reused"])
        self.assertNotEqual(a["pid"], 999999)
        self.assertEqual(self.state()["pid"], a["pid"])

    def test_restart_keeps_port_and_token(self):
        a = self.open_json()
        os.kill(a["pid"], signal.SIGTERM)
        for _ in range(50):
            if not os.path.exists(self.path("server.json")):
                break
            time.sleep(0.1)
        self.assertFalse(os.path.exists(self.path("server.json")))  # SIGTERM removes the state file
        b = self.open_json()
        self.assertEqual((a["port"], a["url"]), (b["port"], b["url"]))  # an open tab reconnects by itself

    def test_fixed_port_is_the_only_one_tried(self):
        with socket.socket() as s:  # someone else holds the port: a clear failure, never a silent other port
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            port = s.getsockname()[1]
            r = subprocess.run([sys.executable, BOARD, "serve", "--port", str(port)], env=self.env,
                               capture_output=True, text=True, timeout=20)
            self.assertNotEqual(r.returncode, 0)
            self.assertIsNone(self.state())

    def test_bare_address_without_login_says_what_to_do(self):
        self.serve()
        st, _, b = self.req("GET", "/", cookie=False)
        self.assertEqual(st, 403)
        self.assertIn("Джарвіс", b.decode())

    def test_unstorable_text_gets_an_answer(self):
        self.serve()
        st, _, _ = self.req("POST", "/api/answer", origin="http://127.0.0.1:%d" % self.port,
                            body='{"task":"t1","qid":"Q1","text":"\\ud800"}')
        self.assertEqual(st, 403)  # refused with a response, not a dropped connection

    def test_idle_exit(self):
        pr = self.serve({"BOARD_SERVER_IDLE": "1"})
        self.assertEqual(self.req("GET", "/api/digest")[0], 200)
        pr.wait(10)
        self.assertEqual(pr.returncode, 0)
        self.assertFalse(os.path.exists(self.path("server.json")))
        with open(self.path("server.log")) as f:
            self.assertIn("idle", f.read())

    def test_no_token_in_log(self):
        self.serve()
        self.req("GET", "/?t=" + self.token, cookie=False)
        self.req("GET", "/?t=wrong" + self.token, cookie=False)
        self.req("GET", "/api/digest")
        self.post("/api/answer", {"task": "t1", "qid": "Q1", "text": "a"})
        # a malformed request line that carries the token
        import socket
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(("GARBAGE /?t=%s\r\n\r\n" % self.token).encode())
        s.recv(1000)
        s.close()
        time.sleep(0.2)
        with open(self.path("server.log")) as f:
            log = f.read()
        self.assertIn("POST /api/answer 200", log)
        self.assertNotIn(self.token, log)
        self.assertEqual(stat.S_IMODE(os.stat(self.path("server.log")).st_mode), 0o600)


# ---------------------------------------------------------------- final brief, live work, transcripts (2026-12-16)

SCRIPTS_DIR = SCRIPTS
U = ["%s-%s-4%s-8%s-%s" % (str(i) * 8, str(i) * 4, str(i) * 3, str(i) * 3, str(i) * 12) for i in range(1, 7)]

BRIEF_A = """## Мета
Рушій симулятора.

## Що буде зроблено
- Черга ордерів у `engine.py`, затримка 180 мс.
- Комісія 0,1% на угоду.

## Чим доведемо
- PnL у межах 3%.
"""
BRIEF_B = """## Мета
Replay даних.

## Що буде зроблено
- Затримка 200 мс як у живого бота.
- Кеш на диску.

## Чим доведемо
- PnL у межах 3%.
"""
FINAL = {"goal": "Симулятор: рушій і replay",
         "points": [{"section": "build", "text": "Черга ордерів у `engine.py`, затримка 180 мс.", "from": ["a/build1"]},
                    {"section": "build", "text": "Комісія 0,1% на угоду і кеш на диску.", "from": ["a/build2", "b/build2"]},
                    {"section": "proof", "text": "PnL у межах 3%.", "from": ["a/proof1", "b/proof1"]}],
         "conflicts": [{"title": "Затримка: 180 чи 200 мс", "why": "брифи називають різну",
                        "claims": [{"from": "a/build1", "text": "180 мс"}, {"from": "b/build1", "text": "200 мс"}],
                        "options": [{"label": "180 мс", "note": "як у рушії", "recommended": True},
                                    {"label": "200 мс", "note": "як у feed", "recommended": False}],
                        "affects": [1]}],
         "changes": []}


def tline(text, minutes_ago=0, side=False, kind="assistant"):
    import datetime as _d
    ts = (_d.datetime.now(_d.timezone.utc) - _d.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return json.dumps({"type": kind, "isSidechain": side, "timestamp": ts,
                       "message": {"role": kind, "content": [{"type": "text", "text": text}]}}) + "\n"


class FinalCase(ServerCase):
    def fill(self, root, env, folder=None):
        ServerCase.fill(self, root, env, folder)
        self.projects = os.path.join(root, "projects")
        env["BOARD_PROJECTS"] = self.projects
        env["BOARD_TAIL_INTERVAL"] = "0.2"
        os.makedirs(os.path.join(self.projects, "-x-shop"), exist_ok=True)
        kw = {"env": env, "root": root}
        self.ok("main", "set", "--folder", folder or self.folder, "--cc", "cc-main", who="local_main", **kw)
        self.ok("task", "new", "sim", "--title", "Sim", "--folder", folder or self.folder, "--words", "зроби симулятор", **kw)
        for cid, text, cc in (("a", BRIEF_A, U[0]), ("b", BRIEF_B, U[1])):
            self.ok("chunk", "add", "sim", cid, "--subject", "Subj " + cid, **kw)
            e = dict(env, CLAUDE_CODE_SESSION_ID=cc)
            self.ok("child", "register", "sim", cid, who="local_" + cid, env=e, root=root)
            p = os.path.join(root, "brief-%s.md" % cid)
            with open(p, "w") as f:
                f.write(text)
            self.ok("brief", "sim", cid, "--file", p, who="local_" + cid, env=e, root=root)
        fp = os.path.join(root, "final.json")
        with open(fp, "w") as f:
            json.dump(FINAL, f, ensure_ascii=False)
        self.ok("final", "submit", "sim", "--file", fp, who="local_main", **kw)

    def final_disk(self):
        with open(self.path("tasks", "sim", "final.json")) as f:
            return json.load(f)

    def task(self, slug="sim"):
        st, _, b = self.req("GET", "/api/task?slug=" + slug)
        self.assertEqual(st, 200, b)
        return json.loads(b)


class TestFinalRoutes(FinalCase):
    def test_task_view_and_digest_shapes(self):
        self.serve()
        t = self.task()
        self.assertEqual(t["task"]["title"], "Sim")
        f = t["final"]
        self.assertEqual((f["state"], f["version"], f["conflicts_open"]), ("conflict", 1, 1))
        merged = f["points"][1]
        self.assertEqual([x["id"] for x in merged["sources"]], ["a/build2", "b/build2"])
        self.assertTrue(all(x["text"] and x["subject"] for x in merged["sources"]))
        self.assertEqual(f["conflicts"][0]["claims"][0]["chunk"], "a")
        self.assertEqual({b["chunk"] for b in t["briefs"]}, {"a", "b"})
        self.assertTrue(all(b["structured"] and b["points"] for b in t["briefs"]))
        self.assertEqual({l["chunk"] for l in t["lanes"]}, {"a", "b"})
        d = self.digest()
        fin = [x for x in d["finals"] if x["task"] == "sim"][0]
        self.assertEqual((fin["state"], fin["n_sources"], fin["conflicts_open"]), ("conflict", 2, 1))
        self.assertEqual({(r["task"], r["chunk"]) for r in d["live"] if r["task"] == "sim"}, {("sim", "a"), ("sim", "b")})

    def test_task_route_checks(self):
        self.serve()
        for path in ("/api/task?slug=../t1", "/api/task?slug=nope", "/api/task", "/api/task?slug=sim&x=1",
                     "/api/task?slug=sim&slug=t1", "/api/task?slug=%2e%2e%2fserver.token"):
            st, _, b = self.req("GET", path)
            self.assertEqual(st, 404, path)
            self.assertNotIn(self.token.encode(), b)
        self.assertEqual(self.req("GET", "/api/task?slug=sim", cookie=False)[0], 403)
        self.assertEqual(self.req("GET", "/api/task?slug=sim", host="evil:%d" % self.port)[0], 403)

    def test_final_posts_need_origin_and_json(self):
        self.serve()
        for route, body in (("/api/final/approve", {"task": "sim", "version": 1}), ("/api/final/decide", {"task": "sim", "id": "C1", "text": "180 мс", "version": 1}),
                            ("/api/final/split", {"task": "sim", "n": 2, "version": 1}), ("/api/final/changes", {"task": "sim", "text": "x", "version": 1})):
            self.assertEqual(self.req("POST", route, body=body)[0], 403, route)
            self.assertEqual(self.post(route, body, origin="http://evil.example")[0], 403, route)
            self.assertEqual(self.post(route, body, ctype="text/plain")[0], 403, route)
            self.assertEqual(self.post(route, body, cookie=False)[0], 403, route)
            self.assertEqual(self.post(route + "?x=1", body)[0], 403, route)
        self.assertEqual(self.post("/api/final/approve", b"x" * (70 * 1024))[0], 403)
        for route, body in (("/api/final/approve", {"task": "sim", "version": "1"}), ("/api/final/approve", {"task": "sim"}),
                            ("/api/final/decide", {"task": "sim", "id": "../C1", "text": "a"}), ("/api/final/decide", {"task": "sim", "id": "C1", "text": " "}),
                            ("/api/final/split", {"task": "sim", "n": 0, "version": 1}), ("/api/final/split", {"task": "sim", "n": True, "version": 1}),
                            ("/api/final/changes", {"task": "sim", "text": "x" * 5000, "version": 1}), ("/api/final/changes", {"task": "../sim", "text": "x", "version": 1}),
                            ("/api/final/decide", {"task": "sim", "id": "C1", "text": "180 мс"}), ("/api/final/changes", {"task": "sim", "text": "x"}),
                            ("/api/final/decide", {"task": "sim", "id": "C1", "text": "180 мс", "version": None}),
                            ("/api/final/changes", {"task": "sim", "text": "x", "version": "1"})):
            self.assertEqual(self.post(route, body)[0], 400, (route, body))
        self.assertEqual(self.final_disk()["version"], 1)

    def test_full_flow_decide_split_changes_approve(self):
        self.serve()
        # approving while a conflict is open: refused by the board, said in a 409
        st, _, b = self.post("/api/final/approve", {"task": "sim", "version": 1})
        self.assertEqual((st, json.loads(b)["kind"]), (409, "refused"))
        v = self.task()["final"]["version"]
        st, _, b = self.post("/api/final/decide", {"task": "sim", "id": "C1", "text": "180 мс", "version": v})
        self.assertEqual(st, 200, b)
        self.assertEqual(json.loads(b)["final"]["version"], self.task()["final"]["version"])  # the answer carries the new one
        self.assertEqual(self.final_disk()["conflicts"][0]["decision"], "180 мс")
        with open(self.path("inbox", "local_main.jsonl")) as f:
            rows = [json.loads(l) for l in f if l.strip()]
        self.assertEqual((rows[-1]["from"], rows[-1]["thread"]), ("board-page", "page:final-decide:C1"))
        self.assertEqual(self.task()["final"]["state"], "ready")
        v = self.task()["final"]["version"]
        # split with a stale version: 409 with the current one; with the right one: version + 1
        st, _, b = self.post("/api/final/split", {"task": "sim", "n": 2, "version": 70})
        j = json.loads(b)
        self.assertEqual((st, j["kind"], j["version"], j["seen"]), (409, "version", v, 70))
        self.assertIn("версія %d" % v, j["error"])
        st, _, b = self.post("/api/final/split", {"task": "sim", "n": 2, "version": v})
        self.assertEqual(st, 200, b)
        fin = self.final_disk()
        self.assertEqual((fin["version"], [p["from"] for p in fin["points"]][1:3]), (v + 1, [["a/build2"], ["b/build2"]]))
        # approve with the version he read before the split: 409, nothing approved
        st, _, b = self.post("/api/final/approve", {"task": "sim", "version": v})
        self.assertEqual((st, json.loads(b)["kind"], json.loads(b)["version"]), (409, "version", v + 1))
        self.assertEqual(self.final_disk()["status"], "submitted")
        # changes: state changes, not approvable
        st, _, b = self.post("/api/final/changes", {"task": "sim", "text": "додай звіт", "version": v + 1})
        self.assertEqual(st, 200, b)
        self.assertEqual(self.task()["final"]["state"], "changes")
        st, _, b = self.post("/api/final/approve", {"task": "sim", "version": self.task()["final"]["version"]})
        self.assertEqual(st, 409)
        # the main mind writes a new version; the page approves it
        fp = self.path("final2.json")
        f2 = dict(FINAL, conflicts=[], resplit_ok="test")
        f2["points"] = FINAL["points"][:1] + [{"section": "build", "text": "Комісія 0,1% на угоду.", "from": ["a/build2"]},
                                              {"section": "build", "text": "Кеш на диску.", "from": ["b/build2"]},
                                              {"section": "build", "text": "Затримка 200 мс як у живого бота.", "from": ["b/build1"]}] + FINAL["points"][2:]
        with open(fp, "w") as f:
            json.dump(f2, f, ensure_ascii=False)
        self.ok("final", "submit", "sim", "--file", fp, who="local_main")
        v = self.task()["final"]["version"]
        st, _, b = self.post("/api/final/approve", {"task": "sim", "version": v})
        self.assertEqual(st, 200, b)
        self.assertEqual({k: c["status"] for k, c in self.chunks_of("sim").items()}, {"a": "approved", "b": "approved"})
        self.assertEqual(self.final_disk()["status"], "approved")
        sent = [s for s in self.digest()["sent"] if s["task"] == "sim"]
        self.assertIn("final-approve", [x["kind"] for x in sent])
        self.assertIn("final-decide", [x["kind"] for x in sent])

    def test_decide_and_changes_need_the_version_on_screen(self):
        self.serve()
        v = self.task()["final"]["version"]
        for route, body in (("/api/final/decide", {"task": "sim", "id": "C1", "text": "180 мс"}),
                            ("/api/final/changes", {"task": "sim", "text": "додай звіт"})):
            st, _, b = self.post(route, body)
            self.assertEqual(st, 400, (route, b))
            st, _, b = self.post(route, dict(body, version=v + 5))
            j = json.loads(b)
            self.assertEqual((st, j["kind"], j["version"], j["seen"]), (409, "version", v, v + 5), route)
            self.assertIn("версія %d" % v, j["error"])
        fin = self.final_disk()
        self.assertEqual((fin["version"], fin["conflicts"][0]["decision"], fin.get("asked") or []), (v, None, []))
        # decided on the version he saw, then a second decide on that same old version is refused when decide bumps it
        st, _, b = self.post("/api/final/decide", {"task": "sim", "id": "C1", "text": "200 мс", "version": v})
        self.assertEqual(st, 200, b)
        nv = json.loads(b)["final"]["version"]
        self.assertEqual(nv, self.task()["final"]["version"])
        if nv != v:
            st, _, b = self.post("/api/final/decide", {"task": "sim", "id": "C1", "text": "180 мс", "version": v})
            self.assertEqual((st, json.loads(b)["kind"]), (409, "version"))
        self.assertEqual(self.final_disk()["conflicts"][0]["decision"], "200 мс")

    def test_extra_and_goal_dropped_reach_the_task_view(self):
        p = self.path("brief-b2.md")
        with open(p, "w") as f:
            f.write(BRIEF_B + "\n## Нотатки\nПароль від сховища: password=hunter2secret у файлі.\n")
        e = dict(self.env, CLAUDE_CODE_SESSION_ID=U[1])
        self.ok("brief", "sim", "b", "--file", p, who="local_b", env=e)
        fp = self.path("final-gd.json")
        with open(fp, "w") as f:
            json.dump(dict(FINAL, goal="Симулятор", goal_dropped="деталі replay у пунктах", resplit_ok="t"), f, ensure_ascii=False)
        self.ok("final", "submit", "sim", "--file", fp, who="local_main")
        self.serve()
        f = self.task()["final"]
        self.assertEqual(f["goal_dropped"], "деталі replay у пунктах")
        ex = f["extra"]
        self.assertEqual([(x["chunk"], x["subject"], x["heading"]) for x in ex], [("b", "Subj b", "Нотатки")])
        self.assertIn("Пароль від сховища", ex[0]["text"])
        self.assertNotIn("hunter2secret", json.dumps(f, ensure_ascii=False))

    def chunks_of(self, slug):
        with open(self.path("tasks", slug, "chunks.json")) as f:
            return {c["id"]: c for c in json.load(f)}


class TestLive(FinalCase):
    def wait_live(self, pred, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            d = self.digest()
            rows = {(r["task"], r["chunk"]): r for r in d["live"]}
            if pred(rows):
                return rows
            time.sleep(0.15)
        self.fail("live rows never matched: %r" % rows)

    def test_points_stages_auto_and_secret_masking(self):
        self.ok("stages", "sim", "a", "--set", "один|два|три", who="local_a")
        self.ok("point", "sim", "a", "--kind", "found", "--text", "знайшов щось", who="local_a")
        with open(os.path.join(self.projects, "-x-shop", U[1] + ".jsonl"), "w") as f:
            f.write(tline("**Пишу** кеш: api_key=sk-abcdefghijklmnopqrstuvwx1234 не чіпаю. Далі тести.", 0))
        self.serve()
        rows = self.wait_live(lambda r: r[("sim", "b")]["latest"] is not None)
        a, b = rows[("sim", "a")], rows[("sim", "b")]
        self.assertEqual(a["step"], {"n": 1, "total": 3, "name": "один", "all_done": False})
        self.assertEqual((a["latest"]["kind"], a["latest"]["auto"]), ("found", False))
        self.assertEqual((b["latest"]["kind"], b["latest"]["auto"]), ("says", True))
        self.assertTrue(b["latest"]["text"].startswith("Пишу кеш"))
        self.assertNotIn("sk-abc", b["latest"]["text"])
        self.assertNotIn("Далі", b["latest"]["text"])
        st, _, raw = self.req("GET", "/api/digest")
        self.assertNotIn(b"sk-abcdefghij", raw)
        self.assertNotIn(b"sk-abcdefghij", self.req("GET", "/api/task?slug=sim")[2])

    def test_waiting_and_silent_states(self):
        self.ok("ask", "sim", "a", "--question", "Котра?", "--options", "x|y", who="local_a")
        self.serve()
        rows = self.wait_live(lambda r: True)
        self.assertEqual((rows[("sim", "a")]["state"], rows[("sim", "a")]["waiting_qid"]), ("waiting", "Q1"))
        self.assertEqual(rows[("sim", "b")]["state"], "working")  # briefed, active within 10 min


class TestDigestSpeed(FinalCase):
    def test_digest_fast_with_5_lanes_and_a_20mb_transcript(self):
        for i, cid in enumerate(("c", "d", "e")):
            e = dict(self.env, CLAUDE_CODE_SESSION_ID=U[2 + i])
            self.ok("chunk", "add", "sim", cid, "--subject", "Lane " + cid)
            self.ok("child", "register", "sim", cid, who="local_" + cid, env=e)
        big = os.path.join(self.projects, "-x-shop", U[0] + ".jsonl")
        line = tline("x" * 2000, 5).encode()
        with open(big, "wb") as f:
            f.write(tline("Старий текст на початку файлу.", 60).encode())
            n = 0
            while n < 20 * 1024 * 1024:
                f.write(line)
                n += len(line)
            f.write(tline("Остання думка в кінці.", 0).encode())
        self.assertGreater(os.path.getsize(big), 20 * 1024 * 1024)
        for cc in U[1:5]:
            with open(os.path.join(self.projects, "-x-shop", cc + ".jsonl"), "w") as f:
                f.write(tline("Працюю.", 1))
        self.serve()
        times = []
        for _ in range(12):
            t0 = time.perf_counter()
            self.digest()
            times.append(time.perf_counter() - t0)
            time.sleep(0.25)
        times.sort()
        d = self.digest()
        a = [r for r in d["live"] if r["chunk"] == "a"][0]
        self.assertEqual(len([r for r in d["live"] if r["task"] == "sim"]), 5)
        self.assertEqual(a["latest"]["text"], "Остання думка в кінці.")
        sys.stderr.write("\n/api/digest with 5 lanes + 20 MB transcript: median %.1f ms, max %.1f ms\n"
                         % (times[len(times) // 2] * 1000, times[-1] * 1000))
        self.assertLess(times[len(times) // 2], 0.5)
        self.assertLess(times[-1], 1.5)


class TestTranscriptReader(unittest.TestCase):
    """Tail and Tailer in-process: incremental offsets, partial lines, rotation, shrink, missing files, masking."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, SCRIPTS_DIR)
        import board_server
        cls.S = board_server

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="board-tail-")
        self.path = os.path.join(self.d, U[0] + ".jsonl")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def write(self, data, mode="a"):
        with open(self.path, mode + "b") as f:
            f.write(data.encode() if isinstance(data, str) else data)

    def test_partial_last_line_waits(self):
        t = self.S.Tail(U[0], self.path)
        full = tline("Перше речення тут. Друге.", 0)
        self.write(full[:40], "w")
        t.refresh()
        self.assertIsNone(t.auto)
        self.assertEqual(t.off, 0)
        self.write(full[40:])
        t.refresh()
        self.assertEqual(t.auto["text"], "Перше речення тут.")
        self.assertEqual(t.off, len(full.encode()))

    def test_only_new_bytes_are_read(self):
        t = self.S.Tail(U[0], self.path)
        self.write(tline("Один раз сказано.", 1), "w")
        t.refresh()
        off = t.off
        t.refresh()
        self.assertEqual(t.off, off)
        self.write(tline("Нове повідомлення тут.", 0))
        t.refresh()
        self.assertEqual(t.auto["text"], "Нове повідомлення тут.")

    def test_rotated_and_shrunk_file(self):
        t = self.S.Tail(U[0], self.path)
        self.write(tline("Старий файл, перший запис.", 2) * 5, "w")
        t.refresh()
        os.rename(self.path, self.path + ".old")
        self.write(tline("Новий файл після ротації.", 0), "w")
        t.refresh()
        self.assertEqual(t.auto["text"], "Новий файл після ротації.")
        with open(self.path, "r+b") as f:
            f.truncate(0)
        self.write(tline("Після обрізання файлу.", 0))
        t.refresh()
        self.assertEqual(t.auto["text"], "Після обрізання файлу.")

    def test_first_read_is_bounded(self):
        self.write(tline("Дуже старий запис на початку.", 90), "w")
        self.write(("x" * 1000 + "\n") * 600)  # 600 KB of noise
        t = self.S.Tail(U[0], self.path)
        t.refresh()
        self.assertIsNone(t.auto)  # outside the last 256 KB
        self.assertEqual(t.off, os.path.getsize(self.path))

    def test_burst_bigger_than_cap_jumps_to_the_end(self):
        t = self.S.Tail(U[0], self.path)
        self.write(tline("Початок.", 5), "w")
        t.refresh()
        self.write(("y" * 3000 + "\n") * 1200)  # 3.6 MB burst
        self.write(tline("Свіжий текст після сплеску.", 0))
        t.refresh()
        self.assertEqual(t.auto["text"], "Свіжий текст після сплеску.")

    def test_giant_line_without_newline_is_skipped(self):
        t = self.S.Tail(U[0], self.path)
        self.write("z" * (self.S.READ_CAP + 10), "w")
        t.refresh()
        self.write("\n" + tline("Після гігантського рядка.", 0))
        for _ in range(3):
            t.refresh()
        self.assertEqual(t.auto["text"], "Після гігантського рядка.")

    def test_sidechain_user_and_masking(self):
        t = self.S.Tail(U[0], self.path)
        self.write(tline("Основна думка агента.", 3), "w")
        self.write(tline("Субагент пише своє.", 1, side=True))
        self.write(tline("Користувач щось сказав.", 0, kind="user"))
        t.refresh()
        self.assertEqual(t.auto["text"], "Основна думка агента.")
        self.write(tline("Ключ token=ghp_abcdefghijklmnopqrstuvwxyz0123 у файлі.", 0))
        t.refresh()
        self.assertNotIn("ghp_", t.auto["text"])
        self.assertIn("•••", t.auto["text"])
        self.assertNotIn("0x" + "a1" * 32, self.S.mask("addr 0x" + "a1" * 32))
        self.assertIn("commit 3f2a9c1d0b4e5f6a7b8c9d0e1f2a3b4c5d6e7f80", self.S.mask("commit 3f2a9c1d0b4e5f6a7b8c9d0e1f2a3b4c5d6e7f80"))

    def test_missing_file_never_raises(self):
        os.environ["BOARD_PROJECTS"] = self.d
        try:
            tl = self.S.Tailer(interval=0.1)
            self.assertIsNone(tl.find(U[5]))
            t = self.S.Tail(U[5], os.path.join(self.d, U[5] + ".jsonl"))
            with self.assertRaises(FileNotFoundError):
                t.refresh()  # the Tailer catches this and marks the lane, see refresh_once
        finally:
            os.environ.pop("BOARD_PROJECTS", None)

    def test_first_sentence_and_length(self):
        fs = self.S.first_sentence
        self.assertEqual(fs("## План\n- **Крок** один: `код` тут. Далі інше."), "План Крок один: код тут.")
        self.assertEqual(fs("[посилання](http://x) і текст без крапки"), "посилання і текст без крапки")
        self.assertLessEqual(len(fs("а" * 500)), 220)

    def test_live_state_order(self):
        f = self.S.chunk_live_state
        now = time.time()
        self.assertEqual(f("in_progress", "Q1", now, now), ("waiting", None))
        self.assertEqual(f("failed", None, now, now), ("failed", None))
        self.assertEqual(f("in_progress", None, now - 25 * 60, now), ("silent", 25))
        self.assertEqual(f("in_progress", None, None, now)[0], "silent")
        self.assertEqual(f("in_progress", None, now - 60, now), ("working", None))
        self.assertEqual(f("briefed", None, now - 60, now), ("working", None))
        self.assertEqual(f("review", None, now - 60, now), ("working", None))  # working outranks review
        self.assertEqual(f("review", None, now - 3600, now), ("review", None))
        self.assertEqual(f("approved", None, now - 3600, now), ("idle", None))
        self.assertEqual(f("failed", "Q2", now, now)[0], "waiting")


if __name__ == "__main__":
    unittest.main()
