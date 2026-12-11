#!/usr/bin/env python3
"""PreToolUse on Bash: terminating an EC2 server none of our Claude sessions launched asks the owner first.

Owner 2026-12-10: "ask me only when you delete something outside the code, something global"; "our own servers, the
ones we launched, may be deleted". The file, git and Docker checks this hook had since 2026-12-09 were removed (they
only asked about scratch copies and test folders). Kept: the 2026-11-17 failure, a tag-only teardown that terminated
someone else's box. Old version: ~/.claude/archive/2026-12-10/.claude/hooks/delete-gate.py.

When a Bash command mentions `terminate-instances`:
- every instance id in the `terminate-instances` commands (quotes stripped, so `i-0a""bc` counts) must be one of
  ours, and there must be at least one; ids in other commands of the call (a `describe-instances` of a box that stays)
  do not count, unless a `terminate-instances` hides in a string or heredoc: then every id in the call counts;
- ids the hook cannot see ask: `$` (variables, `$(…)`), backticks, `xargs`/`parallel`, `<` input, `file://`,
  `--cli-input-*`;
- "ours" = an id printed by a real `aws … ec2 run-instances` command (parsed with the force-push hook's shell scanner,
  so `grep run-instances` or a comment does not count) in any transcript under <config dir>/projects, subagents
  included; a call that also runs `describe-instances` counts only when each describe is filtered by the launch's
  own key pair (an unfiltered listing would mix in other people's boxes).
A box launched from a script file or by hand is not seen as ours: it asks once.
Transcripts are scanned with a cache (<config dir>/cache/delete-gate-launches.json, per file size + mtime) inside a
15 s budget (the settings timeout is 30 s and a timed-out hook lets the command through); a file not read in time
does not count, so its ids ask. Any error once the trigger matched → ask. Exits 0 always.
Not seen: terminations from Python (boto3) or other SDKs, the console, a script file run by name.
"""
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
CONFIG_DIR = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude")
PROJECTS = os.path.join(CONFIG_DIR, "projects")
LAUNCH_CACHE = os.path.join(CONFIG_DIR, "cache", "delete-gate-launches.json")
CACHE_VERSION = 4  # 4: ids read from the result text itself (2 read json.dumps, where `\ti-…` hid every tab/line-led id)
SCAN_BUDGET_S = 15
INSTANCE_ID = re.compile(r"(?<![A-Za-z0-9-])i-[0-9a-f]{8,17}(?![A-Za-z0-9])", re.I)
# aws calls allowed next to a launch: they print no instance ids of other boxes
LAUNCH_CALL_OK = {"wait", "create-tags", "describe-images", "create-security-group", "authorize-security-group-ingress",
                  "describe-security-groups", "describe-subnets", "describe-vpcs", "describe-key-pairs",
                  "create-key-pair", "import-key-pair", "get-caller-identity", "describe-availability-zones"}
HIDDEN = re.compile(r"\$|`|\{|(?<![\w-])(xargs|parallel)(?![\w-])|<|file://|fileb://|cli-input")
SAFE_VAR_OPT = re.compile(r"--(region|profile|output)[ =]\$\{?[A-Za-z_][A-Za-z0-9_]*\}?(?=\s|$)")


def ask(why):
    return ("Server teardown gate: " + why + ". CLAUDE.md: tearing down infra we did not launch needs the owner's yes "
            "first (2026-11-17 a tag-only teardown terminated someone else's box). Ask the owner; run it only after a yes.")


def load_scanner():
    """The force-push hook's shell scanner, loaded without importlib (its import costs ~80 ms)."""
    import types
    fpg = types.ModuleType("force_push_gate")
    fpg.__file__ = os.path.join(HERE, "force-push-gate.py")
    with open(fpg.__file__) as fh:
        exec(compile(fh.read(), fpg.__file__, "exec"), fpg.__dict__)
    return fpg


