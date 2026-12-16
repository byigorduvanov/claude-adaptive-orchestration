#!/usr/bin/env python3
"""Nobody forgets the key points (contract 2026-12-16 board-pane-redesign, section 4).

Board children only: a session in `<board root>/children.json`, or one whose transcript's first user message holds a valid
`[board-child task=… chunk=…]` marker (board_lib). Every other session exits at once.

- PostToolUse (Bash|Edit|Write|MultiEdit|Agent): counts calls. When the chunk is in_progress, or pending/briefed (research
  before the brief is approved), and both 8 minutes and 12 calls passed since the chunk's last point (or since
  registration), prints additionalContext asking for one `board point` in the owner's language, and for `board stages
  --set` when the chunk has none. At most once per 5 minutes.
- Stop: when the turn made 5+ counted calls and added no point, or the chunk is in_progress with no stages: blocks once
  with the exact command to run. `stop_hook_active` true (or the previous Stop blocked) → never blocks.
- A chunk that is done/failed, a closed task, a chunk with no owner or owned by another session (children.json
  `session`, else env CLAUDE_CODE_HOST_SESSION_ID): silent.

State per session: `<board root>/nudge/<session id>.json`; a corrupt one starts fresh. Exits 0 and prints nothing on any
error of its own.
"""
import json
import os
import re
import sys
import time

COUNTED = ("Bash", "Edit", "Write", "MultiEdit", "Agent", "Task")
ACTIVE = ("in_progress", "pending", "briefed")
MIN_SECONDS = 8 * 60
MIN_CALLS = 12
NUDGE_EVERY = 5 * 60
STOP_CALLS = 5
BOARD = "~/.claude/bin/board"
SAFE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")


def epoch(ts):
    import datetime
    try:
        t = datetime.datetime.fromisoformat(str(ts))
        if t.tzinfo is None:
            t = t.astimezone()
        return t.timestamp()
    except Exception:
        return None


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, type(default)) else default
    except Exception:
        return default


def write_state(path, st):
    import tempfile
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".nudge.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(st, f)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def last_point_ts(r, task, chunk):
    last = None
    try:
        with open(os.path.join(r, "tasks", task, "points.jsonl"), encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("chunk") == chunk:
                    last = d.get("ts")
    except OSError:
        pass
    return epoch(last) if last else None


def point_cmd(task, chunk):
    return ('%s point %s %s --kind found|decided|changed|checked|stuck --text "<one line, in the owner\'s language '
            '(Ukrainian): what you found, decided, changed, checked or where you are stuck>"' % (BOARD, task, chunk))


def stages_cmd(task, chunk):
    return '%s stages %s %s --set "<stage 1>|<stage 2>|<stage 3>"' % (BOARD, task, chunk)


def main():
    data = json.load(sys.stdin)
    if not isinstance(data, dict):
        return
    event = data.get("hook_event_name")
    if event == "PostToolUse":
        if data.get("tool_name") not in COUNTED:
            return
    elif event != "Stop":
        return
    sid = str(data.get("session_id") or "")
    if not SAFE.match(sid):
        return
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import board_lib
    r = board_lib.root()
    kid = board_lib.listed_child(sid, r)
    if kid:
        task, chunk, registered = str(kid.get("task") or ""), str(kid.get("chunk") or ""), kid.get("registered")
        host = str(kid.get("session") or "")
    else:
        m = board_lib.transcript_child(data, r)
        if not m:
            return
        task, chunk, registered = m[0], m[1], None
        host = ""
    host = host or os.environ.get("CLAUDE_CODE_HOST_SESSION_ID", "")
    if not (SAFE.match(task) and SAFE.match(chunk)):
        return
    t = read_json(os.path.join(r, "tasks", task, "task.json"), {})
    if t.get("status") != "open":
        return
    c = next((x for x in read_json(os.path.join(r, "tasks", task, "chunks.json"), []) if isinstance(x, dict)
              and x.get("id") == chunk), None)
    if not c or c.get("status") not in ACTIVE:
        return
    if not c.get("owner") or c.get("owner") != host:
        return  # no owner yet, or the chunk belongs to another session
    status, has_stages = c.get("status"), bool(c.get("stages"))
    now = time.time()
    spath = os.path.join(r, "nudge", sid + ".json")
    st = read_json(spath, {})
    if not st:
        st = {"base": epoch(registered) or now, "calls": 0, "turn_calls": 0, "turn_start": now}
    lp = last_point_ts(r, task, chunk)
    if lp and lp != st.get("last_point"):
        st["last_point"], st["base"], st["calls"] = lp, lp, 0
    for k, dv in (("base", now), ("calls", 0), ("turn_calls", 0), ("turn_start", now), ("last_nudge", 0)):
        if not isinstance(st.get(k), (int, float)):
            st[k] = dv
    if event == "PostToolUse":
        st["calls"] += 1
        st["turn_calls"] += 1
        msg = None
        if now - st["base"] >= MIN_SECONDS and st["calls"] >= MIN_CALLS and now - st["last_nudge"] >= NUDGE_EVERY:
            st["last_nudge"] = now
            mins = int((now - st["base"]) // 60)
            msg = ("Board child %s/%s: %d tool calls and %d minutes without a key point. The owner follows your work "
                   "only through these lines. Write one now: `%s`." % (task, chunk, st["calls"], mins, point_cmd(task, chunk)))
            if not has_stages:
                msg += " This chunk has no stages yet: also `%s` (2-9 short names, then `--next` as you go)." \
                       % stages_cmd(task, chunk)
        write_state(spath, st)
        if msg:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}},
                             ensure_ascii=False))
        return
    # Stop
    no_point = st["turn_calls"] >= STOP_CALLS and not (lp and lp + 1 > st["turn_start"])  # point ts has whole seconds
    no_stages = status == "in_progress" and not has_stages
    block = (no_point or no_stages) and not data.get("stop_hook_active") and not st.get("blocked")
    st["blocked"] = bool(block)
    st["turn_calls"], st["turn_start"] = 0, now
    write_state(spath, st)
    if block:
        need = []
        if no_point:
            need.append("this turn made tool calls but added no key point: run `%s`" % point_cmd(task, chunk))
        if no_stages:
            need.append("the chunk is in progress with no stages: run `%s`" % stages_cmd(task, chunk))
        print(json.dumps({"decision": "block", "reason": "Board child %s/%s, before you stop: %s." % (
            task, chunk, "; and ".join(need))}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
