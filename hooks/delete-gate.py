#!/usr/bin/env python3
"""PreToolUse on Bash: deleting the owner's files or terminating a server asks the owner first.

CLAUDE.md: "deleting my files, force-pushing and tearing down live infra — ask me first". Force-push has its own hook
(`force-push-gate.py`); this one covers the other two. It never denies: it returns `ask`, or nothing.

What asks (owner approved 2026-12-09; measured on 46k past Bash calls: 0.4-0.6 % ask):
- `rm -r` / `rm -rf` (any bundle with r/R, `--recursive`) unless every target is scratch: under /tmp, /private/tmp,
  /var/folders, $TMPDIR, a variable named like tmp/temp/scratch, a worktree under ~/work/hft-wt/, a `.plans/<slug>/`
  folder, or a build artifact folder (target, dist, build, node_modules, __pycache__, …). `rm` without -r: not asked.
- `git clean -f…` (not `-n`) when the repo has untracked (or, with -x/-X, ignored) files.
- `git reset --hard`, `git checkout -- <paths>` / `git checkout .` / `git checkout -f`, `git restore <paths>` (not
  `--staged` only) when `git status` shows tracked changes there. Repo dir unknown (ssh, a variable) → ask. A repo
  under /tmp, /var/folders or $TMPDIR (symlinks resolved, no --git-dir/--work-tree/GIT_DIR/GIT_WORK_TREE) is a
  throwaway copy: not asked (owner 2026-12-10). Worktrees under ~/work/hft-wt/ are still asked.
- Local dev data: `docker volume rm|prune`, `docker system prune`, `docker image rm|prune`, `docker rmi`,
  `docker compose down -v`, `colima delete`.
- `aws ec2 terminate-instances`, unless every literal instance id was printed by a `run-instances` call of this same
  session (its transcript), or the ids come from a `describe-instances` in the same call filtered by a tag value this
  session passed to `run-instances` AND by `key-name` or `launch-time` (CLAUDE.md: a tag unique to the run plus the key
  pair or launch time; a tag-only teardown killed someone else's box on 2026-11-17).
Not covered: real-money actions (they run through trader code, not one shell command), `find -delete`,
`git stash drop`, `git branch -D`, files removed by a Python/Node script, a path hidden in an unnamed variable is
asked, not resolved.
Shell parsing (quotes, `bash -c`, `ssh box '…'`, `$( … )`, heredocs fed to a shell) is the `Scanner` of
`force-push-gate.py`, imported by path. Exits 0 always; unreadable input → nothing.
"""
import json
import os
import re
import shlex
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
# The force-push hook's scanner, loaded without importlib (its import costs ~80 ms on every Bash call).
fpg = types.ModuleType("force_push_gate")
fpg.__file__ = os.path.join(HERE, "force-push-gate.py")
try:
    with open(fpg.__file__) as _fh:
        exec(compile(_fh.read(), fpg.__file__, "exec"), fpg.__dict__)
except Exception:  # scanner missing or broken: allow, never block on our own fault
    sys.exit(0)

HOME = os.path.expanduser("~")
TRIGGER = re.compile(r"\brm\b|\bgit\b|docker|colima|terminate-instances")
WRAPPERS = {"sudo", "command", "env", "nice", "time", "nohup", "exec", "xargs", "timeout", "gtimeout", "caffeinate",
            "builtin", "doas", "stdbuf", "ionice", "chronic", "unbuffer"}
# These run their string on another machine or in a container: the local cwd means nothing there.
REMOTE_RUNNERS = {"ssh", "mosh", "docker", "kubectl"}
# Regenerable folders: deleting one of them, or anything inside one, is not asked.
ARTIFACTS = {"target", "dist", "build", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
             ".next", ".turbo", "coverage", "htmlcov", ".parcel-cache", ".gradle", ".tox", ".nox", ".eggs", "venv",
             ".venv", ".playwright-mcp", ".cache", ".svelte-kit", ".nuxt", ".output", ".vite", ".dart_tool"}
# The artifact names mean nothing in document folders (`~/Documents/Taxes/dist` is a real folder).
NO_ARTIFACT_RULE = [HOME + "/Documents/", HOME + "/Desktop/", HOME + "/work/Claude-AI/"]
SCRATCH_PREFIXES = ["/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/", HOME + "/work/hft-wt/",
                    HOME + "/Library/Caches/"]
