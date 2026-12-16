#!/usr/bin/env python3
"""Local web board: the board page and a small JSON API on 127.0.0.1, started on demand.

Started by `board open` (detached) or `board serve --foreground` (tests). Stdlib only.
Design: a small local server, only for this Mac, with a login token.

Security, every request:
- bound to 127.0.0.1 only; Host must be 127.0.0.1:<port> or localhost:<port> (DNS rebinding);
- a 32-byte token: first load `/?t=<token>` sets an HttpOnly SameSite=Strict cookie and redirects
  to `/`; every later request needs the cookie; the token file is mode 0600;
- POST also needs Origin equal to this server's own origin and a JSON object body
  (Content-Type application/json, at most 64 KB);
- anything else: 403 with no detail. No CORS headers. No file serving: fixed routes only.
Writes go through board.py's own cmd_* functions (its checks, lock, events and files).
Files in the board root: server.json (port, pid, started), server.token (0600), server.lock
(held while serving: one server per root), server.lastport (the next start tries it, so an
open tab reconnects by itself), server.log (rotated at 1 MB, never the token).
Exits after 15 min with no request (env BOARD_SERVER_IDLE, seconds, for tests) or on SIGTERM.
"""
import argparse
import contextlib
import errno
import fcntl
import hashlib
import hmac
import http.cookies
import io
import json
import os
import re
import secrets
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
_main = sys.modules.get("__main__")
if os.path.realpath(getattr(_main, "__file__", None) or "-") == os.path.realpath(os.path.join(HERE, "board.py")):
    B = _main  # run as `board.py open|serve`: the same module, so its Bad / Refused reach its own handler
else:
    import board as B  # noqa: E402

PAGE_FILE = os.path.join(HERE, "board_page.html")
BOARD_PY = os.path.join(HERE, "board.py")
PAGE_ID = "board-page"            # who the page writes as (events, inbox lines)
IDLE_DEFAULT = 15 * 60
MAX_BODY = 64 * 1024
MAX_TEXT = 4000
LOG_MAX = 1024 * 1024
EVENTS_WINDOW_H = 24
EVENTS_CAP = 400
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")

# board.py keeps the caller's identity (ARGS) and prints to sys.stdout: one command at a time here.
CMD = threading.Lock()


def state_path():
    return B.p("server.json")


def token_path():
    return B.p("server.token")


def log_path():
    return B.p("server.log")


def lock_path():
    return B.p("server.lock")


def lastport_path():
    return B.p("server.lastport")


def idle_seconds():
    try:
        v = float(os.environ.get("BOARD_SERVER_IDLE") or IDLE_DEFAULT)
        return v if v > 0 else IDLE_DEFAULT
    except ValueError:
        return IDLE_DEFAULT


def cookie_name():
    return "bt_" + hashlib.sha256(os.path.realpath(B.root()).encode()).hexdigest()[:10]


# ---------------------------------------------------------------- files

