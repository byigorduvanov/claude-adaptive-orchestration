"""Shared helpers for the board hooks (spec: ~/work/.plans/2026-12-15-single-entry-main-mind/board-spec.md).

Imported by ask-gate.py, board-child.py, task-contract.py, main-mind-nocode.py and bagmode/phone_hook.py. Every
function returns a "nothing special" answer (None / False / "") on any error, so a broken board or transcript never
changes what an ordinary session sees. Not a hook itself: no stdin, no output.

- Main mind: `session_id` is the `cc_session` of `<board root>/main.json` (the default main) or of any folder in
  `<board root>/mains.json` (`{"folders": {<path>: {...}}}`, one main mind per work folder, 2026-12-15).
- Board child marker: a line `[board-child task=<slug> chunk=<id>]` on its own, valid only when
  `<board root>/tasks/<slug>/task.json` exists and the session is not the main mind.
- Unattended run (2026-12-15): a scheduled goal-loop run has nobody to answer. Its FIRST prompt holds the line
  `[unattended-run goal=<slug>]` on its own (skill `goal-loop`, section 3, the scheduled task's prompt).
- "First user message" = the first owner-typed entry of the transcript (not meta, not a sidechain, not a tool
  result, not an app notification), so a marker written once in the first prompt still counts when a later write
  (children.json registration) failed.
"""
import json
import os
import re

MARKER = re.compile(r"^[ \t]*\[board-child task=([A-Za-z0-9._-]+) chunk=([A-Za-z0-9._-]+)\][ \t]*$", re.M)
UNATTENDED = re.compile(r"^[ \t]*\[unattended-run goal=([A-Za-z0-9._-]+)\][ \t]*$", re.M)
SYSTEM_PREFIXES = ("<task-notification", "<side-sessions-event", "<ci-monitor-event", "[Artifact comment", "<local-command",
                   "[SYSTEM NOTIFICATION", "Caveat:", "<command-message", "[Request interrupted")
TAG = re.compile(r"<(system-reminder)>.*?</\1>", re.S)
FIRST_SCAN_LINES = 400  # the first prompt is within the first few lines; never read a whole long transcript for it


def root():
    return os.environ.get("BOARD_ROOT") or os.path.expanduser("~/.claude/board")


def load_json(r, name):
    try:
        with open(os.path.join(r, name), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def main_cc(r=None):
    """cc_session of the default main (main.json), or ""."""
    return str(load_json(r or root(), "main.json").get("cc_session") or "")


def main_ccs(r=None):
    """cc_session of every main mind: the default one and each folder's (mains.json). Empty set on any error."""
    ids = set()
    try:
        r = r or root()
        ids.add(main_cc(r))
        folders = load_json(r, "mains.json").get("folders")
        if isinstance(folders, dict):
            for v in folders.values():
                if isinstance(v, dict):
                    ids.add(str(v.get("cc_session") or ""))
    except Exception:
        pass
    ids.discard("")
    return ids


def is_main(sid, r=None):
    try:
        return bool(sid) and str(sid) in main_ccs(r)
    except Exception:
        return False


def prompt_text(d):
    """Owner-typed text of one transcript entry, or "" when the entry is not an owner prompt."""
    if not isinstance(d, dict) or d.get("type") != "user" or d.get("isSidechain") or d.get("isMeta"):
        return ""
    content = (d.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in content):
            return ""
        content = "\n".join(x.get("text", "") for x in content if isinstance(x, dict) and x.get("type") == "text")
    t = TAG.sub("", content if isinstance(content, str) else "").strip()
    return "" if not t or t.startswith(SYSTEM_PREFIXES) else t


def first_user_text(path):
    """Text of the first owner prompt in the transcript, or "" (no transcript, none yet, any error)."""
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for i, line in enumerate(f):
                if i >= FIRST_SCAN_LINES:
                    break
                try:
                    t = prompt_text(json.loads(line))
                except ValueError:
                    continue
                if t:
                    return t
    except Exception:
        pass
    return ""


def valid_marker(text, sid, r=None):
    """(task, chunk) of a board-child marker line in text that counts for this session, else None."""
    try:
        r = r or root()
        m = MARKER.search(text) if isinstance(text, str) else None
        if not m or is_main(sid, r) or not os.path.isfile(os.path.join(r, "tasks", m.group(1), "task.json")):
            return None
        return m.group(1), m.group(2)
    except Exception:
        return None


def transcript_child(data, r=None):
    """(task, chunk) when the first user message of this session's transcript holds a valid marker, else None."""
    try:
        sid = str(data.get("session_id") or "")
        return valid_marker(first_user_text(data.get("transcript_path")), sid, r)
    except Exception:
        return None


def listed_child(sid, r=None):
    """This session's children.json entry (a dict), or None; the main mind is never a child."""
    try:
        r = r or root()
        if not sid or is_main(sid, r):
            return None
        me = load_json(r, "children.json").get(str(sid))
        return me if isinstance(me, dict) else None
    except Exception:
        return None


def unattended_goal(data, prompt=None):
    """Goal slug when this session is an unattended run, else None.

    The marker counts only in the session's first prompt: the transcript's first user message when there is one, else
    the prompt being submitted (UserPromptSubmit of the first prompt, before the transcript holds it)."""
    try:
        text = first_user_text(data.get("transcript_path"))
        if not text and isinstance(prompt, str):
            text = prompt
        m = UNATTENDED.search(text) if text else None
        return m.group(1) if m else None
    except Exception:
        return None