if os.environ.get("TMPDIR"):
    SCRATCH_PREFIXES.append(os.path.realpath(os.environ["TMPDIR"]).rstrip("/") + "/")
    SCRATCH_PREFIXES.append(os.environ["TMPDIR"].rstrip("/") + "/")
# git's "throws away uncommitted changes" check skips a repo under these: a throwaway copy there holds nothing to lose
# (`rm -r` there is not asked either). `~/work/hft-wt/` worktrees are NOT here: they hold real unpushed work.
TEMP_PREFIXES = ["/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/"]
try:  # $TMPDIR counts only when it really is a temp folder (a `TMPDIR=$HOME` would make every repo "temp")
    _t = os.path.realpath(os.environ.get("TMPDIR") or "/tmp").rstrip("/") + "/"
    if _t.startswith(("/private/var/folders/", "/private/tmp/", "/var/folders/", "/tmp/")):
        TEMP_PREFIXES.append(_t)
except (ValueError, OSError):
    pass
SCRATCH_WORDS = {"tmp", "temp", "tmpdir", "tempdir", "scratch", "scratchdir", "scratchpad", "tmpd", "mktemp"}


def scratch_var(name):
    """`$TMP`, `$tmp_dir`, `$SCRATCH`, `$WORK_TMP` — not `$TEMPLATE_DIR`."""
    return any(t in SCRATCH_WORDS for t in name.lower().split("_"))
VAR = re.compile(r"\$\$|\$\{([A-Za-z_][A-Za-z0-9_]*)(?:[:#%/][^}]*)?\}|\$([A-Za-z_][A-Za-z0-9_]*)")
REDIRECT = re.compile(r"^\d*(>>?|<|>&|&>)")
INSTANCE_ID = re.compile(r"\bi-[0-9a-f]{8,17}\b")
REPLAY = False  # set by the replay harness: git state is gone, treat every git check as dirty


def ask(why):
    return "Deletion/teardown gate: " + why + ". CLAUDE.md says deleting the owner's files or tearing down live infra needs his yes first. Ask the owner; run it only after a yes."


# ---------- paths ----------

def expand(p, vars_):
    """Expand ~, $HOME, $TMPDIR, tmp-named variables and variables set earlier in the same call. An unknown part
    becomes \\0 (the caller decides on what comes before it)."""
    if p.startswith("~/") or p == "~":
        p = HOME + p[1:]
    def sub(m):
        if m.group(0) == "$$":
            return "1"
        name = m.group(1) or m.group(2)
        if name in vars_:
            return vars_[name] if vars_[name] is not None else "\0"
        if name == "HOME":
            return HOME
        if name == "TMPDIR":
            return "/tmp"
        if scratch_var(name):
            return "/tmp/" + name
        return "\0"
    for _ in range(3):
        q = VAR.sub(sub, p)
        if q == p:
            break
        p = q
    return p.replace("$()", "\0")


def resolve(p, cwd, vars_=None):
    """Absolute path for p, or None when it can't be known (a variable we don't know, `$()`)."""
    p = expand(p, vars_ or {})
    if "\0" in p or "$" in p:
        return None
    if not p.startswith("/"):
        if cwd is None:
            return None
        p = os.path.join(cwd, p)
    return os.path.normpath(p)


def known_prefix(p, cwd, vars_):
    """The literal part before the first unknown piece, made absolute; None if that part is relative with no cwd."""
    p = expand(p, vars_).split("\0", 1)[0]
    p = p.split("$", 1)[0]
    if not p.startswith("/"):
        if cwd is None or p == "":
            return None
        p = os.path.join(cwd, p)
    return p


