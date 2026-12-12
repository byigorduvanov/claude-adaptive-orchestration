#!/usr/bin/env python3
"""PreToolUse on Bash: a force-push without a lease is refused (deny to the session); nothing else is stopped.

Owner 2026-12-12: «ти можеш і без мого так робити форсе пуш» — force-push needs no owner yes. A push with
`--force-with-lease` (any abbreviation, with or without `--force-if-includes`) goes through silently. A push that forces
with no lease (`-f`, `--force`, a bundle with `f`, a `+refspec`, `--mirror`) gets `deny` with a reason telling the session
to fetch and push with `--force-with-lease=<branch>:<fetched sha>`: other people push to the team repos, and the lease
is what keeps their commits. The hook never prompts the owner. Old ask version:
~/.claude/archive/2026-12-12/.claude/hooks/force-push-gate.py. Below, "asks" in the history notes now means "is refused".

Replaces the wildcard `Bash(git push * -f*)`-style `ask` rules in settings.json. Those matched the whole command
string, so in a multi-line command any later `-f`, `--force`, `+` token (`tail -f`, `rm -f`, `date +%s`, a commit
message) stopped even a bypass session (measured 2026-11-26; owner 13f33d8f: "непитайся в менен таке дозволяй сам").

How it decides:
- The command is read with shell quoting in mind (`Scanner`). It is cut into simple commands only at operators that
  are outside quotes; `$(…)` and backticks are followed even inside double quotes, because the shell runs them.
- A simple command asks when any of its words is `git` and that git runs `push` with `-f`, `--force`,
  `--mirror`, a short-flag bundle with `f` (`-uf`), or a `+refspec` (a lease alone does not count).
  That covers `timeout 10 git push -f`, `sudo -u x git push -f`, `ssh box git push -f`.
- A quoted string is DATA unless a program that runs strings comes before it (`bash -c`, `eval`, `ssh`, `su -c`,
  `watch`, `tmux`, `xargs`, …): then the string is checked as a command too. So a prompt for `claude -p`, a commit
  message, `echo`/`grep` text that only mentions a force-push does not ask (owner 2026-11-28, on a `claude -p` probe
  whose prompt quoted `git push -f`: "завжди таке дозволяти не питати мене"). A nested `claude` runs this same hook on
  its own Bash calls, so the push it was told to run is still gated there.
- A heredoc body is checked as a script only when a shell is in the same call (`bash <<EOF`, `cat <<EOF | ssh box`);
  otherwise it is text (a commit message via `-F -` or `$(cat <<'EOF' …)`).
- Anything the scanner can't follow (unbalanced quotes or parens) goes through the cut-everywhere check (`crude`),
  which is stricter, never looser.
Written 2026-11-28 by two sessions: the quote-aware scanner from the "Дозволяти без запитання" session, merged with
the abbreviated-option, `$'…'`, digit-bundle and bad-input handling of the earlier version.
Verified 2026-11-28: a PreToolUse `ask` is honoured in bypassPermissions mode (headless probe: the call was denied
for lack of a prompter, the control call ran); since 2026-12-12 the answer is `deny`, honoured the same way. Not caught (inherent):
a flag hidden in a variable (`git push $F`), a git alias defined elsewhere, a string run by a program not in STRING_RUNNERS
(`python -c`, `perl -e`, `node -e`), a script written to a file and run later. Stricter than needed (accepted): a quoted
string after ssh/docker/find/xargs is checked as a command even when it is only an argument of the program they run.
Exits 0 always.
"""
import json
import re
import shlex
import sys

SPLIT = re.compile(r"\n|;|&&|\|\||\||&(?!>)|\$\(|`|\(|\)")
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env", "--super-prefix"}
WRAPPERS = {"sudo", "command", "env", "nice", "time", "nohup", "exec", "xargs"}
# Programs that run a string argument as a shell command: a quoted string after one of these is a command, not data.
STRING_RUNNERS = {
    "bash", "sh", "zsh", "dash", "ksh", "fish", "eval", "ssh", "mosh", "su", "watch", "tmux", "screen", "parallel",
    "xargs", "find", "docker", "kubectl", "osascript", "trap", "flock", "script", "runuser", "sg", "at",
}
# A bare shell (or ssh/at) in the same call reads its script from stdin: `echo '…' | bash`, `bash <<<'…'`.
STDIN_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish", "ssh", "mosh", "at", "su", "sudo"}
# A heredoc body is a script only when one of these is in the same Bash call (`bash <<EOF`, `cat <<EOF | ssh box`);
# otherwise it is text (a commit message, a file being written).
HEREDOC_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish", "ssh", "mosh", "su", "sudo", "eval", "source", "."}
# git itself runs a string for these: `submodule foreach '…'`, `rebase --exec '…'`, `bisect run`, `-c alias.x='!…'`.
GIT_STRING_ARGS = re.compile(r"^(foreach|--exec(=.*)?|-x|run|filter-branch|.*alias\..*)$")
FORCE_TOKEN = re.compile(r"(?:^|[\s'\"])(?:-f\b|--force(?!-with-lease|-if-includes|-w|-i)|--mir|-[A-Za-z0-9]*f[A-Za-z0-9]*\b|\+[^\s%])")
SHELL_CHARS = re.compile(r"[\s;|&()`$]")
REASON = ("Force-push without a lease: other people push to these repos and a plain force overwrites their commits. "
          "Run `git fetch`, check nobody pushed since, then push with `--force-with-lease=<branch>:<sha you fetched>` "
          "(no `-f`, `--force`, `+refspec` or `--mirror`). No owner yes is needed for a lease push (owner 2026-12-12).")


