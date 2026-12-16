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
    relay = {"answer": ("send",), "overturn": ("send",), "approve": ("started", "claim", "child", "send"),
             "final-approve": ("started", "claim", "child", "send"), "final-decide": ("send", "final"),
             "final-split": ("send", "final"), "final-changes": ("send", "final")}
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
        if it["kind"].startswith("final-"):
            m2 = re.search(r": [^:]+?: (.*)$", text, re.S) if it["kind"] in ("final-decide", "final-changes") else None
            it["value"] = mask(m2.group(1)) if m2 else ""
    items.sort(key=lambda x: x["ts"] or "", reverse=True)
    return items[:30]


# ---------------------------------------------------------------- secrets

_SECRET_RES = [
    (re.compile(r"-----BEGIN [A-Z0-9 ]+-----[\s\S]*?(?:-----END [A-Z0-9 ]+-----|$)"), None),
    (re.compile(r"(?i)\b((?:[a-z0-9_]*?)(?:api[_-]?key|token|secret|passwd|password|pwd|access[_-]?key|private[_-]?key)"
                r"[a-z0-9_]*)(\s*[:=]\s*|\s+is\s+)(\"[^\"]*\"|'[^']*'|[^\s,;]+)"), "kv"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|gh[ousr]_[A-Za-z0-9]{16,}|xox[abposr]-[A-Za-z0-9-]{8,}"
                r"|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}(?:\.[A-Za-z0-9_-]+)?)"), None),
    (re.compile(r"\b0x[0-9a-fA-F]{64}\b"), None),
]
_LONG_RUN = re.compile(r"(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_=-]{32,}")
_SHA_BEFORE = re.compile(r"(?i)(?:commit|sha|@)\s*[:=]?\s*$")


def _mask_local(text):
    """The contract's mask (section 1) for when board.py has none: likely secrets become •••."""
    s = str(text or "")
    for rx, kind in _SECRET_RES:
        if kind == "kv":
            s = rx.sub(lambda m: m.group(1) + m.group(2) + "•••", s)
        else:
            s = rx.sub("•••", s)

    def run(m):
        v = m.group(0)
        if not (re.search(r"\d", v) and re.search(r"[A-Za-z]", v)):
            return v
        if len(v) <= 40 and re.fullmatch(r"[0-9a-fA-F]+", v) and _SHA_BEFORE.search(s[max(0, m.start() - 12):m.start()]):
            return v
        return "•••"
    return _LONG_RUN.sub(run, s)


def mask(text):
    fn = getattr(B, "mask", None)
    if callable(fn):
        try:
            return fn(str(text or ""))
        except Exception:
            pass
    return _mask_local(text)


# ---------------------------------------------------------------- transcripts (contract section 5)

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
FIRST_READ = 256 * 1024       # the first read of a transcript: its last 256 KB
READ_CAP = 1024 * 1024        # most new bytes read per refresh; more than that: jump to the last 256 KB
SUBAGENTS_MAX = 200
SILENT_MIN = 10
AUTO_NEWER_S = 180
AUTO_LEN = 220
FIND_EVERY = 30.0


def projects_root():
    return os.path.expanduser(os.environ.get("BOARD_PROJECTS") or "~/.claude/projects")


