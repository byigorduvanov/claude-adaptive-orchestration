#!/usr/bin/env python3
"""PreToolUse on Bash: a real force-push asks the owner; unrelated -f / + tokens do not.

Replaces the wildcard `Bash(git push * -f*)`-style `ask` rules in settings.json. Those matched the whole command
string, so in a multi-line command any later `-f`, `--force`, `+` token (`tail -f`, `rm -f`, `date +%s`, a commit
message) stopped even a bypass session (measured 2026-11-26; owner 13f33d8f: "непитайся в менен таке дозволяй сам").
The four anchored rules (`git push -f*`, `--force*`, `+*`, `--mirror*`) stay in settings.json as a backstop.

How: heredoc bodies are dropped, the command is tokenized once with shell quoting kept (shlex, punctuation_chars),
split into simple commands on operator tokens, and every `git` token starts a check: skip git's global options;
if the subcommand is `push` and an argument forces (`-f`, `--force*`, `--mirror`, a short-flag bundle with `f`,
a `+refspec`), ask. Any quoted token that contains whitespace and "push" (`bash -lc "…"`, `eval '…'`,
`submodule foreach '…'`) is checked again as a command. If the command cannot be tokenized, it fails closed: a
"push" word plus any forcing-looking token asks.
Verified 2026-11-28: a PreToolUse `ask` is honoured in bypassPermissions mode (headless probe: denied for lack of
a prompter; the control call ran). A real force-push still needs the owner's yes. Not caught (inherent): a flag
hidden in a variable (`git push $F`) or a git alias.
Exits 0 always.
"""
import json
import re
import shlex
import sys

OPERATORS = {";", "&&", "||", "|", "&", "(", ")", ";;", "|&", "{", "}", "!"}
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env", "--super-prefix"}
HEREDOC_OPEN = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
SHELL_WORD = re.compile(r"(?:^|[\s;&|(])(?:\S*/)?(?:bash|sh|zsh)\b")
MAX_CMD = 200_000
BACKTICK = re.compile(r"`([^`]*)`")
FORCE_TOKEN = re.compile(r"(?:^|[\s'\"])(?:-f\b|--force|--mir|-[A-Za-z0-9]*f[A-Za-z0-9]*\b|\+[^\s%])")
REASON = "Force-push: CLAUDE.md says a force-push needs the owner's yes. Ask the owner; run it only after a yes."


def forcing(args):
    for a in args:
        if a in OPERATORS:
            break
        opt = a.split("=", 1)[0]
        if a in ("-f", "--force") or a.startswith("--force="):
            return True
        # git accepts unambiguous prefixes of long options: --mir, --force-w, --force-i
        if len(opt) >= 5 and opt.startswith("--m") and "--mirror".startswith(opt):
            return True
        if opt.startswith("--force-") and any(full.startswith(opt) for full in ("--force-with-lease", "--force-if-includes")):
            return True
        if re.fullmatch(r"-[A-Za-z0-9]*f[A-Za-z0-9]*", a):
            return True
        if a.startswith("+") and len(a) > 1:
            return True
    return False


def split_heredocs(cmd):
    """(command with heredoc bodies removed, bodies fed to a shell). The opener line is kept whole."""
    lines, out, shell_bodies, i = cmd.split("\n"), [], [], 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        for _, delim in HEREDOC_OPEN.findall(line):
            body = []
            while i < len(lines) and lines[i].strip() != delim:
                body.append(lines[i])
                i += 1
            i += 1
            if SHELL_WORD.search(line):
                shell_bodies.append("\n".join(body))
    return "\n".join(out), shell_bodies


def tokens(cmd):
    cmd = re.sub(r"\$(['\"])", r"\1", BACKTICK.sub(" X ", cmd))
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def rough(cmd):
    return bool(re.search(r"\bpush\b", cmd) and FORCE_TOKEN.search(cmd))


def check(cmd, depth=0):
    if depth > 4 or len(cmd) > MAX_CMD:
        return rough(cmd)  # fail closed
    cmd, bodies = split_heredocs(cmd.replace("\\\n", " "))
    if any(check(b, depth + 1) for b in bodies):
        return True
    if any(check(inner, depth + 1) for inner in BACKTICK.findall(cmd)):
        return True
    cmd = cmd.replace("\n", " ; ")
    try:
        toks = tokens(cmd)
    except ValueError:
        return rough(cmd)
    for i, t in enumerate(toks):
        if re.search(r"\s", t) and "push" in t and check(t, depth + 1):
            return True
        if t.rsplit("/", 1)[-1] != "git" or (i and toks[i - 1] in ("-u", "--user")):
            continue
        j = i + 1
        while j < len(toks) and toks[j].startswith("-"):
            opt = toks[j].split("=", 1)[0]
            j += 2 if (opt in GIT_OPTS_WITH_ARG and "=" not in toks[j]) else 1
        if j < len(toks) and toks[j] == "push" and forcing(toks[j + 1:]):
            return True
    return False


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return
    inp = data.get("tool_input")
    cmd = str(inp.get("command", "")) if isinstance(inp, dict) else ""
    if check(cmd):
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": REASON}}))


if __name__ == "__main__":
    main()
