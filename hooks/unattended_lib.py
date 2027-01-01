"""Is this session an unattended run? Shared by ask-gate.py and task-contract.py (a module, not a hook: no stdin, no output).

A scheduled goal-loop run has nobody to answer. Its FIRST prompt holds the line `[unattended-run goal=<slug>]` on its own
(skill `goal-loop`, section 3, the scheduled task's prompt). "First prompt" = the first owner-typed entry of the transcript:
not meta, not a sidechain, not a tool result, not an app notification. Any error means "an ordinary session".
"""
import json
import re

UNATTENDED = re.compile(r"^[ \t]*\[unattended-run goal=([A-Za-z0-9._-]+)\][ \t]*$", re.M)
SYSTEM_PREFIXES = ("<task-notification", "<side-sessions-event", "<ci-monitor-event", "[Artifact comment", "<local-command",
                   "[SYSTEM NOTIFICATION", "Caveat:", "<command-message", "[Request interrupted")
TAG = re.compile(r"<(system-reminder)>.*?</\1>", re.S)
FIRST_SCAN_LINES = 400  # the first prompt is within the first few lines; never read a whole long transcript for it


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
