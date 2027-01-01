#!/usr/bin/env python3
"""UserPromptSubmit: remind the model of the task contract on every owner prompt.

The owner should not have to write "done when" or reproduce-first into prompts:
the model derives them, and asks at once only for what it cannot find itself.
The hook also fires on background-agent reports and app events: those get nothing.

Past CONTEXT_LIMIT tokens of context it also tells the model to save the state of the work and go on in the same
chat (owner 2026-12-22: "в нас автоконтекст 400 і най так буде": auto-compact is the only limit, no new-chat card).
CONTEXT_LIMIT (300k since 2026-12-15, owner: "Так, 300k"; 250k from 2026-12-08, when sessions past 200k held 89% of all tokens; before that 400k) must stay well below autoCompactWindow (400k in settings.json since 2026-12-16, compaction near ~367k) or
compaction resets the context before the notice can ever fire. 2026-12-04..22 the notice offered a fresh chat.

The full contract is printed once per session and again after a compaction; every later prompt gets one line saying
it still applies, since the text is already in context (2026-11-28 review: the owner's A/B measured +57% tokens for
the rules on a small task). A long prompt used to re-print it too; on 2026-11-30 that gave 21 copies in one planning
chat and 12 in a status chat, so it was dropped.
BRIEF_LINE follows the contract (full or short) on every owner prompt (owner 2026-12-14): 12-08..14 gave 63 big tasks
with 0 questions and almost no brief, mostly new tasks in mid-session where only the one-line repeat was in view, and
wrong guesses showed up only in the result.
The context-limit notice is printed once when the limit is crossed and again only every NOTICE_STEP tokens after
(2026-11-28 review, 23e36343: it repeated 5 times); each one re-saves the task file.

The built-in contract is for any code repo. A folder can replace it: if `.claude/task-contract.md` exists in the
working directory or a parent, its text is printed instead (an empty file means no contract there). The trading
workspace carries its own with the trade-id and exchange-port lines; a personal assistant folder carries one for
documents and payments.

An unattended run (first prompt holds the line `[unattended-run goal=<slug>]`) gets its own notice: state into the goal
file, end the run, no card, no owner text.
"""
import json
import os
import re
import sys

try:
    import unattended_lib  # shared by ask-gate.py and task-contract.py; missing or broken means an ordinary session
except Exception:
    unattended_lib = None

CONTEXT_LIMIT = int(os.environ.get("TASK_CONTRACT_CONTEXT_LIMIT", "300000"))
NOTICE_STEP = 50_000  # owner 2026-12-04: a notice at the limit and every 50k after it, each refreshing the task file
SHORT_LINE = "Task contract: the one given earlier in this session still applies."
BRIEF_LINE = (
    "New task in this message (not a plain question; a correction or a changed goal counts): after a first look and "
    "before the first change, open with the brief, at most 5 lines (2 for a small edit): the goal as understood, the "
    "plan, the proof of done, assumptions tagged `з твоїх слів` / `знайшов` / `вгадав`. Ask at once only a guess that "
    "changes the result, is costly to redo and you cannot check, and keep working on the rest; any other guess stays "
    "a marked default."
)
NOTICE_RE = re.compile(r"Context is (\d+)k tokens, over the owner")
USAGE = re.compile(r'"input_tokens":(\d+),"cache_creation_input_tokens":(\d+),"cache_read_input_tokens":(\d+)')

