#!/usr/bin/env python3
"""PreToolUse on Edit|Write|MultiEdit|NotebookEdit and on Bash: the main mind writes no code.

Spec: ~/work/.plans/2026-12-15-single-entry-main-mind/board-spec.md, section 3. When this session's `session_id` equals
`cc_session` in `<board root>/main.json` or of any folder in `mains.json` (one main mind per work folder), a target path under `~/work/` is denied unless it is under
`~/work/Claude-AI/`, under a `.plans/` folder (`~/work/.plans/` or `~/work/<folder>/.plans/`), or is the file
`~/work/CLAUDE.md` (compared case-insensitively, after `~`, `$HOME`, relative paths, `..` and symlinks are resolved).
Everything else (`~/.claude/`, `/tmp`, …) and every other session is allowed.

Bash (added 2026-12-15b): a guard against slips, not a sandbox. It denies only a command that plainly writes to such a
path: a `>` / `>>` / `&>` redirect or `tee` with the target there, `sed -i` / `perl -i` on a file there, `cp` / `mv`
(their last argument or `-t`), `rm` / `touch` / `mkdir` with an argument there, and git writes (`commit`, `push`,
`merge`, `rebase`, `apply`, `stash` other than list/show, `reset`, `add`, `checkout -b`, `switch -c`) run with
`-C <path there>` or in a working folder there (the session's cwd, changed by an earlier `cd` in the same command).
Quoted text and heredoc bodies never trigger it; reads (`cat`, `ls`, `grep`, `git log/status/diff`) pass. When the
command cannot be parsed or a path holds an unknown `$VAR`, it allows: `bash -c '…'`, `ssh`, `xargs`, `find -exec`,
scripts and variables are not followed.
Board root: env `BOARD_ROOT`, else `~/.claude/board`. Exits 0 and prints nothing on any internal error.
"""
import json
import os
import re
import shlex
import sys

REASON = "Main mind writes no code: give this change to an orchestrator (skill `main-mind`)."
HEREDOC = re.compile(r"(<<-?\s*(['\"]?)(\w+)\2[^\n]*\n)(?:.*?\n)?[ \t]*\3[ \t]*(?=\n|$)", re.S)
SEPARATORS = set(";&|()\n")
REDIRECTS = (">", ">>", ">|", "&>", "&>>")
WRAPPERS = ("sudo", "command", "nohup", "time", "env", "exec")
GIT_WRITES = ("commit", "push", "merge", "rebase", "apply", "stash", "reset", "add", "checkout", "switch")
GIT_OPT_WITH_VALUE = ("-c", "--git-dir", "--work-tree", "--namespace")


def root():
    return os.environ.get("BOARD_ROOT") or os.path.expanduser("~/.claude/board")


def main_sessions(r):
    """cc_session of every main mind: main.json (the default) and each folder of mains.json."""
    ids = set()
    for name in ("main.json", "mains.json"):
        try:
            with open(os.path.join(r, name), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict):
            continue
        entries = [d] if name == "main.json" else list((d.get("folders") or {}).values()) if isinstance(d.get("folders"), dict) else []
        for e in entries:
            if isinstance(e, dict) and e.get("cc_session"):
                ids.add(str(e["cc_session"]))
    return ids


def under(path, base):
    """Case-insensitive: this Mac's filesystem is (~/Work/hft is ~/work/hft); both sides are realpath'd first."""
    path, base = path.casefold(), base.casefold()
    return path == base or path.startswith(base.rstrip(os.sep) + os.sep)


def resolve(target, cwd):
    """Absolute real path of a target, or None when it holds a variable we cannot expand."""
    home = os.path.expanduser("~")
    target = target.replace("${HOME}", home).replace("$HOME", home)
    if "$" in target or "`" in target:
        return None
    target = os.path.expanduser(target)
    if not os.path.isabs(target):
        target = os.path.join(cwd or os.getcwd(), target)
    return os.path.realpath(target)


def forbidden(path):
    """True when a resolved path is in a code folder under ~/work/."""
    if not path:
        return False
    home = os.path.expanduser("~")
    work = os.path.realpath(os.path.join(home, "work"))
    if not under(path, work):
        return False
    if under(path, os.path.realpath(os.path.join(home, "work", "Claude-AI"))):
        return False
    if path.casefold() == os.path.realpath(os.path.join(home, "work", "CLAUDE.md")).casefold():
        return False
    rel = path[len(work):].lstrip(os.sep).split(os.sep)
    parts = [p.casefold() for p in rel]
    if parts and (parts[0] == ".plans" or (len(parts) > 1 and parts[1] == ".plans")):
        return False
    return True


