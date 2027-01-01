#!/usr/bin/env python3
"""PreToolUse on Bash: `aws ec2 terminate-instances` of a server on the protected list is refused; any other server
may be terminated without asking anyone.

Owner 2026-12-12: «зробити список те чого не можна видаляти, а все інше можна … подивились список, якщо його немає в
списку — видалили; якщо мені треба буде щось додати в список, я скажу». The list is <config dir>/protected-servers.txt
(or $PROTECTED_SERVERS): every `i-…` id in it is protected; a line changes only on the owner's word.
History: until 2026-12-11 the hook asked the owner about every server no session of ours had launched (transcript
scan); that version is archived under ~/.claude/archive/2026-12-12/.claude/hooks/delete-gate.py.

The hook never asks the owner. It answers the session with `deny` and a reason when:
- an id the call terminates is on the protected list;
- the ids are not written in the command (`$`, `$(…)`, backticks, xargs, `<`, file://, --cli-input-*): the session
  prints them first, then terminates with the literal ids;
- there is no literal id, the list is missing, unreadable or empty, or the hook itself fails (fail closed).
Ids that count: those inside the `terminate-instances` commands (option values like --query skipped); when one hides
in a string, variable, heredoc, alias or a pipe into a shell, every id in the whole call counts. A command word the
shell builds (`terminate-${X}`, `$'\x74…'`) is refused. A mention (grep, git, echo nobody runs) is not a teardown.
`cancel-spot-fleet-requests` and `delete-fleets` with `--terminate-instances` are refused (2027-01-01): they terminate
instances whose ids are not in the command, so the list cannot be checked; `--no-terminate-instances` goes through.
A string git itself runs (`-c core.pager=…`, `rebase --exec`, `GIT_PAGER=…`) is a command, not a mention.
This guards against mistakes, not against someone hiding a terminate on purpose.
Not seen: terminations from Python (boto3) or other SDKs, the console, a script file run by name.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
CONFIG_DIR = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude")
PROTECTED = os.environ.get("PROTECTED_SERVERS") or os.path.join(CONFIG_DIR, "protected-servers.txt")
INSTANCE_ID = re.compile(r"(?<![A-Za-z0-9-])i-[0-9a-f]{8,17}(?![A-Za-z0-9])", re.I)
HIDDEN = re.compile(r"\$|`|\{|(?<![\w-])(xargs|parallel)(?![\w-])|<|file://|fileb://|cli-input")
SAFE_VAR_OPT = re.compile(r"--(region|profile|output)[ =]\$\{?[A-Za-z_][A-Za-z0-9_]*\}?(?=\s|$)")


def deny(why):
    return "Server teardown gate: " + why


def load_scanner():
    """The force-push hook's shell scanner, loaded without importlib (its import costs ~80 ms)."""
    import types
    fpg = types.ModuleType("force_push_gate")
    fpg.__file__ = os.path.join(HERE, "force-push-gate.py")
    with open(fpg.__file__) as fh:
        exec(compile(fh.read(), fpg.__file__, "exec"), fpg.__dict__)
    return fpg


def protected_ids():
    """Every instance id in the protected list (comments included: an id is never unprotected by a `#`)."""
    with open(PROTECTED, errors="replace") as fh:
        return {x.lower() for x in INSTANCE_ID.findall(fh.read())}


# Commands that only show or store text: `terminate-instances` in their arguments is a mention, unless a shell in the
# same call reads it (`echo '…' | sh`).
TEXT_CMDS = {"grep", "egrep", "fgrep", "rg", "ag", "git", "gh", "echo", "printf", "cat", "head", "tail",
             "less", "more", "jq", "wc", "sort", "tee", "touch", "ls", "diff", "column", "cut", "tr", "pbcopy"}
# (awk `system()` and sed `e` run strings: not text commands; git runs `-c alias.x='!…'`, so git with `alias.` is not)
# The command word built by the shell (`terminate-${X}`, `terminate-$(…)`, `${C}-instances`).
BUILT = re.compile(r"terminate-[$`{(]|[$`})]\w*-instances")
EC2 = re.compile(r"(?<![\w/.-])ec2(?![\w/.-])")  # the word, not a path like docs/ec2/x.md
SCOPED_HIDDEN = re.compile(r"\$|`|\{|(?<![\w-])(xargs|parallel)(?![\w-])|file://|fileb://|cli-input")
HOLDS_COMMAND = re.compile(r"[\s;|&]")  # a string argument that holds a command line (not a file name)
OPT_VALUE = {"--query", "--output", "--region", "--profile", "--color", "--cli-read-timeout", "--cli-connect-timeout"}