def is_scratch(p, cwd, vars_=None):
    vars_ = vars_ or {}
    parts = [x for x in expand(p, vars_).split("/") if x not in ("", ".")]
    a = resolve(p, cwd, vars_)
    docs = a is not None and any((a + "/").startswith(x) for x in NO_ARTIFACT_RULE)
    if ".." not in parts and not docs and any(x in ARTIFACTS or x.endswith(".egg-info") for x in parts):
        return True
    if a is None:
        # `/tmp/run-$X`, `$TMPDIR/$f`: the known head already sits inside a scratch folder
        k = known_prefix(p, cwd, vars_)
        return bool(k) and any(k.startswith(x) for x in SCRATCH_PREFIXES)
    a2 = a + "/"
    if any(a2.startswith(x) and len(a2) > len(x) for x in SCRATCH_PREFIXES):
        return True
    parts = a.split("/")
    i = parts.index(".plans") if ".plans" in parts else -1
    if i >= 0 and i < len(parts) - 1 and not re.search(r"[*?\[]", parts[i + 1]) and not parts[i + 1].endswith(".md"):
        return True
    return False


# ---------- per command ----------

KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "{", "}", "!", "done", "fi", "esac"}


def starts(w):
    """Indexes where a program may start: the first word after keywords and assignments, and any word after a wrapper."""
    out = []
    j = 0
    while j < len(w) and (w[j] in KEYWORDS or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", w[j])):
        j += 1
    if j < len(w):
        out.append(j)
    out += [k + 1 for k in range(j, len(w) - 1) if w[k] in ("-exec", "-execdir", "-ok", "-okdir")]
    for k in range(j, len(w)):
        if fpg.base(w[k]) in WRAPPERS:
            out.extend(range(k + 1, len(w)))
            break
    return out


def rm_check(args, cwd, vars_=None, via_xargs=False):
    recursive = False
    targets = []
    opts_done = False
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        if re.fullmatch(r"\d*(>>?|<|&>|>\|)", a):  # `> /dev/null`: the next word is the redirect target
            skip = True
            continue
        if not opts_done and a == "--":
            opts_done = True
        elif not opts_done and a.startswith("--"):
            if a == "--recursive":
                recursive = True
        elif not opts_done and a.startswith("-") and len(a) > 1:
            if re.search(r"[rR]", a[1:]):
                recursive = True
        elif REDIRECT.match(a) or a in ("+", ";", "\\;"):
            continue
        else:
            targets.append(a)
    if recursive and not targets and via_xargs:
        return ask("`xargs rm -r` deletes paths read from input")
    if not recursive or not targets:
        return None
    bad = [t for t in targets if not is_scratch(t, cwd, vars_)]
    if bad:
        return ask("`rm -r` of " + ", ".join(bad[:3]) + (" …" if len(bad) > 3 else ""))
    return None


def git_split(w):
    """w[0] is git. Returns (repo dir option or None, subcommand index)."""
    i = 1
    cdir = None
    while i < len(w) and w[i].startswith("-"):
        opt = w[i].split("=", 1)[0]
        if opt == "-C" and i + 1 < len(w):
            cdir = w[i + 1]
        if opt in fpg.GIT_OPTS_WITH_ARG and "=" not in w[i]:
            i += 2
        else:
            i += 1
    return cdir, i


def git_dirty(repo, paths, untracked, ignored=False):
    """True when there is something to lose, or when we can't tell."""
    if REPLAY:
        return True
    if repo is None:
        return True
    import subprocess
    cmd = ["git", "--no-optional-locks", "-C", repo, "status", "--porcelain"]
    if ignored:
        cmd.append("--ignored")
    cmd += ["--untracked-files=all" if untracked else "--untracked-files=no"]
    if paths:
        cmd += ["--"] + paths
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return True
    if r.returncode != 0:
        return True
    lines = [x for x in r.stdout.splitlines() if x.strip()]
    if untracked:
        return any(x.startswith("??") or x.startswith("!!") for x in lines)
    return bool(lines)


SAFE_ABS = re.compile(r"/[A-Za-z0-9._/+@:=,%-]+")  # a literal absolute path: no variable, ~, glob, {} or quote
HARMLESS_GIT_OPTS = {"--no-pager", "-P", "--no-optional-locks", "--no-replace-objects", "--literal-pathspecs",
                     "--no-advice", "--bare"}
# Words that put the command on another machine or in a container, where this Mac's /tmp says nothing.
ELSEWHERE = re.compile(r"\b(ssh|mosh|docker|podman|nerdctl|kubectl|limactl|lima|colima|multipass|vagrant|orb|orbctl|"
                       r"lxc|incus|chroot|scp|rsync)\b")


SHUFFLE = re.compile(r"(?<![\w-])(cp|mv|ln|rsync|ditto|tar|unzip|rm|rmdir|mkdir|install|clone|worktree|init|python3?|"
                     r"node|perl|ruby|bash|sh|zsh|eval|exec|source|tee|sed|awk|gawk|dd|truncate|patch|config|"
                     r"submodule|update-ref|symbolic-ref|update-index|replace|alias)(?![\w-])|(?:^|[;&|(){}\n])[ \t]*\.(?=[ \t])"
                     r"|(?:\d*|&)>>?\|?(?![ \t]*(?:&|/dev/null\b))")  # last: a redirect that writes a file
CHAIN_STOP = re.compile(r"\|\||[;|\n(){}`]|\$\(|(?<![&>])&(?![&>])")


# Anything that can change what a word runs: a variable or expansion (`$X dir`, `${c}d`), a function or alias over
# `git`/`cd`, `builtin cd`, `command cd`, submodules (their git dirs may sit outside).
DYNAMIC = re.compile(r"\$|[\w-]\s*\(\s*\)|(?<![\w-])(function|builtin|command|alias|unalias|hash|enable)(?![\w-])"
                     r"|recurse-submodules|submodule")


def in_temp(p):
    r = os.path.realpath(p).rstrip("/") + "/"
    return any(r.startswith(x) and len(r) > len(x) for x in TEMP_PREFIXES)


def isolated_temp_repo(path):
    """True only when git itself says the whole repo at `path` lives in a temp folder: work tree, git dir and common dir.
    A linked worktree of an outside repo is not isolated even on a detached HEAD (`checkout -B`, `switch -C` write the
    shared refs), and a `cp -R` of one shares the original's index and branch through its `.git` file."""
    if REPLAY or not os.path.isdir(path):
        return False
    import subprocess
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        r = subprocess.run(["git", "--no-optional-locks", "-C", path, "rev-parse", "--path-format=absolute",
                            "--show-toplevel", "--absolute-git-dir", "--git-common-dir"],
                           capture_output=True, text=True, timeout=3, env=env)
        if r.returncode != 0:
            return False
        top, gitdir, common = (r.stdout.splitlines() + ["", "", ""])[:3]
        if not (top and gitdir and common and in_temp(top) and in_temp(path)):
            return False
        return in_temp(gitdir) and in_temp(common)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False


def temp_repo(w, i, cwd, ctx, wrapped=False):
    """The git command provably runs in an isolated temp repo. The path is trusted only from the command's own single
    literal `-C /abs` (a `cd /abs && git` is rewritten to that by `pin_cd`) or from the call's real cwd when the call
    never changes directory: the hook's own `cd` tracking is a guess (`cd x; …`, `cd -`, subshells)."""
    if ctx.get("elsewhere") or ctx.get("git_env") or ctx.get("shuffles"):
        return False
    path, seen_c = None, 0
    k = 1
    while k < i:
        a = w[k]
        if a == "-C" and k + 1 < i:
            seen_c += 1
            path = w[k + 1]
            k += 2
        elif a in HARMLESS_GIT_OPTS:
            k += 1
        else:
            return False  # -c, --config-env, --git-dir, --work-tree, -C=…, anything unknown
    if seen_c > 1:
        return False
    if seen_c == 1:
        if not SAFE_ABS.fullmatch(path):
            return False
    else:
        if wrapped or ctx.get("moves") or cwd is None or cwd != ctx.get("cwd0"):
            return False
        path = cwd
    return isolated_temp_repo(path)


def pin_cd(cmd):
    """`cd /abs && git …` → `cd /abs && git -C /abs …`: git runs there or not at all. Only when the `cd` always runs
    when reached (not after `||`, `|`, `!`, a lone `&`) and its path is a literal absolute one."""
    out, last = [], 0
    for m in re.finditer(r"(?<![\w./-])cd[ \t]+(['\"]?)(/[A-Za-z0-9._/+@:=,%-]+)\1[ \t]*&&[ \t]*git(?=[ \t])", cmd):
        line = cmd[:m.start()].rstrip(" \t")
        prev = line.rstrip()
        ok = prev == "" or (prev.endswith(("&&", ";", "(", "{")) and not prev.endswith(";;")) \
            or bool(re.search(r"(^|[\s;&(){}])(then|do|else)$", prev)) \
            or (line.endswith("\n") and not prev.endswith(("||", "|", "\\", "!")))
        if ok:
            out.append(cmd[last:m.end()] + " -C " + m.group(2))
            last = m.end()
            # later `&& git` of the same `&&`-only chain also run there (or not at all)
            stop = CHAIN_STOP.search(cmd, last)
            end = stop.start() if stop else len(cmd)
            pos = last
            for part in re.finditer(r"&&([ \t]*)([^&]*)", cmd[last:end]):
                words = part.group(2).split()
                if not words or words[0] != "git":
                    break  # only a chain of git commands keeps the directory proven
                if words[0] == "git":
                    at = last + part.start(2) + 3
                    out.append(cmd[pos:at] + " -C " + m.group(2))
                    pos = at
            last = pos
    out.append(cmd[last:])
    return "".join(out)


def git_check(w, cwd, ctx=None, wrapped=False):
    cdir, i = git_split(w)
    if i >= len(w):
        return None
    sub, rest = w[i], w[i + 1:]
    repo = cwd
    if cdir is not None:
        repo = resolve(cdir, cwd)
    if sub in ("clean", "reset", "checkout", "restore", "switch") and temp_repo(w, i, cwd, ctx or {}, wrapped):
        return None
    if sub == "clean":
        flags = "".join(a[1:] for a in rest if re.fullmatch(r"-[A-Za-z]+", a))
        if not ("f" in flags or "--force" in rest) or "n" in flags or "--dry-run" in rest:
            return None
        paths, skip = [], False
        for a in rest:
            if skip:
                skip = False
            elif a in ("-e", "--exclude"):
                skip = True
            elif not a.startswith("-"):
                paths.append(a)
        if git_dirty(repo, paths, untracked=True, ignored=("x" in flags or "X" in flags)):
            return ask("`git clean -f` removes untracked files in " + (repo or "an unknown repo"))
        return None
    if sub == "reset" and "--hard" in rest:
        if git_dirty(repo, [], untracked=False):
            return ask("`git reset --hard` throws away uncommitted changes in " + (repo or "an unknown repo"))
        return None
    if sub in ("checkout", "restore", "switch"):
        if sub == "restore" and ("--staged" in rest or "-S" in rest) and not ("--worktree" in rest or "-W" in rest):
            return None
        force = any(a in ("--force", "--discard-changes") or re.fullmatch(r"-[A-Za-z]*f[A-Za-z]*", a) for a in rest)
        if sub == "switch":
            paths = []
        elif "--" in rest:
            paths = rest[rest.index("--") + 1:]
        else:
            # `git checkout main` and `git checkout src/a.rs` look alike: every word is checked as a pathspec, and
            # a branch name that is not a changed path finds nothing to lose.
            paths, skip = [], False
            for a in rest:
                if skip:
                    skip = False
                elif a in ("-b", "-B", "--orphan", "-s", "--source", "--conflict", "--pathspec-from-file"):
                    skip = True
                elif not a.startswith("-"):
                    paths.append(a)
            if sub == "restore" and not paths:
                paths = ["."]
        if not paths and not force:
            return None
        if force and sub != "restore":
            paths = []
        if git_dirty(repo, [] if paths in ([], ["."]) else paths, untracked=False):
            return ask("`git " + sub + "` throws away uncommitted changes in " + (repo or "an unknown repo"))
    return None


OPT_WITH_ARG = {"-H", "--host", "--context", "-c", "--config", "-l", "--log-level", "-p", "--profile", "-f", "--file",
                "--project-name", "--project-directory", "--env-file", "--tlscacert", "--tlscert", "--tlskey"}


def split_opts(args):
    words, flags, skip = [], [], False
    for a in args:
        if skip:
            skip = False
        elif a.startswith("-"):
            flags.append(a)
            skip = a in OPT_WITH_ARG and not words  # only global options before the subcommand take a value here
        else:
            words.append(a)
    return words, flags


def docker_check(w, vars_=None):
    words, flags = split_opts(w[1:])
    joined = " ".join(words[:3])
    if fpg.base(w[0]) == "docker-compose":
        words = ["compose"] + words
    if re.match(r"(volume|image) (rm|prune|remove)\b", joined) or re.match(r"system prune\b", joined) or (words[:1] == ["rmi"]):
        return ask("`docker " + joined + "` removes local Docker data")
    if words[:1] == ["compose"] and "down" in words and any(f == "--volumes" or re.fullmatch(r"-[A-Za-z]*v[A-Za-z]*", f) for f in flags):
        return ask("`docker compose down -v` removes Docker volumes")
    if words[:1] == ["run"] and any(fpg.base(x) in ("rm", "grm") for x in w):
        # a container deleting through a bind mount deletes on this machine
        for k, a in enumerate(w):
            src = None
            if a in ("-v", "--volume") and k + 1 < len(w):
                src = w[k + 1].split(":", 1)[0]
            elif a.startswith("--volume=") or a.startswith("-v"):
                src = a.split("=", 1)[-1][2:] if a.startswith("-v") and "=" not in a else a.split("=", 1)[1]
                src = src.split(":", 1)[0]
            elif a == "--mount" and k + 1 < len(w):
                m = re.search(r"(?:source|src)=([^,]+)", w[k + 1])
                src = m.group(1) if m else None
            if src and src.startswith(("/", "~", "$", ".")) and not is_scratch(src, None, vars_):
                return ask("`docker run` with `rm` inside a container that mounts " + src)
    return None


def colima_check(w):
    words, _ = split_opts(w[1:])
    if words[:1] == ["delete"]:
        return ask("`colima delete` removes the Docker VM and its data")
    return None


def aws_check(w, call, ctx, vars_):
    words = [a for a in w[1:] if not a.startswith("-")]
    if "ec2" not in words or "terminate-instances" not in words or "--dry-run" in w:
        return None
    after = w[w.index("terminate-instances") + 1:]
    literal = [a for a in after if INSTANCE_ID.fullmatch(a)]
    dynamic = [a for a in after if ("$" in a)]
    launched_ids, launched_tags = session_launches(ctx.get("transcript"))
    if literal and not dynamic and all(x in launched_ids for x in literal):
        return None
    if dynamic and not [x for x in literal if x not in launched_ids]:
        for d in call:
            if "describe-instances" in d and own_filter([expand(a, vars_) for a in d], launched_tags):
                return None
    return ask("`aws ec2 terminate-instances` on instances this session did not launch (or a filter without the run's own tag plus key-name / launch-time)")


GENERIC_TAG = re.compile(r"^(staging|stage|prod|production|dev|develop|test|testing|instance|volume|network-interface|true|false|on|off|yes|no)$|^(ami|subnet|sg|vpc|i|eni|vol|snap)-", re.I)


def own_filter(w, own):
    """True when the describe filter pins this run: a tag value it set (not a generic one like env=staging) AND
    the key pair it launched with. Every filter value must be one of those (`Values=a,b` with a foreign b fails)."""
    tags, keys = own
    text = " ".join(w)
    tag_vals = [v for m in re.finditer(r"Name=tag:[^,\s]+,Values=([^\s'\"]+)", text) for v in m.group(1).split(",")]
    key_vals = [v for m in re.finditer(r"Name=key-name,Values=([^\s'\"]+)", text) for v in m.group(1).split(",")]
    tag_ok = any(v in tags and not GENERIC_TAG.search(v) for v in tag_vals)
    key_ok = bool(key_vals) and all(v in keys for v in key_vals)
    return tag_ok and key_ok


_launch_cache = {}


def session_launches(path):
    """Instance ids printed by, and tag values passed to, `run-instances` in this session's transcripts."""
    if not path:
        return set(), set()
    if path in _launch_cache:
        return _launch_cache[path]
    files = [path]
    sub = os.path.join(os.path.splitext(path)[0], "subagents")
    if os.path.isdir(sub):
        files += [os.path.join(sub, f) for f in os.listdir(sub) if f.endswith(".jsonl")]
    ids, tags, keys, run_ids = set(), set(), set(), set()
    describes, outs = {}, {}
    for f in files:
        try:
            fh = open(f, errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if "run-instances" not in line and "describe-instances" not in line and not (
                        '"tool_use_id"' in line and any(k in line for k in list(run_ids) + list(describes))):
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                content = (rec.get("message") or {}).get("content")
                if not isinstance(content, list):
                    continue
                for c in content:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "tool_use" and c.get("name") == "Bash":
                        cmd = str((c.get("input") or {}).get("command", ""))
                        if "run-instances" in cmd:
                            run_ids.add(c.get("id"))
                            for m in re.finditer(r"Value[\"']?\s*[=:]\s*[\"']?([A-Za-z0-9_.:/+@-]+)", cmd):
                                tags.add(m.group(1))
                            for m in re.finditer(r"\b[A-Za-z_][A-Za-z0-9_]*=([A-Za-z0-9][A-Za-z0-9_.:-]{5,})", cmd):
                                tags.add(m.group(1))  # `TAG=run-123 …Value=$TAG`
                            for m in re.finditer(r"--key-name[= ]+[\"']?([A-Za-z0-9_.@-]+)", cmd):
                                keys.add(m.group(1))
                        elif "describe-instances" in cmd:
                            describes[c.get("id")] = cmd
                    elif c.get("type") == "tool_result" and c.get("tool_use_id") in run_ids:
                        ids.update(INSTANCE_ID.findall(json.dumps(c.get("content"))))
                    elif c.get("type") == "tool_result" and c.get("tool_use_id") in describes:
                        outs[c.get("tool_use_id")] = json.dumps(c.get("content"))
    # ids listed by a describe that was pinned to this run's own tag plus key-name / launch-time
    for k, cmd in describes.items():
        if k in outs:
            v = {}
            for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)=([A-Za-z0-9][A-Za-z0-9_.:-]*)", cmd):
                v[m.group(1)] = m.group(2)
            if own_filter([expand(a, v) for a in cmd.split()], (tags, keys)):
                ids.update(INSTANCE_ID.findall(outs[k]))
    _launch_cache[path] = (ids, (tags, keys))
    return ids, (tags, keys)


# ---------- walking the shell ----------

def analyze(w, cwd, call, ctx, vars_=None):
    for j in starts(w):
        b = fpg.base(w[j])
        if b in ("rm", "grm"):
            r = rm_check(w[j + 1:], cwd, vars_, via_xargs=any(fpg.base(x) in ("xargs", "parallel") for x in w[:j]))
        elif b == "git":
            ctx["git_env"] = ctx.get("git_env") or any(k.startswith("GIT_") for k in (vars_ or {})) \
                or any(x.startswith("GIT_") and "=" in x for x in w[:j])
            # git behind another program (sudo -D, find -execdir, xargs, env -C …) may run in another directory
            r = git_check(w[j:], cwd, ctx, wrapped=any(x not in KEYWORDS for x in w[:j]))
        elif b in ("docker", "docker-compose"):
            r = docker_check(w[j:], vars_)
        elif b == "colima":
            r = colima_check(w[j:])
        elif b == "aws":
            r = aws_check(w[j:], call, ctx, vars_ or {})
        else:
            continue
        if r:
            return r
    return None


def crude(cmd, cwd, ctx):
    for seg in fpg.SPLIT.split(cmd):
        try:
            w = shlex.split(seg, comments=True, posix=True)
        except ValueError:
            w = [x.strip("'\"") for x in seg.split()]
        r = analyze(w, None, [w], ctx)
        if r:
            return r
    return None


SSH_OPT_ARG = set("bcDEeFIiJLlmOoPpQRSWw")


def ssh_command(args):
    """The remote command words of `ssh [opts] host cmd…`."""
    k = 0
    while k < len(args) and args[k].startswith("-"):
        k += 2 if (len(args[k]) == 2 and args[k][1] in SSH_OPT_ARG) else 1
    return args[k + 1:]


ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.S)