def base(word):
    return word.rsplit("/", 1)[-1]


def forcing(args):
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        if a == "--":
            continue
        if a in ("-o", "--push-option", "--repo", "--receive-pack", "--exec"):
            skip = True  # their value is not a flag: `git push -o -f origin main` does not force (review 2026-12-12)
            continue
        if a.startswith("-o") and not a.startswith("--"):
            continue  # `-ofoo` = push option `foo`
        opt = a.split("=", 1)[0]
        if a in ("-f", "--force") or a.startswith("--force="):
            return True
        # git accepts unambiguous prefixes of long options: --mir, --force-w, --force-i (checked with real git 2026-11-28)
        if len(opt) >= 3 and opt.startswith("--m") and "--mirror".startswith(opt):
            return True
        # `--force-with-lease`, `--force-if-includes` (and their prefixes) are the safe force: not counted (2026-12-12)
        if re.fullmatch(r"-[A-Za-z0-9]*f[A-Za-z0-9]*", a):
            return True
        if a.startswith("+") and len(a) > 1:
            return True
    return False


def git_push_forces(w):
    """w[0] is git (or the `git-push` binary): True when its subcommand is `push` and the push forces."""
    if base(w[0]) == "git-push":
        return forcing(w[1:])
    i = 1
    while i < len(w) and w[i].startswith("-"):
        opt = w[i].split("=", 1)[0]
        i += 2 if (opt in GIT_OPTS_WITH_ARG and "=" not in w[i]) else 1
    return i < len(w) and w[i] == "push" and forcing(w[i + 1:])


class Scanner:
    """Quote-aware cut of a shell command into simple commands (lists of words) and heredoc bodies.

    Raises ValueError when quotes or parens don't balance; the caller then falls back to `crude`.
    """

    def __init__(self, text):
        self.t = text
        self.n = len(text)
        self.cmds = []
        self.bodies = []
        self.pending = []  # heredoc (delimiter, strip_tabs) waiting for the next newline

    def run(self):
        self.commands(0, None)
        return self.cmds, self.bodies

    def heredocs(self, i):
        t, n = self.t, self.n
        for delim, strip in self.pending:
            lines = []
            while i < n:
                j = t.find("\n", i)
                if j == -1:
                    j = n
                line = t[i:j]
                i = min(j + 1, n)
                if (line.lstrip("\t") if strip else line) == delim:
                    break
                lines.append(line)
            self.bodies.append("\n".join(lines))
        self.pending = []
        return i

    def dquote(self, i):
        """i is just after the opening quote. Returns (text, index after the closing quote)."""
        t, n = self.t, self.n
        out = []
        while i < n:
            c = t[i]
            if c == "\\" and i + 1 < n:
                out.append(t[i + 1])
                i += 2
            elif c == '"':
                return "".join(out), i + 1
            elif c == "$" and t[i + 1:i + 2] == "(":
                i = self.commands(i + 2, ")")
                out.append("$()")
            elif c == "`":
                i = self.commands(i + 1, "`")
                out.append("$()")
            else:
                out.append(c)
                i += 1
        raise ValueError("unterminated double quote")

    def commands(self, i, term):
        """Read simple commands from i until `term` (None = end of text). Returns the index after `term`."""
        t, n = self.t, self.n
        words = []
        buf = None

        def end_word():
            nonlocal buf
            if buf is not None:
                words.append("".join(buf))
                buf = None

        def end_cmd():
            nonlocal words
            end_word()
            if words:
                self.cmds.append(words)
            words = []

        def add(s):
            nonlocal buf
            if buf is None:
                buf = []
            buf.append(s)

        while i < n:
            c = t[i]
            if c == "\\":
                if t[i + 1:i + 2] == "\n":
                    i += 2
                    continue
                add(t[i + 1:i + 2])
                i += 2
            elif c == "'":
                j = t.find("'", i + 1)
                if j == -1:
                    raise ValueError("unterminated single quote")
                add(t[i + 1:j])
                i = j + 1
            elif c == '"':
                s, i = self.dquote(i + 1)
                add(s)
            elif c == "$" and t[i + 1:i + 2] == "(":
                i = self.commands(i + 2, ")")
                add("$()")
            elif c == "$" and t[i + 1:i + 2] in ("'", '"'):
                i += 1  # $'…' / $"…": the quote branch reads it
            elif c == "`":
                if term == "`":
                    end_cmd()
                    return i + 1
                i = self.commands(i + 1, "`")
                add("$()")
            elif c == ")":
                end_cmd()
                if term == ")":
                    return i + 1
                i += 1  # a `case` pattern
            elif c == "(":
                end_cmd()
                i = self.commands(i + 1, ")")
            elif c in " \t":
                end_word()
                i += 1
            elif c == "\n":
                end_cmd()
                i += 1
                if self.pending:
                    i = self.heredocs(i)
            elif c == "&" and (t[i + 1:i + 2] == ">" or (buf and buf[-1][-1:] in ("<", ">"))):
                add(c)  # `&>file`, `2>&1`: a redirection, not a separator
                i += 1
            elif c in ";|&":
                end_cmd()
                i += 1
            elif c == "#" and buf is None:
                j = t.find("\n", i)
                i = n if j == -1 else j
            elif c == "<" and t[i:i + 3] == "<<<":
                add("<<<")
                i += 3
            elif c == "<" and t[i:i + 2] == "<<":
                i += 2
                strip = t[i:i + 1] == "-"
                if strip:
                    i += 1
                while i < n and t[i] in " \t":
                    i += 1
                j = i
                while j < n and t[j] not in " \t\n;|&()<>":
                    j += 1
                delim = re.sub(r"[\\'\"]", "", t[i:j])
                if delim:
                    self.pending.append((delim, strip))
                i = j
            else:
                add(c)
                i += 1
        if term is not None:
            raise ValueError("unbalanced " + term)
        end_cmd()
        return i


