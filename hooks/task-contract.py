#!/usr/bin/env python3
"""UserPromptSubmit: remind the model of the task contract on every owner prompt.

The owner should not have to write "done when" or reproduce-first into prompts:
the model derives them, and asks at once only for what it cannot find itself.
The hook also fires on background-agent reports and app events: those get nothing.

Past CONTEXT_LIMIT tokens of context it also tells the model to hand the work off to a new
session: every request re-reads the whole conversation, so long sessions are where the cost is.
CONTEXT_LIMIT (300k since 2026-12-15, owner: "Так, 300k"; 250k from 2026-12-08, when sessions past 200k held 89% of all tokens; before that 400k) must stay well below autoCompactWindow (600k in settings.json, compaction near ~567k) or
compaction resets the context before the notice can ever fire. 2026-12-04: Anthropic's 400k default was tried and
reverted by the owner: he wants this notice and a fresh chat, compaction only as the net for unattended plans.

The full contract is printed once per session and again after a compaction; every later prompt gets one line saying
it still applies, since the text is already in context (2026-11-28 review: the owner's A/B measured +57% tokens for
the rules on a small task). A long prompt used to re-print it too; on 2026-11-30 that gave 21 copies in one planning
chat and 12 in a status chat, so it was dropped.
BRIEF_LINE follows the contract (full or short) on every owner prompt (owner 2026-12-14): 12-08..14 gave 63 big tasks
with 0 questions and almost no brief, mostly new tasks in mid-session where only the one-line repeat was in view, and
wrong guesses showed up only in the result.
The context-limit notice is printed once when the limit is crossed and again only every NOTICE_STEP tokens after
(2026-11-28 review, 23e36343: it repeated 5 times), and offers a fresh session (a card plus a one-line prompt; never `hand_off_to_session` or a fork). Each repeat (owner,
2026-12-04: every 50k) re-saves the task file and re-offers the card with a fresh prompt, even if he kept going here.

The built-in contract is for any code repo. A folder can replace it: if `.claude/task-contract.md` exists in the
working directory or a parent, its text is printed instead (an empty file means no contract there). The trading
workspace carries its own with the trade-id and exchange-port lines; a personal assistant folder carries one for
documents and payments.

The context-limit notice (first and repeats) has three more variants (2026-12-15): a board child (plan file +
`board report`), the main mind (task file + a one-line prompt in a code block, never a card; the new main chat runs
`board main set`), and an unattended run (first prompt holds the line `[unattended-run goal=<slug>]`: state into the
goal file, end the run, no card, no owner text). Every other session gets the notice above unchanged.
"""
import json
import os
import re
import sys

try:
    import board_lib  # main mind / unattended-run detection, shared with ask-gate.py; missing means neither
except Exception:
    board_lib = None