def assignments(w, prev, vars_):
    """Record `NAME=value` words of an assignment-only command (also after export/local/declare). True if it was one."""
    while w and w[0] in KEYWORDS:
        w = w[1:]
    ws = w[1:] if w and w[0] in ("export", "local", "declare", "readonly", "typeset") else w
    if not ws or not all(ASSIGN.fullmatch(a) for a in ws):
        return False
    for a in ws:
        name, val = ASSIGN.fullmatch(a).groups()
        if val == "$()":
            vars_[name] = "/tmp/mktemp" if prev and fpg.base(prev[0]) in ("mktemp", "gmktemp") else "\0"
        else:
            vars_[name] = expand(val, vars_)
    return True


def check(cmd, cwd, ctx, depth=0):
    if not TRIGGER.search(re.sub(r"[\\'\"]", "", cmd)):
        return None
    if depth > 4:
        return crude(cmd, cwd, ctx)
    try:
        cmds, bodies = fpg.Scanner(cmd).run()
    except (ValueError, RecursionError):
        return crude(cmd, cwd, ctx)
    if bodies and any(fpg.base(x) in fpg.HEREDOC_SHELLS for w in cmds for x in w):
        remote = any(fpg.base(x) in REMOTE_RUNNERS for w in cmds for x in w)
        for b in bodies:
            r = check(b, None if remote else cwd, ctx, depth + 1)
            if r:
                return r
    sink = any(fpg.first_word(w) in fpg.STDIN_SHELLS and not any(re.fullmatch(r"-[A-Za-z]*c", a) for a in w) for w in cmds)
    if sink or any(a.startswith("<<<") for w in cmds for a in w):  # a shell reads a script from a pipe or `<<<`
        remote = any(fpg.first_word(w) in REMOTE_RUNNERS for w in cmds)
        for w in cmds:
            for a in w:
                for v in fpg.strings_of(a):
                    if re.search(r"\s", v):
                        r = check(v, None if remote else cwd, ctx, depth + 1)
                        if r:
                            return r
    cur = cwd
    vars_ = ctx.setdefault("vars", {})
    prev = None
    for w in cmds:
        if assignments(w, prev, vars_):
            prev = w
            continue
        prev = w
        k = 0
        while k < len(w) and w[k] in KEYWORDS:
            k += 1
        if w[k:k + 1] == ["cd"]:
            cur = resolve(w[k + 1], cur, vars_) if len(w) > k + 1 else HOME
            continue
        r = analyze(w, cur, cmds, ctx, vars_)
        if r:
            return r
        for j, x in enumerate(w):
            if fpg.base(x) in fpg.STRING_RUNNERS:
                sub_cwd = None if fpg.base(x) in REMOTE_RUNNERS else cur
                rest = w[j + 1:]
                if fpg.base(x) in ("ssh", "mosh"):
                    rest = ssh_command(rest)
                for a in rest:
                    for v in fpg.strings_of(a):
                        if fpg.SHELL_CHARS.search(v):
                            r = check(v, sub_cwd, ctx, depth + 1)
                            if r:
                                return r
                r = check(shlex.join(rest), sub_cwd, ctx, depth + 1)
                if r:
                    return r
                break
    return None