def load_or_make_token():
    """The token in server.token (kept across restarts, so an open tab reconnects); a new one when the
    file is missing, not ours, not 0600 or malformed."""
    path = token_path()
    try:
        st = os.lstat(path)
        if stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and not (st.st_mode & 0o077):
            with open(path, encoding="ascii") as f:
                t = f.read().strip()
            if TOKEN_RE.match(t):
                return t
    except (OSError, UnicodeDecodeError):
        pass
    t = secrets.token_urlsafe(32)
    fd, tmp = tempfile.mkstemp(dir=B.root(), prefix=".tmp-token-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(t + "\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return t


def try_server_lock():
    """The serving lock, or None when another process serves this root."""
    os.makedirs(B.root(), exist_ok=True)
    f = open(lock_path(), "a+")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except (BlockingIOError, PermissionError):
        f.close()
        return None


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def port_open(port, timeout=0.3):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except (OSError, ValueError, TypeError):
        return False


def live_state():
    """server.json of the live server of this root, else None; a stale state file is removed."""
    st = B.read_json(state_path(), None)
    lk = try_server_lock()
    if lk is not None:  # nobody holds the serving lock: no server
        lk.close()
        if st is not None:
            with contextlib.suppress(OSError):
                os.remove(state_path())
        return None
    if isinstance(st, dict) and pid_alive(st.get("pid")) and port_open(st.get("port")):
        return st
    return None


class Log(object):
    """Appends to server.log, rotates at 1 MB (one old file kept), scrubs the token from every line."""

    def __init__(self, token):
        self.token = token
        self.path = log_path()
        self.lock = threading.Lock()

    def scrub(self, s):
        s = str(s)
        if self.token:
            s = s.replace(self.token, "***")
        return re.sub(r"([?&]t=)[^&\s\"']*", r"\1***", s)

    def _std_is_log(self):
        try:
            a, b = os.fstat(2), os.stat(self.path)
            return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)
        except OSError:
            return False

    def write(self, msg):
        line = "%s %s\n" % (B.now(), self.scrub(msg).replace("\n", " | "))
        with self.lock:
            try:
                if os.path.exists(self.path) and os.path.getsize(self.path) > LOG_MAX:
                    follow = self._std_is_log()
                    os.replace(self.path, self.path + ".1")
                    if follow:  # a detached server's stdout/stderr go to the log: move them too
                        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                        os.dup2(fd, 1)
                        os.dup2(fd, 2)
                        os.close(fd)
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError:
                pass


# ---------------------------------------------------------------- board calls

def run_cmd(fn, ns, as_id):
    """Call one board.py command as `as_id`; returns (stdout lines, mutated). Raises B.Bad / B.Refused."""
    buf = io.StringIO()
    with CMD:
        old = B.ARGS
        B.ARGS = argparse.Namespace(as_id=as_id, cc_id=None)
        try:
            with contextlib.redirect_stdout(buf):
                _code, mutated = fn(ns)
            if mutated:
                try:
                    B.write_html()  # as board.py's main() does after a change
                except Exception:
                    pass
        finally:
            B.ARGS = old
    return [l for l in buf.getvalue().splitlines() if l.strip()], bool(mutated)


def folder_name(path):
    s = str(path or "").rstrip("/")
    return os.path.basename(s) or "без папки"


STATE_OF_STATUS = {"pending": "idle", "briefed": "waiting", "approved": "working", "in_progress": "working",
                   "review": "working", "blocked": "waiting", "done": "done", "failed": "failed"}
REPORT_STATE = {"done": "working", "failed": "failed", "blocked": "waiting"}


def chunk_transitions(events, decisions):
    """{chunk: [(ts, state)]} from a task's events, oldest first, in the page's words."""
    q_chunk = {str(d.get("id")): d.get("chunk") for d in decisions if isinstance(d, dict)}
    out = {}

    def put(c, ts, st):
        if c and ts:
            out.setdefault(c, []).append((ts, st))

    for e in events:
        t, ts = str(e.get("text") or ""), e.get("ts")
        m = re.match(r"^chunk (\S+) added", t)
        if m:
            put(m.group(1), ts, "idle")
            continue
        m = re.match(r"^brief for chunk (\S+) (written|approved)$", t)
        if m:
            put(m.group(1), ts, "waiting" if m.group(2) == "written" else "working")
            continue
        m = re.match(r"^chunk (\S+) claimed by ", t)
        if m:
            put(m.group(1), ts, "working")
            continue
        m = re.match(r"^chunk (\S+) → ([a-z_]+)", t)
        if m:
            put(m.group(1), ts, STATE_OF_STATUS.get(m.group(2), "working"))
            continue
        m = re.match(r"^chunk (\S+) reported (done|failed|blocked)", t)
        if m:
            put(m.group(1), ts, REPORT_STATE[m.group(2)])
            continue
        m = re.match(r"^(Q\d+) waiting-owner \(([^)]*)\)", t)
        if m:
            put(m.group(2), ts, "waiting")
            continue
        m = re.match(r"^(Q\d+) answered", t)
        if m and q_chunk.get(m.group(1)):
            c = q_chunk[m.group(1)]
            if out.get(c) and out[c][-1][1] == "waiting":
                put(c, ts, "working")
    return out


