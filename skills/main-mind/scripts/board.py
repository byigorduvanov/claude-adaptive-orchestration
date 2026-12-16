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
    if getattr(a, "points", False) or (getattr(a, "json", False) and not a.file):
        load_task(slug)
        text = read_brief(slug, cid)
        if text is None:
            raise Bad("no brief for %s/%s" % (slug, cid))
        pb = parse_brief(text, cid)
        if getattr(a, "json", False):
            jout(pb)
        else:
            if not pb["structured"]:
                out("(free text, no known sections: the whole brief is one point)")
            for pt in pb["points"]:
                out("%s [%s] %s" % (pt["id"], pt["section"], pt["text"]))
        return 0, False
    if not a.file:
        raise Bad("brief needs --file <path>, --show or --points")
    try:
        with open(os.path.expanduser(a.file), encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise Bad("cannot read %s: %s" % (a.file, e.strerror))
    if not text.strip():
        raise Bad("brief file is empty")
    pb = parse_brief(text, cid)
    if is_registered_child() and not is_main_of(me(required=False), slug):
        if not pb["structured"]:
            raise Refused("a child's brief needs the sections (## headings, list items under them): %s" % HEADINGS_HELP)
        if pb["empty"]:
            raise Refused("empty section(s): %s: write what goes there, or leave the heading out"
                          % ", ".join(SECTION_UA[k] for k in pb["empty"]))
    with Lock():
        load_task(slug)
        chunks = load_chunks(slug)
        c = find_chunk(chunks, cid)
        had = os.path.exists(bpath)  # a chunk of the old board: a brief file but no brief_version
        atomic_write(bpath, text)
        c["status"] = "briefed"
        c["brief_version"] = int(c.get("brief_version") or (1 if had else 0)) + 1
        c["brief_ts"] = now()
        c["updated"] = c["brief_ts"]
        save_chunks(slug, chunks)
        add_event(slug, "brief", "brief for chunk %s written" % cid)
    out("chunk %s/%s: briefed (brief version %d, %d points)" % (slug, cid, c["brief_version"], len(pb["points"])))
    if pb["extra"]:
        sys.stderr.write("note: text outside the known sections is shown as \"Ще в брифах\", not merged: %s\n"
                         % ", ".join(e["heading"] or "(before the first heading)" for e in pb["extra"]))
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
        no_final = getattr(a, "no_final", None)
        if no_final is not None and not one_line(no_final):
            raise Bad("--no-final needs the reason")
        v = final_view(slug) if targets else None
        if v and v["state"] in ("conflict", "changes", "stale") and no_final is None:
            raise Refused("the final brief of %s is %s (%s): approve it with `board final approve`, not chunk by chunk, "
                          "or pass --no-final \"<why>\"" % (slug, v["state"], v["label"]))
        if v and v["state"] == "merging" and no_final is None:
            raise Refused("%s has %d briefs waiting to be merged into one final brief: submit it (`board final submit`) "
                          "and approve that, or pass --no-final \"<why>\"" % (slug, v["n_sources"]))
        for c in targets:
            done.append(c["id"])
        _approve_chunks(slug, chunks, targets, one_line(no_final) if no_final else "")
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


# ---------------------------------------------------------------- secrets mask (contract 2026-12-16, section 1)

MASK = "•••"
_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]+-----.*?(?:-----END [A-Z0-9 ]+-----|$)", re.S)
_TOKENS = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abposr]-[A-Za-z0-9-]{10,}"
                     r"|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]+)?)")
_ASSIGN = re.compile(r"(?i)(?<![\w-])([\w.-]*(?:api[_-]?key|key|token|secret|passw(?:or)?d|pass|pwd|пароль|ключ|токен|секрет)"
                     r"[\w.-]*)(\s*[:=]\s*[\"']?|\s+(?:is|—|-)\s+[\"']?)([^\s\"',;]+)")
