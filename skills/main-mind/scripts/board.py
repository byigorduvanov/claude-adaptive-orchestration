#!/usr/bin/env python3
"""Board: files shared by the main mind and its orchestrator children.

Contract: board-spec.md in the owner's plan folder (not published; `board --help` and the skill `main-mind` describe every command)
Root: ~/.claude/board/ (env BOARD_ROOT overrides). Stdlib only.
Exit codes: 0 ok, 1 "no" for child whoami/is, 2 bad input, 3 refused.
"""
import argparse
import datetime as _dt
import fcntl
import html
import json
import os
import re
import sys
import tempfile
import time

CHUNK_STATUSES = ["pending", "briefed", "approved", "in_progress", "blocked", "review", "done", "failed"]
DECISION_STATUSES = ["auto-closed", "waiting-owner", "answered", "overturned"]
CLOSED_CHUNK = ("done", "failed")
TASK_STATUSES = ("open", "done", "stopped")
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
LOCK_TIMEOUT = 10.0


class Bad(Exception):
    code = 2


class Refused(Exception):
    code = 3


# ---------------------------------------------------------------- basics

def root():
    return os.path.expanduser(os.environ.get("BOARD_ROOT") or "~/.claude/board")


def p(*parts):
    return os.path.join(root(), *parts)


def now():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def parse_ts(s):
    try:
        t = _dt.datetime.fromisoformat(s)
        if t.tzinfo is None:
            t = t.astimezone()
        return t
    except Exception:
        return None


def check_name(kind, v):
    if not v or not SLUG_RE.match(v) or ".." in v:
        raise Bad("bad %s: %r (letters, digits, . _ - only)" % (kind, v))
    return v


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except ValueError:
        return default


class Raw(str):
    """A jsonl line that does not parse to an object (a torn write): kept verbatim when the file is rewritten."""


def read_jsonl(path, keep_bad=False):
    """Objects of a jsonl file; an unparsable line is skipped, or kept as Raw when keep_bad (for a rewrite)."""
    out = []
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    v = json.loads(s)
                except ValueError:
                    v = None
                if isinstance(v, dict):
                    out.append(v)
                elif keep_bad:
                    out.append(Raw(line.rstrip("\r\n")))
    except FileNotFoundError:
        pass
    return out


def atomic_write(path, text):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-", suffix=".part")
    try:
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path, obj):
    atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=1) + "\n")


def write_jsonl(path, rows):
    atomic_write(path, "".join((r if isinstance(r, Raw) else json.dumps(r, ensure_ascii=False)) + "\n" for r in rows))