def segments(trans, status, stalled_last):
    """[[state, from, to|None]] without idle stretches; a stalled chunk ends in a silent one."""
    segs = []
    for ts, st in trans:
        if segs and segs[-1][2] is None:
            if segs[-1][0] == st:
                continue
            segs[-1][2] = ts
        if st != "idle":
            segs.append([st, ts, None])
    if status in ("done", "failed") and segs and segs[-1][2] is None and segs[-1][0] not in ("done", "failed"):
        segs[-1][2] = segs[-1][1]
    if segs and segs[-1][0] in ("done", "failed"):
        segs[-1][2] = segs[-1][1]
    if stalled_last:
        if segs and segs[-1][2] is None:
            segs[-1][2] = stalled_last
        segs.append(["silent", stalled_last, None])
    return segs[-40:]


def brief_summary(slug, cid):
    try:
        with open(os.path.join(B.tdir(slug), "briefs", cid + ".md"), encoding="utf-8", errors="replace") as f:
            text = f.read(4000)
    except OSError:
        return ""
    lines = [l.strip().lstrip("#").strip() for l in text.splitlines()]
    s = " ".join(l for l in lines if l)
    return (s[:217] + "…") if len(s) > 220 else s


def page_sent(tasks, events_by_task, cutoff):
    """What the page wrote, from board state only: its inbox lines to main minds, and for tasks with no
    main its own events. state: recorded -> read (the main read its inbox) -> delivered (the main passed
    it on: a later send / start / claim event in that task by someone else)."""
    open_slugs = {t["slug"] for t in tasks}
    items = []
    try:
        names = sorted(os.listdir(B.p("inbox")))
    except FileNotFoundError:
        names = []
    for n in names:
        if not n.endswith(".jsonl"):
            continue
        for r in B.read_jsonl(B.p("inbox", n)):
            if r.get("from") != PAGE_ID or r.get("task") not in open_slugs:
                continue
            ts = B.parse_ts(r.get("ts") or "")
            if not ts or ts < cutoff:
                continue
            parts = str(r.get("thread") or "").split(":")
            kind = parts[1] if len(parts) > 1 and parts[0] == "page" else "note"
            items.append({"ts": r.get("ts"), "task": r.get("task"), "kind": kind,
                          "ref": parts[2] if len(parts) > 2 else "", "text": r.get("text"),
                          "via": "inbox", "to": B.short(n[:-6]), "read": bool(r.get("read"))})
    has_main = {t["slug"]: bool(t.get("main")) for t in tasks}
    for slug, evs in events_by_task.items():
        if has_main.get(slug):
            continue
        for e in evs:
            if e.get("who") != PAGE_ID or e.get("kind") not in ("answer", "overturn", "approve"):
                continue
            ts = B.parse_ts(e.get("ts") or "")
            if not ts or ts < cutoff:
                continue
            m = re.match(r"^(Q\d+)", str(e.get("text") or ""))
            items.append({"ts": e.get("ts"), "task": slug, "kind": e.get("kind"), "ref": m.group(1) if m else "",
                          "text": e.get("text"), "via": "event", "to": None, "read": False})
    relay = {"answer": ("send",), "overturn": ("send",), "approve": ("started", "claim", "child", "send")}
    for it in items:
        it["state"] = "read" if it["read"] else "recorded"
        it["delivered_ts"] = None
        t0 = B.parse_ts(it["ts"])
        for e in events_by_task.get(it["task"], []):
            if e.get("who") in (PAGE_ID, None) or e.get("kind") not in relay.get(it["kind"], ("send",)):
                continue
            te = B.parse_ts(e.get("ts") or "")
            if te and t0 and te >= t0:
                it["state"], it["delivered_ts"] = "delivered", e.get("ts")
                break
        del it["read"]
        text = str(it.get("text") or "")
        m = re.search(r"(?:answered|overturned): (.*)$", text, re.S) or re.search(r"^[^:]*: \S+ Q\d+: (.*)$", text, re.S)
        it["value"] = m.group(1) if m and it["kind"] in ("answer", "overturn") else ""
    items.sort(key=lambda x: x["ts"] or "", reverse=True)
    return items[:30]