_URLAUTH = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@")
_BEARER = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}")
_FLAG = re.compile(r"(?i)(--(?:password|passwd|pass|token|api-key|apikey|key|secret)(?:=|\s+))(?!--)\S+")
_HEX0X = re.compile(r"\b0x[0-9a-fA-F]{64}\b")
_RUN = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/=_-]{32,}")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_SHA_BEFORE = re.compile(r"(?i)(?:\bcommit|\bsha\d*|@)[\s:=#]*$")


def _mask_run(m, text):
    s = m.group(0)
    if not (re.search(r"\d", s) and re.search(r"[A-Za-z]", s)) or _UUID.match(s):
        return s
    if re.match(r"^[0-9a-fA-F]{7,40}$", s) and _SHA_BEFORE.search(text[:m.start()]):
        return s  # a git sha after commit/sha/@ stays
    if any(len(w) >= 4 and w.isalpha() and w.islower() for w in re.split(r"[-_/+=.]", s)):
        return s  # a path or slug made of words, not a key
    return MASK


def _secret_value(v):
    """A value after "password:" etc. that looks like a secret: has a digit, or 8+ characters of mixed kinds."""
    v = v.rstrip(".!?)")
    if MASK in v or not v:
        return False
    if re.search(r"\d", v):
        return True
    kinds = sum(bool(re.search(rx, v)) for rx in (r"[a-zа-яіїєґ]", r"[A-ZА-ЯІЇЄҐ]", r"[^\w]"))
    return len(v) >= 8 and kinds >= 2


def mask(text):
    """Likely secrets in `text` replaced with •••; anything that is not a str is returned as is."""
    if not isinstance(text, str) or not text:
        return text
    t = _PEM.sub(MASK, text)
    t = _URLAUTH.sub(lambda m: m.group(1) + MASK + "@", t)
    t = _TOKENS.sub(MASK, t)
    t = _BEARER.sub(lambda m: m.group(1) + MASK, t)
    t = _FLAG.sub(lambda m: m.group(1) + MASK, t)
    t = _ASSIGN.sub(lambda m: m.group(1) + m.group(2) + MASK + m.group(3)[len(m.group(3).rstrip(".!?)")):]
                    if _secret_value(m.group(3)) else m.group(0), t)
    t = _HEX0X.sub(MASK, t)
    return _RUN.sub(lambda m: _mask_run(m, t), t)


def one_line(text):
    return re.sub(r"\s+", " ", text or "").strip()


# ---------------------------------------------------------------- key points and stages (section 1)

POINT_KINDS = ("found", "decided", "changed", "checked", "stuck")
POINT_MAX = 220


def points_path(slug):
    return os.path.join(tdir(slug), "points.jsonl")


def load_points(slug):
    """Every key point of a task, oldest first: [{ts, who, chunk, kind, text}], texts masked."""
    check_name("task", slug)
    rows = read_jsonl(points_path(slug))
    for r in rows:
        r["text"] = mask(r.get("text"))
    return rows


def _own_chunk(slug, c, what):
    """Refused when the chunk belongs to another session, unless the caller is the task's main mind."""
    sid = me(required=False)
    owner = c.get("owner")
    if owner and owner != sid and not is_main_of(sid, slug):
        raise Refused("%s: chunk %s/%s is owned by %s, not you" % (what, slug, c["id"], owner))


def cmd_point(a):
    """board point <slug> <chunk> --kind K --text T. Namespace: slug, id (chunk), kind, text."""
    slug = check_name("task", a.slug)
    cid = check_name("chunk", a.id)
    if a.kind not in POINT_KINDS:
        raise Bad("point --kind must be one of: %s" % ", ".join(POINT_KINDS))
    text = one_line(a.text)
    if not text or len(text) > POINT_MAX:
        raise Bad("point --text must be one line of 1-%d characters (got %d)" % (POINT_MAX, len(text)))
    text = mask(text)
    with Lock():
        load_task(slug)
        chunks = load_chunks(slug)
        c = find_chunk(chunks, cid)
        _own_chunk(slug, c, "point")
        prev = [r for r in read_jsonl(points_path(slug)) if r.get("chunk") == cid]
        if prev and prev[-1].get("kind") == a.kind and mask(prev[-1].get("text")) == text:
            out("already there: %s/%s %s" % (slug, cid, a.kind))
            return 0, False
        append_jsonl(points_path(slug), {"ts": now(), "who": who(), "chunk": cid, "kind": a.kind, "text": text})
        c["updated"] = now()
        save_chunks(slug, chunks)
    out("point %s/%s: %s" % (slug, cid, a.kind))
    return 0, True


def current_stage(stages):
    """Index of the first stage not done, or None when all are done (or there are none)."""
    for i, s in enumerate(stages or []):
        if not s.get("done"):
            return i
    return None


def cmd_stages(a):
    """board stages <slug> <chunk> --set "a|b|c" | --next | --at N | --done. Namespace: slug, id, set, next, at, done."""
    slug = check_name("task", a.slug)
    cid = check_name("chunk", a.id)
    acts = [x for x in ("set", "next", "at", "done") if getattr(a, x, None) not in (None, False)]
    if len(acts) != 1:
        raise Bad("stages needs exactly one of --set, --next, --at N, --done")
    names = None
    if a.set is not None:
        names = [one_line(x) for x in a.set.split("|") if one_line(x)]
        if not 2 <= len(names) <= 9:
            raise Bad("stages --set needs 2-9 names separated by | (got %d)" % len(names))
        long_ = [x for x in names if len(x) > 60]
        if long_:
            raise Bad("stage name longer than 60 characters: %r" % long_[0])
        names = [mask(x) for x in names]
    with Lock():
        load_task(slug)
        chunks = load_chunks(slug)
        c = find_chunk(chunks, cid)
        _own_chunk(slug, c, "stages")
        old = c.get("stages") or []
        ts = now()
        if names is not None:
            by_name = {s.get("name"): s for s in old}
            st = []
            for n in names:
                o = by_name.get(n) or {}
                st.append({"name": n, "started": o.get("started"), "done": o.get("done")})
        else:
            if not old:
                raise Refused("chunk %s/%s has no stages: run `board stages %s %s --set \"a|b|c\"` first"
                              % (slug, cid, slug, cid))
            st = [dict(s) for s in old]
            cur = current_stage(st)
            if a.next:
                if cur is None:
                    raise Refused("every stage of %s/%s is already done" % (slug, cid))
                st[cur]["started"] = st[cur].get("started") or ts
                st[cur]["done"] = ts
            elif a.done:
                for s in st:
                    s["started"] = s.get("started") or ts
                    s["done"] = s.get("done") or ts
            else:
                n = a.at
                if not 1 <= n <= len(st):
                    raise Bad("stages --at must be 1..%d" % len(st))
                for i, s in enumerate(st):
                    if i < n - 1:
                        s["started"] = s.get("started") or ts
                        s["done"] = s.get("done") or ts
                    elif i == n - 1:
                        s["done"] = None
                    else:
                        s["started"], s["done"] = None, None
        cur = current_stage(st)
        if cur is not None:
            st[cur]["started"] = st[cur].get("started") or ts
        c["stages"] = st
        c["updated"] = ts
        save_chunks(slug, chunks)
    cur = current_stage(st)
    out("stages %s/%s: %s" % (slug, cid, "all done" if cur is None else "%d/%d %s" % (cur + 1, len(st), st[cur]["name"])))
    return 0, True


# ---------------------------------------------------------------- structured briefs (section 2)

SECTIONS = ("goal", "build", "not", "proof", "assume")
HEADINGS = (("goal", ("мета", "goal")),
            ("build", ("що буде зроблено", "what will exist")),
            ("not", ("чого не робимо", "what i will not do")),
            ("proof", ("чим доведемо", "proof of done")),
            ("assume", ("припущення", "assumptions")))
HEADINGS_HELP = "## Мета / Goal, ## Що буде зроблено / What will exist, ## Чого не робимо / What I will not do, " \
                "## Чим доведемо / Proof of done, ## Припущення / Assumptions"
SECTION_UA = {"goal": "Мета", "build": "Що буде зроблено", "not": "Чого не робимо", "proof": "Чим доведемо",
              "assume": "Припущення", "whole": "Бриф"}
_H2 = re.compile(r"^ {0,3}##[ \t]+(.+?)[ \t#]*$")
_ITEM = re.compile(r"^ ?(?:[-*+]|\d{1,3}[.)])[ \t]+(.*)$")


def section_key(heading):
    h = re.sub(r"[*_`:.\s]+$", "", heading.strip().strip("*_`").replace("’", "'")).casefold().strip()
    for key, names in HEADINGS:
        if any(h == n or h.startswith(n + " ") or h.startswith(n + "(") or h.startswith(n + " /") for n in names):
            return key
    return None


def parse_brief(text, cid):
    """{"structured", "goal", "points": [{"id", "section", "text"}], "extra": [{"heading", "text"}], "empty": [key]}.

    The goal, when non-empty, is the first point (id <chunk>/goal, section goal). Under a known section every list item
    and every paragraph outside a list is a point, in document order, so nothing there is lost. Text under unknown ##
    headings and before the first heading (a # title aside) is `extra`. `empty`: known sections with no text at all.
    Texts are masked."""
    sec, head = None, None
    goal_lines, items, seen, filled = [], [], [], set()
    extra = [{"heading": "", "lines": []}]
    cur = para = None
    blank = False
    for line in (text or "").splitlines():
        m = _H2.match(line)
        if m and not line.lstrip().startswith("###"):
            sec = section_key(m.group(1))
            if sec:
                seen.append(sec)
            else:
                extra.append({"heading": m.group(1).strip(), "lines": []})
            head, cur, para, blank = m.group(1), None, None, False
            continue
        if sec is None:
            if head is None and re.match(r"^ {0,3}#[ \t]", line):
                continue  # the # title
            extra[-1]["lines"].append(line)
            continue
        if line.strip():
            filled.add(sec)
        if sec == "goal":
            goal_lines.append(line)
            continue
        mi = _ITEM.match(line)
        if mi:
            cur, para = [sec, [mi.group(1)]], None
            items.append(cur)
            blank = False
        elif not line.strip():
            blank, para = True, None
        elif cur is not None and (line[:1] in (" ", "\t") or not blank):
            cur[1].append(line.strip())
            blank = False
        else:
            cur = None
            if para is None or line.lstrip().startswith("#"):
                para = [sec, []]
                items.append(para)
            para[1].append(line.strip())
            blank = False
    extras = [{"heading": e["heading"], "text": mask(one_line("\n".join(e["lines"])))} for e in extra]
    # the plan file doubles as the brief: its progress notes (Context / Status / Next) are not brief content
    extras = [e for e in extras if e["text"] and not re.match(r"(?i)^(context|status|next|стан)(\s*/\s*(context|status|next|стан))*$", e["heading"])]
    structured = bool(set(seen) - {"goal"})
    if not structured:
        whole = mask(one_line(text))
        return {"structured": False, "goal": "", "extra": [], "empty": [],
                "points": [{"id": "%s/whole" % cid, "section": "whole", "text": whole}] if whole else []}
    goal = mask(one_line("\n".join(_ITEM.sub(r"\1", l) for l in goal_lines)))
    pts = [{"id": "%s/goal" % cid, "section": "goal", "text": goal}] if goal else []
    count = {}
    for s_, lines in items:
        t = mask(one_line(" ".join(lines)))
        if not t:
            continue
        count[s_] = count.get(s_, 0) + 1
        pts.append({"id": "%s/%s%d" % (cid, s_, count[s_]), "section": s_, "text": t})
    return {"structured": True, "goal": goal, "points": pts, "extra": extras,
            "empty": [k for k in dict.fromkeys(seen) if k not in filled]}


def read_brief(slug, cid):
    try:
        with open(os.path.join(tdir(slug), "briefs", cid + ".md"), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def is_registered_child():
    """True when children.json holds the caller (by cc session id or by host session id) and it is not a main mind."""
    kids = read_json(p("children.json"), {}) or {}
    if not isinstance(kids, dict):
        return False
    cc, sid = my_cc(required=False), me(required=False)
    if cc and isinstance(kids.get(cc), dict):
        return True
    return bool(sid) and any(isinstance(v, dict) and v.get("session") == sid for v in kids.values())


# ---------------------------------------------------------------- merge checks (section 3, fix 3)

_DATE_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_DATE_DMY = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
_TIME = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_CODE = re.compile(r"`([^`\n]+)`")
_CAPS = re.compile(r"(?<![\w-])[A-ZА-ЯІЇЄҐ][A-ZА-ЯІЇЄҐ0-9_]{2,}(?![\w-])")
_SNAKE = re.compile(r"(?<![\w-])[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+(?![\w-])")
_LETTER = "A-Za-zА-Яа-яІіЇїЄєҐґ'’"
_MULT = re.compile(r"(?<![\w])[xх×](\d+(?:[.,]\d+)?)(?![\w])")
_NUM = re.compile(r"(?<![%s_\d.,])(\d+(?:[.,]\d+)*)(?:\s?(%%|‰|\$|[%s]+))?" % (_LETTER, _LETTER))
_NEG = re.compile(r"(?i)(?<![\w'’])(не|ні|без|немає|нема|ніколи|ніде|жодн\w*|no|not|never|without|none|nothing|\w+n['’]t)(?![\w'’])")
UNIT_EXACT = {"%": "%", "‰": "‰", "$": "usd", "мс": "ms", "ms": "ms", "с": "s", "s": "s", "сек": "s", "sec": "s",
              "хв": "min", "min": "min", "m": "min", "h": "h", "год": "h", "hr": "h", "д": "d", "d": "d", "дн": "d",
              "р": "y", "x": "x", "х": "x", "kb": "kb", "кб": "kb", "mb": "mb", "мб": "mb", "gb": "gb", "гб": "gb",
              "tb": "tb", "тб": "tb", "грн": "uah", "usd": "usd", "usdt": "usdt", "usdc": "usdc", "eur": "eur",
              "btc": "btc", "eth": "eth", "bps": "bps", "бп": "bps", "rps": "rps", "qps": "qps", "k": "k", "к": "k",
              "тис": "k", "млн": "m", "m$": "m", "ns": "ns", "нс": "ns", "us": "us", "мкс": "us"}
UNIT_PREFIX = (("мілісек", "ms"), ("millisec", "ms"), ("мікросек", "us"), ("microsec", "us"), ("наносек", "ns"),
               ("секунд", "s"), ("second", "s"), ("хвилин", "min"), ("minute", "min"), ("годин", "h"), ("hour", "h"),
               ("доб", "d"), ("день", "d"), ("дні", "d"), ("днів", "d"), ("днях", "d"), ("day", "d"), ("тижн", "w"),
               ("тижд", "w"), ("week", "w"), ("місяц", "mo"), ("month", "mo"), ("рок", "y"), ("рік", "y"),
               ("year", "y"), ("відсот", "%"), ("процент", "%"), ("percent", "%"), ("долар", "usd"), ("dollar", "usd"),
               ("гривн", "uah"), ("тисяч", "k"), ("thousand", "k"), ("мільйон", "m"), ("million", "m"),
               ("рядк", "line"), ("рядок", "line"), ("line", "line"), ("раз", "x"), ("time", "x"))


def unit_of(word):
    """Canonical unit of the word after a number: a known unit, else the word's 4-letter stem, else None."""
    if not word:
        return None
    w = word.casefold().strip("'’")
    if w in UNIT_EXACT:
        return UNIT_EXACT[w]
    for pre, u in UNIT_PREFIX:
        if w.startswith(pre):
            return u
    return "~" + w[:4] if len(w) >= 3 else None


KNOWN_UNITS = set(UNIT_EXACT.values()) | {u for _, u in UNIT_PREFIX}


def norm_num(s):
    s = s.replace(",", ".")
    if s.count(".") > 1:
        return s
    whole, _, frac = s.partition(".")
    whole, frac = whole.lstrip("0") or "0", frac.rstrip("0")
    return whole + ("." + frac if frac else "")


_NAME = re.compile(r"(?<![\w-])[A-Za-z][A-Za-z0-9]+(?![\w-])")
_SENT_START = re.compile(r"(?:^|[.!?:;]\s+|^\s*(?:[-*+]|\d+[.)])\s+)$")
COMMON_EN = set("""a an the this that these those it its we i you they he she our my your their all any each every
some no not none one two three new old add use run make get set put keep check build write read show send start stop
when if then else for from to in on at by of with without after before during while until also only just more most
less fix test tests replay proof goal what will each other first second last next real live main full feed data
risk report engine order orders trade trades price prices market limit limits max min config setting settings
support simple fast slow local remote server client user users api kill switch cancel close open export import
store save load log logs alert alerts retry cache queue matching latency fee fees position positions daily""".split())


def proper_names(text):
    """Latin words that are names: a capital first letter (not ALL-CAPS) or mixed case. A capitalised ordinary
    English word that only starts a sentence is skipped."""
    res = set()
    for m in _NAME.finditer(text or ""):
        w = m.group(0)
        if w.isupper() or not (w[0].isupper() or any(c.isupper() for c in w[1:])):
            continue
        if w[1:].islower() and w.lower() in COMMON_EN and _SENT_START.search(text[:m.start()]):
            continue
        res.add(w)
    return res


def num_alts(s):
    """Readings of a number: "1,000" is both 1000 (thousands) and 1 (decimal comma)."""
    if re.match(r"^\d{1,3}(?:,\d{3})+$", s):
        return (norm_num(s.replace(",", "")), norm_num(s))
    return (norm_num(s),)


def facts(text):
    """{"dates", "ids", "names", "nums": [(readings, unit|None)]} found in a text: what a merge must keep."""
    t = text or ""
    dates, ids, nums = set(), set(), []
    for m in _CODE.finditer(t):
        ids.add(m.group(1).strip())
    t = _CODE.sub(" ", t)
    names = proper_names(t)
    for m in _DATE_ISO.finditer(t):
        dates.add("%04d-%02d-%02d" % (int(m.group(1)), int(m.group(2)), int(m.group(3))))
    t = _DATE_ISO.sub(" ", t)
    for m in _DATE_DMY.finditer(t):
        dates.add("%04d-%02d-%02d" % (int(m.group(3)), int(m.group(2)), int(m.group(1))))
    t = _DATE_DMY.sub(" ", t)
    for m in _TIME.finditer(t):
        dates.add("%02d:%s" % (int(m.group(1)), m.group(2)))
    t = _TIME.sub(" ", t)
    for m in _SNAKE.finditer(t):
        ids.add(m.group(0))
    t = _SNAKE.sub(" ", t)
    for m in _CAPS.finditer(t):
        ids.add(m.group(0))  # kept in the text: "2 BTC" is a number with its unit
    for m in _MULT.finditer(t):
        nums.append((num_alts(m.group(1)), "x"))  # x10, ×10
    t = _MULT.sub(" ", t)
    for m in _NUM.finditer(t):
        nums.append((num_alts(m.group(1)), unit_of(m.group(2))))
    return {"dates": dates, "ids": ids, "names": names, "nums": nums}


def lost_facts(src, merged):
    """Facts of the source text that the merged text no longer carries, as readable strings."""
    a, b = facts(src), facts(merged)
    lost = ["date %s" % d for d in sorted(a["dates"] - b["dates"])]
    for i in sorted(a["ids"]):
        if i not in b["ids"] and not re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(i), merged or ""):
            lost.append("`%s`" % i)
    for w in sorted(a["names"]):
        if not re.search(r"(?i)(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(w), merged or ""):
            lost.append("name %s" % w)
    have_vu = {(v, u) for alts, u in b["nums"] for v in alts}
    have_v = {v for alts, _ in b["nums"] for v in alts}
    have_u = {u for _, u in b["nums"]}
    for alts, u in a["nums"]:
        # "180 мс" is kept by "180 мс" and by "180 або 200 мс" (the value, and the unit elsewhere in the text)
        if u in KNOWN_UNITS:
            ok = any((v, u) in have_vu or (v in have_v and u in have_u) for v in alts)
        else:
            ok = any(v in have_v for v in alts)
        if not ok:
            s = "%s%s" % (alts[0], (" " + u) if u in KNOWN_UNITS else "")
            if s not in lost:
                lost.append(s)
    return lost


def number_clash(texts):
    """Units for which two sources each carry a number the other has not (e.g. 180 ms vs 200 ms)."""
    per = []
    for t in texts:
        d = {}
        for alts, u in facts(t)["nums"]:
            if u:
                d.setdefault(u, []).append(alts)
        per.append(d)

    def unique(x, y):  # readings groups of x that match no reading of y
        ys = {v for alts in y for v in alts}
        return [alts[0] for alts in x if not set(alts) & ys]

    out_ = []
    for i in range(len(per)):
        for j in range(i + 1, len(per)):
            for u in sorted(set(per[i]) & set(per[j])):
                ui, uj = unique(per[i][u], per[j][u]), unique(per[j][u], per[i][u])
                if ui and uj:
                    s = "%s vs %s %s" % ("/".join(sorted(set(ui))), "/".join(sorted(set(uj))), u.lstrip("~"))
                    if s not in out_:
                        out_.append(s)
    return out_


_EXC = re.compile(r"(?i)(?<![\w'’])(крім|окрім|except|excluding|лише|тільки|only)(?![\w'’])")


def meaning_lost(src, merged, section):
    """lost_facts plus negations and exceptions ("крім", "лише", "only") the merged text dropped."""
    lost = lost_facts(src, merged)
    if section != "not" and negated(src) and not negated(merged):
        lost.append("the negation (не/без/no/not)")
    ns, nm = len(_NEG.findall(src or "")), len(_NEG.findall(merged or ""))
    if section == "not" and ns >= 2 and nm < ns:
        lost.append("a negation (%d in the source, %d merged)" % (ns, nm))
    exc = sorted({m.group(1).casefold() for m in _EXC.finditer(src or "")})
    if exc and not _EXC.search(merged or ""):
        lost.append("the exception (%s)" % ", ".join(exc))
    return lost


def negated(text):
    return bool(_NEG.search(text or ""))


def same_text(x, y):
    n = lambda s: re.sub(r"[\s.;,!]+$", "", one_line(s).casefold())
    return n(x) == n(y)


# ---------------------------------------------------------------- final brief (section 3)

FLEX = ("assume", "whole")  # sections that may merge with any other
SECTION_ORDER = ("goal", "build", "not", "proof", "assume", "whole")
STATE_UA = {"draft": "чернетка", "merging": "головний розум зводить", "ready": "готовий до затвердження",
            "conflict": "є суперечності", "stale": "бриф змінився після зведення", "changes": "ти попросив змін",
            "approved": "затверджено"}


class VersionMismatch(Refused):
    """Approve/split with a version that is not the current one; `.current` holds the current version."""

    def __init__(self, msg, current):
        Refused.__init__(self, msg)
        self.current = current


def final_path(slug):
    return os.path.join(tdir(slug), "final.json")


def load_final(slug):
    """The stored final brief (dict) of a task, or None."""
    check_name("task", slug)
    f = read_json(final_path(slug), None)
    return f if isinstance(f, dict) else None


def _save_final(slug, fin, old=None):
    """Every write of final.json: the replaced record goes to final-history.jsonl when it was another version or an
    approved one."""
    if old and not old.get("stub") and (old.get("version") != fin.get("version") or old.get("status") == "approved"):
        append_jsonl(os.path.join(tdir(slug), "final-history.jsonl"), old)
    write_json(final_path(slug), fin)


def _round(chunks):
    """(sources {cid: chunk} = briefed chunks, missing = pending chunks with an owner), in chunk order."""
    src = {c["id"]: c for c in chunks if c.get("status") == "briefed"}
    missing = [c for c in chunks if c.get("status") == "pending" and c.get("owner")]
    return src, missing


def _bv(c):
    return int(c.get("brief_version") or 1)


def _current(fin, src):
    """The stored final when it belongs to this round, else None."""
    if not fin or fin.get("stub"):
        return None
    srcs = fin.get("sources") or {}
    if fin.get("status") == "approved" and set(src) - set(srcs):
        return None  # a new round of briefs after an approved final
    if fin.get("auto") and fin.get("status") != "approved" and len(src) == 1 and set(src) == set(srcs):
        cid = list(src)[0]
        if _bv(src[cid]) != srcs.get(cid):
            return None  # the only brief was rewritten: it passes through again
    return fin


def _stale(fin, src, chunks):
    srcs = fin.get("sources") or {}
    res = []
    for cid, c in src.items():
        if cid not in srcs:
            res.append("новий бриф %s (%s)" % (cid, c.get("subject") or ""))
        elif _bv(c) != srcs[cid]:
            res.append("бриф %s змінився: версія %s → %s" % (cid, srcs[cid], _bv(c)))
    if fin.get("status") != "approved":
        st = {c["id"]: c.get("status") for c in chunks}
        for cid in srcs:
            if cid not in src:
                res.append("бриф %s більше не чекає затвердження (%s)" % (cid, STATUS_UA.get(st.get(cid), st.get(cid))))
    return res


def _src_detail(slug, chunks, cids):
    """{point id: {"id","chunk","subject","section","text"}} of these chunks' current briefs."""
    subj = {c["id"]: c.get("subject") or "" for c in chunks}
    res = {}
    for cid in cids:
        for pt in parse_brief(read_brief(slug, cid) or "", cid)["points"]:
            res[pt["id"]] = dict(pt, chunk=cid, subject=subj.get(cid, ""))
    return res


def _src_extra(slug, chunks, cids):
    subj = {c["id"]: c.get("subject") or "" for c in chunks}
    return [dict(e, chunk=cid, subject=subj.get(cid, "")) for cid in cids
            for e in parse_brief(read_brief(slug, cid) or "", cid)["extra"]]


def final_view(slug):
    """What the owner sees of a task's final brief (contract section 3), or None when there is nothing to show."""
    t = load_task(slug)
    chunks = load_chunks(slug)
    fin = load_final(slug)
    src, missing = _round(chunks)
    cur = _current(fin, src)
    if not src and (not cur or cur.get("status") != "approved"):
        return None  # nothing waits: a final whose sources all left `briefed` stays on disk only
    srcs = dict(cur.get("sources") or {}) if cur else {cid: _bv(c) for cid, c in src.items()}
    detail = _src_detail(slug, chunks, list(dict.fromkeys(list(srcs) + list(src))))
    stale = []
    if cur:
        stale = _stale(cur, src, chunks)
        opn = [c for c in cur.get("conflicts") or [] if not c.get("decision")]
        if stale:
            state = "stale"
        elif cur.get("status") == "approved":
            state = "approved"
        elif cur.get("status") == "changes":
            state = "changes"
        elif opn:
            state = "conflict"
        else:
            state = "ready"
        version, goal = cur.get("version"), mask(cur.get("goal") or "")
        points = [dict(pt) for pt in cur.get("points") or []]
        conflicts = [dict(c, open=not c.get("decision")) for c in cur.get("conflicts") or []]
        merged_count = cur.get("merged_count", 0)
    else:
        state = "draft" if missing else ("merging" if len(src) >= 2 else "ready")
        only = list(src)[0] if len(src) == 1 else None
        version = _bv(src[only]) if only else None
        goal = detail.get("%s/goal" % only, {}).get("text", "") if only else ""
        points = []
        for sec in SECTION_ORDER[1:]:
            for pid, d in detail.items():
                if d["section"] == sec and d["chunk"] in src:
                    points.append({"section": sec, "text": d["text"], "from": [pid], "dropped_detail": None,
                                   "by": "sources"})
        for i, pt in enumerate(points):
            pt["n"] = i + 1
        conflicts, merged_count = [], 0
    for pt in points:
        pt["text"] = mask(pt.get("text") or "")
        pt["section_ua"] = SECTION_UA.get(pt.get("section"), pt.get("section"))
        pt["sources"] = [{k: detail[i][k] for k in ("id", "chunk", "subject", "section", "text")} if i in detail
                         else {"id": i, "chunk": i.split("/")[0], "subject": "", "section": "", "text": ""}
                         for i in pt.get("from") or []]
    n_open = sum(1 for c in conflicts if c["open"])
    miss = [{"chunk": c["id"], "subject": c.get("subject") or ""} for c in missing]
    label = {
        "draft": "чернетка: ще пишуть бриф %s" % ", ".join(m["subject"] or m["chunk"] for m in miss),
        "merging": "головний розум зводить %d брифи" % len(src),
        "ready": "готовий до затвердження, версія %s" % version,
        "conflict": "є суперечності: %d не вирішено" % n_open,
        "stale": "бриф змінився після зведення (%s), чекає нової версії" % "; ".join(stale),
        "changes": "ти попросив змін, чекає нової версії",
        "approved": "затверджено %s" % hhmm((cur or {}).get("approved_ts")),
    }[state]
    return {
        "task": slug, "title": t.get("title") or slug, "folder": t.get("folder"),
        "state": state, "state_ua": STATE_UA[state], "label": label, "approvable": state == "ready",
        "version": version, "submitted": bool(cur), "auto": bool(cur and cur.get("auto")) or not cur,
        "goal": goal, "goal_dropped": (cur or {}).get("goal_dropped"),
        "extra": _src_extra(slug, chunks, list(srcs)),
        "goals": [{k: d[k] for k in ("id", "chunk", "subject", "text")} for d in detail.values()
                  if d["section"] == "goal" and d["chunk"] in srcs],
        "points": points, "conflicts": conflicts, "conflicts_open": n_open,
        "changes": list((cur or {}).get("changes") or []), "asked": list((fin or {}).get("asked") or []),
        "sources": srcs, "n_sources": len(srcs), "n_expected": len(srcs) + len(missing), "missing": miss,
        "stale": stale, "merged_count": merged_count,
        "merged": [{"n": pt["n"], "from": pt["from"]} for pt in points if len(pt.get("from") or []) > 1],
        "ts": (cur or {}).get("ts"), "approved_ts": (cur or {}).get("approved_ts"),
    }


def _main_only(slug, what):
    m = main_for_task(slug)
    if m and m.get("session") != me(required=False):
        raise Refused("%s: only the main mind of this task's folder may do this (%s)" % (what, m.get("session")))


def _ints(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def next_conflict(slug):
    """First conflict number never used in this task (final.json and final-history.jsonl)."""
    n = 0
    recs = read_jsonl(os.path.join(tdir(slug), "final-history.jsonl")) + [load_final(slug) or {}]
    for r in recs:
        for c in r.get("conflicts") or []:
            m = re.match(r"^C(\d+)$", str(c.get("id", "")) if isinstance(c, dict) else "")
            if m:
                n = max(n, int(m.group(1)))
    return n + 1


FINAL_SCHEMA = """final submit --file <final.json>: the merged brief, written by the main mind from `board brief <slug> <chunk> --points`.

{
 "goal": str,                      the task goal (source goals count as covered when it is non-empty)
 "goal_dropped": str (optional),   why a number/date/name/negation of a source goal is in neither goal nor any point
 "points": [{                      in order; numbered 1.. by position
   "section": "goal"|"build"|"not"|"proof"|"assume"|"whole",
   "text": str,
   "from": [source point ids],     e.g. "a/build1", "a/goal"; [] = added by the main mind (stored by: "main")
   "dropped_detail": str (optional) why a number, date, `code`, NAME, name, negation or exception of a source is not in text
 }],                               stored with "n" and "by" ("sources", "main", "split"): do not send them
 "conflicts": [{                   ids C1, C2.. are given by the board and never reused in a task
   "title": str, "why": str,
   "claims": [{"from": source id, "text": str}],          2 or more
   "options": [{"label": str, "note": str, "recommended": bool}],   2 or more, exactly one recommended
   "affects": [point numbers or source ids]
 }],
 "changes": [str],                 what changed against the previous version
 "resplit_ok": str (optional)      why ids the owner split are merged again
}
Every source point id must be in some point's "from" or some conflict claim. Sources of one point share a section
(assume and whole merge with any).

EXAMPLE JSON:
{"goal": "Симулятор ордерів із replay",
 "points": [{"section": "build", "text": "Черга ордерів і replay, затримка 150 мс (див. C1)",
             "from": ["a/build1", "b/build1"], "dropped_detail": "200 мс з replay винесено в C1"}],
 "conflicts": [{"title": "Затримка: 150 чи 200 мс", "why": "брифи називають різну затримку",
                "claims": [{"from": "a/build1", "text": "150 мс"}, {"from": "b/build1", "text": "200 мс"}],
                "options": [{"label": "150 мс", "note": "як у рушії", "recommended": true},
                            {"label": "200 мс", "note": "як у replay"}],
                "affects": [1]}],
 "changes": []}
"""


def check_final(data, known, splits, first_conflict=1):
    """(problems, record parts) for a submitted final. `known`: {source point id: detail}; `splits`: id groups."""
    P = []
    if not isinstance(data, dict):
        return ["the file must hold a JSON object"], None
    goal = data.get("goal")
    if not isinstance(goal, str):
        P.append("goal must be a string")
        goal = ""
    goal = mask(goal.strip())
    raw_pts = data.get("points")
    raw_cf = data.get("conflicts") or []
    changes = data.get("changes") or []
    if not isinstance(raw_pts, list) or not raw_pts:
        return P + ["points must be a non-empty list"], None
    if not isinstance(raw_cf, list):
        return P + ["conflicts must be a list"], None
    if not isinstance(changes, list) or not all(isinstance(x, str) for x in changes):
        P.append("changes must be a list of strings")
        changes = []
    resplit = data.get("resplit_ok")
    pts, used = [], set()
    for i, rp in enumerate(raw_pts):
        n = i + 1
        if not isinstance(rp, dict):
            P.append("point %d: must be an object" % n)
            continue
        sec, text, frm, dd = rp.get("section"), rp.get("text"), rp.get("from") or [], rp.get("dropped_detail")
        if sec not in SECTIONS + ("whole",):
            P.append("point %d: section %r is not one of %s" % (n, sec, ", ".join(SECTIONS)))
        if not isinstance(text, str) or not text.strip():
            P.append("point %d: text is empty" % n)
            text = ""
        if not isinstance(frm, list) or not all(isinstance(x, str) for x in frm):
            P.append("point %d: from must be a list of point ids" % n)
            frm = []
        if dd is not None and not (isinstance(dd, str) and dd.strip()):
            P.append("point %d: dropped_detail must be a non-empty string when given" % n)
            dd = None
        text, dd = mask(one_line(text)), mask(one_line(dd)) if dd else None
        frm = list(dict.fromkeys(frm))
        for x in frm:
            if x not in known:
                P.append("point %d: unknown source id %s" % (n, x))
        used.update(frm)
        pts.append({"n": n, "section": sec, "text": text, "from": frm, "dropped_detail": dd,
                    "by": "main" if not frm else "sources"})
    cfs = []
    for i, rc in enumerate(raw_cf):
        cn = "C%d" % (i + first_conflict)
        if not isinstance(rc, dict):
            P.append("conflict %s: must be an object" % cn)
            continue
        claims = rc.get("claims") if isinstance(rc.get("claims"), list) else []
        opts = rc.get("options") if isinstance(rc.get("options"), list) else []
        if not one_line(rc.get("title") if isinstance(rc.get("title"), str) else ""):
            P.append("conflict %s: needs a title" % cn)
        if not one_line(rc.get("why") if isinstance(rc.get("why"), str) else ""):
            P.append("conflict %s: needs a why" % cn)
        good_claims = [c for c in claims if isinstance(c, dict) and isinstance(c.get("from"), str)
                       and isinstance(c.get("text"), str) and c["text"].strip()]
        if len(good_claims) < 2 or len(good_claims) != len(claims):
            P.append("conflict %s: needs 2+ claims, each {from: <id>, text}" % cn)
        for c in good_claims:
            if c["from"] not in known:
                P.append("conflict %s: unknown source id %s" % (cn, c["from"]))
            used.add(c["from"])
        good_opts = [o for o in opts if isinstance(o, dict) and isinstance(o.get("label"), str) and o["label"].strip()]
        if len(good_opts) < 2 or len(good_opts) != len(opts):
            P.append("conflict %s: needs 2+ options, each with a label" % cn)
        if sum(1 for o in good_opts if o.get("recommended") is True) != 1:
            P.append("conflict %s: exactly one option must be recommended" % cn)
        aff = rc.get("affects") or []
        if not isinstance(aff, list):
            P.append("conflict %s: affects must be a list" % cn)
            aff = []
        for x in aff:
            k = _ints(x)
            if not ((k is not None and 1 <= k <= len(raw_pts)) or (isinstance(x, str) and x in known)):
                P.append("conflict %s: affects %r is neither a point number nor a source id" % (cn, x))
        cfs.append({"id": cn, "title": mask(one_line(str(rc.get("title") or ""))), "why": mask(one_line(str(rc.get("why") or ""))),
                    "claims": [{"from": c["from"], "text": mask(one_line(c["text"]))} for c in good_claims],
                    "options": [{"label": mask(one_line(o["label"])), "note": mask(one_line(str(o.get("note") or ""))),
                                 "recommended": o.get("recommended") is True} for o in good_opts],
                    "affects": aff, "decision": None, "decided_ts": None})
    # goals: every source goal's facts must be in the final goal or in some final point (a fact may move there)
    gd = data.get("goal_dropped")
    if gd is not None and not (isinstance(gd, str) and gd.strip()):
        P.append("goal_dropped must be a non-empty string when given")
        gd = None
    gd = mask(one_line(gd)) if gd else None
    everything = " \n".join([goal] + [pt["text"] for pt in pts])
    for pid in sorted(known):
        if known[pid]["section"] == "goal" and not gd:
            lost = meaning_lost(known[pid]["text"], everything, "goal")
            if lost:
                P.append("goal %s: lost %s (put it in goal or a point, or say why in goal_dropped)"
                         % (pid, ", ".join(lost)))
    # a. coverage
    for pid in known:
        if pid in used or (pid.endswith("/goal") and goal):
            continue
        P.append("source point %s is in no point's from and no conflict claim: «%s»" % (pid, known[pid]["text"][:80]))

    def covered(pt):
        for c in cfs:
            for x in c["affects"]:
                if _ints(x) == pt["n"] or x in pt["from"]:
                    return True
            if len({cl["from"] for cl in c["claims"]} & set(pt["from"])) >= 1:
                return True
        return False

    for pt in pts:
        frm = [x for x in pt["from"] if x in known]
        if not frm:
            continue
        n, dd = pt["n"], pt["dropped_detail"]
        # e. sections
        secs = {known[x]["section"] for x in frm} - set(FLEX)
        if len(secs) > 1:
            P.append("point %d: merges different sections (%s): only assume merges with another section"
                     % (n, ", ".join(sorted(secs))))
        elif secs and pt["section"] not in secs and pt["section"] not in FLEX:
            P.append("point %d: section %s, but its sources are %s" % (n, pt["section"], list(secs)[0]))
        # b. facts kept
        if len(frm) > 1 or not same_text(known[frm[0]]["text"], pt["text"]):
            for x in frm:
                lost = meaning_lost(known[x]["text"], pt["text"], pt["section"])
                if lost and not dd:
                    P.append("point %d: lost %s from %s (put it back or say why in dropped_detail)"
                             % (n, ", ".join(lost), x))
        # c. contradicting sources
        if len(frm) > 1 and not dd and not covered(pt):
            clash = number_clash([known[x]["text"] for x in frm])
            if clash:
                P.append("point %d: sources disagree on numbers (%s): add a conflict or dropped_detail"
                         % (n, "; ".join(clash)))
            neg = [x for x in frm if negated(known[x]["text"])]
            if neg and len(neg) < len(frm):
                P.append("point %d: %s says no/not and %s does not: add a conflict or dropped_detail"
                         % (n, ", ".join(neg), ", ".join(x for x in frm if x not in neg)))
        # split undo
        for g in splits:
            both = sorted(set(g) & set(frm))
            if len(both) >= 2 and not (isinstance(resplit, str) and resplit.strip()):
                P.append("point %d: merges %s again, which the owner split; add \"resplit_ok\": \"<reason>\""
                         % (n, " + ".join(both)))
    return P, {"goal": goal, "goal_dropped": gd, "points": pts, "conflicts": cfs, "changes": [mask(one_line(x)) for x in changes],
               "resplit_ok": resplit if isinstance(resplit, str) and resplit.strip() else None}


def _merged_count(points, detail):
    total = sum(1 for d in detail.values() if d["section"] != "goal")
    return max(0, total - sum(1 for pt in points if pt.get("from")))


def _approve_chunks(slug, chunks, targets, why=""):
    for c in targets:
        c["status"] = "approved"
        c["updated"] = now()
        add_event(slug, "approve", "brief for chunk %s approved" % c["id"])
    if targets and why:
        add_event(slug, "final", "approved without a final brief (%s): %s" % (", ".join(c["id"] for c in targets), why))
    if targets:
        save_chunks(slug, chunks)


def cmd_final(a):
    """board final submit|show|decide|split|changes|approve <slug>. Namespace: slug, action, and as relevant
    file (submit), id (decide: C1), n (split), text (decide, changes), version (approve; split optional), json (show)."""
    slug = check_name("task", a.slug)
    act = a.action
    if act == "show":
        v = final_view(slug)
        if getattr(a, "json", False):
            jout(v)
        else:
            out(final_text(v, slug))
        return 0, False
    if act == "submit":
        if not getattr(a, "file", None):
            raise Bad("final submit needs --file <final.json>")
        try:
            with open(os.path.expanduser(a.file), encoding="utf-8") as f:
                data = json.load(f)
        except OSError as e:
            raise Bad("cannot read %s: %s" % (a.file, e.strerror))
        except ValueError as e:
            raise Bad("%s is not valid JSON: %s" % (a.file, e))
    text = one_line(getattr(a, "text", None))
    if act in ("decide", "changes") and not text:
        raise Bad("final %s needs --text" % act)
    with Lock():
        load_task(slug)
        _main_only(slug, "final " + act)
        chunks = load_chunks(slug)
        fin = load_final(slug)
        src, missing = _round(chunks)
        cur = _current(fin, src)
        if act == "submit":
            if not src:
                raise Refused("no briefed chunk in %s: nothing to merge" % slug)
            if missing:
                raise Refused("briefs still missing: %s (wait for them, or release the chunk)"
                              % ", ".join(c["id"] for c in missing))
            detail = _src_detail(slug, chunks, list(src))
            splits = [g for g in (fin or {}).get("splits") or [] if isinstance(g, list)]
            problems, rec = check_final(data, detail, splits, next_conflict(slug))
            if problems:
                raise Refused("final refused, %d problem(s):\n%s" % (len(problems), "\n".join(problems)))
            base = max([(fin or {}).get("version") or 0] + ([_bv(c) for c in src.values()] if len(src) == 1 else []))
            new = dict(rec, version=base + 1, ts=now(), by=who(), sources={cid: _bv(c) for cid, c in src.items()},
                       merged_count=_merged_count(rec["points"], detail), status="submitted",
                       asked=list((fin or {}).get("asked") or []), approved_ts=None, splits=splits)
            _save_final(slug, new, fin)
            add_event(slug, "final", "final brief v%d submitted: %d points, %d conflicts, merged %d"
                      % (new["version"], len(new["points"]), len(new["conflicts"]), new["merged_count"]))
            out("final %s: v%d submitted (%d points, %d conflicts)" % (slug, new["version"], len(new["points"]),
                                                                     len(new["conflicts"])))
            return 0, True
        v = final_view(slug)
        if v is None:
            raise Refused("task %s has no final brief and no briefed chunk" % slug)
        if act == "approve":
            ver = _ints(getattr(a, "version", None))
            if ver is None:
                raise Bad("final approve needs --version N (the version the owner read)")
            if v["state"] != "ready":
                raise Refused("final brief of %s is %s: %s" % (slug, v["state"], v["label"]))
            if ver != v["version"]:
                raise VersionMismatch("version %s is not current: the brief changed, read version %s "
                                      "(бриф змінився, прочитай версію %s)" % (ver, v["version"], v["version"]),
                                      v["version"])
            targets = [c for c in chunks if c.get("status") == "briefed" and c["id"] in v["sources"]]
            _approve_chunks(slug, chunks, targets)
            ts = now()
            if cur:
                new = dict(cur, status="approved", approved_ts=ts)
            else:  # one brief passed through: the record of what was approved
                new = {"version": v["version"], "ts": ts, "by": who(), "auto": True, "goal": v["goal"],
                       "points": [{k: pt[k] for k in ("n", "section", "text", "from", "dropped_detail", "by")}
                                  for pt in v["points"]],
                       "conflicts": [], "changes": [], "sources": v["sources"], "merged_count": 0,
                       "status": "approved", "asked": v["asked"], "approved_ts": ts,
                       "splits": (fin or {}).get("splits") or []}
            _save_final(slug, new, fin)
            add_event(slug, "final", "final brief v%s approved (%s)" % (v["version"], ", ".join(c["id"] for c in targets)))
            out("final %s: v%s approved" % (slug, v["version"]))
            for c in targets:
                out("chunk %s/%s: approved" % (slug, c["id"]))
            return 0, True
        ver = _ints(getattr(a, "version", None))
        if act in ("decide", "changes") and ver is not None and ver != v["version"]:
            raise VersionMismatch("version %s is not current: the brief changed, read version %s "
                                  "(бриф змінився, прочитай версію %s)" % (ver, v["version"], v["version"]), v["version"])
        if act == "changes":
            if v["state"] == "approved":
                raise Refused("final brief of %s is already approved" % slug)
            ask = {"ts": now(), "text": mask(text)}
            if cur:
                new = dict(cur, status="changes", asked=list(cur.get("asked") or []) + [ask])
            elif v["state"] == "ready":  # the one brief that passed through: kept, waiting for a newer version
                new = {"version": v["version"], "ts": now(), "by": who(), "auto": True, "goal": v["goal"],
                       "points": [{k: pt[k] for k in ("n", "section", "text", "from", "dropped_detail", "by")}
                                  for pt in v["points"]],
                       "conflicts": [], "changes": [], "sources": v["sources"], "merged_count": 0,
                       "status": "changes", "asked": v["asked"] + [ask], "approved_ts": None,
                       "splits": (fin or {}).get("splits") or []}
            else:  # draft / merging: only the request is kept, for the version being written
                new = {"stub": True, "version": (fin or {}).get("version") or 0, "status": "changes",
                       "asked": v["asked"] + [ask], "splits": (fin or {}).get("splits") or []}
            _save_final(slug, new, fin)
            add_event(slug, "final", "owner asked for changes in the final brief: %s" % ask["text"])
            out("final %s: changes asked" % slug)
            return 0, True
        if not cur or v["state"] == "approved":
            raise Refused("final brief of %s is %s: nothing to %s" % (slug, v["state"], act))
        if act == "decide":
            cid = getattr(a, "id", None)
            c = next((x for x in cur.get("conflicts") or [] if x.get("id") == cid), None)
            if c is None:
                raise Bad("no conflict %s in the final brief of %s" % (cid, slug))
            lab = next((o["label"] for o in c.get("options") or [] if o.get("label", "").casefold() == text.casefold()), None)
            new = json.loads(json.dumps(cur))
            c = next(x for x in new["conflicts"] if x.get("id") == cid)
            c["decision"] = mask(lab or text)
            c["decided_ts"] = now()
            new["version"] = (cur.get("version") or 0) + 1
            new["ts"] = c["decided_ts"]
            new["changes"] = list(cur.get("changes") or []) + ["%s: вирішено «%s»" % (cid, c["decision"])]
            _save_final(slug, new, cur)
            add_event(slug, "final", "%s decided: %s (final brief v%d)" % (cid, c["decision"], new["version"]))
            out("final %s: %s decided, v%d" % (slug, cid, new["version"]))
            return 0, True
        if act == "split":
            n = _ints(getattr(a, "n", None))
            ver = _ints(getattr(a, "version", None))
            if ver is not None and ver != cur.get("version"):
                raise VersionMismatch("version %s is not current: read version %s (прочитай версію %s)"
                                      % (ver, cur.get("version"), cur.get("version")), cur.get("version"))
            pts = cur.get("points") or []
            pt = next((x for x in pts if x.get("n") == n), None)
            if pt is None:
                raise Bad("no point %s in the final brief of %s" % (getattr(a, "n", None), slug))
            if len(pt.get("from") or []) < 2:
                raise Refused("point %s has one source: nothing to split" % n)
            detail = _src_detail(slug, chunks, list(cur.get("sources") or {}))
            gone = [x for x in pt["from"] if x not in detail]
            if gone:
                raise Refused("source %s is no longer in its brief: the final is stale, wait for a new version"
                              % ", ".join(gone))
            newpts, remap = [], {}
            for x in pts:
                if x is pt:
                    remap[x["n"]] = []
                    for sid_ in pt["from"]:
                        d = detail[sid_]
                        sec = d["section"] if d["section"] in SECTIONS[1:] else pt.get("section")
                        newpts.append({"section": sec, "text": d["text"], "from": [sid_], "dropped_detail": None,
                                       "by": "split"})
                        remap[x["n"]].append(len(newpts))
                else:
                    newpts.append(dict(x))
                    remap[x["n"]] = [len(newpts)]
            for i, x in enumerate(newpts):
                x["n"] = i + 1
            cfs = []
            for c in cur.get("conflicts") or []:
                aff = []
                for y in c.get("affects") or []:
                    k = _ints(y)
                    aff.extend(remap.get(k, []) if k is not None else [y])
                cfs.append(dict(c, affects=aff))
            note = "Роз'єднано пункт %d: %s" % (n, " + ".join(pt["from"]))
            new = dict(cur, version=(cur.get("version") or 0) + 1, ts=now(), points=newpts, conflicts=cfs,
                       changes=list(cur.get("changes") or []) + [note],
                       status="changes" if cur.get("status") == "changes" else "submitted",
                       merged_count=_merged_count(newpts, detail),
                       splits=list(cur.get("splits") or []) + [sorted(pt["from"])])
            _save_final(slug, new, cur)
            add_event(slug, "final", "final brief v%d: %s" % (new["version"], note))
            out("final %s: point %d split, v%d" % (slug, n, new["version"]))
            return 0, True
    raise Bad("unknown final action %r" % act)


def final_text(v, slug):
    """The final brief as readable Ukrainian text for the chat."""
    if v is None:
        return "Фінального брифу для %s ще немає." % slug
    L = ["Фінальний бриф: %s" % v["title"], "Стан: %s%s" % (v["label"],
         "" if v["state"] not in ("ready",) else " — затвердити: `board final approve %s --version %s`" % (slug, v["version"]))]
    if v["goal"]:
        L += ["", "## Мета", v["goal"]]
        if v.get("goal_dropped"):
            L.append("(Пояснення до мети: %s)" % v["goal_dropped"])
    elif v["goals"]:
        L += ["", "## Мета (з брифів)"] + ["- %s [%s]" % (g["text"], g["id"]) for g in v["goals"]]
    last = None
    for pt in v["points"]:
        if pt["section"] != last:
            L += ["", "## %s" % pt["section_ua"]]
            last = pt["section"]
        s = "%d. %s" % (pt["n"], pt["text"])
        if pt["from"]:
            s += " [%s]" % ", ".join(pt["from"])
        else:
            s += " [додав головний розум]"
        if pt.get("dropped_detail"):
            s += " (Пояснення до зведення: %s)" % pt["dropped_detail"]
        L.append(s)
    if v["conflicts"]:
        L += ["", "## Суперечності"]
        for c in v["conflicts"]:
            L.append("%s. %s — %s" % (c["id"], c["title"], ("вирішено: %s" % c["decision"]) if c.get("decision") else "не вирішено"))
            L.append("   Чому: %s" % c["why"])
            for cl in c["claims"]:
                L.append("   [%s] %s" % (cl["from"], cl["text"]))
            for o in c["options"]:
                L.append("   - %s%s%s" % (o["label"], (": " + o["note"]) if o.get("note") else "",
                                         " (рекомендую)" if o.get("recommended") else ""))
            if not c.get("decision"):
                L.append("   Відповідь: `board final decide %s %s --text \"<варіант>\"`" % (slug, c["id"]))
    if v["changes"]:
        L += ["", "## Що змінилось"] + ["- %s" % x for x in v["changes"]]
    if v["asked"]:
        L += ["", "## Ти просив"] + ["- %s %s" % (hhmm(x.get("ts")), x.get("text")) for x in v["asked"]]
    if v.get("extra"):
        L += ["", "## Ще в брифах (не зводиться)"] + ["- [%s%s] %s" % (e["chunk"], (" / " + e["heading"]) if e["heading"]
                                                                       else "", e["text"]) for e in v["extra"]]
    if v["missing"]:
        L += ["", "Ще пишуть бриф: %s" % ", ".join(m["subject"] or m["chunk"] for m in v["missing"])]
    merged = [pt for pt in v["points"] if len(pt["from"]) > 1]
    if merged:
        L += ["", "## Об'єднані оригінали"]
        for pt in merged:
            L.append("Пункт %d (об'єднано з %d):" % (pt["n"], len(pt["from"])))
            for s in pt["sources"]:
                L.append("   [%s] %s" % (s["id"], s["text"]))
    return "\n".join(L)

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
    waiting, briefs, auto, work, events, finals = [], [], [], [], [], []
    for t in tasks:
        slug = t["slug"]
        chunks = load_chunks(slug)
        try:
            fv = final_view(slug)
        except Exception:
            fv = None
        if fv:
            finals.append((t, fv))
        for r in load_decisions(slug):
            if r.get("status") == "waiting-owner":
                waiting.append((t, r))
            elif r.get("status") == "auto-closed" and not r.get("reviewed"):
                auto.append((t, r))
        for c in chunks:
            if c.get("status") == "briefed" and not fv:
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
            "tasks": tasks, "multi": multi, "waiting": waiting, "briefs": briefs, "auto": auto, "finals": finals,
            "finals_waiting": [(t, f) for t, f in finals if f["state"] in FINAL_WAITING],
            "work": work, "stalled": stalled_rows(30, folders), "events": events[:events_limit]}


FINAL_WAITING = ("ready", "conflict")  # only these wait for the owner


def final_line(t, f):
    return "Фінальний бриф %s: %s" % (t.get("title") or t["slug"], f["label"])


def hhmm(ts):
    t = parse_ts(ts or "")
    return t.strftime("%d.%m %H:%M") if t else (ts or "")


def digest_text(v):
    L = []
    L.append("## Чекає на тебе")
    if not v["waiting"] and not v["briefs"] and not v["goals_waiting"] and not v["finals_waiting"]:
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
    for t, f in v["finals_waiting"]:
        L.append("- %s (`board final show %s`)" % (final_line(t, f), t["slug"]))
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
    for t, f in v["finals"]:
        if f["state"] not in FINAL_WAITING:
            L.append("- " + final_line(t, f))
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
            "finals": [{"task": t["slug"], "title": f["title"], "state": f["state"], "label": f["label"],
                        "line": final_line(t, f), "version": f["version"], "approvable": f["approvable"],
                        "waiting": f["state"] in FINAL_WAITING, "n_sources": f["n_sources"],
                        "n_expected": f["n_expected"], "conflicts_open": f["conflicts_open"]} for t, f in v["finals"]],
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
    if not v["waiting"] and not v["briefs"] and not v["goals_waiting"] and not v["finals_waiting"]:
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
    for t, f in v["finals_waiting"]:
        H.append('<div class="q">%s</div>' % e(final_line(t, f)))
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
    s.add_argument("--points", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_brief)

    s = sub.add_parser("approve")
    s.add_argument("slug")
    s.add_argument("id", nargs="?")
    s.add_argument("--all", action="store_true")
    s.add_argument("--no-final", dest="no_final")
    s.set_defaults(fn=cmd_approve)

    s = sub.add_parser("point")
    s.add_argument("slug")
    s.add_argument("id")
    s.add_argument("--kind", required=True)
    s.add_argument("--text", required=True)
    s.set_defaults(fn=cmd_point)

    s = sub.add_parser("stages")
    s.add_argument("slug")
    s.add_argument("id")
    s.add_argument("--set")
    s.add_argument("--next", action="store_true")
    s.add_argument("--at", type=int)
    s.add_argument("--done", action="store_true")
    s.set_defaults(fn=cmd_stages)

    s = sub.add_parser("final", epilog=FINAL_SCHEMA, formatter_class=argparse.RawDescriptionHelpFormatter)
    s.add_argument("action", choices=["submit", "show", "decide", "split", "changes", "approve"])
    s.add_argument("slug")
    s.add_argument("target", nargs="?")
    s.add_argument("--file")
    s.add_argument("--text")
    s.add_argument("--version", type=int)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_final)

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
    if a.cmd == "final":
        if a.action == "decide":
            if not a.target:
                raise Bad("final decide needs <slug> <conflict id, e.g. C1>")
            a.id = a.target
        if a.action == "split":
            if _ints(a.target) is None:
                raise Bad("final split needs <slug> <point number>")
            a.n = _ints(a.target)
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