def real_launch(cmd, fpg):
    """True when the command really runs `aws … ec2 run-instances` (not --dry-run) and every describe-instances in the
    same call is filtered by a key pair that this launch uses (an unfiltered listing would mix in other people's
    boxes, and their ids would look like ours)."""
    if "run-instances" not in cmd:
        return False
    try:
        cmds, _bodies = fpg.Scanner(cmd).run()
    except (ValueError, RecursionError):
        return False
    launch, keys, describes = False, set(), []
    for w in cmds:
        k = 0
        while k < len(w) and (w[k] == "{" or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", w[k], re.S)):
            k += 1  # `AWS_PROFILE=x aws …`, `f(){ aws …; }`
        if any(fpg.base(x) in fpg.STRING_RUNNERS for x in w):
            return False  # `bash -c '…'`, `ssh box '…'`, `eval`: what runs inside is not seen
        if not any(fpg.base(x) == "aws" for x in w[k:]):
            continue
        if k >= len(w) or fpg.base(w[k]) != "aws":
            return False  # `echo aws ec2 run-instances`, `sudo aws …`: not a plain aws call
        args = w[k + 1:]
        rest = [a for a in args if not a.startswith("-")]
        sub = next((a for a in rest if a in LAUNCH_CALL_OK or a == "describe-instances" or a == "run-instances"), None)
        if sub is None or (rest[:1] != ["ec2"] and rest[:1] != ["sts"] and "ec2" not in rest[:3]):
            return False  # any other aws call (describe-volumes, ssm, …) may print other people's instance ids
        if sub == "describe-instances":
            describes.append(args)
        elif sub == "run-instances":
            if "--dry-run" in args:
                continue
            launch = True
            for j, a in enumerate(args):
                if a == "--key-name" and j + 1 < len(args):
                    keys.add(args[j + 1])
                elif a.startswith("--key-name="):
                    keys.add(a.split("=", 1)[1])
    if not launch:
        return False
    for args in describes:
        vals = set()
        for a in args:
            m = re.search(r"Name=key-name,Values=([^\s]+)", a)
            if m:
                vals.update(m.group(1).split(","))
        if vals and keys and vals <= keys:
            continue
        if launched_var_only(args, cmd):
            continue
        return False
    return True


def launched_var_only(args, cmd):
    """`describe-instances --instance-ids $ID` where every variable was set in this call by `ID=$(aws … run-instances …)`:
    it lists only the box just launched."""
    if "--instance-ids" not in args:
        return False
    i = args.index("--instance-ids") + 1
    vals = []
    while i < len(args) and not args[i].startswith("-"):
        vals.append(args[i])
        i += 1
    names = [re.fullmatch(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", v) for v in vals]
    # the variable is set once in the call, and that once is the launch (`ID=$(aws … run-instances …); ID=$(cat old)`
    # would describe other boxes: review 2026-12-11)
    return bool(names) and all(
        m and len(re.findall(r"(?<![\w])" + m.group(1) + r"=", cmd)) == 1
        and re.search(r"(?<![\w])" + m.group(1) + r"=\$\(\s*aws\b[^()]*\brun-instances\b", cmd) for m in names)


def strings(obj):
    """Every string inside a tool result. Read raw, not through json.dumps: there `\t`/`\n` before an id become
    `\\ti-…`, the letter before `i-` fails the id pattern, and every id of `--output text` was missed (2026-12-11)."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, list):
        for x in obj:
            yield from strings(x)
    elif isinstance(obj, dict):
        for x in obj.values():
            yield from strings(x)


def launches_in(path, fpg, deadline):
    """Instance ids printed by real launches in one transcript; None if the deadline passed while reading it."""
    ids, launch_calls = set(), set()
    with open(path, errors="replace") as fh:
        for n, line in enumerate(fh):
            if n % 2000 == 0 and time.monotonic() > deadline:
                return None
            if "run-instances" not in line and not (launch_calls and '"tool_use_id"' in line):
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            msg = rec.get("message") if isinstance(rec, dict) else None
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for c in content:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "tool_use" and c.get("name") == "Bash":
                    inp = c.get("input")
                    cmd = str(inp.get("command", "")) if isinstance(inp, dict) else ""
                    if real_launch(cmd, fpg):
                        launch_calls.add(c.get("id"))
                elif c.get("type") == "tool_result" and c.get("tool_use_id") in launch_calls:
                    for text in strings(c.get("content")):
                        ids.update(x.lower() for x in INSTANCE_ID.findall(text))
    return ids


def our_instances(transcript, fpg):
    """Ids launched by any of our sessions. Files whose size and mtime did not change are taken from the cache."""
    deadline = time.monotonic() + SCAN_BUDGET_S
    try:
        with open(LAUNCH_CACHE) as fh:
            cache = json.load(fh)
        files = cache["files"] if cache.get("version") == CACHE_VERSION and cache.get("root") == PROJECTS else {}
        if not isinstance(files, dict):
            files = {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        files = {}
    paths = []
    for root, _dirs, names in os.walk(PROJECTS):
        paths += [os.path.join(root, n) for n in names if n.endswith(".jsonl")]
    if transcript and transcript not in paths and os.path.isfile(transcript):
        paths.append(transcript)
    ours, fresh = set(), {}
    for f in paths:
        try:
            st = os.stat(f)
        except OSError:
            continue
        sig = [st.st_size, int(st.st_mtime)]
        old = files.get(f)
        if isinstance(old, list) and len(old) == 3 and old[:2] == sig and isinstance(old[2], list):
            ids = old[2]
        elif time.monotonic() > deadline:
            continue  # not read this time: its launches don't count (→ ask); the next call goes on
        else:
            got = launches_in(f, fpg, deadline)
            if got is None:
                continue
            ids = sorted(got)
        fresh[f] = sig + [ids]
        ours.update(ids)
    for f, v in files.items():  # keep what this call had no time to re-read
        if f not in fresh and os.path.exists(f):
            fresh[f] = v
    try:
        os.makedirs(os.path.dirname(LAUNCH_CACHE), exist_ok=True)
        tmp = LAUNCH_CACHE + ".%d.tmp" % os.getpid()
        with open(tmp, "w") as fh:
            json.dump({"version": CACHE_VERSION, "root": PROJECTS, "files": fresh}, fh)
        os.replace(tmp, LAUNCH_CACHE)
    except OSError:
        pass
    return ours


def is_teardown(cmd, fpg):
    """The word `terminate-instances` is in a command the shell runs: a plain word, a string handed to a shell runner
    (`bash -c`, `ssh box '…'`, `xargs`), or a heredoc fed to a shell. Text written to a file or fed to python is not."""
    try:
        cmds, bodies = fpg.Scanner(cmd).run()
    except (ValueError, RecursionError):
        return True
    if any("terminate-instances" in x for w in cmds for x in w) and any(
            fpg.base(x) in fpg.STDIN_SHELLS | {"alias", "function"} for w in cmds for x in w):
        return True  # `echo '… terminate-instances …' | sh`, `alias t='aws ec2 terminate-instances …'; t`
    for w in cmds:
        if "terminate-instances" in w:
            return True
        bases = {fpg.base(x) for x in w}
        if bases & (fpg.STRING_RUNNERS | fpg.STDIN_SHELLS) and any("terminate-instances" in x for x in w):
            return True
    shells = any(fpg.base(x) in fpg.HEREDOC_SHELLS | fpg.STDIN_SHELLS for w in cmds for x in w)
    return shells and any("terminate-instances" in b for b in bodies)


def terminated_ids(joined, plain, fpg):
    """Ids the teardown will terminate. When every `terminate-instances` is a plain word of a command the scanner sees,
    only the ids in those commands count: a `describe-instances --instance-ids <recorder>` next to it terminates
    nothing (2026-12-11: a check that the recorder is still running made the teardown of our own boxes ask). When one
    sits inside a string or heredoc (`bash -c '…'`, `ssh box '…'`), every id in the whole command counts."""
    everything = {x.lower() for x in INSTANCE_ID.findall(plain)}
    try:
        cmds, _bodies = fpg.Scanner(joined).run()
    except (ValueError, RecursionError):
        return everything
    seen, ids = 0, set()
    for w in cmds:
        if "terminate-instances" in w:
            seen += w.count("terminate-instances")
            for x in w:
                ids.update(i.lower() for i in INSTANCE_ID.findall(re.sub(r"[\\'\"]", "", x)))
    return ids if seen and seen == plain.count("terminate-instances") else everything


def decide(data):
    """Returns the ask reason, or None."""
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return None
    inp = data.get("tool_input")
    cmd = str(inp.get("command", "")) if isinstance(inp, dict) else ""
    joined = re.sub(r"\\\r?\n", "", cmd)  # bash joins a backslash-newline before anything else
    plain = re.sub(r"[\\'\"]", "", joined)
    if "terminate-instances" not in plain or not re.search(r"(?<![\w-])ec2(?![\w-])", plain):
        return None  # a mention (grep, a commit message) is not a teardown
    if re.search(r"terminate-instances(?:[ \t]+[^\s;&|]+)*?[ \t]+--dry-run(?![\w-])", plain) and \
            plain.count("terminate-instances") == 1 and not re.search(r"[;&|\n]", plain):
        return None  # a single dry-run terminate call terminates nothing
    try:
        fpg = load_scanner()
        if not is_teardown(joined, fpg):
            return None
        if HIDDEN.search(SAFE_VAR_OPT.sub("", plain)):
            return ask("`terminate-instances` with ids the hook cannot read (a variable, `$(…)`, xargs, a file)")
        ids = terminated_ids(joined, plain, fpg)
        if not ids:
            return ask("`terminate-instances` without a literal instance id")
        transcript = data.get("transcript_path") if isinstance(data.get("transcript_path"), str) else None
        foreign = sorted(ids - our_instances(transcript, fpg))
        if foreign:
            return ask("`terminate-instances` of " + ", ".join(foreign[:3]) + (" …" if len(foreign) > 3 else "")
                       + ", not launched by any of our Claude sessions")
        return None
    except Exception:  # once a teardown is in the command, our own fault asks rather than lets it through
        return ask("`terminate-instances`, and the hook could not check whose servers these are")


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    why = decide(data)
    if why:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                                 "permissionDecisionReason": why}}))


if __name__ == "__main__":
    main()
