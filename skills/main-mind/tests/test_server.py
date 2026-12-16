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
        self.assertEqual(d["briefs"][0]["summary"], "Бриф Зробити перший крок.")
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
        st, _, b = self.post("/api/approve", {"task": "t1", "chunk": "c1"})
        self.assertEqual(st, 200, b)
        self.assertIsNone(json.loads(b)["inbox"])
        self.assertEqual(self.chunks()["c1"]["status"], "approved")
        self.assertFalse(os.path.exists(self.path("inbox")))

    def test_approve_refused_for_other_main(self):
        # the default main exists but the task's folder main is someone else: page acts as the folder main
        self.ok("main", "set", "--cc", "cc-def", who="local_default")
        self.ok("main", "set", "--folder", self.folder, "--cc", "cc-f", who="local_fmain")
        self.serve()
        st, _, _ = self.post("/api/approve", {"task": "t1", "chunk": "c2"})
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
        for body in ({"task": "t1", "chunk": "../c1"}, {"task": "t1"}, {"task": "t1", "all": "yes"}):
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


if __name__ == "__main__":
    unittest.main()