def append_jsonl(path, row):
    """Append one record; after a torn last line (no trailing newline) it starts on a fresh line."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "ab") as f:
        lead = b""
        if f.tell() > 0:
            with open(path, "rb") as r:
                r.seek(-1, os.SEEK_END)
                if r.read(1) != b"\n":
                    lead = b"\n"
        f.write(lead + (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))


class Lock(object):
    """flock on <root>/.lock; refused (exit 3) when busy for 10 s."""

    def __enter__(self):
        os.makedirs(root(), exist_ok=True)
        self.f = open(p(".lock"), "a+")
        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except (BlockingIOError, PermissionError):
                if time.monotonic() >= deadline:
                    self.f.close()
                    raise Refused("board lock busy for %d s" % LOCK_TIMEOUT)
                time.sleep(0.02)

    def __exit__(self, *a):
        try:
            fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
        finally:
            self.f.close()


# ---------------------------------------------------------------- identity

ARGS = None  # parsed args, set in main()


def me(required=True):
    v = getattr(ARGS, "as_id", None) or os.environ.get("CLAUDE_CODE_HOST_SESSION_ID")
    if not v and required:
        raise Bad("no identity: CLAUDE_CODE_HOST_SESSION_ID is not set (or pass --as <id>)")
    return v


def my_cc(required=True):
    v = getattr(ARGS, "cc_id", None) or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not v and required:
        raise Bad("no cc session id: CLAUDE_CODE_SESSION_ID is not set (or pass --cc <uuid>)")
    return v


def who():
    return me(required=False) or "?"


def short(sid):
    if not sid:
        return "—"
    s = str(sid)
    if s.startswith("local_"):
        s = s[6:]
    return s[:8]


# ---------------------------------------------------------------- task data

def tdir(slug):
    return p("tasks", slug)


def load_task(slug):
    check_name("task", slug)
    t = read_json(os.path.join(tdir(slug), "task.json"), None)
    if t is None:
        raise Bad("no task %s" % slug)
    return t


def load_chunks(slug):
    return read_json(os.path.join(tdir(slug), "chunks.json"), [])


def save_chunks(slug, chunks):
    write_json(os.path.join(tdir(slug), "chunks.json"), chunks)


def find_chunk(chunks, cid):
    for c in chunks:
        if c.get("id") == cid:
            return c
    raise Bad("no chunk %s" % cid)


def add_event(slug, kind, text, who_=None):
    append_jsonl(os.path.join(tdir(slug), "events.jsonl"),
                 {"ts": now(), "who": who_ or who(), "kind": kind, "text": text})


def all_tasks():
    out = []
    try:
        names = sorted(os.listdir(p("tasks")))
    except FileNotFoundError:
        return out
    for n in names:
        t = read_json(p("tasks", n, "task.json"), None)
        if isinstance(t, dict):
            out.append(t)
    return out


def open_tasks():
    return [t for t in all_tasks() if t.get("status") == "open"]


def csv(v):
    if not v:
        return []
    return [x.strip() for x in v.split(",") if x.strip()]


def out(line=""):
    sys.stdout.write(line + "\n")


def jout(obj):
    out(json.dumps(obj, ensure_ascii=False, indent=1))


# ---------------------------------------------------------------- commands

# ---------------------------------------------------------------- main minds (one per folder, 2026-12-15)
# mains.json: {"folders": {<real path>: {"session", "cc_session", "since"}}}: the main mind of each work folder.
# main.json (the single main of the first version) stays as the default: the main of every folder without its own.

def norm_folder(path):
    return os.path.realpath(os.path.expanduser(str(path))).rstrip("/") or "/"


def _fkey(path):
    return norm_folder(path).lower()  # this filesystem is case-insensitive


def load_mains():
    d = read_json(p("mains.json"), {}) or {}
    f = d.get("folders") if isinstance(d, dict) else None
    return {k: v for k, v in f.items() if isinstance(v, dict) and v.get("session")} if isinstance(f, dict) else {}


def default_main():
    m = read_json(p("main.json"), None)
    return m if isinstance(m, dict) and m.get("session") else None


def main_for_folder(folder):
    """(entry, folder key or None for the default main); the deepest folder main at or above `folder` wins."""
    if folder:
        want = _fkey(folder)
        best = None
        for k, v in load_mains().items():
            kk = _fkey(k)
            if want == kk or want.startswith(kk.rstrip("/") + "/"):
                if best is None or len(kk) > len(_fkey(best[1])):
                    best = (v, k)
        if best:
            return best
    return default_main(), None


def main_for_task(slug):
    t = read_json(os.path.join(tdir(slug), "task.json"), {}) or {}
    return main_for_folder(t.get("folder"))[0]


def is_main_of(sid, slug):
    m = main_for_task(slug)
    return bool(sid and m and m.get("session") == sid)


def my_folders(sid):
    """Folders this session is the main mind of; None when it is the default main (it sees everything)."""
    if not sid:
        return []
    d = default_main()
    if d and d.get("session") == sid:
        return None
    return [k for k, v in load_mains().items() if v.get("session") == sid]


def in_folders(folder, folders):
    """True when `folder` belongs to one of these folder mains: its deepest main (the one with the rights) is theirs."""
    if folders is None:
        return True
    if not folder:
        return False
    key = main_for_folder(folder)[1]
    return bool(key) and _fkey(key) in {_fkey(k) for k in folders}


def _main_lines(m, folder=None):
    if folder:
        out("folder: %s" % folder)
    out("main: %s" % m.get("session"))
    out("cc_session: %s" % m.get("cc_session"))
    out("since: %s" % m.get("since"))


def cmd_main(a):
    folder = norm_folder(a.folder) if getattr(a, "folder", None) else None
    if a.action == "set":
        sid = me()
        cc = my_cc()
        entry = {"session": sid, "cc_session": cc, "since": now()}
        if folder and not os.path.isdir(folder):
            raise Bad("main set --folder: %s is not a folder (give the full path of the work folder)" % folder)
        with Lock():
            if folder:
                mains = load_mains()
                have = next((k for k in mains if _fkey(k) == _fkey(folder)), None)
                if have and mains[have].get("session") != sid and not a.takeover:
                    raise Refused("folder %s already has a main mind: %s since %s. Pass --takeover only when that "
                                  "session is gone or archived, or the owner said to take over"
                                  % (have, mains[have].get("session"), mains[have].get("since")))
                if have:
                    del mains[have]
                mains[folder] = entry
                write_json(p("mains.json"), {"folders": mains})
            else:
                write_json(p("main.json"), entry)
        if folder:
            out("folder: %s" % folder)
        out("main: %s" % sid)
        out("cc_session: %s" % cc)
        return 0, False
    if a.action == "clear":
        with Lock():
            if folder:
                mains = load_mains()
                have = next((k for k in mains if _fkey(k) == _fkey(folder)), None)
                if not have:
                    raise Refused("folder %s has no main mind" % folder)
                del mains[have]
                write_json(p("mains.json"), {"folders": mains})
                out("main cleared: %s" % have)
            elif a.default:
                if os.path.exists(p("main.json")):
                    os.remove(p("main.json"))
                out("default main cleared")
            else:
                raise Bad("main clear needs --folder <path> or --default")
        return 0, False
    # show: one main (--folder, --task, or the caller's own task when it is a child), else every main
    one = None
    if getattr(a, "task", None):
        one = main_for_folder(load_task(check_name("task", a.task)).get("folder"))
    elif folder:
        one = main_for_folder(folder)
    else:
        cc = my_cc(required=False)
        kid = (read_json(p("children.json"), {}) or {}).get(cc) if cc else None
        if isinstance(kid, dict) and kid.get("task"):
            t = read_json(os.path.join(tdir(str(kid["task"])), "task.json"), None)
            if isinstance(t, dict):
                one = main_for_folder(t.get("folder"))
    mains = load_mains()
    d = default_main()
    if one is not None:
        m, key = one
        if not m:
            out("main: not set")
            return 0, False
        asked = bool(getattr(a, "task", None) or folder)
        if a.json:
            jout(dict(m, folder=key) if key else (dict(m, default=True) if asked else m))
        else:
            if asked and not key:
                out("no main of its own for this folder; the default main covers it:")
            _main_lines(m, key)
        return 0, False
    if not d and not mains:
        out("main: not set")
        return 0, False
    if a.json:
        jout(dict(d or {}, folders=mains) if mains else d)
        return 0, False
    if d:
        _main_lines(d)
        if mains:
            out("(default: the main of every folder without its own)")
    for k in sorted(mains):
        if d or k != sorted(mains)[0]:
            out("")
        _main_lines(mains[k], k)
    return 0, False


def cmd_task(a):
    if a.action == "new":
        slug = check_name("task", a.slug)
        if not a.title or not a.folder or a.words is None:
            raise Bad("task new needs --title, --folder and --words")
        with Lock():
            if os.path.exists(os.path.join(tdir(slug), "task.json")):
                raise Refused("task %s already exists" % slug)
            m = main_for_folder(a.folder)[0] or {}
            t = {"slug": slug, "title": a.title, "folder": os.path.expanduser(a.folder),
                 "owner_words": a.words, "status": "open", "created": now(),
                 "main_session": m.get("session") or me(required=False)}
            os.makedirs(os.path.join(tdir(slug), "briefs"), exist_ok=True)
            write_json(os.path.join(tdir(slug), "task.json"), t)
            save_chunks(slug, [])
            add_event(slug, "task", "task created: %s" % a.title)
        out("task %s: open" % slug)
        return 0, True
    if a.action == "list":
        ts = all_tasks()
        if a.json:
            jout(ts)
            return 0, False
        if not ts:
            out("no tasks")
        for t in ts:
            out("%s [%s] %s — %s" % (t.get("slug"), t.get("status"), t.get("title"), t.get("folder")))
        return 0, False
    if a.action == "show":
        t = load_task(a.slug)
        chunks = load_chunks(a.slug)
        if a.json:
            jout({"task": t, "chunks": chunks})
            return 0, False
        out("task: %s [%s]" % (t["slug"], t.get("status")))
        out("title: %s" % t.get("title"))
        out("folder: %s" % t.get("folder"))
        out("owner words: %s" % t.get("owner_words"))
        out("created: %s" % t.get("created"))
        for c in chunks:
            out("chunk %s [%s] owner=%s: %s" % (c["id"], c["status"], c.get("owner") or "-", c.get("subject")))
        return 0, False
    if a.action == "close":
        st = a.status or "done"
        if st not in ("done", "stopped"):
            raise Bad("task status must be done or stopped, not %r" % st)
        with Lock():
            t = load_task(a.slug)
            t["status"] = st
            t["closed"] = now()
            write_json(os.path.join(tdir(a.slug), "task.json"), t)
            add_event(a.slug, "task", "task closed: %s" % st)
        out("task %s: %s" % (a.slug, st))
        return 0, True
    raise Bad("unknown task action")


def _claim(slug, chunks, c, sid):
    owner = c.get("owner")
    if owner and owner != sid:
        raise Refused("chunk %s/%s is owned by %s" % (slug, c["id"], owner))
    if owner == sid:
        return False
    c["owner"] = sid
    c["updated"] = now()
    add_event(slug, "claim", "chunk %s claimed by %s" % (c["id"], sid), sid)
    return True


def cmd_chunk(a):
    slug = check_name("task", a.slug)
    cid = check_name("chunk", a.id)
    if a.action == "add":
        if not a.subject:
            raise Bad("chunk add needs --subject")
        files = csv(a.files)
        with Lock():
            load_task(slug)
            chunks = load_chunks(slug)
            if any(c.get("id") == cid for c in chunks):
                raise Refused("chunk %s already exists in %s" % (cid, slug))
            for c in chunks:
                if c.get("status") in CLOSED_CHUNK:
                    continue
                both = sorted(set(files) & set(c.get("files") or []))
                if both:
                    raise Refused("file %s is already in open chunk %s" % (both[0], c["id"]))
            chunks.append({"id": cid, "subject": a.subject, "description": a.description or "",
                           "files": files, "owner": None, "status": "pending",
                           "blockedBy": csv(a.blocked_by), "proof": "", "updated": now()})
            save_chunks(slug, chunks)
            add_event(slug, "chunk", "chunk %s added: %s" % (cid, a.subject))
        out("chunk %s/%s: pending" % (slug, cid))
        return 0, True
    if a.action == "claim":
        sid = me()
        with Lock():
            load_task(slug)
            chunks = load_chunks(slug)
            c = find_chunk(chunks, cid)
            if _claim(slug, chunks, c, sid):
                save_chunks(slug, chunks)
                out("claimed %s/%s by %s" % (slug, cid, sid))
            else:
                out("already yours: %s/%s" % (slug, cid))
        return 0, True
    if a.action == "release":
        sid = me()
        with Lock():
            load_task(slug)
            chunks = load_chunks(slug)
            c = find_chunk(chunks, cid)
            owner = c.get("owner")
            by_main = False
            if owner and owner != sid:
                if not is_main_of(sid, slug):
                    raise Refused("chunk %s/%s is owned by %s, not you" % (slug, cid, owner))
                by_main = True
            if owner:
                c["owner"] = None
                c["updated"] = now()
                save_chunks(slug, chunks)
                if by_main:
                    add_event(slug, "release", "chunk %s released by the main mind %s (previous owner %s)"
                              % (cid, sid, owner), sid)
                else:
                    add_event(slug, "release", "chunk %s released by %s" % (cid, sid), sid)
        out("released %s/%s" % (slug, cid))
        return 0, True
    if a.action == "status":
        st = a.status
        if st not in CHUNK_STATUSES:
            raise Bad("bad chunk status %r (one of: %s)" % (st, ", ".join(CHUNK_STATUSES)))
        if st == "done" and not (a.proof or "").strip():
            raise Bad("status done needs --proof")
        with Lock():
            load_task(slug)
            chunks = load_chunks(slug)
            c = find_chunk(chunks, cid)
            if st == "approved" or (st == "in_progress" and c.get("status") in ("pending", "briefed")):
                # work starts only after the brief is approved, and only the main mind approves
                caller = me(required=False)
                if not is_main_of(caller, slug):
                    if st == "approved":
                        raise Refused("only the main mind sets approved (`board approve`, after the owner's yes)")
                    raise Refused("chunk %s/%s is %s: it starts after `board approve` (the owner's yes on the brief)"
                                  % (slug, cid, c.get("status")))
            c["status"] = st
            if a.proof:
                c["proof"] = a.proof
            c["updated"] = now()
            save_chunks(slug, chunks)
            add_event(slug, "status", "chunk %s → %s%s" % (cid, st, (": " + a.proof) if a.proof else ""))
        out("chunk %s/%s: %s" % (slug, cid, st))
        return 0, True
    raise Bad("unknown chunk action")


def cmd_brief(a):
    slug = check_name("task", a.slug)
    cid = check_name("chunk", a.id)
    bpath = os.path.join(tdir(slug), "briefs", cid + ".md")
    if a.show:
        load_task(slug)
        try:
            with open(bpath, encoding="utf-8") as f:
                sys.stdout.write(f.read())
        except FileNotFoundError:
            raise Bad("no brief for %s/%s" % (slug, cid))
        return 0, False
    if not a.file:
        raise Bad("brief needs --file <path> or --show")
    try:
        with open(os.path.expanduser(a.file), encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise Bad("cannot read %s: %s" % (a.file, e.strerror))
    if not text.strip():
        raise Bad("brief file is empty")
    with Lock():
        load_task(slug)
        chunks = load_chunks(slug)
        c = find_chunk(chunks, cid)
        atomic_write(bpath, text)
        c["status"] = "briefed"
        c["updated"] = now()
        save_chunks(slug, chunks)
        add_event(slug, "brief", "brief for chunk %s written" % cid)
    out("chunk %s/%s: briefed" % (slug, cid))
    return 0, True


def cmd_approve(a):
    slug = check_name("task", a.slug)
    if not a.all and not a.id:
        raise Bad("approve needs a chunk id or --all")
    done = []
    with Lock():
        load_task(slug)
        owner_main = main_for_task(slug)
        if owner_main and owner_main.get("session") != me(required=False):
            raise Refused("only the main mind of this task's folder approves (%s)" % owner_main.get("session"))
        chunks = load_chunks(slug)
        if a.all:
            targets = [c for c in chunks if c.get("status") == "briefed"]
        else:
            c = find_chunk(chunks, check_name("chunk", a.id))
            if c.get("status") != "briefed":
                raise Refused("chunk %s is %s, not briefed" % (c["id"], c.get("status")))
            targets = [c]
        for c in targets:
            c["status"] = "approved"
            c["updated"] = now()
            done.append(c["id"])
            add_event(slug, "approve", "brief for chunk %s approved" % c["id"])
        if done:
            save_chunks(slug, chunks)
    if not done:
        out("nothing to approve in %s" % slug)
    for cid in done:
        out("chunk %s/%s: approved" % (slug, cid))
    return 0, bool(done)


def load_decisions(slug, keep_bad=False):
    return read_jsonl(os.path.join(tdir(slug), "decisions.jsonl"), keep_bad)


def save_decisions(slug, rows):
    write_jsonl(os.path.join(tdir(slug), "decisions.jsonl"), rows)


def cmd_ask(a):
    slug = check_name("task", a.slug)
    cid = check_name("chunk", a.chunk)
    if not (a.question or "").strip():
        raise Bad("ask needs --question")
    if a.recommended is not None and not a.recommended.strip():
        raise Bad("--recommended must not be blank")
    if a.recommended is not None and not (a.why or "").strip():
        raise Bad("--recommended needs --why")
    opts = [o.strip() for o in (a.options or "").split("|") if o.strip()]
    auto = a.recommended is not None and not a.gate
    with Lock():
        load_task(slug)
        find_chunk(load_chunks(slug), cid)
        rows = load_decisions(slug)
        n = 0
        for r in rows:
            m = re.match(r"^Q(\d+)$", str(r.get("id", "")))
            if m:
                n = max(n, int(m.group(1)))
        qid = "Q%d" % (n + 1)
        ts = now()
        row = {"id": qid, "ts": ts, "chunk": cid, "from": who(), "question": a.question,
               "context": a.context or "", "options": opts, "recommended": a.recommended,
               "why": a.why or "", "gate": bool(a.gate),
               "status": "auto-closed" if auto else "waiting-owner",
               "answer": a.recommended if auto else None,
               "answered_ts": ts if auto else None, "reviewed": False}
        append_jsonl(os.path.join(tdir(slug), "decisions.jsonl"), row)
        add_event(slug, "ask", "%s %s (%s): %s" % (qid, row["status"], cid, a.question))
    out(qid)
    out("status: %s" % row["status"])
    return 0, True


def _update_decision(slug, qid, fn):
    with Lock():
        load_task(slug)
        rows = load_decisions(slug, keep_bad=True)
        for r in rows:
            if isinstance(r, dict) and r.get("id") == qid:
                fn(r)
                save_decisions(slug, rows)
                return r
        raise Bad("no decision %s in %s" % (qid, slug))


def cmd_answer(a):
    slug = check_name("task", a.slug)
    if not (a.text or "").strip():
        raise Bad("answer needs --text")

    def fn(r):
        if r.get("status") not in ("waiting-owner", "answered"):
            raise Refused("%s is %s: use overturn for an auto-closed one" % (r["id"], r.get("status")))
        r["status"] = "answered"
        r["answer"] = a.text
        r["answered_ts"] = now()
        r["reviewed"] = True
        add_event(slug, "answer", "%s answered: %s" % (r["id"], a.text))
    _update_decision(slug, a.qid, fn)
    out("%s: answered" % a.qid)
    return 0, True


def cmd_overturn(a):
    slug = check_name("task", a.slug)
    if not (a.text or "").strip():
        raise Bad("overturn needs --text")

    def fn(r):
        if r.get("status") not in ("auto-closed", "overturned"):
            raise Refused("%s is %s, only an auto-closed decision can be overturned" % (r["id"], r.get("status")))
        r["status"] = "overturned"
        r["answer"] = a.text
        r["answered_ts"] = now()
        r["reviewed"] = True
        add_event(slug, "overturn", "%s overturned: %s" % (r["id"], a.text))
    _update_decision(slug, a.qid, fn)
    out("%s: overturned" % a.qid)
    return 0, True


def cmd_reviewed(a):
    slug = check_name("task", a.slug)
    if not a.all and not a.qid:
        raise Bad("usage: board reviewed <slug> <qid>|--all")
    changed = []
    with Lock():
        load_task(slug)
        rows = load_decisions(slug, keep_bad=True)
        found = False
        for r in rows:
            if not isinstance(r, dict):
                continue
            if a.all or r.get("id") == a.qid:
                found = True
                if not r.get("reviewed"):
                    r["reviewed"] = True
                    changed.append(r["id"])
        if not a.all and not found:
            raise Bad("no decision %s in %s" % (a.qid, slug))
        if changed:
            save_decisions(slug, rows)
    out("reviewed: %s" % (", ".join(changed) if changed else "nothing new"))
    return 0, bool(changed)


def fmt_decision(r):
    s = "%s [%s] %s: %s" % (r.get("id"), r.get("status"), r.get("chunk"), r.get("question"))
    if r.get("answer") is not None:
        s += " → %s" % r.get("answer")
    if r.get("gate"):
        s += " (gate)"
    if r.get("status") == "auto-closed" and not r.get("reviewed"):
        s += " (unreviewed)"
    return s


def cmd_decisions(a):
    slug = check_name("task", a.slug)
    load_task(slug)
    rows = load_decisions(slug)
    if a.waiting:
        rows = [r for r in rows if r.get("status") == "waiting-owner"]
    if a.unreviewed:
        rows = [r for r in rows if r.get("status") == "auto-closed" and not r.get("reviewed")]
    if a.json:
        jout(rows)
        return 0, False
    if not rows:
        out("no decisions")
    for r in rows:
        out(fmt_decision(r))
    return 0, False


def cmd_report(a):
    slug = check_name("task", a.slug)
    cid = check_name("chunk", a.chunk)
    if a.status not in ("done", "failed", "blocked"):
        raise Bad("report status must be done, failed or blocked, not %r" % a.status)
    if not (a.result or "").strip():
        raise Bad("report needs --result")
    new_status = "review" if a.status == "done" else a.status
    with Lock():
        load_task(slug)
        chunks = load_chunks(slug)
        c = find_chunk(chunks, cid)
        append_jsonl(os.path.join(tdir(slug), "reports.jsonl"),
                     {"ts": now(), "chunk": cid, "status": a.status, "result": a.result,
                      "proof": a.proof or "", "files": csv(a.files)})
        c["status"] = new_status
        if a.proof:
            c["proof"] = a.proof
        c["updated"] = now()
        save_chunks(slug, chunks)
        add_event(slug, "report", "chunk %s reported %s: %s" % (cid, a.status, a.result))
    out("report %s/%s: %s" % (slug, cid, a.status))
    out("chunk %s/%s: %s" % (slug, cid, new_status))
    return 0, True


def inbox_path(sid):
    return p("inbox", check_name("session id", sid) + ".jsonl")


def cmd_send(a):
    to = check_name("session id", a.to)
    if not (a.text or "").strip():
        raise Bad("send needs --text")
    if a.task:
        check_name("task", a.task)
    with Lock():
        path = inbox_path(to)
        rows = read_jsonl(path)
        n = max([int(r.get("id", 0)) for r in rows if str(r.get("id", "")).isdigit()] + [0]) + 1
        append_jsonl(path, {"id": n, "ts": now(), "from": who(), "task": a.task, "thread": a.thread,
                            "text": a.text, "read": False})
        unread = sum(1 for r in rows if not r.get("read")) + 1
        if a.task and os.path.exists(os.path.join(tdir(a.task), "task.json")):
            add_event(a.task, "send", "message to %s: %s" % (to, a.text))
    out("board: inbox %d unread" % unread)
    return 0, bool(a.task)


def cmd_inbox(a):
    sid = me()
    path = inbox_path(sid)
    if a.peek:
        rows = [r for r in read_jsonl(path) if not r.get("read")]
    else:
        with Lock():
            allrows = read_jsonl(path, keep_bad=True)
            rows = [dict(r) for r in allrows if isinstance(r, dict) and not r.get("read")]
            if rows:
                for r in allrows:
                    if isinstance(r, dict):
                        r["read"] = True
                write_jsonl(path, allrows)
    if a.json:
        jout(rows)
        return 0, False
    if not rows:
        out("inbox: empty")
    for r in rows:
        tag = ""
        if r.get("task"):
            tag = " [%s%s]" % (r["task"], ("#" + str(r["thread"])) if r.get("thread") else "")
        out("%s from %s%s: %s" % (r.get("id"), r.get("from"), tag, r.get("text")))
    return 0, False


def cmd_event(a):
    slug = check_name("task", a.slug)
    if not a.kind or not (a.text or "").strip():
        raise Bad("event needs --kind and --text")
    with Lock():
        load_task(slug)
        add_event(slug, a.kind, a.text)
    out("event %s: %s" % (slug, a.kind))
    return 0, True


def cmd_child(a):
    if a.action == "register":
        slug = check_name("task", a.slug)
        cid = check_name("chunk", a.chunk)
        sid = me()
        cc = my_cc()
        with Lock():
            load_task(slug)
            chunks = load_chunks(slug)
            c = find_chunk(chunks, cid)
            if _claim(slug, chunks, c, sid):
                save_chunks(slug, chunks)
            kids = read_json(p("children.json"), None)
            if kids is None and os.path.exists(p("children.json")):
                # exists but does not parse: keep it for inspection, never overwrite other children
                os.replace(p("children.json"), p("children.json.corrupt-%d" % int(time.time())))
            if not isinstance(kids, dict):
                kids = {}
            kids[cc] = {"session": sid, "task": slug, "chunk": cid, "registered": now()}
            write_json(p("children.json"), kids)
            add_event(slug, "child", "child %s registered for chunk %s" % (sid, cid), sid)
        out("child %s: task %s chunk %s" % (sid, slug, cid))
        return 0, True
    kids = read_json(p("children.json"), {}) or {}
    if a.action == "whoami":
        cc = my_cc(required=False)
        k = kids.get(cc) if cc else None
        if not k:
            out("not a child")
            return 1, False
        if a.json:
            jout(k)
        else:
            out("task: %s" % k.get("task"))
            out("chunk: %s" % k.get("chunk"))
            out("session: %s" % k.get("session"))
        return 0, False
    if a.action == "is":
        return (0 if a.uuid in kids else 1), False
    raise Bad("unknown child action")


def roster_rows(slug=None):
    rows = []
    tasks = [load_task(slug)] if slug else open_tasks()
    for t in tasks:
        for c in load_chunks(t["slug"]):
            rows.append((t, c))
    return rows


def cmd_roster(a):
    rows = roster_rows(check_name("task", a.slug) if a.slug else None)
    if a.json:
        jout([{"task": t["slug"], "chunk": c["id"], "owner": c.get("owner"), "status": c["status"]}
              for t, c in rows])
        return 0, False
    if not rows:
        out("no chunks")
    for t, c in rows:
        out("%s / %s / %s / %s" % (t["slug"], c["id"], c.get("owner") or "-", c["status"]))
    return 0, False


def stalled_rows(minutes=30, folders=None):
    cutoff = _dt.datetime.now().astimezone() - _dt.timedelta(minutes=minutes)
    res = []
    for t in open_tasks():
        if not in_folders(t.get("folder"), folders):
            continue
        slug = t["slug"]
        events = read_jsonl(os.path.join(tdir(slug), "events.jsonl"))
        reports = read_jsonl(os.path.join(tdir(slug), "reports.jsonl"))
        for c in load_chunks(slug):
            if c.get("status") != "in_progress":
                continue
            owner = c.get("owner")
            last = parse_ts(c.get("updated") or "")
            stamps = [parse_ts(e.get("ts", "")) for e in events if owner and e.get("who") == owner]
            stamps += [parse_ts(r.get("ts", "")) for r in reports if r.get("chunk") == c["id"]]
            for s in stamps:
                if s and (last is None or s > last):
                    last = s
            if last is None or last < cutoff:
                res.append((t, c, last))
    return res


def cmd_stalled(a):
    rows = stalled_rows(a.minutes, None if a.all else (my_folders(me(required=False)) or None))
    if not rows:
        out("nothing stalled")
    for t, c, last in rows:
        out("%s / %s / %s / last %s" % (t["slug"], c["id"], c.get("owner") or "-",
                                        last.isoformat(timespec="seconds") if last else "never"))
    return 0, False


# ---------------------------------------------------------------- owner's view

STATUS_UA = {"pending": "чекає", "briefed": "бриф готовий", "approved": "затверджено",
             "in_progress": "в роботі", "blocked": "заблоковано", "review": "на перевірці",
             "done": "готово", "failed": "не вдалося"}
TITLES = ["Чекає на тебе", "Вирішено без тебе", "Хто що робить", "Довгі цілі", "Зупинились"]

# Long-running goals live in a separate registry (goal-loop/scripts/registry.py); read-only here.
GOAL_FINISHED = ("done", "stopped")
GOAL_WAITING = ("waiting-owner", "gate")
GOAL_STATUS_UA = {"running": "іде", "waiting-owner": "чекає на тебе", "gate": "стоїть на гейті (потрібне твоє «так»)",
                  "paused": "пауза", "done": "готово", "stopped": "зупинено"}


def goals_registry_path():
    return os.path.expanduser(os.environ.get("GOALS_REGISTRY") or "~/.claude/goals/registry.json")


def load_goals():
    """Unfinished goals as [(slug, record)], sorted by slug. Missing/empty/unparsable registry -> []."""
    try:
        with open(goals_registry_path(), encoding="utf-8") as f:
            reg = json.load(f)
    except Exception:
        return []
    if not isinstance(reg, dict):
        return []
    res = []
    for slug in sorted(reg, key=str):
        rec = reg[slug]
        if isinstance(rec, dict) and rec.get("status") not in GOAL_FINISHED:
            res.append((str(slug), rec))
    return res


def goal_line(slug, g):
    """Plain-text description from the fields the registry really has."""
    st = g.get("status")
    parts = ["%s" % slug]
    for label, key in (("папка", "folder"), ("етап", "stage"), ("прогрес", "progress"),
                       ("ритм", "cadence"), ("останній запуск", "updated"), ("примітка", "note")):
        if g.get(key):
            parts.append("%s: %s" % (label, g[key]))
    parts.insert(1, "статус: %s" % GOAL_STATUS_UA.get(st, st or "невідомо"))
    return " | ".join(parts)


def goal_waits_for(g):
    if g.get("note"):
        return str(g["note"])
    if g.get("stage"):
        return "%s (етап %s)" % ("гейт" if g.get("status") == "gate" else "відповідь у файлі цілі", g["stage"])
    return "гейт" if g.get("status") == "gate" else "відповідь на відкрите питання у файлі цілі"


def goal_waiting_line(slug, g):
    return "ціль %s: %s (файл цілі: %s)" % (slug, goal_waits_for(g), g.get("goal_file") or "не вказано")


def answer_line(qid, slug, multi):
    return ("%s %s: <відповідь>" % (slug, qid)) if multi else ("%s: <відповідь>" % qid)


def collect_view(events_limit, folders=None):
    """`folders`: only tasks and goals in these folders (a folder main's own view); None means everything."""
    tasks = [t for t in open_tasks() if in_folders(t.get("folder"), folders)]
    multi = len(tasks) > 1
    waiting, briefs, auto, work, events = [], [], [], [], []
    for t in tasks:
        slug = t["slug"]
        chunks = load_chunks(slug)
        for r in load_decisions(slug):
            if r.get("status") == "waiting-owner":
                waiting.append((t, r))
            elif r.get("status") == "auto-closed" and not r.get("reviewed"):
                auto.append((t, r))
        for c in chunks:
            if c.get("status") == "briefed":
                briefs.append((t, c))
            work.append((t, c))
        for e in read_jsonl(os.path.join(tdir(slug), "events.jsonl")):
            events.append((t, e))
    floor = _dt.datetime.min.replace(tzinfo=_dt.timezone.utc)
    order = sorted(range(len(events)), key=lambda i: (parse_ts(events[i][1].get("ts", "")) or floor, i),
                   reverse=True)
    events = [events[i] for i in order]
    goals = [(s, g) for s, g in load_goals() if in_folders(g.get("folder"), folders)]
    return {"goals": goals, "goals_waiting": [(s, g) for s, g in goals if g.get("status") in GOAL_WAITING],
            "tasks": tasks, "multi": multi, "waiting": waiting, "briefs": briefs, "auto": auto,
            "work": work, "stalled": stalled_rows(30, folders), "events": events[:events_limit]}


def hhmm(ts):
    t = parse_ts(ts or "")
    return t.strftime("%d.%m %H:%M") if t else (ts or "")


def digest_text(v):
    L = []
    L.append("## Чекає на тебе")
    if not v["waiting"] and not v["briefs"] and not v["goals_waiting"]:
        L.append("нічого")
    for t, r in v["waiting"]:
        s = "- %s (%s/%s): %s" % (r["id"], t["slug"], r.get("chunk"), r.get("question"))
        if r.get("options"):
            s += " Варіанти: %s." % " | ".join(r["options"])
        if r.get("recommended") is not None:
            s += " Рекомендую: %s (%s)." % (r["recommended"], r.get("why") or "")
        if r.get("gate"):
            s += " [потрібне твоє «так»]"
        s += " Відповідь: `%s`" % answer_line(r["id"], t["slug"], v["multi"])
        L.append(s)
    for t, c in v["briefs"]:
        L.append("- бриф чекає затвердження: %s/%s — %s" % (t["slug"], c["id"], c.get("subject")))
    for slug, g in v["goals_waiting"]:
        L.append("- " + goal_waiting_line(slug, g))
    L.append("")
    L.append("## Вирішено без тебе")
    if not v["auto"]:
        L.append("нічого")
    last = None
    for t, r in v["auto"]:
        if t["slug"] != last:
            L.append("%s:" % (t.get("title") or t["slug"]))
            last = t["slug"]
        L.append("- %s: %s → %s (%s)" % (r["id"], r.get("question"), r.get("answer"), r.get("why") or ""))
    L.append("")
    L.append("## Хто що робить")
    if not v["work"]:
        L.append("нічого")
    for t, c in v["work"]:
        L.append("- %s/%s: %s — %s" % (t["slug"], c["id"], c.get("subject"),
                                      STATUS_UA.get(c["status"], c["status"])))
    L.append("")
    L.append("## Довгі цілі")
    if not v["goals"]:
        L.append("нічого")
    for slug, g in v["goals"]:
        L.append("- " + goal_line(slug, g))
    L.append("")
    L.append("## Зупинились")
    if not v["stalled"]:
        L.append("нічого")
    for t, c, last_ts in v["stalled"]:
        L.append("- %s/%s (%s): немає подій з %s" % (t["slug"], c["id"], short(c.get("owner")),
                                                   hhmm(last_ts.isoformat()) if last_ts else "початку"))
    L.append("")
    L.append("## Останні події")
    if not v["events"]:
        L.append("нічого")
    for t, e in v["events"]:
        L.append("- %s %s: %s" % (hhmm(e.get("ts")), t["slug"], e.get("text")))
    return "\n".join(L)


def cmd_digest(a):
    # a folder main sees its own folders; the default main, any other session, --all and the hook see everything
    mine = None if (a.hook or a.all) else my_folders(me(required=False))
    v = collect_view(10, mine or None)
    if a.hook:
        if not v["tasks"]:
            return 0, False
        text = "Дошка (board), відкриті задачі: %d\n\n%s" % (len(v["tasks"]), digest_text(v))
        out(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                               "additionalContext": text}}, ensure_ascii=False))
        return 0, False
    if a.json:
        jout({
            "waiting": [dict(r, task=t["slug"]) for t, r in v["waiting"]],
            "briefs": [{"task": t["slug"], "chunk": c["id"], "subject": c.get("subject")} for t, c in v["briefs"]],
            "auto_closed": [dict(r, task=t["slug"]) for t, r in v["auto"]],
            "work": [{"task": t["slug"], "chunk": c["id"], "subject": c.get("subject"), "status": c["status"],
                      "owner": c.get("owner"), "updated": c.get("updated")} for t, c in v["work"]],
            "goals": [dict(g, slug=s) for s, g in v["goals"]],
            "goals_waiting": [{"slug": s, "waits_for": goal_waits_for(g), "goal_file": g.get("goal_file")}
                              for s, g in v["goals_waiting"]],
            "stalled": [{"task": t["slug"], "chunk": c["id"], "owner": c.get("owner")} for t, c, _ in v["stalled"]],
            "events": [dict(e, task=t["slug"]) for t, e in v["events"]],
        })
        return 0, False
    if not v["tasks"] and not v["goals"]:
        out("Відкритих задач немає.")
        return 0, False
    out(digest_text(v))
    return 0, False


