#!/usr/bin/env python3
"""UserPromptSubmit: remind the model of the task contract on every owner prompt.

The owner should not have to write "done when" or reproduce-first into prompts:
the model derives them, and asks at once only for what it cannot find itself.
The hook also fires on background-agent reports and app events: those get nothing.

Past CONTEXT_LIMIT tokens of context it also tells the model to hand the work off to a new
session: every request re-reads the whole conversation, so long sessions are where the cost is.

The full contract is printed once per session and again after a compaction; every later prompt gets one line saying
it still applies, since the text is already in context (2026-11-28 review: the owner's A/B measured +57% tokens for
the rules on a small task). A long prompt used to re-print it too; on 2026-11-30 that gave 21 copies in one planning
chat and 12 in a status chat, so it was dropped.
The context-limit notice is printed once when the limit is crossed and again only every NOTICE_STEP tokens after
(2026-11-28 review, 23e36343: it repeated 5 times), and points to the app's one-click handoff.

The built-in contract is for any code repo. A folder can replace it: if `.claude/task-contract.md` exists in the
working directory or a parent, its text is printed instead (an empty file means no contract there). The trading
workspace carries its own with the trade-id and exchange-port lines; a personal assistant folder carries one for
documents and payments.
"""
import json
import os
import re
import sys

CONTEXT_LIMIT = int(os.environ.get("TASK_CONTRACT_CONTEXT_LIMIT", "250000"))
NOTICE_STEP = 150_000
SHORT_LINE = "Task contract: the one given earlier in this session still applies."
NOTICE_RE = re.compile(r"Context is (\d+)k tokens, over the owner")
USAGE = re.compile(r'"input_tokens":(\d+),"cache_creation_input_tokens":(\d+),"cache_read_input_tokens":(\d+)')

CONTRACT = """Task contract (ignore for a plain question or conversation):
1. You choose the workflow yourself (solo, agents and which, plan file), per the loop in CLAUDE.md Orchestration. Done when: derive the proof yourself and state it, with the chosen shape, in the brief (CLAUDE.md Orchestration step 3) (a test that fails now and passes after, a command and its output, a log line, a record id). Before reporting, try to break your own result on 3–5 realistic cases (too strict, too loose, edge and exempt cases) and fix what breaks; name the cases. Quote that proof in your final message; if you did not get it, say "not verified".
2. Bug or incident: reproduce or prove the cause with a log line or record first, then a failing test, then the fix. Name the record, time and id you found.
3. Port from a sibling service or module: read the sibling first, copy without new logic, list the differences.
4. Missing facts: first look in code, logs, memory and git. If the result still depends on something only the owner knows (expected behaviour, which account, money, irreversible steps), ask at once with one AskUserQuestion before doing the work. If nothing is missing, do not ask. Mid-task, never stop to wait for the owner: a choice you would mark "(Recommended)" is your answer, take it and list it in the final summary; ask mid-task only rarely (deleting files, force-push, live infra teardown, more money at risk than the task allowed, or an owner-only choice with no recommended answer), and only after everything else is done. Real money you were not asked to touch: don't, name it in the summary.
5. Money bug: keep the failing test in the repo, with real numbers from the incident, not round ones.
6. Big or vague task: interview the owner with AskUserQuestion, write the answers and steps to the plan file (CLAUDE.md, Orchestration), and build it in a fresh session that reads that file first.
7. After two failed fixes in a row, stop and report what is known and a clean prompt for a new session instead of a third try."""

SYSTEM_PREFIXES = ("<task-notification", "<side-sessions-event", "<ci-monitor-event", "[Artifact comment", "<local-command-stdout")


def context_tokens(path):
    """Context size of the main session's latest request, read from the tail of its transcript."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 600_000))
            tail = f.read().decode("utf-8", "ignore")
    except (OSError, TypeError):
        return 0
    for line in reversed(tail.splitlines()):
        if '"isSidechain":true' in line:
            continue
        m = USAGE.search(line)
        if m:
            return sum(int(x) for x in m.groups())
    return 0


def history(path, marker):
    """(marker injected since the last compaction?, context size at the last context-limit notice since then)."""
    seen, last_notice = False, 0
    try:
        f = open(path, encoding="utf-8", errors="ignore")
    except (OSError, TypeError):
        return False, 0
    with f:
        for line in f:
            if '"compact_boundary"' in line:
                seen, last_notice = False, 0
                continue
            if '"hook_success"' not in line and '"hook_additional_context"' not in line:
                continue
            if marker and marker in line:
                seen = True
            m = NOTICE_RE.search(line)
            if m:
                last_notice = int(m.group(1)) * 1000
    return seen, last_notice


def project_contract(cwd):
    """Text of the nearest .claude/task-contract.md at or above cwd, or None when there is none."""
    d = os.path.abspath(cwd) if cwd else ""
    for _ in range(12):
        if not d:
            break
        try:
            with open(os.path.join(d, ".claude", "task-contract.md"), encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            pass
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return None


def main():
    try:
        data = json.load(sys.stdin)
        prompt = data.get("prompt") or ""
    except (ValueError, AttributeError):
        return
    head = prompt.lstrip()
    if head.startswith(SYSTEM_PREFIXES) or "[SYSTEM NOTIFICATION" in head[:200]:
        return
    own = project_contract(data.get("cwd"))
    text = CONTRACT if own is None else own
    path = data.get("transcript_path")
    seen, last_notice = history(path, text.splitlines()[0][:60] if text else "")
    if text:
        print(SHORT_LINE if seen else text)
    used = context_tokens(path)
    if used >= CONTEXT_LIMIT and (not last_notice or used >= last_notice + NOTICE_STEP):
        print(
            f"\nContext is {used // 1000}k tokens, over the owner's {CONTEXT_LIMIT // 1000}k limit. Do what this message asks. "
            "If the work goes on, hand it off yourself: in the desktop app call `mcp__ccd_session__hand_off_to_session` "
            "with the goal, what is done and proven, what is left, the files and commands, what proves done (one click "
            "for the owner, never a copy-paste). Without that tool, end with a ready-to-paste prompt for a new session. "
            "Skip it only if the owner already said to keep going here."
        )


if __name__ == "__main__":
    main()