def segments(cmd):
    """Simple commands as token lists; redirects stay inside. None when the command does not tokenize."""
    if len(cmd) > 20000:
        return None
    cmd = HEREDOC.sub(lambda m: m.group(1), cmd)
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()<>\n")
    lex.whitespace = " \t\r"
    lex.commenters = ""
    lex.wordchars += "$@%+,:{}[]^!#"  # keep `$HOME/work/x` and `a,b` one word
    try:
        tokens = list(lex)
    except ValueError:
        return None
    out, cur = [], []
    for t in tokens:
        if t and set(t) <= SEPARATORS:
            if cur:
                out.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        out.append(cur)
    return out


def args_of(words):
    return [w for w in words if not w.startswith("-")]


def bash_writes(cmd, cwd):
    """True when the command plainly writes into a code folder under ~/work/."""
    segs = segments(cmd)
    if segs is None:
        return False
    for seg in segs:
        words, i = [], 0
        while i < len(seg):  # pull redirects out of the words
            t = seg[i]
            if t and set(t) <= set("<>&|()"):
                nxt = seg[i + 1] if i + 1 < len(seg) else ""
                if words and words[-1].isdigit() and ">" in t:
                    words.pop()  # the fd number of `2>` / `2>&1`
                if t in REDIRECTS or (t == ">&" and not (nxt.isdigit() or nxt == "-")):
                    if forbidden(resolve(nxt, cwd)):
                        return True
                    i += 2
                elif "<" in t or t == ">&":
                    i += 2  # input / heredoc word, or an fd duplicate
                else:
                    i += 1
                continue
            words.append(t)
            i += 1
        while words and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]) or words[0] in WRAPPERS):
            words = words[1:]
        if not words:
            continue
        name, rest = os.path.basename(words[0]), words[1:]
        if name in ("cd", "pushd"):
            a = args_of(rest)
            if not a:
                cwd = os.path.expanduser("~")
            else:
                new = resolve(a[0], cwd)
                if new is None:
                    return False  # unknown folder: we can no longer tell where relative paths point
                cwd = new
            continue
        targets = []
        if name == "tee":
            targets = args_of(rest)
        elif name in ("rm", "touch", "mkdir", "rmdir"):
            targets = args_of(rest)
        elif name in ("cp", "mv", "install", "rsync"):
            for j, w in enumerate(rest):
                if w in ("-t", "--target-directory") and j + 1 < len(rest):
                    targets.append(rest[j + 1])
                elif w.startswith("--target-directory="):
                    targets.append(w.split("=", 1)[1])
            a = args_of(rest)
            if len(a) >= 2:
                targets.append(a[-1])
        elif name in ("sed", "gsed", "perl"):
            inplace = any(w == "--in-place" or w.startswith("--in-place=") or re.match(r"^-[A-Za-z]*i", w) for w in rest)
            if inplace:
                script_given, skip, files = False, False, []
                for w in rest:
                    if skip:
                        skip = False
                        continue
                    if (name != "perl" and w in ("-e", "-f", "--expression", "--file")) or (name == "perl" and re.match(r"^-[A-Za-z]*[eE]$", w)):
                        script_given, skip = True, True
                        continue
                    if w and not w.startswith("-"):
                        files.append(w)
                targets = files if script_given else files[1:]
        elif name == "git":
            repo, j, sub = cwd, 0, None
            while j < len(rest):
                w = rest[j]
                if w == "-C" and j + 1 < len(rest):
                    repo = resolve(rest[j + 1], repo)
                    if repo is None:
                        return False
                    j += 2
                    continue
                if w in GIT_OPT_WITH_VALUE:
                    j += 2
                    continue
                if w.startswith("-"):
                    j += 1
                    continue
                sub = w
                break
            if sub in GIT_WRITES:
                tail = rest[j + 1:]
                write = True
                if sub == "checkout":
                    write = any(w in ("-b", "-B") for w in tail)
                elif sub == "switch":
                    write = any(w in ("-c", "-C", "--create", "--force-create") for w in tail)
                elif sub == "stash":
                    write = not (tail and tail[0] in ("list", "show"))
                if write and forbidden(repo):
                    return True
        if any(forbidden(resolve(t, cwd)) for t in targets):
            return True
    return False


def deny():
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": REASON}}))


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    sid = str(data.get("session_id") or "")
    if not sid or sid not in main_sessions(root()):
        return
    inp = data.get("tool_input")
    if not isinstance(inp, dict):
        return
    cwd = str(data.get("cwd") or os.getcwd())
    if data.get("tool_name") == "Bash":
        cmd = inp.get("command")
        if isinstance(cmd, str) and cmd and bash_writes(cmd, cwd):
            deny()
        return
    target = inp.get("file_path") or inp.get("notebook_path") or ""
    if not isinstance(target, str) or not target:
        return
    target = os.path.expanduser(target)
    if not os.path.isabs(target):
        target = os.path.join(cwd, target)
    if forbidden(os.path.realpath(target)):
        deny()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