PILL = {"pending": "#8a8f98", "briefed": "#b7791f", "approved": "#2b6cb0", "in_progress": "#3182ce",
        "blocked": "#c53030", "review": "#805ad5", "done": "#2f855a", "failed": "#9b2c2c"}

CSS = """
:root{--bg:#fafafa;--fg:#1a1a1a;--muted:#666;--card:#fff;--line:#e3e3e3;--code:#f0f0f0}
@media (prefers-color-scheme: dark){:root{--bg:#16181c;--fg:#e8e8e8;--muted:#9aa0a6;--card:#1f2228;--line:#30343b;--code:#2a2e35}}
body{background:var(--bg);color:var(--fg);font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:0;padding:16px;max-width:1000px}
h1{font-size:18px;margin:0 0 12px} h2{font-size:15px;margin:0 0 8px}
section{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin:0 0 12px}
.empty{color:var(--muted)} .muted{color:var(--muted)} .q{margin:0 0 10px;padding:0 0 10px;border-bottom:1px solid var(--line)}
.q:last-child{border-bottom:0;margin:0;padding:0}
code{background:var(--code);padding:1px 5px;border-radius:4px}
table{border-collapse:collapse;width:100%} td{padding:3px 6px;border-top:1px solid var(--line);vertical-align:top}
.pill{display:inline-block;color:#fff;border-radius:10px;padding:0 8px;font-size:12px}
h3{font-size:14px;margin:10px 0 4px} ul{margin:4px 0;padding-left:18px}
"""


