#!/usr/bin/env python3
"""Board child contract (spec: ~/work/.plans/2026-12-15-single-entry-main-mind/board-spec.md, section 3).

A "board child" is an orchestrator session started by the main mind for one chunk of a task. It never asks the owner:
its brief, questions, decisions and results go to the board (`~/.claude/bin/board`), and the main mind shows them.

- UserPromptSubmit: when this session's `session_id` is in `<board root>/children.json`, or the prompt has the marker
  line `[board-child task=<slug> chunk=<id>]` (then this hook registers it in children.json under the board lock),
  print the child contract as context. Any other session gets nothing. The marker counts only when
  `<board root>/tasks/<slug>/task.json` exists and this session is not the main mind (`main.json` `cc_session`): a pasted
  quote of a marker for a missing task, or in the main mind, registers nothing. The main mind is never a child, even if
  children.json lists it. A children.json that exists but does not parse is never overwritten.
- PreToolUse on `mcp__ccd_session__start_session`: in a child session a card for the owner (`initiation`
  `own_initiative` or `offer`) is denied; `user_asked` (a worker session) goes through. A child here is a session in
  children.json or one whose transcript's first user message holds a valid marker (board_lib.transcript_child), so a
  failed registration does not let a child offer cards.

Board root: env `BOARD_ROOT`, else `~/.claude/board`. Exits 0 and prints nothing on any internal error.
"""
import datetime
import fcntl
import json
import os
import re
import sys
import tempfile
import time

try:
    import board_lib  # shared marker / transcript helper (ask-gate.py uses the same); missing means children.json only
except Exception:
    board_lib = None

MARKER = re.compile(r"^[ \t]*\[board-child task=([A-Za-z0-9._-]+) chunk=([A-Za-z0-9._-]+)\][ \t]*$", re.M)
CARD_INITIATIONS = ("own_initiative", "offer")
START_SESSION = "mcp__ccd_session__start_session"
LOCK_WAIT = 2.0  # seconds (0.5 until 2026-12-15b); hook timeout is 5 s, a lock still busy after this skips the registration
# (the session still counts as a child through the marker in its transcript's first user message)


def root():
    return os.environ.get("BOARD_ROOT") or os.path.expanduser("~/.claude/board")


def load_children(r):
    try:
        with open(os.path.join(r, "children.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def main_ccs(r):
    """cc_session of every main mind: main.json (the default) and each folder of mains.json; empty when unknown."""
    ids = set()
    for name in ("main.json", "mains.json"):
        try:
            with open(os.path.join(r, name), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict):
            continue
        entries = [d] if name == "main.json" else list((d.get("folders") or {}).values()) if isinstance(d.get("folders"), dict) else []
        for e in entries:
            if isinstance(e, dict) and e.get("cc_session"):
                ids.add(str(e["cc_session"]))
    return ids


def is_main(r, sid):
    return bool(sid) and sid in main_ccs(r)


def task_exists(r, task):
    return os.path.isfile(os.path.join(r, "tasks", task, "task.json"))


def valid_marker(r, sid, prompt):
    """(task, chunk) of a marker line that may register this session, else None (same rule in task-contract.py)."""
    m = MARKER.search(prompt) if isinstance(prompt, str) else None
    if not m or is_main(r, sid) or not task_exists(r, m.group(1)):
        return None
    return m.group(1), m.group(2)


def child_entry(r, sid):
    """This session's children.json entry, or None; the main mind is never a child."""
    if not sid or is_main(r, sid):
        return None
    me = load_children(r).get(sid)
    return me if isinstance(me, dict) else None


def contract(task, chunk):
    return (
        f"You are a board child for task {task}, chunk {chunk}. Never ask the owner: no AskUserQuestion, no proposal "
        "cards. Your brief, questions, decisions and results go to the board with `~/.claude/bin/board` (skill "
        "`orchestrator-child`). Read your inbox (`board inbox`) at every step boundary."
    )


def register(r, sid, task, chunk):
    """Store this session in children.json (both ids, task, chunk) under the board lock, atomically."""
    os.makedirs(r, exist_ok=True)
    with open(os.path.join(r, ".lock"), "a") as lk:
        deadline = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    return False
                time.sleep(0.02)
        try:
            path = os.path.join(r, "children.json")
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        kids = json.load(f)
                except ValueError:
                    return False  # corrupt: never overwrite what we cannot read
                if not isinstance(kids, dict):
                    return False
            else:
                kids = {}
            old = kids.get(sid) or {}
            if not isinstance(old, dict):
                old = {}
            host = os.environ.get("CLAUDE_CODE_HOST_SESSION_ID", "")
            if old.get("task") == task and old.get("chunk") == chunk and (old.get("session") or not host):
                return True
            kids[sid] = {
                "session": host or old.get("session", ""),
                "task": task,
                "chunk": chunk,
                "registered": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            }
            fd, tmp = tempfile.mkstemp(dir=r, prefix=".children.", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(kids, f, ensure_ascii=False, indent=1)
                os.replace(tmp, os.path.join(r, "children.json"))
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            return True
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def on_prompt(data, r):
    sid = str(data.get("session_id") or "")
    prompt = data.get("prompt") or ""
    m = valid_marker(r, sid, prompt)
    if m:
        task, chunk = m
        if sid:
            try:
                register(r, sid, task, chunk)
            except Exception:
                pass  # registration failed: the contract is still printed for this prompt
        print(contract(task, chunk))
        return
    me = child_entry(r, sid)
    if me:
        print(contract(me.get("task", "?"), me.get("chunk", "?")))


def on_tool(data, r):
    if data.get("tool_name") != START_SESSION:
        return
    sid = str(data.get("session_id") or "")
    me = child_entry(r, sid)
    if not me and board_lib:
        m = board_lib.transcript_child(data, r)
        me = {"task": m[0], "chunk": m[1]} if m else None
    if not me:
        return
    inp = data.get("tool_input")
    initiation = inp.get("initiation") if isinstance(inp, dict) else None
    if initiation not in CARD_INITIATIONS:
        return
    reason = (
        f"Board child (task {me.get('task', '?')}, chunk {me.get('chunk', '?')}): no proposal cards for the owner. "
        "Put the proposal on the board (`board ask` / `board event`) for the main mind; a worker session you start "
        "yourself uses initiation \"user_asked\"."
    )
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}))


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    r = root()
    event = data.get("hook_event_name")
    if event == "PreToolUse" or (event is None and "tool_name" in data):
        on_tool(data, r)
    elif event == "UserPromptSubmit" or (event is None and "prompt" in data):
        on_prompt(data, r)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