def decide(data):
    """Returns the ask reason, or None. Never raises on odd input."""
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return None
    inp = data.get("tool_input")
    cmd = str(inp.get("command", "")) if isinstance(inp, dict) else ""
    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else None
    plain = re.sub(r"[\\'\"]", "", cmd)  # `con''fig`, `core.work\\tree`: quotes split words the regexes look for
    ctx = {"transcript": data.get("transcript_path") if isinstance(data.get("transcript_path"), str) else None,
           "cwd0": cwd, "elsewhere": bool(ELSEWHERE.search(cmd) or ELSEWHERE.search(plain)),
           "moves": bool(re.search(r"(?<![\w-])(cd|pushd|popd|chdir|-D|--chdir|-execdir|-execdir|--working-directory|"
                                   r"--prefix|--directory|--cwd)(?![\w-])", plain)) or "-C" in plain.replace("git -C", ""),
           # GIT_DIR / GIT_WORK_TREE can be spelled GIT_$Y, ${G}_DIR, $'\x47IT_DIR': any upper-case GIT, ANSI-C quote
           # or environment-setting word turns the exemption off
           "git_env": bool(re.search(r"GIT|\$'|(?<![\w-])(export|declare|typeset|readonly|local|env|set|printf|read|"
                                     r"mapfile)(?![\w-])", plain)),
           # the same call may build or swap the folder after this check (`cp -R` of a linked worktree shares its
           # git dir with the original): the temp exemption is only for git in a repo that already exists as it is
           "shuffles": bool(SHUFFLE.search(cmd) or SHUFFLE.search(plain)) or bool(DYNAMIC.search(plain))}
    return check(pin_cd(cmd), cwd, ctx)


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    try:
        why = decide(data)
    except Exception:  # never block on our own bug
        return
    if why:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": why}}))


if __name__ == "__main__":
    main()