CONTRACT = """Task contract (ignore for a plain question or conversation):
1. You choose the workflow yourself (solo, agents and which, plan file), per the loop in CLAUDE.md Orchestration. Done when: derive the proof yourself and state it, with the chosen shape, in the brief (CLAUDE.md Orchestration step 3) (a test that fails now and passes after, a command and its output, a log line, a record id). Before reporting, try to break the result and name the cases (global rule "Verify before reporting"). Quote that proof in your final message; if you did not get it, say "not verified".
2. Bug or incident: reproduce or prove the cause with a log line or record first, then a failing test, then the fix. Name the record, time and id you found.
3. Port from a sibling service or module: read the sibling first, copy without new logic, list the differences; before changing anything, record what the old code answers on recorded real inputs (captures, logs, DB rows), replayed offline and never against a live endpoint, and done = the new code gives the same answers on the same inputs (for another venue: that venue's recorded inputs for the same cases), every difference listed with its reason (no recorded inputs: say so in the brief and name the proof you use instead).
4. Missing facts: look in code, logs, memory and git first; what only the owner knows (expected behaviour, which account, money, irreversible steps) is asked before the work (global rule "Ask and say no"). Mid-task, never stop to wait for the owner: a technical choice you would mark "(Recommended)" is your answer, take it and list it in the final summary; ask mid-task only rarely (deleting his personal files, a server on the protected list, more money at risk than the task allowed, or a choice about what he wants: the goal, thresholds, what to build or show), and only after everything else is done. Real money you were not asked to touch: don't, name it in the summary.
5. Money bug: keep the failing test in the repo, with real numbers from the incident, not round ones.
6. Big or vague task: interview, plan file, fresh session (CLAUDE.md Orchestration step 2).
7. After two failed fixes in a row, stop and report what is known and what a different approach would start from, instead of a third try of the same fix."""

SYSTEM_PREFIXES = ("<task-notification", "<side-sessions-event", "<ci-monitor-event", "[Artifact comment", "<local-command-stdout")
# Another session or agent talking, not the owner (state-keeper.py NOT_OWNER has the same ones): no contract and no
# "New task" brief line, but the context notices still apply (2026-12-28).
PEER_PREFIXES = ("<agent-message", "<cross-session-message", "<teammate-message", "[Cross-session", "Another Claude session sent")


def save_notice(used, last_notice):
    """The context notice for the owner's ordinary chats: save the state, go on here, tell him nothing."""
    again = f" (repeat; previous notice at {last_notice // 1000}k)" if last_notice else ""
    return (
        f"\nContext is {used // 1000}k tokens, over the owner's {CONTEXT_LIMIT // 1000}k save mark{again}. The app "
        "compacts this chat by itself (auto-compact at 400k is the owner's only limit, 2026-12-22), so save the state "
        "now and go on here. Do what this message asks first. If the work goes on, update the task file (the case "
        "journal in ~/work/Claude-AI, else ~/work/.plans/; the .plans/ file in code work, never inside a git repo; none "
        "yet: create it) with everything since the previous notice: each step's status (done with proof / open), the "
        "goal, his requests in his words, decisions with reasons, exact ids, paths and commands, what proves done, and "
        "running background jobs with id or pid, log path and ETA. In a worktree session commit work in progress too. "
        "Offer no new chat, card, fork, hand-off or prompt to paste, and do not mention the context size to him."
    )


def unattended_notice(used, goal):
    """The context-limit notice for a scheduled goal-loop run: nobody is there, so no card and no owner text."""
    return (
        f"\nContext is {used // 1000}k tokens, over the owner's {CONTEXT_LIMIT // 1000}k limit. Unattended run (goal "
        f"{goal}): nobody reads this chat. Finish only the step in hand, write the state into the goal file as the "
        "skill `goal-loop` says (what was done with proof, the next step, running jobs with id or pid, log path and "
        "ETA), and end the run; the next scheduled run continues from the goal file. No card, no session start, no "
        "text for the owner."
    )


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
        if '"compact_boundary"' in line:
            return 0  # compacted since the last request: the old usage is pre-compaction size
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
    if text and not head.startswith(PEER_PREFIXES):
        print(SHORT_LINE if seen else text)
        print(BRIEF_LINE)
    used = context_tokens(path)
    if last_notice and used < last_notice - 10_000:
        last_notice = 0  # context shrank without a compaction (/rewind): re-arm the first notice
    due = used >= CONTEXT_LIMIT and (not last_notice or used >= last_notice + NOTICE_STEP)
    goal = unattended_lib.unattended_goal(data, prompt) if (due and unattended_lib) else None
    if goal:
        print(unattended_notice(used, goal))
    elif due:
        print(save_notice(used, last_notice))


if __name__ == "__main__":
    main()