def first_sentence(text):
    """Plain first sentence of an assistant message: markdown stripped, masked, at most 220 characters."""
    s = str(text or "")
    s = re.sub(r"```[\s\S]*?(```|$)", " ", s)
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"(?m)^\s{0,3}(#{1,6}\s+|>\s?|[-*+]\s+|\d+[.)]\s+)", "", s)
    s = re.sub(r"(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", s)
    s = re.sub(r"(?m)^\s*\|.*\|\s*$", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    m = re.match(r"(.+?[.!?…])(?=\s|$)", s)
    if m and len(m.group(1)) >= 12:
        s = m.group(1)
    s = mask(s)
    if len(s) > AUTO_LEN:
        s = s[:AUTO_LEN - 1].rstrip() + "…"
    return s


class Tail(object):
    """Incremental reader of one transcript: only bytes after the last offset, never the whole file."""

    def __init__(self, cc, path):
        self.cc, self.path = cc, path
        self.ident = None   # (dev, ino) of the file read so far
        self.off = 0
        self.skip = False   # the bytes at `off` are the middle of a line: drop up to the next newline
        self.auto = None    # {"text", "ts"} newest assistant text, not sidechain
        self.mtime = None
        self.sub_mtime = None
        self.error = None

    def refresh(self):
        st = os.stat(self.path)
        ident = (st.st_dev, st.st_ino)
        size = st.st_size
        if self.ident != ident or size < self.off:  # first read, a rotated or a shrunk file
            self.ident = ident
            self.off = max(0, size - FIRST_READ)
            self.skip = self.off > 0
        if size - self.off > READ_CAP:  # a burst too big to read: the newest part is what matters
            self.off = size - FIRST_READ
            self.skip = True
        self.mtime = st.st_mtime
        self.sub_mtime = self._subagents_mtime()
        if size <= self.off:
            return
        with open(self.path, "rb") as f:
            f.seek(self.off)
            data = f.read(min(size - self.off, READ_CAP))
        pos = 0
        if self.skip:
            i = data.find(b"\n")
            if i < 0:
                self.off += len(data)
                return
            pos = i + 1
            self.skip = False
        last = data.rfind(b"\n")
        if last < pos:  # only a partial last line: read it again when it is whole
            self.off += pos
            return
        self.off += last + 1
        for line in data[pos:last].split(b"\n"):
            self._line(line)

    def _line(self, line):
        if b'"assistant"' not in line or b'"text"' not in line:
            return
        try:
            r = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            return
        if not isinstance(r, dict) or r.get("type") != "assistant" or r.get("isSidechain"):
            return
        msg = r.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            return
        texts = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"
                 and isinstance(b.get("text"), str) and b.get("text").strip()]
        if not texts:
            return
        s = first_sentence(texts[-1])
        if s:
            self.auto = {"text": s, "ts": r.get("timestamp")}

    def _subagents_mtime(self):
        d = os.path.join(os.path.dirname(self.path), self.cc, "subagents")
        best = None
        try:
            with os.scandir(d) as it:
                for i, e in enumerate(it):
                    if i >= SUBAGENTS_MAX:
                        break
                    if e.name.endswith(".jsonl"):
                        try:
                            m = e.stat().st_mtime
                        except OSError:
                            continue
                        best = m if best is None or m > best else best
        except OSError:
            return None
        return best

    def snapshot(self):
        acts = [x for x in (self.mtime, self.sub_mtime) if x]
        return {"auto": dict(self.auto) if self.auto else None, "last_activity": max(acts) if acts else None,
                "error": self.error}


class Tailer(object):
    """Keeps the transcripts of registered children read in a background thread; the payload only takes a
    snapshot, so a slow or broken transcript never delays or breaks /api/digest."""

    def __init__(self, interval=None):
        self.lock = threading.Lock()
        self.tails = {}        # cc -> Tail
        self.paths = {}        # cc -> (path or None, found_at)
        self.snap = {}
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.interval = interval if interval is not None else float(os.environ.get("BOARD_TAIL_INTERVAL") or 2.0)
        self.active_until = 0.0

    def wanted(self):
        kids = B.read_json(B.p("children.json"), {}) or {}
        if not isinstance(kids, dict):
            return []
        open_slugs = {t.get("slug") for t in B.open_tasks()}
        out = [cc for cc, k in kids.items() if UUID_RE.match(str(cc)) and isinstance(k, dict) and k.get("task") in open_slugs]
        return sorted(out)[:100]

    def find(self, cc):
        path, at = self.paths.get(cc, (None, 0.0))
        if path and os.path.isfile(path):
            return path
        if not path and time.monotonic() - at < FIND_EVERY and cc in self.paths:
            return None
        found = None
        try:
            with os.scandir(projects_root()) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        cand = os.path.join(e.path, cc + ".jsonl")
                        if os.path.isfile(cand):
                            found = cand
                            break
        except OSError:
            found = None
        self.paths[cc] = (found, time.monotonic())
        return found

    def refresh_once(self):
        snap = {}
        for cc in self.wanted():
            path = self.find(cc)
            t = self.tails.get(cc)
            if not path:
                snap[cc] = dict(t.snapshot(), error="transcript not found") if t else \
                    {"auto": None, "last_activity": None, "error": "transcript not found"}
                continue
            if t is None or t.path != path:
                old = t
                t = Tail(cc, path)
                if old:
                    t.auto = old.auto
                self.tails[cc] = t
            try:
                t.refresh()
                t.error = None
            except FileNotFoundError:
                t.error = "transcript gone"
                self.paths.pop(cc, None)
            except Exception as ex:  # one bad transcript never stops the others
                t.error = "read failed: %s" % ex.__class__.__name__
            snap[cc] = t.snapshot()
        with self.lock:
            self.snap = snap

    def snapshot(self):
        self.active_until = time.monotonic() + 120
        self.wake.set()
        with self.lock:
            return dict(self.snap)

    def run(self):
        while not self.stop.is_set():
            if time.monotonic() < self.active_until:
                try:
                    self.refresh_once()
                except Exception:
                    pass
            self.wake.wait(self.interval)
            self.wake.clear()

    def start(self):
        threading.Thread(target=self.run, daemon=True, name="board-tailer").start()