def render_html(v):
    e = lambda s: html.escape("" if s is None else str(s), quote=True)
    H = ['<!doctype html><html lang="uk"><head><meta charset="utf-8">',
         '<meta http-equiv="refresh" content="10">',
         '<meta name="viewport" content="width=device-width,initial-scale=1">',
         '<title>Дошка</title><style>%s</style></head><body>' % CSS,
         '<h1>Дошка <span class="muted">оновлено %s</span></h1>' % e(hhmm(now()))]

    def empty():
        H.append('<p class="empty">нічого</p>')

    H.append('<section><h2>Чекає на тебе</h2>')
    if not v["waiting"] and not v["briefs"] and not v["goals_waiting"]:
        empty()
    for t, r in v["waiting"]:
        H.append('<div class="q"><b>%s</b> <span class="muted">%s / %s</span>%s<br>%s'
                 % (e(r["id"]), e(t.get("title") or t["slug"]), e(r.get("chunk")),
                    ' <b>[потрібне твоє «так»]</b>' if r.get("gate") else "", e(r.get("question"))))
        if r.get("context"):
            H.append('<br><span class="muted">Контекст:</span> %s' % e(r["context"]))
        if r.get("options"):
            H.append('<br><span class="muted">Варіанти:</span> %s' % " | ".join(e(o) for o in r["options"]))
        if r.get("recommended") is not None:
            H.append('<br><span class="muted">Рекомендую:</span> %s (%s)' % (e(r["recommended"]), e(r.get("why"))))
        H.append('<br><span class="muted">Напиши в головному чаті:</span> <code>%s</code></div>'
                 % e(answer_line(r["id"], t["slug"], v["multi"])))
    for t, c in v["briefs"]:
        H.append('<div class="q">Бриф чекає затвердження: <b>%s</b> <span class="muted">%s / %s</span></div>'
                 % (e(c.get("subject")), e(t.get("title") or t["slug"]), e(c["id"])))
    for slug, g in v["goals_waiting"]:
        H.append('<div class="q">%s</div>' % e(goal_waiting_line(slug, g)))
    H.append('</section>')

    H.append('<section><h2>Вирішено без тебе</h2>')
    if not v["auto"]:
        empty()
    last = None
    for t, r in v["auto"]:
        if t["slug"] != last:
            if last is not None:
                H.append('</ul>')
            H.append('<h3>%s</h3><ul>' % e(t.get("title") or t["slug"]))
            last = t["slug"]
        H.append('<li><b>%s</b> %s → %s <span class="muted">(%s)</span></li>'
                 % (e(r["id"]), e(r.get("question")), e(r.get("answer")), e(r.get("why"))))
    if last is not None:
        H.append('</ul>')
    H.append('</section>')

    H.append('<section><h2>Хто що робить</h2>')
    if not v["work"]:
        empty()
    last = None
    for t, c in v["work"]:
        if t["slug"] != last:
            if last is not None:
                H.append('</table>')
            H.append('<h3>%s</h3><table>' % e(t.get("title") or t["slug"]))
            last = t["slug"]
        st = c.get("status")
        H.append('<tr><td>%s</td><td class="muted">%s</td><td><span class="pill" style="background:%s">%s</span></td></tr>'
                 % (e(c.get("subject")), e(short(c.get("owner"))), PILL.get(st, "#666"),
                    e(STATUS_UA.get(st, st))))
    if last is not None:
        H.append('</table>')
    H.append('</section>')

    H.append('<section><h2>Довгі цілі</h2>')
    if not v["goals"]:
        empty()
    else:
        H.append('<ul>')
        for slug, g in v["goals"]:
            H.append('<li>%s</li>' % e(goal_line(slug, g)))
        H.append('</ul>')
    H.append('</section>')

    H.append('<section><h2>Зупинились</h2>')
    if not v["stalled"]:
        empty()
    else:
        H.append('<ul>')
        for t, c, last_ts in v["stalled"]:
            H.append('<li>%s / %s (%s): немає подій з %s</li>'
                     % (e(t.get("title") or t["slug"]), e(c.get("subject")), e(short(c.get("owner"))),
                        e(hhmm(last_ts.isoformat()) if last_ts else "початку")))
        H.append('</ul>')
    H.append('</section>')

    H.append('<section><h2>Хронологія</h2>')
    if not v["events"]:
        empty()
    else:
        H.append('<table>')
        for t, ev in v["events"]:
            H.append('<tr><td class="muted">%s</td><td>%s</td><td>%s</td></tr>'
                     % (e(hhmm(ev.get("ts"))), e(t["slug"]), e(ev.get("text"))))
        H.append('</table>')
    H.append('</section></body></html>\n')
    return "\n".join(H)


