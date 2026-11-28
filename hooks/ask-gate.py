#!/usr/bin/env python3
"""PreToolUse on AskUserQuestion: a mid-task question that offers a "(Recommended)" option is denied.

CLAUDE.md "Questions go up front": mid-task, a choice Claude would mark Recommended is already the answer; take it,
keep going, list it as "decided X because Y". The text rule alone did not hold: mid-task questions with a
Recommended option were 6, 4 and 4 in the weeks to 2026-11-17, 11-23 and 11-28 (collect.py `mid_recommended`).

Mid-task = after the first file edit since the owner's latest prompt, or after MID_ASK_CALLS tool calls
(same definition as setup-self-improve/scripts/collect.py; measured: up-front questions came after 2-10 calls).
Allowed even mid-task: questions about the rule's exceptions (deletion, force-push, live infra teardown,
order size / more money at risk) and anything about live trading or payouts; those words in the question or
options let it through. It errs toward letting a money question through: a wrong deny there costs more than a
needless question.
Exits 0 always; a block is a JSON `deny` with the reason, which Claude sees and acts on.
"""
import json
import re
import sys

MID_ASK_CALLS = 15
EDITS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
BASH_EDIT = re.compile(r"\bsed\s+-i|(?<![<>&0-9])>>?\s*(?![\s&>]|/tmp|/private/tmp|/dev/|\$)\S|\btee\s+(?:-a\s+)?(?!/tmp|/dev/|\$)\S|\bgit\s+(?:commit|apply)\b")
RECOMMENDED = re.compile(r"recommended|рекоменд", re.I)
EXCEPTIONS = re.compile(r"\bremov|\bwipe|\bdestroy|shut ?down|\bdrop\b|\bзнищ|\bприбра|\bстер|\bpayment|\bоплат|\bплатіж|\bleverage|\bплеч|\bкапітал|\bcapital|trade size|\bnotional|\bгрош|\bdelet|\bвидал|force[- ]?push|--force|\bteardown|\btear down|\bterminat|\bзнести|\bзнес|\border size|розмір ордер|"
                        r"mainnet|real money|реальн\w* грош|більше грошей|ризик\w* грош|"
                        # live money: trading or payout parameters stay the owner's call (2026-11-28 replay: fa0df1dd, 8734cc4b)
                        r"\blive\b|\bжив\w*|\bTP\b|\bSL\b|\bстоп-?лос|\bтейк|\bордер|\b(?:place|limit|market|stop|open|close) orders?\b|\bпозиці|\bpositions?\b|\bкупів|\bпродаж|\bbuy\b|\bsell\b|"
                        r"\bwithdraw|\bвивід|\bвиводу|\bвиплат|\bpayouts?\b", re.I)
# Writing the plan file or memory is part of planning, not of doing the task (CLAUDE.md: plan file before step 1).
PLANNING_PATHS = re.compile(r"/\.plans/|/\.claude/(?!worktrees/)(?:projects/[^/]+/memory/|skills/|CLAUDE\.md|self-improve/)")
SYSTEM_PREFIXES = ("<task-notification", "<side-sessions-event", "<ci-monitor-event", "[Artifact comment", "<local-command",
                   "[SYSTEM NOTIFICATION", "Caveat:", "<command-message", "[Request interrupted")
TAG = re.compile(r"<(system-reminder)>.*?</\1>", re.S)
REASON = (
    "Mid-task question with a (Recommended) option: CLAUDE.md \"Questions go up front\" says that option is already "
    "your answer. Take it, keep working, and list it in the final summary as \"decided X because Y\" so the owner can "
    "reverse it. Ask mid-task only for deletion, force-push, live infra teardown or more money at risk; if this is "
    "one of those, name it in the question and ask again."
)


def owner_prompt(d):
    if d.get("type") != "user" or d.get("isSidechain") or d.get("isMeta"):
        return False
    content = (d.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in content):
            return False
        content = "\n".join(x.get("text", "") for x in content if isinstance(x, dict) and x.get("type") == "text")
    t = TAG.sub("", content if isinstance(content, str) else "").strip()
    return bool(t) and not t.startswith(SYSTEM_PREFIXES)


def state(path, current_id):
    """(tool calls since the owner's latest prompt, file edited since then?)."""
    calls, edited = 0, False
    try:
        f = open(path, encoding="utf-8", errors="ignore")
    except (OSError, TypeError):
        return 0, False  # no transcript: never block on our own blind spot
    with f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("isSidechain"):
                continue
            if owner_prompt(d):
                calls, edited = 0, False
                continue
            if d.get("type") != "assistant":
                continue
            for x in (d.get("message") or {}).get("content") or []:
                if not (isinstance(x, dict) and x.get("type") == "tool_use") or x.get("id") == current_id:
                    continue
                calls += 1
                name, inp = x.get("name"), x.get("input") or {}
                if name in EDITS and PLANNING_PATHS.search(str(inp.get("file_path", ""))):
                    continue
                if name == "Bash" and PLANNING_PATHS.search(str(inp.get("command", ""))) and not re.search(r"\bsed\s+-i|\bgit\s+(?:commit|apply)", str(inp.get("command", ""))):
                    continue
                if name in EDITS or (name == "Bash" and BASH_EDIT.search(str(inp.get("command", "")).replace("2>&1", "").replace(">/dev/null", ""))):
                    edited = True
    return calls, edited


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if data.get("tool_name") != "AskUserQuestion":
        return
    text = json.dumps((data.get("tool_input") or {}).get("questions") or [], ensure_ascii=False)
    if not RECOMMENDED.search(text) or EXCEPTIONS.search(text):
        return
    calls, edited = state(data.get("transcript_path"), data.get("tool_use_id"))
    if edited or calls > MID_ASK_CALLS:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": REASON}}))


if __name__ == "__main__":
    main()
