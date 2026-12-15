#!/usr/bin/env python3
"""Compaction guard: what to keep when a conversation is compacted, and where to find what was dropped.

The reminder to move work to a new session past ~300k tokens is NOT here: task-contract.py has done that on
owner prompts since 2026-11-28 (TASK_CONTRACT_CONTEXT_LIMIT). This hook only covers compaction, which
autoCompactWindow 600000 in settings.json (owner kept it over Anthropic's 400k default, 2026-12-04) makes the safety
net for long plans run while the owner is away
(owner, 2026-12-03: such a plan must never be interrupted because of context size).

Modes (hook_event_name):
- PreCompact (manual /compact or auto-compact): stdout becomes instructions for the summary: keep the
  owner's requests, decisions, ids, numbers and file paths verbatim.
- SessionStart, source "compact": adds where the full pre-compaction conversation is (the same transcript
  file) and to re-read the task file before continuing.
Always exits 0; any error means silence.
"""
import json
import sys

PRECOMPACT = (
    "Compaction instructions (owner's rule, 2026-12-02): keep verbatim the owner's requests and corrections, "
    "every decision with its reason, deadlines with dates, and all exact ids, file paths, URLs, amounts and "
    "commands that later steps need. Keep what is done (with proof), what is open and which session or job owns "
    "it, and the next step. Name the task file (case journal or .plans file) if one exists. Drop tool output "
    "bodies, keep their conclusions."
)


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    if not isinstance(data, dict):
        return
    ev = data.get("hook_event_name")
    if ev == "PreCompact":
        print(PRECOMPACT)
    elif ev == "SessionStart" and data.get("source") == "compact":
        tp = data.get("transcript_path") or "(this session's transcript)"
        text = (
            f"This conversation was just compacted. The full conversation before compaction is still in {tp}: "
            f"grep it for any exact detail the summary lacks instead of guessing. Before continuing, re-read this "
            f"task's state file (the case journal vault/cases/<slug>.md in ~/work/Claude-AI, or the .plans/ file "
            f"in code workspaces) if there is one, then carry on with the work."
        )
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