TAILER = None


def tail_snapshot():
    return TAILER.snapshot() if TAILER is not None else {}


# ---------------------------------------------------------------- live rows and finals (contract sections 5, 6)

POINTS_TAIL = 512 * 1024
LIVE_POINTS = 5
TASK_POINTS = 200


def tail_jsonl(path, max_bytes=POINTS_TAIL):
    """Objects from the last `max_bytes` of a jsonl file (a partial first line is dropped)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = max(0, size - max_bytes)
            f.seek(start)
            data = f.read()
    except OSError:
        return []
    if start > 0:
        i = data.find(b"\n")
        data = data[i + 1:] if i >= 0 else b""
    out = []
    for line in data.split(b"\n"):
        if not line.strip():
            continue
        try:
            v = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            continue
        if isinstance(v, dict):
            out.append(v)
    return out


def _ts_epoch(s):
    if not s or not isinstance(s, str):
        return None
    s = s.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    t = B.parse_ts(s)
    if t is None and "." in s:  # 3.9 fromisoformat wants 3 or 6 fraction digits
        t = B.parse_ts(re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], s))
    return t.timestamp() if t else None


def _iso(epoch):
    if epoch is None:
        return None
    return B._dt.datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")


def clean_point(r):
    return {"kind": str(r.get("kind") or "found"), "text": mask(r.get("text") or ""), "ts": r.get("ts"),
            "who": B.short(r.get("who")) if r.get("who") else None, "auto": False}


def stage_step(stages):
    """(clean stages, step {n, total, name} or None)."""
    if not isinstance(stages, list) or not stages:
        return [], None
    st = [{"name": mask(s.get("name") or ""), "started": s.get("started"), "done": s.get("done")}
          for s in stages if isinstance(s, dict)]
    if not st:
        return [], None
    cur = next((i for i, s in enumerate(st) if not s.get("done")), None)
    if cur is None:
        return st, {"n": len(st), "total": len(st), "name": st[-1]["name"], "all_done": True}
    return st, {"n": cur + 1, "total": len(st), "name": st[cur]["name"], "all_done": False}


LIVE_ORDER = ("waiting", "failed", "silent", "working", "review", "idle")


def chunk_live_state(status, waiting_q, activity, now_s):
    """waiting > failed > silent > working > review > idle (contract section 5). Returns (state, silent_min)."""
    quiet = None if activity is None else max(0.0, now_s - activity) / 60.0
    if waiting_q:
        return "waiting", None
    if status == "failed":
        return "failed", None
    if status == "in_progress" and (quiet is None or quiet >= SILENT_MIN):
        return "silent", (int(quiet) if quiet is not None else None)
    if status == "in_progress" or (status not in ("done", "failed") and quiet is not None and quiet < SILENT_MIN):
        return "working", None
    if status == "review":
        return "review", None
    return "idle", None


def children_by_chunk():
    kids = B.read_json(B.p("children.json"), {}) or {}
    out = {}
    if isinstance(kids, dict):
        for cc, k in kids.items():
            if not isinstance(k, dict) or not UUID_RE.match(str(cc)):
                continue
            key = (k.get("task"), k.get("chunk"))
            prev = out.get(key)
            if prev is None or str(k.get("registered") or "") >= str(prev[1].get("registered") or ""):
                out[key] = (cc, k)
    return out


def live_rows(task, chunks, decisions, points, tails, kids, now_s, all_points=False, include_done=False):
    slug = task["slug"]
    waiting = {}
    for d in decisions:
        if d.get("status") == "waiting-owner" and d.get("chunk") not in waiting:
            waiting[d.get("chunk")] = d.get("id")
    by_chunk = {}
    for r in points:
        by_chunk.setdefault(r.get("chunk"), []).append(r)
    rows = []
    for c in chunks:
        cid = c.get("id")
        status = c.get("status")
        if not c.get("owner") and not include_done:
            continue
        if status == "done" and not include_done:
            continue
        kid = kids.get((slug, cid))
        tail = None
        if kid and (not c.get("owner") or kid[1].get("session") == c.get("owner")):
            tail = tails.get(kid[0])
        pts = sorted(by_chunk.get(cid, []), key=lambda r: str(r.get("ts") or ""), reverse=True)
        clean = [clean_point(r) for r in pts[:TASK_POINTS if all_points else LIVE_POINTS]]
        stages, step = stage_step(c.get("stages"))
        acts = [x for x in (_ts_epoch(c.get("updated")), _ts_epoch(pts[0].get("ts")) if pts else None,
                            tail.get("last_activity") if tail else None) if x]
        activity = max(acts) if acts else None
        state, silent_min = chunk_live_state(status, waiting.get(cid), activity, now_s)
        if status == "done":
            state = "done"
        latest = dict(clean[0]) if clean else None
        auto = tail.get("auto") if tail else None
        if auto and auto.get("text"):
            a_ts = _ts_epoch(auto.get("ts"))
            p_ts = _ts_epoch(latest.get("ts")) if latest else None
            if a_ts and (p_ts is None or a_ts - p_ts >= AUTO_NEWER_S):
                latest = {"kind": "says", "text": auto["text"], "ts": _iso(a_ts), "auto": True}
        rows.append({"task": slug, "chunk": cid, "subject": c.get("subject") or cid, "folder": folder_name(task.get("folder")),
                     "status": status, "state": state, "silent_min": silent_min,
                     "last_activity": _iso(activity), "stages": stages, "step": step, "points": clean,
                     "latest": latest, "waiting_qid": waiting.get(cid), "owner": B.short(c.get("owner")),
                     "transcript": bool(tail and not tail.get("error"))})
    return rows


def _final_view(slug):
    fn = getattr(B, "final_view", None)
    if not callable(fn):
        return None
    return fn(slug)


def final_summary(task, fv):
    srcs = fv.get("sources") or {}
    return {"task": task["slug"], "title": task.get("title") or task["slug"], "folder": folder_name(task.get("folder")),
            "state": fv.get("state"), "version": fv.get("version"), "goal": mask(fv.get("goal") or ""),
            "n_sources": fv.get("n_sources", len(srcs) if isinstance(srcs, (dict, list)) else 0),
            "n_expected": fv.get("n_expected"), "missing": _missing(fv),
            "merged_count": fv.get("merged_count") or 0,
            "conflicts_open": fv.get("conflicts_open",
                                     sum(1 for x in (fv.get("conflicts") or []) if isinstance(x, dict) and not x.get("decision"))),
            "stale": _stale(fv), "label": mask(fv.get("label") or ""), "ts": fv.get("ts")}


def _missing(fv):
    out = []
    for x in fv.get("missing") or []:
        out.append(mask(x.get("subject") or x.get("chunk") or "") if isinstance(x, dict) else mask(x))
    return out


def _stale(fv):
    v = fv.get("stale")
    if isinstance(v, list):
        return "; ".join(mask(x) for x in v if x) or None
    return mask(v) if v else None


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
    live, finals = [], []
    try:
        tails, kids, now_s = tail_snapshot(), children_by_chunk(), time.time()
        for t in B.open_tasks():
            slug = t["slug"]
            try:
                live += live_rows(t, B.load_chunks(slug), B.load_decisions(slug),
                                  tail_jsonl(os.path.join(B.tdir(slug), "points.jsonl")), tails, kids, now_s)
            except Exception as ex:  # one torn task file must not hide the rest
                log_error("live %s: %r" % (slug, ex))
            try:
                fv = _final_view(slug)
                if fv:
                    finals.append(final_summary(t, fv))
            except Exception as ex:
                log_error("final_view %s: %r" % (slug, ex))
                finals.append({"task": slug, "title": t.get("title") or slug, "folder": folder_name(t.get("folder")),
                               "state": "error", "error": "фінальний бриф не прочитався"})
    except Exception as ex:
        log_error("live block: %r" % ex)
    rank = {s: i for i, s in enumerate(LIVE_ORDER)}
    live.sort(key=lambda r: (r["task"], rank.get(r["state"], 9)))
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
        "live": live,
        "finals": finals,
    }


ERRLOG = None


def log_error(msg):
    if ERRLOG is not None:
        ERRLOG.write(msg)


def brief_text(slug, cid, limit=64 * 1024):
    try:
        with open(os.path.join(B.tdir(slug), "briefs", cid + ".md"), "rb") as f:
            data = f.read(limit + 1)
    except OSError:
        return None
    s = data[:limit].decode("utf-8", "replace")
    return mask(s) + ("\n…" if len(data) > limit else "")


def _point_sources(fv, brief_pts, subjects):
    """final points with `sources:[{id, chunk, subject, text}]` (the originals, side by side)."""
    out = []
    for i, pt in enumerate(fv.get("points") or []):
        if not isinstance(pt, dict):
            continue
        q = dict(pt)
        q["text"] = mask(q.get("text") or "")
        if q.get("dropped_detail"):
            q["dropped_detail"] = mask(q["dropped_detail"])
        if isinstance(q.get("sources"), list):
            q["sources"] = [dict(x, text=mask(x.get("text") or ""), subject=x.get("subject") or subjects.get(x.get("chunk"), x.get("chunk")))
                            for x in q["sources"] if isinstance(x, dict)]
            q.setdefault("n", i + 1)
            out.append(q)
            continue
        srcs = []
        for pid in q.get("from") or []:
            pid = str(pid)
            cid = pid.split("/")[0]
            srcs.append({"id": pid, "chunk": cid, "subject": subjects.get(cid, cid),
                         "text": mask(brief_pts.get(pid, ""))})
        q["sources"] = srcs
        q.setdefault("n", i + 1)
        out.append(q)
    return out


def task_view(slug):
    """GET /api/task: the task, its final brief with sources, its briefs and every lane."""
    slug = B.check_name("task", slug)
    t = B.read_json(os.path.join(B.tdir(slug), "task.json"), None)
    if not isinstance(t, dict):
        raise B.Bad("no task %s" % slug)
    chunks = B.load_chunks(slug)
    subjects = {c.get("id"): c.get("subject") or c.get("id") for c in chunks}
    briefs, brief_pts = [], {}
    parse = getattr(B, "parse_brief", None)
    for c in chunks:
        cid = c.get("id")
        if not cid or not B.SLUG_RE.match(str(cid)):
            continue
        text = brief_text(slug, cid)
        if text is None:
            continue
        parsed = None
        if callable(parse):
            try:
                parsed = parse(text, cid)
            except Exception:
                parsed = None
        pts = []
        if isinstance(parsed, dict):
            for pt in parsed.get("points") or []:
                if pt.get("section") == "goal":
                    continue
                pid = str(pt.get("id") or "")
                if not pid.startswith(cid + "/"):
                    pid = "%s/%s" % (cid, pid)
                pts.append({"id": pid, "section": pt.get("section"), "text": mask(pt.get("text") or "")})
                brief_pts[pid] = pt.get("text") or ""
            if parsed.get("goal"):
                brief_pts["%s/goal" % cid] = parsed.get("goal")
        briefs.append({"chunk": cid, "subject": subjects.get(cid), "text": text, "status": c.get("status"),
                       "version": c.get("brief_version"), "ts": c.get("brief_ts") or c.get("updated"),
                       "structured": bool(parsed and parsed.get("structured")),
                       "goal": mask(parsed.get("goal") or "") if isinstance(parsed, dict) else "", "points": pts})
    fv = None
    try:
        fv = _final_view(slug)
    except Exception as ex:
        log_error("final_view %s: %r" % (slug, ex))
        fv = {"state": "error", "error": "фінальний бриф не прочитався"}
    final = None
    if fv:
        final = dict(fv)
        final["goal"] = mask(final.get("goal") or "")
        final["points"] = _point_sources(fv, brief_pts, subjects)
        final["conflicts"] = [dict(c, title=mask(c.get("title") or ""), why=mask(c.get("why") or ""),
                                   claims=[dict(x, text=mask(x.get("text") or ""),
                                                chunk=str(x.get("from") or "").split("/")[0],
                                                subject=subjects.get(str(x.get("from") or "").split("/")[0]))
                                           for x in c.get("claims") or [] if isinstance(x, dict)])
                              for c in fv.get("conflicts") or [] if isinstance(c, dict)]
        final["changes"] = [mask(x) for x in fv.get("changes") or []]
        final["asked"] = [dict(x, text=mask(x.get("text") or "")) for x in fv.get("asked") or [] if isinstance(x, dict)]
        final["summary"] = final_summary(t, fv)
        final["missing"] = final["summary"]["missing"]
        final["stale"] = final["summary"]["stale"]
        final["label"] = final["summary"]["label"]
        final["goals"] = [dict(g, text=mask(g.get("text") or "")) for g in fv.get("goals") or [] if isinstance(g, dict)]
        final["goal_dropped"] = mask(fv.get("goal_dropped")) if fv.get("goal_dropped") else None
        final["extra"] = [{"chunk": x.get("chunk"), "subject": x.get("subject") or subjects.get(x.get("chunk"), x.get("chunk")),
                           "heading": mask(x.get("heading") or ""), "text": mask(x.get("text") or "")}
                          for x in fv.get("extra") or [] if isinstance(x, dict)]
    lanes = live_rows(t, chunks, B.load_decisions(slug), tail_jsonl(os.path.join(B.tdir(slug), "points.jsonl")),
                      tail_snapshot(), children_by_chunk(), time.time(), all_points=True, include_done=True)
    return {"task": {"slug": slug, "title": t.get("title") or slug, "folder": t.get("folder") or "",
                     "folder_name": folder_name(t.get("folder")), "words": mask(t.get("owner_words") or ""),
                     "created": t.get("created"), "status": t.get("status")},
            "final": final, "briefs": briefs, "lanes": lanes,
            "chunks": [{"id": c.get("id"), "subject": c.get("subject"), "status": c.get("status")} for c in chunks],
            "now_ms": int(time.time() * 1000)}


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
        nf = body.get("no_final")
        if nf is not None and (not isinstance(nf, str) or not nf.strip() or len(nf) > MAX_TEXT):
            raise B.Bad("no_final needs the reason as text")
        lines, mutated = run_cmd(B.cmd_approve, argparse.Namespace(slug=slug, id=None if every else cid, all=every,
                                                                   no_final=nf), main_sid or PAGE_ID)
        done = [l.split(":")[0].split("/")[-1] for l in lines if l.endswith(": approved")]
        if done:
            thread = "page:approve:%s" % ",".join(done)
            note = "Схвалено з дошки: %s, частини %s. Запусти їх." % (slug, ", ".join(done))
    elif kind.startswith("final-"):
        lines, thread, note = final_action(kind[6:], slug, body, main_sid or PAGE_ID)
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
    after = None
    if kind.startswith("final-"):
        try:
            fv2 = _final_view(slug) or {}
            after = {"version": fv2.get("version"), "state": fv2.get("state")}
        except Exception:
            after = None
    return {"ok": True, "board": lines, "inbox": inbox, "final": after, "main": B.short(main_sid) if main_sid else None,
            "folder": folder_name((B.read_json(os.path.join(B.tdir(slug), "task.json"), {}) or {}).get("folder"))}


class VersionConflict(Exception):
    """The owner acted on a version of the final brief that is no longer current: 409 with the current one."""

    def __init__(self, seen, fv):
        self.seen = seen
        self.version = (fv or {}).get("version")
        self.state = (fv or {}).get("state")
        Exception.__init__(self, "Бриф змінився, поки ти читав: ти дивився версію %s, зараз версія %s. Нічого не записано; "
                                 "прочитай нову версію." % (seen, self.version))


def _version(body, allow_null=False):
    """The version of the final brief the owner had on screen: required; null only while there is none (draft)."""
    if "version" not in body:
        raise B.Bad("потрібна версія брифу, яку ти бачив")
    v = body.get("version")
    if v is None and allow_null:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise B.Bad("потрібна версія брифу (число)")
    return v


def _seen_or_409(body, fv, allow_null=False):
    v = _version(body, allow_null)
    if v != fv.get("version"):
        raise VersionConflict(v, fv)
    return v


def _cmd_or_409(action, slug, as_id, seen, **kw):
    try:
        return _final_cmd(action, slug, as_id, version=seen, **kw)
    except B.Refused as ex:
        if ex.__class__.__name__ == "VersionMismatch":
            raise VersionConflict(seen, _final_view(slug))
        raise


def _final_cmd(action, slug, as_id, **kw):
    fn = getattr(B, "cmd_final", None)
    if not callable(fn):
        raise B.Refused("ця дошка ще не знає фінальних брифів (board.py без `final`)")
    ns = argparse.Namespace(action=action, slug=slug, json=False, file=None, version=None, text=None, id=None, n=None)
    for k, v in kw.items():
        setattr(ns, k, v)
    return run_cmd(fn, ns, as_id)


def final_action(what, slug, body, as_id):
    """One of approve / decide / split / changes on the final brief, through board.py's `final` command."""
    fv = _final_view(slug)
    if not fv:
        raise B.Refused("у задачі %s немає фінального брифу" % slug)
    if what == "approve":
        v = _version(body)
        if v != fv.get("version"):
            raise VersionConflict(v, fv)
        try:
            lines, _ = _final_cmd("approve", slug, as_id, version=v)
        except B.Refused as ex:
            fv2 = _final_view(slug) or {}
            if fv2.get("version") != v or ex.__class__.__name__ == "VersionMismatch":
                raise VersionConflict(v, fv2)
            raise
        return lines, "page:final-approve:v%d" % v, \
            "Фінальний бриф схвалено з дошки: %s, версія %d. Запусти схвалені частини." % (slug, v)
    if what == "decide":
        cid = body.get("id")
        if not isinstance(cid, str) or not re.match(r"^C\d{1,3}$", cid):
            raise B.Bad("bad conflict id: %r" % (cid,))
        text = _text(body)
        v = _seen_or_409(body, fv)
        lines, _ = _cmd_or_409("decide", slug, as_id, v, id=cid, text=text)
        return lines, "page:final-decide:%s" % cid, "Рішення з дошки: %s %s: %s" % (slug, cid, text)
    if what == "split":
        n = body.get("n")
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise B.Bad("bad point number: %r" % (n,))
        v = _version(body)
        if v != fv.get("version"):
            raise VersionConflict(v, fv)
        try:
            lines, _ = _final_cmd("split", slug, as_id, n=n, version=v)
        except B.Refused as ex:
            if ex.__class__.__name__ == "VersionMismatch":
                raise VersionConflict(v, _final_view(slug))
            raise
        return lines, "page:final-split:%d" % n, \
            "Роз'єднано з дошки: %s, пункт %d версії %d повернуто до оригіналів." % (slug, n, v)
    if what == "changes":
        text = _text(body)
        v = _seen_or_409(body, fv, allow_null=True)
        lines, _ = _cmd_or_409("changes", slug, as_id, v, text=text)
        return lines, "page:final-changes:%s" % (fv.get("version") or 0), \
            "Зміни до фінального брифу з дошки: %s: %s" % (slug, text)
    raise B.Bad("unknown final action")