CONTEXT_LIMIT = int(os.environ.get("TASK_CONTRACT_CONTEXT_LIMIT", "300000"))
NOTICE_STEP = 50_000  # owner 2026-12-04: a notice at the limit and every 50k after it, each refreshing the task file and prompt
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
1. You choose the workflow yourself (solo, agents and which, plan file), per the loop in CLAUDE.md Orchestration. Done when: derive the proof yourself and state it, with the chosen shape, in the brief (CLAUDE.md Orchestration step 3) (a test that fails now and passes after, a command and its output, a log line, a record id). Before reporting, try to break your own result on 3–5 realistic cases (too strict, too loose, edge and exempt cases) and fix what breaks; name the cases. Quote that proof in your final message; if you did not get it, say "not verified".
2. Bug or incident: reproduce or prove the cause with a log line or record first, then a failing test, then the fix. Name the record, time and id you found.
3. Port from a sibling service or module: read the sibling first, copy without new logic, list the differences; before changing anything, record what the old code answers on recorded real inputs (captures, logs, DB rows), replayed offline and never against a live endpoint, and done = the new code gives the same answers on the same inputs (for another venue: that venue's recorded inputs for the same cases), every difference listed with its reason (no recorded inputs: say so in the brief and name the proof you use instead).
4. Missing facts: first look in code, logs, memory and git. If the result still depends on something only the owner knows (expected behaviour, which account, money, irreversible steps), ask at once with one AskUserQuestion before doing the work. If nothing is missing, do not ask. Mid-task, never stop to wait for the owner: a choice you would mark "(Recommended)" is your answer, take it and list it in the final summary; ask mid-task only rarely (deleting files, force-push, live infra teardown, more money at risk than the task allowed, or an owner-only choice with no recommended answer), and only after everything else is done. Real money you were not asked to touch: don't, name it in the summary.
5. Money bug: keep the failing test in the repo, with real numbers from the incident, not round ones.
6. Big or vague task: interview the owner with AskUserQuestion, write the answers and steps to the plan file (CLAUDE.md, Orchestration), and build it in a fresh session that reads that file first.
7. After two failed fixes in a row, stop and report what is known and a clean prompt for a new session instead of a third try."""

SYSTEM_PREFIXES = ("<task-notification", "<side-sessions-event", "<ci-monitor-event", "[Artifact comment", "<local-command-stdout")
# Board child (board-spec.md section 3, 2026-12-15): a session the main mind started for one chunk never asks the owner.
# Same test as board-child.py: session_id in <BOARD_ROOT or ~/.claude/board>/children.json, or a valid marker in the prompt
# (tasks/<slug>/task.json exists); the main mind (main.json cc_session) is never a child.
BOARD_CHILD_LINE = (
    "Board child: this session's brief, questions and decisions go to the board (`board brief`, `board ask`), never to "
    "the chat; nothing here is asked with AskUserQuestion or a card, and \"open with the brief\" / \"ask at once\" above "
    "mean write it on the board and keep going. Where the contract says to interview the owner, build in a fresh "
    "session or hand him a clean prompt for a new session: put the questions on the board with `board ask`, and for a "
    "fresh session run `board report <slug> <chunk> --status blocked --result \"needs successor: <plan file>\"`."
)
BOARD_MARKER = re.compile(r"^[ \t]*\[board-child task=([A-Za-z0-9._-]+) chunk=([A-Za-z0-9._-]+)\][ \t]*$", re.M)


def _board_json(root, name):
    try:
        with open(os.path.join(root, name), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def board_child(data, prompt):
    """(task, chunk) when this session is a board child, else None; None on any error, so other sessions see no change."""
    try:
        sid = str(data.get("session_id") or "")
        root = os.environ.get("BOARD_ROOT") or os.path.expanduser("~/.claude/board")
        main_cc = str(_board_json(root, "main.json").get("cc_session") or "")
        if (main_cc and sid == main_cc) or (board_lib and board_lib.is_main(sid, root)):
            return None  # the default main or a folder's main (mains.json)
        m = BOARD_MARKER.search(prompt)
        if m and os.path.isfile(os.path.join(root, "tasks", m.group(1), "task.json")):
            return m.group(1), m.group(2)
        if not sid:
            return None
        me = _board_json(root, "children.json").get(sid)
        return (str(me.get("task") or "<slug>"), str(me.get("chunk") or "<chunk>")) if isinstance(me, dict) else None
    except Exception:
        return None


def child_notice(used, child):
    """The context-limit notice for a board child (skill orchestrator-child section 7): no card, no owner."""
    return (
        f"\nContext is {used // 1000}k tokens, over the owner's {CONTEXT_LIMIT // 1000}k limit. Board child (task "
        f"{child[0]}, chunk {child[1]}): finish only the step in hand, then update your plan file with Context / Status "
        f"/ Next, run `board report {child[0]} {child[1]} --status blocked --result \"needs successor: <plan file "
        "path>\"`, and start no new piece of work here (skill `orchestrator-child` section 7). No card, no message to the "
        "owner: the main mind starts the successor."
    )


def main_notice(used, last_notice):
    """The context-limit notice for the main mind (skill main-mind section 7): no card, the owner opens the new chat."""
    again = f" (repeat; previous notice at {last_notice // 1000}k)" if last_notice else ""
    return (
        f"\nContext is {used // 1000}k tokens, over the owner's {CONTEXT_LIMIT // 1000}k limit{again}. Main mind (skill "
        "`main-mind` section 7): the task state is on the board and in the task file, nothing may live only in this "
        "chat. Do what this message asks first. Then 1) update the task file (the `.plans/` file of the current task, "
        "else its case journal in ~/work/Claude-AI) with everything that changed since the previous notice (at the "
        "first notice: since the task started): chunk and step statuses with proof, new decisions with reasons, ids, "
        "paths, running orchestrators and jobs. 2) Tell him in one or two lines, in his language: context size, that "
        "the task file is updated, and the one-line prompt as text in a code block: \"Read <task file> and continue "
        "it exactly, end to end.\" Do NOT offer or start a session card (`mcp__ccd_session__start_session` "
        "own_initiative / offer), a fork or a hand-off: he opens the new main chat himself, and it takes over with "
        "`board main set --folder <the work folder> --takeover`. 3) Orchestrators the current task needs may still be started as usual (skill `main-mind` "
        "section 3); then go on with his message."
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
    if text:
        print(SHORT_LINE if seen else text)
        print(BRIEF_LINE)
    child = board_child(data, prompt)
    if child:
        print(BOARD_CHILD_LINE)
    used = context_tokens(path)
    if last_notice and used < last_notice - 10_000:
        last_notice = 0  # context shrank without a compaction (/rewind): re-arm the first notice
    due = used >= CONTEXT_LIMIT and (not last_notice or used >= last_notice + NOTICE_STEP)
    main_mind = bool(due and not child and board_lib and board_lib.is_main(data.get("session_id")))
    goal = board_lib.unattended_goal(data, prompt) if (due and not child and not main_mind and board_lib) else None
    if child and due:
        print(child_notice(used, child))
    elif main_mind:
        print(main_notice(used, last_notice))
    elif goal:
        print(unattended_notice(used, goal))
    elif used >= CONTEXT_LIMIT and last_notice and used >= last_notice + NOTICE_STEP:
        print(
            f"\nContext is {used // 1000}k tokens, over the owner's {CONTEXT_LIMIT // 1000}k limit (repeat; previous "
            f"notice at {last_notice // 1000}k). Owner's rule (2026-12-04): every {NOTICE_STEP // 1000}k refresh the "
            "hand-off, even if he said to keep going here (this overrides the first notice's skip clause). Do what this message asks first. Then 1) update the task "
            "file with everything since the previous notice: step statuses with proof, new decisions with reasons, "
            "new ids, paths and commands, running background jobs with id or pid, log path and ETA (in a worktree "
            "session commit work in progress first); if there is no task file yet, create it as the first notice says. "
            "2) Dismiss the card you offered at the previous notice (`mcp__ccd_session__dismiss_task`; ignore an "
            "error if he already started or closed it), then offer a new one: `mcp__ccd_session__start_session` "
            "(load it with ToolSearch), context \"fresh\", initiation \"own_initiative\", a `title` under 60 chars, "
            "`prompt` = \"Read <task file> and continue it exactly, end to end.\", `background` = the goal and current "
            f"state in one or two sentences, the file path and this transcript ({path}). 3) Tell him in one or two lines, in his language: context size, that the file and card were "
            "updated, and the one-line prompt in a code block. Then go on with his message: the first notice's \"start "
            "no new chunk of that work here\" does not apply to repeats, and this notice alone is no reason to stop "
            "work he asked for."
        )
    elif used >= CONTEXT_LIMIT and not last_notice:
        print(
            f"\nContext is {used // 1000}k tokens, over the owner's {CONTEXT_LIMIT // 1000}k limit. Do what this message "
            "asks. If the work goes on, prepare the hand-off yourself and offer the owner a new chat (owner, "
            "2026-12-03); do not start it yourself, he decides. "
            "1) First save everything to the task file (the case journal in ~/work/Claude-AI, else ~/work/.plans/; "
            "the .plans/ file in code work, never inside a git repo): the plan with each step's status (done with "
            "proof / open), the goal, the owner's requests in his words, decisions with reasons, exact ids, paths "
            "and commands, what proves done, and running background jobs with id or pid, log path and ETA. "
            "In a worktree session commit work in progress first, or the new chat will not see it. "
            "2) Then offer a FRESH session, never a fork and never `mcp__ccd_session__hand_off_to_session` (both "
            "carry this whole context, so nothing gets cheaper): load `mcp__ccd_session__start_session` with "
            "ToolSearch and call it with context \"fresh\", initiation \"own_initiative\" (a card he starts with one "
            "click), a `title` under 60 chars, `prompt` = \"Read <task file> and continue it exactly, end to end.\", "
            f"`background` = one or two sentences of the goal, the file path and this transcript ({path}) to grep "
            "for exact details. "
            "3) Tell him in his language: context size, the task file, and the same one-line prompt in a code block, "
            "so he can also paste it into any chat or the terminal. Until he answers, start no new chunk of that "
            "work here, so nothing runs twice (running jobs, agents and their checks finish as planned); the go-ahead or "
            "task in the message this notice came with (\"так, будуй\", \"тестуй\") is not a new chunk: do it here "
            "after steps 1-3, and dismiss the card if that was all the remaining work. If he says to keep going here, dismiss the card "
            "(`mcp__ccd_session__dismiss_task`) and continue. Without that tool, do steps 1 and 3 the same way. "
            "Skip all this only if the owner already said to keep going here."
        )


if __name__ == "__main__":
    main()