def crude_words(segment):
    try:
        return shlex.split(segment, comments=True, posix=True)
    except ValueError:
        return [x.strip("'\"") for x in segment.split()]


def crude(cmd, depth=0):
    """Cut at every operator, quoted or not. Stricter; used where the scanner can't be trusted."""
    if depth > 3:
        return bool(re.search(r"\bpush\b", cmd) and FORCE_TOKEN.search(cmd))  # fail closed
    for seg in SPLIT.split(cmd):
        w = crude_words(seg)
        while w and (re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", w[0]) or w[0] in WRAPPERS):
            w = w[1:]
        if not w:
            continue
        if w[0] in ("bash", "sh", "zsh") and "-c" in w[1:]:
            i = w.index("-c")
            if i + 1 < len(w) and crude(w[i + 1], depth + 1):
                return True
            continue
        if w[0] == "eval":
            if crude(" ".join(w[1:]), depth + 1):
                return True
            continue
        if any(base(x) in ("git", "git-push") and git_push_forces(w[j:]) for j, x in enumerate(w)):
            return True
    return False


def strings_of(a):
    """The string a word may run: the word itself, the value after `=` (`--exec='…'`, `alias.x='!…'`), minus `<<<`."""
    a = a[3:] if a.startswith("<<<") else a
    out = [a]
    if "=" in a:
        out.append(a.split("=", 1)[1].lstrip("!"))
    return out


def command_forces(w, depth):
    for j, x in enumerate(w):
        if base(x) in ("git", "git-push") and git_push_forces(w[j:]):
            return True
    for j, x in enumerate(w):
        if base(x) in STRING_RUNNERS or (base(x) == "git" and any(GIT_STRING_ARGS.match(a.split("=", 1)[0]) or ".alias." in a or "alias." in a for a in w[j + 1:])):
            rest = w[j + 1:]
            if any(SHELL_CHARS.search(v) and check(v, depth + 1) for a in rest for v in strings_of(a)):
                return True
            return check(shlex.join(rest), depth + 1)
    return False


def first_word(w):
    for x in w:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", x):
            return base(x)
    return ""


def stdin_script(cmds, depth):
    """A bare shell reads a script from a pipe or `<<<`: check every multi-word argument in the same call."""
    sink = any(first_word(w) in STDIN_SHELLS and not any(re.fullmatch(r"-[A-Za-z]*c", a) for a in w) for w in cmds)
    herestring = any(a.startswith("<<<") for w in cmds for a in w)
    if not (sink or herestring):
        return False
    return any(re.search(r"\s", v) and check(v, depth + 1) for w in cmds for a in w for v in strings_of(a))


def check(cmd, depth=0):
    if "push" not in re.sub(r"[\\'\"]", "", cmd):
        return False
    if depth > 4:
        return crude(cmd)
    try:
        cmds, bodies = Scanner(cmd).run()
    except (ValueError, RecursionError):
        return crude(cmd)
    if bodies and any(base(x) in HEREDOC_SHELLS for w in cmds for x in w) and any(check(b, depth + 1) for b in bodies):
        return True
    if len(cmds) > 0 and stdin_script(cmds, depth):
        return True
    return any(command_forces(w, depth) for w in cmds)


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
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": REASON}}))


if __name__ == "__main__":
    main()