FLEET = re.compile(r"(?<![\w-])(?:cancel-spot-fleet-requests|delete-fleets)(?![\w-])")
# git subcommands that run a string or a program they are given; none of them takes a message text
GIT_RUNS = {"config", "submodule", "rebase", "bisect", "filter-branch", "difftool", "clone", "fetch", "pull", "push",
            "ls-remote", "archive"}


def is_teardown(x):
    return "terminate-instances" in x or bool(FLEET.search(x))


def shell_reads_text(cmds, fpg):
    # a bare `.` is `source` only as the command word: `grep -rn '…' .` names a folder
    return any(fpg.base(x) in (fpg.STDIN_SHELLS - {"sudo", "su"}) | {"alias", "function", "eval", "source"}
               or x == "." and i == after_env(w) for w in cmds for i, x in enumerate(w))


def after_env(w):
    """Index of the command word: a leading `{` and `X=…` assignments skipped."""
    k = 0
    while k < len(w) and (w[k] == "{" or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", w[k], re.S)):
        k += 1
    return k


def git_runs_it(w, fpg):
    """w[0] is git: the teardown text sits where git runs it, not in a message or a search pattern."""
    i, conf = fpg.git_split(w)
    return (any(is_teardown(x) for x in conf) or w[i:i + 1] and w[i] in GIT_RUNS or any("alias." in x for x in w)
            or any(x.startswith(("-O", "--open-files-in-pager")) and is_teardown(x) for x in w[i:]))


def is_mention(w, shell_reads, fpg):
    """grep, a commit message, an echo nobody runs."""
    k = after_env(w)
    if k == len(w) or shell_reads or fpg.base(w[k]) not in TEXT_CMDS or fpg.base(w[k]) in fpg.STRING_RUNNERS:
        return False
    if any(is_teardown(x) and re.match(r"(GIT_)?(SEQUENCE_)?(PAGER|EDITOR|ASKPASS)=|VISUAL=|LESSOPEN=|"
                                       r"GIT_(SSH|SSH_COMMAND|EXTERNAL_DIFF|PROXY_COMMAND|CONFIG_\w+)=", x) for x in w[:k]):
        return False  # the program runs this variable
    return not (fpg.base(w[k]) == "git" and git_runs_it(w[k:], fpg))


def fleet_kills(cmds, bodies, fpg):
    """A fleet cancel in the call also terminates the fleet's instances (or reads its options from a file)."""
    def text_kills(x):
        x = re.sub(r"[\\'\"]", "", x)
        return (FLEET.search(x) and re.search(r"(?<![\w-])--te[a-z-]*|cli-input", x)
                and re.search(r"(?<![\w-])(sfr|fleet)-[0-9a-f]|\$|`|xargs|cli-input", x, re.I))
    shell_reads = shell_reads_text(cmds, fpg)
    for w in cmds:
        if not any(FLEET.search(x) for x in w) or is_mention(w, shell_reads, fpg):
            continue
        # the CLI accepts a shortened option: `--terminate-inst`
        if any(FLEET.fullmatch(x) for x in w) and any(re.match(r"--t(e[a-z-]*)?(=|$)|--cli-input", x) for x in w) and \
                not ("--dry-run" in w and "--no-dry-run" not in w):
            return True
        if any(text_kills(x) for x in w if not FLEET.fullmatch(x)):
            return True
    return shell_reads and any(text_kills(b) for b in bodies)


def scan(joined, plain, fpg):
    """(terminate commands as word lists, hidden): `hidden` is true when a terminate the scanner cannot read as plain
    words may run — inside a string handed to a program (`bash -c`, `ssh box`, `env -S`, `python -c`), stored in a
    variable (`X='aws ec2 terminate-instances …'; $X`), piped into a shell, set as an alias, or in a heredoc fed to a
    shell. Raises on a scanner failure (the caller refuses)."""
    cmds, bodies = fpg.Scanner(joined).run()
    shell_reads = shell_reads_text(cmds, fpg)
    terms, hidden = [], False
    for w in cmds:
        if not any("terminate-instances" in x for x in w):
            continue
        if is_mention(w, shell_reads, fpg):
            continue
        k = after_env(w)
        if "terminate-instances" in w[k:]:
            terms.append(w[k:])
        if any("terminate-instances" in x and x != "terminate-instances" and HOLDS_COMMAND.search(x) for x in w):
            hidden = True  # an assignment or a string argument that holds the command (a file name does not)
    if shell_reads and any("terminate-instances" in b for b in bodies):
        hidden = True
    return terms, hidden


def term_words(terms):
    """Words of the terminate commands that carry ids: option values like `--query '…{Id:InstanceId}'` dropped."""
    out = []
    for w in terms:
        skip = False
        for x in w:
            if skip:
                skip = False
                continue
            if x in OPT_VALUE:
                skip = True
                continue
            if x.split("=", 1)[0] in OPT_VALUE:
                continue
            out.append(x)
    return out


def decide(data):
    """Returns the deny reason, or None."""
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return None
    inp = data.get("tool_input")
    cmd = str(inp.get("command", "")) if isinstance(inp, dict) else ""
    joined = re.sub(r"\\\r?\n", "", cmd)  # bash joins a backslash-newline before anything else
    plain = re.sub(r"[\\'\"]", "", joined)
    if ("erminate" not in plain and "-fleet" not in plain) or not EC2.search(plain):
        return None
    try:
        fpg = load_scanner()
        cmds, bodies = fpg.Scanner(joined).run()
        # what the shell runs: the call without heredoc bodies, plus the bodies when a shell reads them (text fed to
        # python or written to a file is not run: 2026-12-12 a test file written through a heredoc was refused)
        outer = joined
        for b in bodies:
            outer = outer.replace(b, "")
        if any(fpg.base(x) in fpg.HEREDOC_SHELLS | fpg.STDIN_SHELLS for w in cmds for x in w):
            outer += "\n" + "\n".join(bodies)
        bare = re.sub(r"[\\'\"]", "", outer)
        literal = "terminate-instances" in bare
        ansi = "$'" in outer and "erminate" in outer  # `$'\x74erminate…'`, or `$'\''` that drifts the quote state
        if EC2.search(bare) and (BUILT.search(outer) or BUILT.search(bare) or (ansi and not literal)):
            return deny("an ec2 terminate whose command word or ids the shell builds (`terminate-${…}`, `$'\\x74…'`, "
                        "`$(…)`). Write `aws ec2 terminate-instances --instance-ids i-…` out literally.")
        if "-fleet" in plain and fleet_kills(cmds, bodies, fpg):
            return deny("a fleet cancel that also terminates the fleet's instances, whose ids are not in the command, so "
                        "the protected list cannot be checked. Cancel with `--no-terminate-instances`, print the "
                        "fleet's instance ids, then run `aws ec2 terminate-instances --instance-ids i-…` with the ids "
                        "written out literally.")
        if "terminate-instances" not in plain:
            return None  # `terminated` in a filter, a mention
        terms, hidden = scan(joined, plain, fpg)
        hidden = hidden or ansi  # ANSI-C quoting next to a terminate: the scanner may misread it, check every id
        if not terms and not hidden:
            return None  # mentions only
        if not hidden and all("--dry-run" in w and "--no-dry-run" not in w for w in terms):
            return None  # every terminate in the call is a dry run
        words = term_words(terms)
        whole = re.sub(r"[\\'\"]", "", joined.replace("$'", "'"))  # `$'…'` is quoting, not an expansion
        if (HIDDEN.search(SAFE_VAR_OPT.sub("", whole)) if hidden else
                SCOPED_HIDDEN.search(SAFE_VAR_OPT.sub("", " ".join(words)))):
            return deny("`terminate-instances` with ids the hook cannot read (a variable, `$(…)`, xargs, a file, "
                        "or the command inside a string). Print the ids first (select by your run tag + key pair), "
                        "then run `aws ec2 terminate-instances --instance-ids i-…` with the ids written out literally.")
        if hidden:
            ids = {x.lower() for x in INSTANCE_ID.findall(plain)}
        else:
            ids = {i.lower() for x in words for i in INSTANCE_ID.findall(re.sub(r"[\\'\"]", "", x))}
        if not ids and hidden:
            return None  # the terminate text sits in a string with no id at all (`claude -p 'how is … gated'`)
        if not ids:
            return deny("`terminate-instances` without a literal instance id. Print the ids first, then terminate "
                        "them written out literally.")
        try:
            guarded = protected_ids()
        except OSError:
            guarded = None
        if not guarded:
            return deny("the protected-server list " + PROTECTED + " is missing, unreadable or holds no ids, so no "
                        "terminate can be checked. Restore it (public repo history or ~/.claude/archive) first.")
        hit = sorted(ids & guarded)
        if hit:
            return deny(", ".join(hit) + (" is" if len(hit) == 1 else " are") + " on the protected-server list "
                        + PROTECTED + " (prod, staging and the other servers the owner keeps): never terminate it. "
                        "Leave it running; a line leaves the list only when the owner says so in his own message.")
        return None
    except Exception as e:  # once a teardown is in the command, our own fault refuses rather than lets it through
        return deny("`terminate-instances`, and the hook failed to check the ids against the protected list ("
                    + type(e).__name__ + "). Fix the hook; do not work around it.")


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    why = decide(data)
    if why:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": why}}))


if __name__ == "__main__":
    main()
