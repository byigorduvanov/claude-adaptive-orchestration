#!/usr/bin/env python3
"""PreToolUse on AskUserQuestion: a mid-task question that offers a "(Recommended)" option is denied.

CLAUDE.md "Questions go up front": mid-task, a choice Claude would mark Recommended is already the answer; take it,
keep going, list it as "decided X because Y". The text rule alone did not hold: mid-task questions with a
Recommended option were 6, 4 and 4 in the weeks to 2026-11-17, 11-23 and 11-28 (collect.py `mid_recommended`).

Mid-task = after the first file edit since the owner's latest prompt, or after MID_ASK_CALLS tool calls
(same definition as setup-self-improve/scripts/collect.py; measured: up-front questions came after 2-10 calls).
Allowed even mid-task: questions about the rule's exceptions (deletion, a protected server; the words force-push and teardown still pass too,
order size / more money at risk) and anything about live trading or payouts; those words in the question or
options let it through. It errs toward letting a money question through: a wrong deny there costs more than a
needless question.
A `>` counts as a file write only outside quotes and heredoc bodies: `created_at>now()` in a quoted psql query or
`a > b` in inline Python made read-only looking count as an edit and denied task-kickoff's up-front questions
(2026-12-07 replay: 2aa6f345 and its two forks). The cost: a write hidden inside `bash -c '...'` or `ssh box '...'`
is not seen as an edit, which again errs toward letting a question through.
A session whose first prompt has the line `[unattended-run goal=<slug>]` (a scheduled goal-loop run, nobody there) is
always denied.
Exits 0 always; a block is a JSON `deny` with the reason, which Claude sees and acts on.
"""
import json
import os
import re
import sys

try:
    import unattended_lib  # shared by ask-gate.py and task-contract.py; missing or broken means an ordinary session
except Exception:
    unattended_lib = None

MID_ASK_CALLS = 15
EDITS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
BASH_EDIT = re.compile(r"\bsed\s+-i|(?<![<>&0-9])>>?\s*(?![\s&>]|/tmp|/private/tmp|/dev/|\$)\S|\btee\s+(?:-a\s+)?(?!/tmp|/dev/|\$)\S|\bgit\s+(?:commit|apply)\b")
HEREDOC = re.compile(r"(<<-?\s*(['\"]?)(\w+)\2[^\n]*\n)(?:.*?\n)?[ \t]*\3[ \t]*(?=\n|$)", re.S)
QUOTED = re.compile(r"\"(?:\\.|[^\"\\])*\"|'[^']*'")
RECOMMENDED = re.compile(r"recommended|рекоменд", re.I)
EXCEPTIONS = re.compile(r"\bremov|\bwipe|\bdestroy|shut ?down|\bdrop\b|\bзнищ|\bприбра|\bстер|\bpayment|\bоплат|\bплатіж|\bleverage|\bплеч|\bкапітал|\bcapital|trade size|\bnotional|\bгрош|\bdelet|\bвидал|force[- ]?push|--force|\bteardown|\btear down|\bterminat|\bзнести|\bзнес|\border size|розмір ордер|"
                        r"mainnet|real money|реальн\w* грош|більше грошей|ризик\w* грош|"
                        # live money: trading or payout parameters stay the owner's call (2026-11-28 replay: fa0df1dd, 8734cc4b)
                        r"\blive\b|\bжив\w*|\bTP\b|\bSL\b|\bстоп-?лос|\bтейк|\bордер|\b(?:place|limit|market|stop|open|close) orders?\b|\bпозиці|\bpositions?\b|\bкупів|\bпродаж|\bbuy\b|\bsell\b|"
                        # what the live trader buys or enters (2026-12-07 replay: 87321179, "покупку" / "запасний вхід")
                        r"\bпокуп|\bвх[оі]д(?:у|и|ів|ом|і)?\b|"
                        r"\bwithdraw|\bвивід|\bвиводу|\bвиплат|\bpayouts?\b", re.I)
# Writing the plan file or memory is part of planning, not of doing the task (CLAUDE.md: plan file before step 1).
PLANNING_PATHS = re.compile(r"/\.plans/|/\.claude/(?!worktrees/)(?:projects/[^/]+/memory/|skills/|CLAUDE\.md|self-improve/)")
SYSTEM_PREFIXES = ("<task-notification", "<side-sessions-event", "<ci-monitor-event", "[Artifact comment", "<local-command",
                   "[SYSTEM NOTIFICATION", "Caveat:", "<command-message", "[Request interrupted")
TAG = re.compile(r"<(system-reminder)>.*?</\1>", re.S)
REASON = (
    "Mid-task question with a (Recommended) option: CLAUDE.md \"Questions go up front\" says that option is already "
    "your answer. Take it, keep working, and list it in the final summary as \"decided X because Y\" so the owner can "
    "reverse it. Ask mid-task only for deleting his personal files, a protected server, more money at risk, or what he wants (goal, thresholds, what to build); if this is "
    "one of those, name it in the question and ask again."
)
UNATTENDED_REASON = (
    "Unattended run: nobody answers here. Write the question into the goal file as the skill `goal-loop` says, set the "
    "goal `waiting-owner`, and end the run."
)


def shell_only(cmd):
    """The command without heredoc bodies and with each quoted string folded to `Q`, so only real redirects remain."""
    if len(cmd) > 20000:  # the two patterns are quadratic on a pathological command (review 2026-12-07: 32 KB took 6 s)
        return cmd
    return QUOTED.sub("Q", HEREDOC.sub(lambda m: m.group(1), cmd))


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
                if name in EDITS or (name == "Bash" and BASH_EDIT.search(shell_only(str(inp.get("command", "")).replace("2>&1", "").replace(">/dev/null", "")))):
                    edited = True
    return calls, edited


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if data.get("tool_name") != "AskUserQuestion":
        return
    if unattended_lib and unattended_lib.unattended_goal(data):
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": UNATTENDED_REASON}}))
        return
    text = json.dumps((data.get("tool_input") or {}).get("questions") or [], ensure_ascii=False)
    if not RECOMMENDED.search(text) or EXCEPTIONS.search(text):
        return
    calls, edited = state(data.get("transcript_path"), data.get("tool_use_id"))
    if edited or calls > MID_ASK_CALLS:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": REASON}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # a malformed transcript line must not turn into a hook error: never block on our own blind spot
        pass
