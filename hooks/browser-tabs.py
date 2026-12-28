#!/usr/bin/env python3
"""Stop: a session that used the owner's real Chrome (`playwright-main`) in this turn and left its tabs open is
blocked once and asked to close them.

Why (owner 2026-12-03): every playwright-main session gets its own tabs and can never reuse the owner's or another
session's, so parallel sessions left e.g. 3 Telegram Web tabs behind. The pw-ext-mcp.mjs wrapper closes a session's
tabs on `browser_close` and when the session ends, but a finished session that stays open keeps them until then.

Assumes playwright-main runs through bin/pw-ext-mcp.mjs, so `browser_close` really closes the tabs.
Tabs count as closed when the last playwright-main call of the turn is `browser_close` or a `browser_tabs` call whose
result says "No open tabs". A tab the owner must act in (login, 2FA, confirm) may stay: the session says so and
stops again; the hook runs at most once per stop (stop_hook_active), so it cannot loop.
"""
import json
import sys

PREFIX = "mcp__playwright-main__"
SYSTEM_PREFIXES = ("<task-notification", "<side-sessions-event", "<ci-monitor-event", "[Artifact comment", "<local-command",
                   "[SYSTEM NOTIFICATION", "Caveat:", "<command-message", "[Request interrupted")
REASON = ("Browser tabs rule: you used the owner's real Chrome (playwright-main) in this turn and your tabs are still open "
          "there. Every session's tabs stay until it closes them, so parallel sessions pile up duplicates (owner 2026-12-03: "
          "3 Telegram tabs). Close them now with browser_close (closes every tab this session opened). Keep a tab only if "
          "the owner must act in it (login, 2FA, confirm) or asked to keep it, and then say in your closing message which "
          "tab stays and why; it stays only while this session lives (the wrapper closes it when the session ends). "
          "Do not redo the work. If your last message was only about tabs or this hook, give the owner your answer for this turn "
          "again, in full: the tab note is one line at its end, never the whole message (2026-12-28: 9 sessions ended on a tab note alone "
          "and the owner asked \"який результат\").")


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for x in content:
            if isinstance(x, dict):
                if x.get("type") == "text":
                    out.append(x.get("text", ""))
                elif x.get("type") == "tool_result":
                    out.append(text_of(x.get("content")))
        return "\n".join(out)
    return ""


def tabs_left_open(path):
    """True when this turn used playwright-main and did not end with its tabs closed."""
    try:
        f = open(path, encoding="utf-8", errors="ignore")
    except (OSError, TypeError):
        return False
    used, closed, last_id = False, False, None
    with f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("isSidechain"):
                continue
            content = (d.get("message") or {}).get("content")
            if d.get("type") == "user" and not d.get("isMeta"):
                if isinstance(content, list) and any(isinstance(x, dict) and x.get("type") == "tool_result" for x in content):
                    for x in content:
                        if isinstance(x, dict) and x.get("type") == "tool_result" and x.get("tool_use_id") == last_id:
                            closed = closed or "No open tabs" in text_of(x.get("content"))
                    continue
                t = text_of(content).strip()
                if t and not t.startswith(SYSTEM_PREFIXES):
                    used, closed, last_id = False, False, None  # a new owner turn starts
            elif d.get("type") == "assistant" and isinstance(content, list):
                for x in content:
                    if isinstance(x, dict) and x.get("type") == "tool_use" and str(x.get("name", "")).startswith(PREFIX):
                        name = x["name"][len(PREFIX):]
                        used, last_id = True, x.get("id")
                        closed = name == "browser_close"
    return used and not closed


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if data.get("stop_hook_active"):
        return
    if tabs_left_open(data.get("transcript_path")):
        print(json.dumps({"decision": "block", "reason": REASON}))


if __name__ == "__main__":
    main()