def payload():
    with CMD:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            B.cmd_digest(argparse.Namespace(hook=False, all=True, json=True))
    digest = json.loads(buf.getvalue())
    now_dt = B._dt.datetime.now().astimezone()
    cutoff = now_dt - B._dt.timedelta(hours=EVENTS_WINDOW_H)
    tasks, events_all, history, decided, events_by_task = [], [], {}, [], {}
    stalled = {(t["slug"], c["id"]): last for t, c, last in B.stalled_rows(30, None)}
    for t in B.open_tasks():
        slug = t["slug"]
        m = B.main_for_task(slug)
        tasks.append({"slug": slug, "title": t.get("title") or slug, "folder": t.get("folder") or "",
                      "folder_name": folder_name(t.get("folder")), "created": t.get("created"),
                      "main": B.short(m.get("session")) if m else None})
        evs = B.read_jsonl(os.path.join(B.tdir(slug), "events.jsonl"))
        events_by_task[slug] = evs
        decs = B.load_decisions(slug)
        trans = chunk_transitions(evs, decs)
        for c in B.load_chunks(slug):
            last = stalled.get((slug, c.get("id")))
            history["%s/%s" % (slug, c.get("id"))] = {
                "segments": segments(trans.get(c.get("id"), []), c.get("status"),
                                     last.isoformat(timespec="seconds") if last else None),
                "stalled_since": last.isoformat(timespec="seconds") if last else None}
        for e in evs:
            ts = B.parse_ts(e.get("ts") or "")
            if ts and ts >= cutoff:
                events_all.append(dict(e, task=slug))
        for d in decs:
            if d.get("status") in ("auto-closed", "overturned"):
                decided.append({k: d.get(k) for k in ("id", "chunk", "question", "answer", "why", "status",
                                                      "reviewed", "ts", "answered_ts", "recommended")})
                decided[-1]["task"] = slug
    events_all.sort(key=lambda e: e.get("ts") or "", reverse=True)
    decided.sort(key=lambda d: d.get("answered_ts") or d.get("ts") or "", reverse=True)
    briefs = [dict(b, summary=brief_summary(b["task"], b["chunk"])) for b in digest.get("briefs", [])]
    mains = [{"folder": k, "folder_name": folder_name(k), "session": B.short(v.get("session")), "since": v.get("since")}
             for k, v in sorted(B.load_mains().items())]
    dm = B.default_main()
    return {
        "now": now_dt.isoformat(timespec="seconds"),
        "now_ms": int(time.time() * 1000),
        "digest": digest,
        "tasks": tasks,
        "mains": mains,
        "default_main": B.short(dm.get("session")) if dm else None,
        "history": history,
        "events": events_all[:EVENTS_CAP],
        "decided": decided[:50],
        "briefs": briefs,
        "sent": page_sent(tasks, events_by_task, cutoff),
    }


def _str(body, key, kind, required=True):
    v = body.get(key)
    if v is None and not required:
        return None
    if not isinstance(v, str):
        raise B.Bad("bad %s: %r" % (kind, v))
    return B.check_name(kind, v)


def _text(body):
    v = body.get("text")
    if not isinstance(v, str) or not v.strip():
        raise B.Bad("порожня відповідь")
    if len(v) > MAX_TEXT:
        raise B.Bad("відповідь довша за %d символів" % MAX_TEXT)
    return v


