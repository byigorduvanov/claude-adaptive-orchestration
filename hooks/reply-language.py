#!/usr/bin/env python3
"""Stop: if the owner's latest own words are Ukrainian/Cyrillic and Claude's closing text is English prose, block once.

CLAUDE.md Language: reply in the language of the owner's latest message; a pasted English brief does not change it.
Misses seen in the 2026-11-28 review: two sessions where "продовжуй" got an English report. The text rule was already there; this hook enforces it.

Only the owner's own words count: pasted-content blocks, command tags and system reminders are removed. Harness lines
(API errors, limits) are not Claude's prose. Code spans, URLs and paths are ignored. If the owner asked for English
("англійською", "in English"), nothing happens. Runs at most once per stop (stop_hook_active), so it cannot loop.
"""
import json
import re
import sys

CYR = re.compile(r"[Ѐ-ӿ]")
LAT = re.compile(r"[A-Za-z]")
TAG = re.compile(r"<(system-reminder|command-[a-z]+|ide_[a-z_]+)>.*?</\1>", re.S)
PASTED = re.compile(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", re.S)
CODE = re.compile(r"```.*?```|`[^`\n]*`|https?://\S+|\S+/\S+", re.S)
HARNESS = re.compile(r"^(API Error|Failed to authenticate|You've hit your|No response requested|Prompt is too long|Credit balance)|requires usage credits|out of usage credits")
WANTS_ENGLISH = re.compile(r"англійськ|английск|\benglish\b|по-английски", re.I)
SYSTEM_PREFIXES = ("<task-notification", "<side-sessions-event", "<ci-monitor-event", "[Artifact comment", "<local-command",
                   "[SYSTEM NOTIFICATION", "Caveat:", "<command-message", "[Request interrupted", "Stop hook feedback")
MARK = "Language rule (CLAUDE.md)"
REASON = (MARK + ": the owner wrote in Ukrainian or Russian, and your closing message is in English. "
          "Write the closing message again in the language of the owner's latest message (code, paths, identifiers and exact terms stay in English). "
          "Do not redo the work.")


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(x.get("text", "") for x in content if isinstance(x, dict) and x.get("type") == "text")
    return ""


def last_turn(path):
    """(owner's latest own words, Claude's last text after them, whether this hook already blocked after them)."""
    prompt, reply, ours = "", "", False
    try:
        f = open(path, encoding="utf-8", errors="ignore")
    except (OSError, TypeError):
        return "", "", False
    with f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("isSidechain"):
                continue
            if MARK in line and (d.get("subtype") == "stop_hook_summary" or (d.get("type") == "user" and d.get("isMeta"))):
                ours = True  # its own block, recorded as hook feedback; a tool result quoting the text does not count
            content = (d.get("message") or {}).get("content")
            if d.get("type") == "user" and not d.get("isMeta"):
                if isinstance(content, list) and any(isinstance(x, dict) and x.get("type") == "tool_result" for x in content):
                    continue
                t = text_of(content).strip()
                if t and not t.startswith(SYSTEM_PREFIXES):
                    prompt, reply, ours = t, "", False
                    continue
            elif d.get("type") == "assistant" and isinstance(content, list):
                for x in content:
                    if isinstance(x, dict) and x.get("type") == "text" and x.get("text", "").strip():
                        reply = x["text"].strip()
    return prompt, reply, ours


def miss(prompt, reply):
    own = TAG.sub("", PASTED.sub("", prompt))
    if WANTS_ENGLISH.search(own) or HARNESS.search(reply[:300]):
        return False
    c, l = len(CYR.findall(own)), len(LAT.findall(own))
    if c < 5 or c < l:
        return False
    prose = CODE.sub("", reply)
    rc, rl = len(CYR.findall(prose)), len(LAT.findall(prose))
    return rl >= 40 and rl > 4 * rc


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    prompt, reply, ours = last_turn(data.get("transcript_path"))
    if data.get("stop_hook_active") and ours:
        return
    if isinstance(data.get("last_assistant_message"), str) and data["last_assistant_message"].strip():
        reply = data["last_assistant_message"].strip()
    if prompt and reply and miss(prompt, reply):
        print(json.dumps({"decision": "block", "reason": REASON}))


if __name__ == "__main__":
    main()
