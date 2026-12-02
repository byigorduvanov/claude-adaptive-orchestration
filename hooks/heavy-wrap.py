#!/usr/bin/env python3
"""PreToolUse on Bash: run CPU-heavy local commands with Low Power Mode off, then put it back.

Owner 2026-12-03: "коли він бачив шо йому треба робити важку задачу він вимикав енерго режим робив задачу а потім
знову вмикав". This hook puts `heavy --begin $$` before a heavy Bash command and `heavy --end $$` after it, in the same shell, so
the command itself runs unchanged (`cd` carry-over, zsh syntax, exit code). `heavy` turns Low Power Mode off for
the life of that shell and restores the owner's per-profile setting when the last heavy job ends; its watcher
ends the hold even if the command calls `exit` or is killed.

- Heavy = a simple command that starts with a build/test/backtest program (HEAVY below): cargo build/test/run/…,
  go build/test/vet/install, docker build / compose build|up|run / run, test-linux.sh, make (not -n), pnpm/npm/yarn
  build/test/install, tsc, vite, pytest, python running a backtest/sweep script, xcodebuild, swift build.
  Matching is case-sensitive and ignores quoted text and heredoc bodies (commit messages, `python3 - <<EOF`).
- Not rewritten: nothing heavy; already wrapped; a command that goes to another host (ssh/mosh/scp/rsync/aws ssm,
  where the work is not on this Mac); Low Power Mode is off on both profiles and no heavy job is running (then the
  wrapper would change nothing, so the command keeps its normal shell, `cd` carry-over included).
- Every call also starts `heavy --gc` in the background when saved state is left over (a restore that failed).
- Not caught (accepted): a heavy program behind a variable, alias, `bash -c "…"` string or a script name not
  listed here. A command ending in a `\` continuation or a trailing `&` (its job outlives the shell) is not rewritten.
Reviewed 2026-12-03 by a fresh reviewer (cd loss, quoted-text matches, lock hang, restore loss fixed).
Exits 0 always; any error → command runs unchanged.
"""
import json
import os
import re
import subprocess
import sys

HEAVY_BIN = os.path.expanduser("~/.claude/bin/heavy")
STATE = os.environ.get("HEAVY_STATE_DIR", os.path.expanduser("~/.claude/state/heavy"))
PMSET = os.environ.get("HEAVY_PMSET", "/usr/bin/pmset")

# start of a simple command: line start or after ; & | ( { ` $( , then optional env assignments and prefixes
START = r"(?:^|[\n;&|({`]|\$\()\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*(?:(?:time|nice|nohup|caffeinate(?:\s+-\w+)*|timeout\s+\S+|env)\s+)*(?:\S*/)?"
HEAVY = re.compile(
    START
    + r"(?:"
    r"cargo\s+(?:\+\S+\s+)?(?:build|b|test|t|run|r|check|c|clippy|bench|nextest|install|doc)\b"
    r"|go\s+(?:build|test|vet|install)\b"
    r"|docker(?:-compose)?\s+(?:build|buildx\s+build|compose\s+(?:[^\s|;&]+\s+)*?(?:build|up|run)|run)\b"
    r"|test-linux\.sh\b"
    r"|make(?=\s|$)(?![^|;&\n]*\s-n\b)"
    r"|(?:pnpm|npm|yarn|bun)\s+(?:(?:run\s+)?(?:build|test|lint|typecheck)|install|i|ci|add)\b"
    r"|(?:npx\s+|pnpm\s+(?:exec\s+)?)?(?:tsc|vite\s+build|next\s+build|webpack)\b"
    r"|(?:python3?|uv\s+run(?:\s+python3?)?)\s+(?:-\S+\s+)*(?:-m\s+pytest|\S*(?:backtest|sweep|grid|replay|study)\S*)"
    r"|pytest\b"
    r"|xcodebuild\b|swift\s+build\b|rustc\b"
    r")"
)
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1[^\n]*\n.*?\n\s*\2\s*(?=\n|$)", re.S)
QUOTED = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"")


def code_only(cmd: str) -> str:
    """The command with heredoc bodies and quoted strings blanked: text in them is data, not commands."""
    cmd = HEREDOC.sub("<<HEREDOC\n", cmd)
    return QUOTED.sub("''", cmd)


REMOTE = re.compile(r"(?:^|[\s;&|(`])(?:ssh|mosh|scp|rsync)\s|aws\s+ssm\b")


def is_heavy(cmd: str) -> bool:
    if ("/.claude/bin/heavy" in cmd or re.match(r"\s*heavy\s", cmd) or cmd.rstrip().endswith("\\")
            or (cmd.rstrip().endswith("&") and not cmd.rstrip().endswith("&&"))):
        return False
    code = code_only(cmd)
    if REMOTE.search(code):
        return False
    return bool(HEAVY.search(code))


def lpm_on() -> bool:
    try:
        out = subprocess.run([PMSET, "-g", "custom"], capture_output=True, text=True, timeout=2).stdout
    except Exception:
        return False
    return any(l.split()[:2] == ["lowpowermode", "1"] for l in out.splitlines())


def holders_alive() -> tuple[bool, bool]:
    """(any live heavy job, leftover saved state from a killed one)"""
    d = os.path.join(STATE, "holders")
    alive = False
    try:
        for name in os.listdir(d):
            try:
                os.kill(int(name), 0)
                alive = True
            except (ValueError, ProcessLookupError):
                pass
            except PermissionError:
                alive = True
    except FileNotFoundError:
        pass
    leftover = not alive and os.path.exists(os.path.join(STATE, "saved"))
    return alive, leftover


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    if data.get("tool_name") != "Bash":
        return
    tool_input = data.get("tool_input") or {}
    cmd = tool_input.get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        return
    alive, leftover = holders_alive()
    if os.path.exists(os.path.join(STATE, "saved")) and os.access(HEAVY_BIN, os.X_OK):  # gc checks holds properly
        subprocess.Popen([HEAVY_BIN, "--gc"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    if not is_heavy(cmd) or not os.access(HEAVY_BIN, os.X_OK):
        return
    if not alive and not lpm_on():
        return
    new_input = dict(tool_input)
    new_input["command"] = (
        f"{HEAVY_BIN} --begin $$\n{cmd}\n__heavy_rc=$?; {HEAVY_BIN} --end $$; (exit $__heavy_rc)"
    )
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "updatedInput": new_input,
            "additionalContext": "heavy-wrap: this command runs with macOS Low Power Mode off; it is restored afterwards.",
        }
    }))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