def do_action(kind, body):
    """One write from the page through board.py's own command; then a line in the main mind's inbox."""
    slug = _str(body, "task", "task")
    if not os.path.exists(os.path.join(B.tdir(slug), "task.json")):
        raise B.Bad("no task %s" % slug)
    main = B.main_for_task(slug)
    main_sid = main.get("session") if main else None
    thread, note = None, None
    if kind == "answer":
        qid, text = _str(body, "qid", "question"), _text(body)
        lines, _ = run_cmd(B.cmd_answer, argparse.Namespace(slug=slug, qid=qid, text=text), PAGE_ID)
        thread, note = "page:answer:%s" % qid, "Відповідь з дошки: %s %s: %s" % (slug, qid, text)
    elif kind == "overturn":
        qid, text = _str(body, "qid", "question"), _text(body)
        lines, _ = run_cmd(B.cmd_overturn, argparse.Namespace(slug=slug, qid=qid, text=text), PAGE_ID)
        thread, note = "page:overturn:%s" % qid, "Зміна з дошки: %s %s: %s" % (slug, qid, text)
    elif kind == "reviewed":
        qid = _str(body, "qid", "question")
        lines, _ = run_cmd(B.cmd_reviewed, argparse.Namespace(slug=slug, qid=qid, all=False), PAGE_ID)
    elif kind == "approve":
        cid = _str(body, "chunk", "chunk", required=False)
        every = body.get("all") is True
        if not cid and not every:
            raise B.Bad("approve needs a chunk or all")
        # acts as the main mind of the task's folder; no main: as the CLI does today (no check)
        lines, mutated = run_cmd(B.cmd_approve, argparse.Namespace(slug=slug, id=None if every else cid, all=every),
                                 main_sid or PAGE_ID)
        done = [l.split(":")[0].split("/")[-1] for l in lines if l.endswith(": approved")]
        if done:
            thread = "page:approve:%s" % ",".join(done)
            note = "Схвалено з дошки: %s, частини %s. Запусти їх." % (slug, ", ".join(done))
    else:
        raise B.Bad("unknown action")
    inbox = None
    if thread and main_sid:
        try:
            sent, _ = run_cmd(B.cmd_send, argparse.Namespace(to=main_sid, text=note, task=slug, thread=thread),
                              PAGE_ID)
            inbox = {"to": B.short(main_sid), "board": sent}
        except (B.Bad, B.Refused) as ex:
            inbox = {"to": B.short(main_sid), "error": str(ex)}
    return {"ok": True, "board": lines, "inbox": inbox, "main": B.short(main_sid) if main_sid else None,
            "folder": folder_name((B.read_json(os.path.join(B.tdir(slug), "task.json"), {}) or {}).get("folder"))}


# ---------------------------------------------------------------- HTTP

ROUTES_POST = {"/api/answer": "answer", "/api/approve": "approve", "/api/reviewed": "reviewed",
               "/api/overturn": "overturn"}


LOGIN_HINT = "Відкрий дошку один раз через меню «Джарвіс» → «Відкрити дошку», далі працюватиме й ця адреса.\n"