def write_html():
    """Render and write under the board lock, so an older view never overwrites a newer one."""
    with Lock():
        atomic_write(p("board.html"), render_html(collect_view(40)))


def cmd_html(a):
    write_html()
    out("written %s" % p("board.html"))
    return 0, False


def _server():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import board_server
    return board_server


def cmd_open(a):
    return _server().cmd_open(a), False


def cmd_serve(a):
    return _server().cmd_serve(a), False


# ---------------------------------------------------------------- CLI

class Parser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write("error: %s\n" % message)
        sys.exit(2)


def build_parser():
    P = Parser(prog="board", description="Board for the main mind and its children.")
    sub = P.add_subparsers(dest="cmd", parser_class=Parser)
    sub.required = True

    s = sub.add_parser("main")
    s.add_argument("action", choices=["set", "show", "clear"])
    s.add_argument("--folder")
    s.add_argument("--task")
    s.add_argument("--takeover", action="store_true")
    s.add_argument("--default", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_main)

    s = sub.add_parser("task")
    s.add_argument("action", choices=["new", "list", "show", "close"])
    s.add_argument("slug", nargs="?")
    s.add_argument("--title")
    s.add_argument("--folder")
    s.add_argument("--words")
    s.add_argument("--status")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_task)

    s = sub.add_parser("chunk")
    s.add_argument("action", choices=["add", "claim", "release", "status"])
    s.add_argument("slug")
    s.add_argument("id")
    s.add_argument("status", nargs="?")
    s.add_argument("--subject")
    s.add_argument("--description")
    s.add_argument("--files")
    s.add_argument("--blocked-by", dest="blocked_by")
    s.add_argument("--proof")
    s.set_defaults(fn=cmd_chunk)

    s = sub.add_parser("brief")
    s.add_argument("slug")
    s.add_argument("id")
    s.add_argument("--file")
    s.add_argument("--show", action="store_true")
    s.set_defaults(fn=cmd_brief)

    s = sub.add_parser("approve")
    s.add_argument("slug")
    s.add_argument("id", nargs="?")
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_approve)

    s = sub.add_parser("ask")
    s.add_argument("slug")
    s.add_argument("chunk")
    s.add_argument("--question")
    s.add_argument("--context")
    s.add_argument("--options")
    s.add_argument("--recommended")
    s.add_argument("--why")
    s.add_argument("--gate", action="store_true")
    s.set_defaults(fn=cmd_ask)

    for name, fn in (("answer", cmd_answer), ("overturn", cmd_overturn)):
        s = sub.add_parser(name)
        s.add_argument("slug")
        s.add_argument("qid")
        s.add_argument("--text")
        s.set_defaults(fn=fn)

    s = sub.add_parser("reviewed")
    s.add_argument("slug")
    s.add_argument("qid", nargs="?")
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_reviewed)

    s = sub.add_parser("decisions")
    s.add_argument("slug")
    s.add_argument("--waiting", action="store_true")
    s.add_argument("--unreviewed", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_decisions)

    s = sub.add_parser("report")
    s.add_argument("slug")
    s.add_argument("chunk")
    s.add_argument("--status", required=True)
    s.add_argument("--result")
    s.add_argument("--proof")
    s.add_argument("--files")
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("send")
    s.add_argument("to")
    s.add_argument("--text")
    s.add_argument("--task")
    s.add_argument("--thread")
    s.set_defaults(fn=cmd_send)

    s = sub.add_parser("inbox")
    s.add_argument("--peek", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_inbox)

    s = sub.add_parser("event")
    s.add_argument("slug")
    s.add_argument("--kind")
    s.add_argument("--text")
    s.set_defaults(fn=cmd_event)

    s = sub.add_parser("child")
    s.add_argument("action", choices=["register", "whoami", "is"])
    s.add_argument("slug", nargs="?")
    s.add_argument("chunk", nargs="?")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_child)

    s = sub.add_parser("roster")
    s.add_argument("slug", nargs="?")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_roster)

    s = sub.add_parser("stalled")
    s.add_argument("--minutes", type=int, default=30)
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_stalled)

    s = sub.add_parser("digest")
    s.add_argument("--hook", action="store_true")
    s.add_argument("--all", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_digest)

    s = sub.add_parser("html")
    s.set_defaults(fn=cmd_html)

    s = sub.add_parser("open")  # the live web board (board_server.py), started on demand
    s.add_argument("--no-browser", dest="no_browser", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_open)

    s = sub.add_parser("serve")
    s.add_argument("--foreground", action="store_true")
    s.add_argument("--port", type=int)
    s.set_defaults(fn=cmd_serve)
    return P


