#!/usr/bin/env python3
"""browser-tabs.py: a turn that used playwright-main and left its tabs open is blocked once; other cases pass."""
import json
import os
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "browser-tabs.py")
PM = "mcp__playwright-main__"
failures = 0


def U(t):
    return {"type": "user", "message": {"role": "user", "content": t}}


def A(name, i, **kw):
    return dict({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": {}}]}}, **kw)


def R(i, t):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": [{"type": "text", "text": t}]}]}}


def blocked(rows, active=False):
    fd, p = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(json.dumps(r) for r in rows))
    r = subprocess.run([sys.executable, HOOK], input=json.dumps({"transcript_path": p, "stop_hook_active": active}),
                       capture_output=True, text=True)
    return '"block"' in r.stdout


CASES = [
    ("navigate, no close", [U("check tg"), A(PM + "browser_navigate", "a"), R("a", "ok")], False, True),
    ("navigate + browser_close", [U("x"), A(PM + "browser_navigate", "a"), R("a", "ok"), A(PM + "browser_close", "b"),
                                  R("b", "No open tabs.")], False, False),
    ("tabs close, none left", [U("x"), A(PM + "browser_navigate", "a"), R("a", "ok"), A(PM + "browser_tabs", "b"),
                               R("b", "### Result No open tabs. Navigate to a URL to create one.")], False, False),
    ("tabs close, one left", [U("x"), A(PM + "browser_navigate", "a"), A(PM + "browser_tabs", "b"),
                              R("b", "- 0: (current) [Telegram Web](https://web.telegram.org/k/)")], False, True),
    ("used in an earlier turn only", [U("x"), A(PM + "browser_navigate", "a"), R("a", "ok"), U("something else")], False, False),
    ("closed, then navigated again", [U("x"), A(PM + "browser_close", "b"), R("b", "No open tabs"),
                                      A(PM + "browser_navigate", "c"), R("c", "ok")], False, True),
    ("stop_hook_active", [U("x"), A(PM + "browser_navigate", "a")], True, False),
    ("headless playwright only", [U("x"), A("mcp__playwright__browser_navigate", "a")], False, False),
    ("subagent (sidechain) use", [U("x"), A(PM + "browser_navigate", "a", isSidechain=True)], False, False),
    ("task-notification is not an owner turn", [U("x"), A(PM + "browser_navigate", "a"), R("a", "ok"),
                                                U("<task-notification>done</task-notification>")], False, True),
]
for name, rows, active, want in CASES:
    if blocked(rows, active) != want:
        failures += 1
        print("FAIL", name)
r = subprocess.run([sys.executable, HOOK], input=json.dumps({"transcript_path": "/nonexistent"}), capture_output=True, text=True)
if r.returncode or r.stdout.strip():
    failures += 1
    print("FAIL missing transcript: silent")
print(f"browser-tabs: {len(CASES) + 1} cases, {failures} failures")
sys.exit(1 if failures else 0)