class Handler(BaseHTTPRequestHandler):
    server_version = "board"
    sys_version = ""
    timeout = 15  # a hung connection must not hold its thread

    # -- plumbing
    def log_message(self, fmt, *args):
        self.server.log.write("%s %s" % (self.address_string(), fmt % args))

    def log_request(self, code="-", size="-"):
        path = urlsplit(self.path or "").path
        self.server.log.write("%s %s %s" % (self.command, path, code))

    def _send(self, code, body, ctype, extra=None):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def deny(self):
        self._send(403, "forbidden\n", "text/plain; charset=utf-8")

    def json_out(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def host_ok(self):
        h = self.headers.get("Host", "")
        return h in self.server.hosts

    def authed(self):
        raw = self.headers.get("Cookie")
        if not raw:
            return False
        try:
            c = http.cookies.SimpleCookie()
            c.load(raw)
        except http.cookies.CookieError:
            return False
        m = c.get(self.server.cookie)
        return bool(m) and hmac.compare_digest(m.value.encode(), self.server.cookie_value.encode())

    def touch(self):
        self.server.last_seen = time.monotonic()

    # -- verbs
    def do_GET(self):
        if not self.host_ok():
            return self.deny()
        url = urlsplit(self.path)
        q = parse_qs(url.query, keep_blank_values=True)
        if "t" in q:
            if url.path != "/" or len(q["t"]) != 1 or not hmac.compare_digest(q["t"][0].encode(),
                                                                                self.server.token.encode()):
                return self.deny()
            self.touch()
            ck = "%s=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=34560000" % (self.server.cookie,
                                                                                          self.server.cookie_value)
            return self._send(303, "", "text/plain; charset=utf-8", {"Location": "/", "Set-Cookie": ck})
        if not self.authed():
            if url.path == "/" and not url.query:  # the bare address in a browser that has not logged in yet
                return self._send(403, LOGIN_HINT, "text/plain; charset=utf-8")
            return self.deny()
        self.touch()
        if url.query:
            return self._send(404, "not found\n", "text/plain; charset=utf-8")
        if url.path == "/":
            return self.page()
        if url.path == "/api/digest":
            try:
                return self.json_out(200, payload())
            except Exception as ex:  # a torn file must not kill the page: say it
                self.server.log.write("digest failed: %r" % ex)
                return self.json_out(500, {"error": "дошка не прочиталась: %s" % ex})
        return self._send(404, "not found\n", "text/plain; charset=utf-8")

    def do_POST(self):
        if not self.host_ok() or not self.authed():
            return self.deny()
        if self.headers.get("Origin") not in self.server.origins:
            return self.deny()
        if not (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() == "application/json":
            return self.deny()
        url = urlsplit(self.path)
        kind = ROUTES_POST.get(url.path)
        if url.query or not kind:
            return self.deny()
        try:
            n = int(self.headers.get("Content-Length") or "-1")
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            return self.deny()
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            json.dumps(body, ensure_ascii=False).encode("utf-8")  # a lone surrogate cannot be stored
        except (ValueError, UnicodeError, TimeoutError):
            return self.deny()
        if not isinstance(body, dict):
            return self.deny()
        self.touch()
        try:
            res = do_action(kind, body)
        except B.Bad as ex:
            return self.json_out(400, {"ok": False, "error": str(ex), "kind": "bad"})
        except B.Refused as ex:
            return self.json_out(409, {"ok": False, "error": str(ex), "kind": "refused"})
        except Exception as ex:
            self.server.log.write("write %s failed: %r" % (kind, ex))
            return self.json_out(500, {"ok": False, "kind": "error",
                                       "error": "помилка під час запису: онови сторінку і перевір, чи відповідь записалась"})
        self.server.log.write("write %s %s" % (kind, body.get("task")))
        return self.json_out(200, res)

    def _no(self):
        self.deny()

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = do_TRACE = do_CONNECT = _no

    def page(self):
        try:
            with open(PAGE_FILE, encoding="utf-8") as f:
                html = f.read()
        except OSError:
            return self._send(500, "page missing\n", "text/plain; charset=utf-8")
        nonce = secrets.token_urlsafe(16)
        html = html.replace("<script>", '<script nonce="%s">' % nonce)
        csp = ("default-src 'none'; script-src 'nonce-%s'; style-src 'unsafe-inline'; font-src data:; "
               "img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
               % nonce)
        self._send(200, html, "text/html; charset=utf-8", {"Content-Security-Policy": csp})


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        self.log.write("handler error: %r" % (sys.exc_info()[1],))


def make_server(token, log, port=None):
    # a port asked for by name is the only one tried: the always-on board lives at one address
    tries = [port] if port else [p for p in (_lastport(),) if p] + [0]
    httpd, last_err = None, None
    for p in tries:
        try:
            httpd = Server(("127.0.0.1", int(p)), Handler)
            break
        except OSError as ex:
            last_err = ex
    if httpd is None:
        raise last_err
    real = httpd.server_address[1]
    httpd.token, httpd.log, httpd.port = token, log, real
    # cookies are not port-scoped, so other local services may see this one: it is derived, never the token itself
    httpd.cookie_value = hmac.new(token.encode(), b"cookie:%d" % real, "sha256").hexdigest()
    httpd.cookie = cookie_name()
    httpd.hosts = ("127.0.0.1:%d" % real, "localhost:%d" % real)
    httpd.origins = ("http://127.0.0.1:%d" % real, "http://localhost:%d" % real)
    httpd.last_seen = time.monotonic()
    return httpd


def _lastport():
    try:
        with open(lastport_path()) as f:
            v = int(f.read().strip())
        return v if 1024 < v < 65536 else None
    except (OSError, ValueError):
        return None


def serve(port=None):
    """Serve until idle or SIGTERM; 0 also when another server already serves this root."""
    os.makedirs(B.root(), exist_ok=True)
    for k in ("CLAUDE_CODE_HOST_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
        os.environ.pop(k, None)  # the page never acts as the session that started it
    lk = try_server_lock()
    if lk is None:
        sys.stderr.write("board server: another server already serves %s\n" % B.root())
        return 0
    try:
        token = load_or_make_token()
        log = Log(token)
        httpd = make_server(token, log, port)
        idle = idle_seconds()
        B.write_json(state_path(), {"port": httpd.port, "pid": os.getpid(), "started": B.now()})
        B.atomic_write(lastport_path(), "%d\n" % httpd.port)
        log.write("started pid %d port %d idle %ss root %s" % (os.getpid(), httpd.port, idle, B.root()))
        stop = threading.Event()

        def watchdog():
            while not stop.wait(min(1.0, idle / 4.0)):
                if time.monotonic() - httpd.last_seen > idle:
                    log.write("idle %ss: exit" % idle)
                    httpd.shutdown()
                    return

        def on_term(signum, _frame):
            log.write("signal %d: exit" % signum)
            threading.Thread(target=httpd.shutdown, daemon=True).start()

        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, on_term)
            signal.signal(signal.SIGINT, on_term)
            signal.signal(signal.SIGHUP, signal.SIG_IGN)
        threading.Thread(target=watchdog, daemon=True).start()
        try:
            httpd.serve_forever(poll_interval=0.2)
        finally:
            stop.set()
            httpd.server_close()
            st = B.read_json(state_path(), None)
            if isinstance(st, dict) and st.get("pid") == os.getpid():
                with contextlib.suppress(OSError):
                    os.remove(state_path())
            log.write("stopped")
    finally:
        lk.close()
    return 0


def ensure_running(timeout=8.0):
    """(state, reused): the live server of this root, started detached when there is none."""
    os.makedirs(B.root(), exist_ok=True)
    st = live_state()
    if st:
        return st, True
    fd = os.open(log_path(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        env = dict(os.environ)
        env["BOARD_ROOT"] = B.root()
        proc = subprocess.Popen([sys.executable, BOARD_PY, "serve"], stdin=subprocess.DEVNULL, stdout=fd,
                                stderr=fd, start_new_session=True, close_fds=True, cwd="/", env=env)
    finally:
        os.close(fd)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = B.read_json(state_path(), None)
        if isinstance(st, dict) and pid_alive(st.get("pid")) and port_open(st.get("port"), 0.2):
            return st, st.get("pid") != proc.pid
        if proc.poll() not in (None, 0):
            break
        time.sleep(0.1)
    raise B.Refused("сервер дошки не запустився: див. %s" % log_path())


def cmd_serve(a):
    return serve(getattr(a, "port", None))


def cmd_open(a):
    st, reused = ensure_running()
    with open(token_path(), encoding="ascii") as f:
        token = f.read().strip()
    url = "http://localhost:%d/?t=%s" % (st["port"], token)
    if not a.no_browser:
        try:
            r = subprocess.run(["open", url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as ex:
            raise B.Refused("браузер не відкрився: %s" % ex)
        if r.returncode != 0:
            raise B.Refused("браузер не відкрився: open вийшов з кодом %d" % r.returncode)
    if a.json:
        B.jout({"url": url, "port": st["port"], "pid": st["pid"], "reused": reused})
    else:
        B.out("board page: http://localhost:%d/ (%s)" % (st["port"], "already running" if reused else "started"))
    return 0