def _flag_options():
    """Option strings that take no value (store_true, --help), across all subcommands."""
    flags = {"-h", "--help"}
    for act in build_parser()._actions:
        for sp in (getattr(act, "choices", None) or {}).values():
            if isinstance(sp, argparse.ArgumentParser):
                for sa in sp._actions:
                    if sa.nargs == 0:
                        flags.update(sa.option_strings)
    return flags


def _is_global(x):
    return x in ("--as", "--cc") or x.startswith(("--as=", "--cc="))


def split_globals(argv):
    """--as <id> and --cc <uuid> may appear anywhere in flag position; as the value of another option
    (`--text --as`) they stay that option's value."""
    rest, as_id, cc_id = [], None, None
    flags = None
    i = 0
    while i < len(argv):
        x = argv[i]
        if x == "--":
            rest.extend(argv[i:])
            break
        if x.startswith("--") and "=" not in x and not _is_global(x) and i + 1 < len(argv) and _is_global(argv[i + 1]):
            if flags is None:
                flags = _flag_options()
            if x not in flags:  # an option that takes a value: the next token is its value
                rest.append("%s=%s" % (x, argv[i + 1]))
                i += 2
                continue
        if x in ("--as", "--cc"):
            if i + 1 >= len(argv):
                raise Bad("%s needs a value" % x)
            if x == "--as":
                as_id = argv[i + 1]
            else:
                cc_id = argv[i + 1]
            i += 2
            continue
        if x.startswith("--as="):
            as_id = x[5:]
        elif x.startswith("--cc="):
            cc_id = x[5:]
        else:
            rest.append(x)
        i += 1
    return rest, as_id, cc_id