# ---------------------------------------------------------------- HTTP

ROUTES_POST = {"/api/answer": "answer", "/api/approve": "approve", "/api/reviewed": "reviewed",
               "/api/overturn": "overturn", "/api/final/approve": "final-approve",
               "/api/final/decide": "final-decide", "/api/final/split": "final-split",
               "/api/final/changes": "final-changes"}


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
        if url.path == "/api/task":
            if set(q) != {"slug"} or len(q["slug"]) != 1:
                return self._send(404, "not found\n", "text/plain; charset=utf-8")
            try:
                return self.json_out(200, task_view(q["slug"][0]))
            except B.Bad as ex:
                return self.json_out(404, {"error": str(ex)})
            except Exception as ex:
                self.server.log.write("task view failed: %r" % ex)
                return self.json_out(500, {"error": "задача не прочиталась: %s" % ex.__class__.__name__})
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
        except VersionConflict as ex:
            return self.json_out(409, {"ok": False, "error": str(ex), "kind": "version", "version": ex.version,
                                       "seen": ex.seen, "state": ex.state})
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
        global TAILER, ERRLOG
        ERRLOG = log
        TAILER = Tailer()
        TAILER.start()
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
            if TAILER is not None:
                TAILER.stop.set()
                TAILER.wake.set()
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