def validate(a):
    """Positional presence checks that argparse cannot express."""
    if a.cmd == "task" and a.action in ("new", "show", "close") and not a.slug:
        raise Bad("task %s needs a slug" % a.action)
    if a.cmd == "chunk" and a.action == "status" and not a.status:
        raise Bad("chunk status needs a status (one of: %s)" % ", ".join(CHUNK_STATUSES))
    if a.cmd == "child":
        if a.action == "register" and not (a.slug and a.chunk):
            raise Bad("child register needs <slug> <chunk>")
        if a.action == "is":
            if not a.slug:
                raise Bad("child is needs <cc uuid>")
            a.uuid = a.slug


def main(argv=None):
    global ARGS
    argv = sys.argv[1:] if argv is None else argv
    try:
        rest, as_id, cc_id = split_globals(argv)
        a = build_parser().parse_args(rest)
        a.as_id, a.cc_id = as_id, cc_id
        ARGS = a
        validate(a)
        code, mutated = a.fn(a)
    except Bad as ex:
        sys.stderr.write("error: %s\n" % ex)
        return 2
    except Refused as ex:
        sys.stderr.write("refused: %s\n" % ex)
        return 3
    if mutated:
        try:
            write_html()
        except Exception:
            pass
    return code


if __name__ == "__main__":
    sys.exit(main())
