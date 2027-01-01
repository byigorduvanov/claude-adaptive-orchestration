#!/usr/bin/env python3
"""Ledger of long-running things Claude starts on this machine (Docker VM, compose projects, containers,
background shells, tunnels), so they do not pile up across sessions on a laptop that only sleeps.

Hook modes (event from the input's hook_event_name; always exits 0, silent when there is nothing to say):
- PostToolUse, matcher Bash: a command that starts something long-lived (colima/limactl/orbctl start, Docker
  Desktop, docker compose up -d, docker run -d, run_in_background, a segment ending in &, ssh -L/-R/-D tunnel,
  kubectl port-forward, brew services start) is appended to the ledger. Processes are recorded by pid + start
  time, found right after launch, so the stop command is `kill <pid>` and never a pattern that could match
  someone else's process. A process that already exited is not recorded. Commands sent over ssh, heredoc
  bodies, quoted text and comments are not launches.
- Stop: when this session's entries still run and nothing keeps them, blocks the turn end once per entry:
  stop it and record `stopped <id>`, or `keep <id> --why ... --for 4h`. Once a keep runs out the session is
  reminded again (once). A Docker VM is shared: a session that only used it (docker, colima, test-linux.sh
  while it ran) is recorded as a user and reminded like the one that started it, and while a container that is
  not this session's own compose/container entry runs in it, the VM reminder waits (no block, not used up). Exception: a Claude Code background
  task (run_in_background, no own `&`/nohup/setsid/disown) younger than BGTASK_QUIET_S does not block, since
  the harness tracks it; it is still recorded, blocks once it is older, and shows as STALE when its session idles.
- SessionStart, and UserPromptSubmit at most once per THROTTLE_S across sessions: scans the machine and reports
  only what needs attention: STALE entries (owner session and every recorded user inactive ACTIVE_S, not kept;
  a VM whose keep ran out and that runs no container: inactive EXPIRED_KEEP_ACTIVE_S), an idle Docker VM, and
  things outside the ledger (containers, orphaned Claude shells, servers started from Claude shells), each
  at most once per NOTICE_S (STALE / idle VM: STALE_NOTICE_S). A probe that fails (docker CLI timeout) is
  "unknown": nothing is marked gone and no VM is called idle.
  The scan itself stops one thing: an orphaned headless Playwright browser that is forgotten(), i.e. the session that
  started it is gone or quiet for ACTIVE_S, or the starter is unknown and the browser is older than ACTIVE_S. Other
  leftovers of such sessions are marked FORGOTTEN for Claude to stop.

CLI (session id from $CLAUDE_CODE_SESSION_ID):
  resource-ledger.py scan                      full report, stale or not
  resource-ledger.py list [--all]              entries with stop (running) or restore (paused) commands
  resource-ledger.py keep ID --why TEXT [--for 4h|--until ISO]
  resource-ledger.py stopped ID [--restore CMD]   paused: stop done, restore command kept
  resource-ledger.py forget ID                 removed for good (or a false record): no restore offered
  resource-ledger.py add --kind K --why TEXT (--pid N|--check-compose P|--check-container C|--check-ps S)
                         --stop CMD --restore CMD [--for 24h]   adopt something started outside the ledger

Files: $RESOURCE_LEDGER (default ~/.claude/state/resources.jsonl), append-only, one event per line.
Tests: $RESOURCE_FAKE_DIR holds ps.txt / docker.txt / lsof.txt / env.txt used instead of running the commands
(docker.txt containing FAIL simulates a failed docker CLI).
"""
import datetime as dt
import fcntl
import glob
import json
import os
import re
import shlex
import subprocess
import sys
import time
import uuid

QUIET_S = 24 * 3600  # a session whose Claude process still runs is in use until it has written nothing for this long
ACTIVE_S = 2 * 3600  # an owner session whose transcript is older than this is inactive
EXPIRED_KEEP_ACTIVE_S = 30 * 60  # a VM whose keep ran out, with no container in it: its users count as gone sooner
DOCKER_USE_PROGS = {"docker", "docker-compose", "colima", "limactl", "lima", "nerdctl"}
DOCKER_USE_SCRIPTS = ("test-linux.sh",)  # scripts that run their work inside the Docker VM
# Looking is not using: a session that only ran these never becomes a VM user (nor is asked to stop the VM).
# Teardown (stop, rm, down, prune) and registry chores do not need the VM to keep running either.
DOCKER_LOOK = {"ps", "inspect", "stats", "images", "info", "version", "logs", "top", "system", "events", "port",
               "diff", "history", "search", "context", "help", "stop", "rm", "rmi", "kill", "down", "pull", "push",
               "login", "logout", "prune", "tag", "save", "wait"}
DOCKER_LOOK_OBJ = {"volume", "image", "network", "container", "compose", "builder", "buildx"}
DOCKER_LOOK_SUB = DOCKER_LOOK | {"ls", "list", "config", "df", "du"}
# Global / compose options that take a value: the value is not the subcommand.
DOCKER_VALUE_FLAGS = {"-f", "--file", "-p", "--project-name", "--project-directory", "--env-file", "--profile",
                      "-c", "--context", "-H", "--host", "--config", "-l", "--log-level", "--ansi", "--parallel",
                      "--progress", "--tlscacert", "--tlscert", "--tlskey"}
LOCAL_DOCKER_CONTEXTS = {"colima", "default", "desktop-linux", "orbstack"}
OTHERS_ACTIVE_S = 10 * 60  # Stop holds a shared VM's reminder while another user wrote its transcript this recently
THROTTLE_S = 3 * 3600  # UserPromptSubmit scan: at most once per this many seconds, any session
ORPHAN_MIN_S = 600
LAUNCH_WINDOW_S = 600  # a process this young that matches the launched command is the launch
START_TOL_S = 5  # pid reuse guard: recorded start time vs ps etime
PAUSED_SHOW_S = 7 * 86400
NOTICE_S = 86400  # a thing outside the ledger is reported again only after this long
STALE_NOTICE_S = 6 * 3600  # STALE entries and an idle VM: repeated at most this often
BGTASK_QUIET_S = 2 * 3600  # a run_in_background task younger than this does not block Stop (the harness tracks it)
DETACH_RE = re.compile(r"\b(nohup|setsid|disown|daemonize)\b|\bscreen\s+(\S+\s+)*-\w*d|\btmux\b[^|;&]*\bnew(-session)?\b[^|;&]*\s-\w*d")
SCAN_BUDGET_S = 8  # after this, the optional VM footprint probe is skipped
SELF = "~/.claude/hooks/resource-ledger.py"
DOCKER_VM_MARKS = ("limactl hostagent", "com.docker.backend", "OrbStack Helper")
VM_MEM_MARKS = ("com.apple.Virtualization.VirtualMachine", "qemu-system")
TRIVIAL = {"sleep", "echo", "printf", "true", "false", "wait", "cat", "disown", "cd", "export", "set", "source", "."}
INTERPRETERS = re.compile(r"^(node|python[\d.]*|Python|bun|deno|ruby|java|php|uvicorn|gunicorn|npm|npx|pnpm|yarn)$")
NOT_OURS_PREFIX = ("/System/", "/usr/", "/sbin/", "/bin/", "/Library/", "/Applications/", os.path.expanduser("~/Library/"))
IGNORE_LISTEN = ("claude-mem", "/.colima/", "limactl", "/claude.app/", "/bin/claude", "chroma-mcp", "Claude Helper")


def ledger_path():
    return os.environ.get("RESOURCE_LEDGER") or os.path.expanduser("~/.claude/state/resources.jsonl")


def now():
    return time.time()


def iso(t):
    return dt.datetime.fromtimestamp(t).astimezone().isoformat(timespec="minutes")


def ago(seconds):
    s = int(max(0, seconds))
    if s >= 86400:
        return f"{s // 86400}d{(s % 86400) // 3600}h"
    if s >= 3600:
        return f"{s // 3600}h{(s % 3600) // 60:02d}m"
    return f"{s // 60}m"


# ---------- ledger ----------

def append(row):
    path = ledger_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    row.setdefault("t", now())
    with open(path, "a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        fcntl.flock(f, fcntl.LOCK_UN)


def load():
    """Fold the event log into {id: state}."""
    state = {}
    try:
        with open(ledger_path(), encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return state
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        rid, ev = r.get("id"), r.get("ev")
        if not rid:
            continue
        if ev == "launch":
            s = dict(r)
            s["status"] = "running"
            state[rid] = s
            continue
        s = state.get(rid)
        if s is None:
            continue
        if ev == "keep":
            s["keep_until"], s["keep_why"] = r.get("until"), r.get("why")
        elif ev == "stopped":
            s["status"], s["paused_at"] = "paused", r.get("t")
            if r.get("restore"):
                s["restore"] = r["restore"]
        elif ev == "gone":
            s["status"], s["gone_at"] = "gone", r.get("t")
        elif ev == "reminded":
            s.setdefault("reminded", []).append(r.get("session"))
            s.setdefault("reminded_at", {})[r.get("session")] = r.get("t")
        elif ev == "use":
            s.setdefault("users", {})[r.get("session")] = r.get("transcript")
    return state


def new_id():
    return "r-" + uuid.uuid4().hex[:6]


# ---------- system probes ----------

def _fake(name):
    d = os.environ.get("RESOURCE_FAKE_DIR")
    if not d:
        return None
    try:
        with open(os.path.join(d, name), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _run(args, timeout):
    """stdout, or None when the command failed or timed out."""
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None
    return p.stdout if p.returncode == 0 else None


def parse_etime(s):
    days = 0
    if "-" in s:
        d, s = s.split("-", 1)
        days = int(d)
    parts = [int(p) for p in s.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, sec = parts
    return days * 86400 + h * 3600 + m * 60 + sec


class Probe:
    def __init__(self):
        self._ps = None
        self.ps_failed = False
        self._docker = False  # False: not asked yet; None: failed; list: rows
        self._listen = None

    def ps(self):
        if self._ps is None:
            raw = _fake("ps.txt")
            if raw is None:
                raw = _run(["ps", "-axo", "pid=,ppid=,etime=,rss=,command="], 3)
                if raw is None:
                    self.ps_failed, raw = True, ""
            rows, me, t = [], os.getpid(), now()
            for line in raw.splitlines():
                parts = line.split(None, 4)
                if len(parts) < 5:
                    continue
                try:
                    pid, ppid, rss = int(parts[0]), int(parts[1]), int(parts[3])
                    age = parse_etime(parts[2])
                except ValueError:
                    continue
                cmd = parts[4]
                if pid == me or "resource-ledger" in cmd:
                    continue
                rows.append({"pid": pid, "ppid": ppid, "age": age, "start": t - age, "rss": rss, "cmd": cmd})
            self._ps = rows
        return self._ps

    def by_pid(self):
        return {p["pid"]: p for p in self.ps()}

    def descendants(self, roots):
        kids = {}
        for p in self.ps():
            kids.setdefault(p["ppid"], []).append(p["pid"])
        out, todo = set(), list(roots)
        while todo:
            x = todo.pop()
            if x in out:
                continue
            out.add(x)
            todo.extend(kids.get(x, []))
        return out

    def ancestors_cmd(self, pid):
        bp, seen, cmds = self.by_pid(), set(), []
        while pid in bp and pid not in seen and pid > 1:
            seen.add(pid)
            cmds.append(bp[pid]["cmd"])
            pid = bp[pid]["ppid"]
        return cmds

    @staticmethod
    def is_claude(cmd):
        """A claude session process. The desktop app keeps its binary under "Application Support": a space in the path."""
        exe = cmd.replace("/Application Support/", "/Application_Support/").split(" ")[0]
        return os.path.basename(exe) in ("claude", "claude.exe")

    def session_root(self):
        """pid of the claude process this hook runs under: walk up from this process, else $CLAUDE_PID."""
        bp, pid, seen = self.by_pid(), os.getppid(), set()
        while pid in bp and pid > 1 and pid not in seen:
            seen.add(pid)
            if self.is_claude(bp[pid]["cmd"]):
                return pid
            pid = bp[pid]["ppid"]
        try:
            return int(os.environ.get("CLAUDE_PID", ""))
        except ValueError:
            return None

    def has_live_claude_ancestor(self, pid):
        bp, seen = self.by_pid(), set()
        while pid in bp and pid > 1 and pid not in seen:
            seen.add(pid)
            if self.is_claude(bp[pid]["cmd"]):
                return True
            pid = bp[pid]["ppid"]
        return False

    def docker_vm(self):
        """Processes that mean a Docker engine VM runs (Colima/lima, Docker Desktop, OrbStack)."""
        return [p for p in self.ps() if any(m in p["cmd"] for m in DOCKER_VM_MARKS)]

    def docker(self):
        """Running containers; [] when no Docker VM runs; None when the docker CLI failed (unknown)."""
        if self._docker is False:
            raw = _fake("docker.txt")
            if raw is None:
                raw = _run(["docker", "ps", "--format",
                            '{{.ID}}\t{{.Names}}\t{{.Label "com.docker.compose.project"}}\t'
                            '{{.Label "com.docker.compose.project.working_dir"}}\t{{.Status}}\t{{.Image}}'],
                           2) if self.docker_vm() else ""
            elif raw.strip() == "FAIL":
                raw = None
            if raw is None:
                self._docker = None
            else:
                rows = []
                for line in raw.splitlines():
                    f = line.split("\t")
                    if len(f) >= 6:
                        rows.append({"id": f[0], "name": f[1], "project": f[2], "dir": f[3], "status": f[4], "image": f[5]})
                self._docker = rows
        return self._docker

    def listeners(self):
        if self._listen is None:
            raw = _fake("lsof.txt")
            if raw is None:
                raw = _run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpn"], 2) or ""
            out, pid = {}, None
            for line in raw.splitlines():
                if line.startswith("p"):
                    try:
                        pid = int(line[1:])
                    except ValueError:
                        pid = None
                elif line.startswith("n") and pid is not None:
                    out.setdefault(pid, []).append(line[1:])
            self._listen = out
        return self._listen

    def vm_mb(self):
        """Memory footprint of VM processes in MB. ps RSS misses guest memory (298 MB vs 5128 MB seen
        2026-11-30 for a Colima vz VM), so ask top for the footprint, falling back to RSS."""
        vms = [p for p in self.ps() if any(m in p["cmd"] for m in VM_MEM_MARKS)]
        if not vms:
            return 0
        if os.environ.get("RESOURCE_FAKE_DIR") is None:
            args = ["top", "-l", "1", "-stats", "pid,mem"]
            for p in vms:
                args += ["-pid", str(p["pid"])]
            total, pids = 0.0, {p["pid"] for p in vms}
            for line in (_run(args, 2) or "").splitlines():
                m = re.match(r"^\s*(\d+)\s+([\d.]+)([KMGB])[+-]?\s*$", line)
                if m and int(m.group(1)) in pids:
                    total += float(m.group(2)) * {"K": 1 / 1024, "M": 1, "G": 1024, "B": 1 / 1048576}[m.group(3)]
            if total:
                return int(total)
        return sum(p["rss"] for p in vms) // 1024


def swap_mb():
    raw = _fake("swap.txt")
    if raw is None:
        raw = _run(["sysctl", "-n", "vm.swapusage"], 1) or ""
    m = re.search(r"used = ([\d.]+)M", raw)
    return float(m.group(1)) if m else None


def alive(entry, probe):
    """True / False, or None when it cannot be known now (docker CLI failed)."""
    c = entry.get("check") or {}
    if "pids" in c:
        if probe.ps_failed:
            return None
        bp = probe.by_pid()
        return any(pid in bp and abs(bp[pid]["start"] - start) <= START_TOL_S for pid, start in c["pids"])
    if "compose" in c or "container" in c:
        rows = probe.docker()
        if rows is None:
            return None
        if "compose" in c:
            return any(r["project"] == c["compose"] for r in rows)
        key = c["container"]
        return any(r["name"] == key or (len(key) >= 12 and r["id"].startswith(key[:12])) for r in rows)
    if "ps" in c:
        return any(c["ps"] in p["cmd"] for p in probe.ps())
    return False


# ---------- command parsing ----------

HEREDOC_ANY = re.compile(r"<<-?\s*\\?(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def _drop_heredoc_bodies(cmd):
    """Remove heredoc bodies wherever the marker is, inside "$(cat <<'EOF' ...)" too, before quotes are
    counted: a body is text for a program's stdin and can hold any number of quote characters. A marker
    that is only text (echo "<<EOF") drops the rest of the command: missing a launch is the safe side."""
    out, end = [], None
    for line in cmd.split("\n"):
        if end is not None:
            if line.strip() == end:
                end = None
            continue
        out.append(line)
        m = None
        for m in HEREDOC_ANY.finditer(line):
            pass
        if m and "<<<" not in line[max(0, m.start() - 1):m.start() + 3]:
            end = m.group(2)
    return "\n".join(out)


def split_cmd(cmd):
    """[(segment, background)] split at && || ; | & and newlines outside quotes.
    Heredoc bodies and comments are dropped: they are not run by this shell."""
    cmd = _drop_heredoc_bodies(cmd)
    segs, cur, pending = [], [], []
    i, n, q = 0, len(cmd), None

    def flush(bg=False):
        text = "".join(cur).strip()
        cur.clear()
        if text:
            segs.append([text, bg])
        elif bg and segs:
            segs[-1][1] = True

    while i < n:
        c = cmd[i]
        if q:
            cur.append(c)
            if c == "\\" and q == '"' and i + 1 < n:
                cur.append(cmd[i + 1])
                i += 2
                continue
            if c == q:
                q = None
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            if cmd[i + 1] != "\n":
                cur.append(c)
                cur.append(cmd[i + 1])
            i += 2
            continue
        if c in ("'", '"'):
            q = c
            cur.append(c)
            i += 1
            continue
        if c == "#" and (i == 0 or cmd[i - 1] in " \t\n;&|("):
            j = cmd.find("\n", i)
            i = n if j == -1 else j
            continue
        if cmd.startswith("<<", i) and not cmd.startswith("<<<", i):
            m = re.match(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1", cmd[i:])
            if m:
                pending.append(m.group(2))
                cur.append(cmd[i:i + m.end()])
                i += m.end()
                continue
        if c == "\n":
            flush()
            i += 1
            while pending:
                d = pending.pop(0)
                while i < n:
                    j = cmd.find("\n", i)
                    line = cmd[i:] if j == -1 else cmd[i:j]
                    i = n if j == -1 else j + 1
                    if line.strip() == d:
                        break
            continue
        two = cmd[i:i + 2]
        if two in ("&&", "||"):
            flush()
            i += 2
            continue
        if c in ";|":
            flush()
            i += 1
            continue
        if c == "&":
            prev = cmd[i - 1] if i else ""
            nxt = cmd[i + 1] if i + 1 < n else ""
            if prev in "<>" or nxt == ">":
                cur.append(c)
                i += 1
                continue
            flush(bg=True)
            i += 1
            continue
        cur.append(c)
        i += 1
    flush()
    return [(s, bg) for s, bg in segs]


def _tokens(seg):
    try:
        tok = shlex.split(seg, comments=False, posix=True)
    except ValueError:
        tok = seg.split()
    if tok and tok[0].startswith("("):
        tok[0] = tok[0].lstrip("(")
        if not tok[0]:
            tok = tok[1:]
    if tok and tok[-1].endswith(")"):
        tok[-1] = tok[-1].rstrip(")")
        if not tok[-1]:
            tok = tok[:-1]
    return tok


def _strip_prefix(tok):
    """Drop env assignments and wrappers that run the rest: sudo, nohup, setsid, exec, time, env, timeout N."""
    env, i = {}, 0
    while i < len(tok):
        t = tok[i]
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", t)
        if m:
            env[m.group(1)] = m.group(2)
            i += 1
        elif t in ("sudo", "nohup", "setsid", "exec", "command", "caffeinate", "time", "env", "nice"):
            i += 1
            while i < len(tok) and tok[i].startswith("-") and tok[i - 1] in ("caffeinate", "time", "env", "nice", "sudo"):
                i += 1
        elif t == "timeout" and i + 1 < len(tok):
            i += 1
            while i < len(tok) and tok[i].startswith("-"):
                i += 1
            i += 1  # the duration
        else:
            break
    return tok[i:], env


def _no_redirects(tok):
    out, skip = [], False
    for t in tok:
        if skip:
            skip = False
            continue
        if re.match(r"^(\d?>>?|<|&>>?)$", t):
            skip = True
            continue
        if re.match(r"^(\d?>>?|<|&>|\d>&\d)", t) or t == "&":
            continue
        out.append(t)
    return out


def _ps_keys(tok):
    """Substrings that the launched process shows in ps: the command with its program, and its args alone
    (python3 shows as .../Python.app/...). At least 8 chars each."""
    tok = _no_redirects(tok)
    keys = []
    for cand in (" ".join(tok), " ".join(tok[1:])):
        cand = cand.strip()[:100]
        if len(cand) >= 8 and cand not in keys:
            keys.append(cand)
    return keys


def _compose_name(s):
    return re.sub(r"[^a-z0-9_-]", "", s.lower())


SSH_VALUE_FLAGS = set("BbcDEeFIiJLlmOoPpQRSWw")
DOCKER_BOOL = {"-d", "--detach", "-i", "--interactive", "-t", "--tty", "--rm", "--init", "--privileged", "-P",
               "--publish-all", "--read-only", "--no-healthcheck", "--oom-kill-disable", "-q", "--quiet"}


def _ssh(tok):
    """(forward specs, flags) of an ssh command; the remote command after the host is ignored."""
    fwd, flags, i = [], set(), 1
    while i < len(tok):
        t = tok[i]
        if not t.startswith("-") or t == "-":
            break
        j = 1
        while j < len(t):
            ch = t[j]
            if ch in SSH_VALUE_FLAGS:
                val = t[j + 1:] or (tok[i + 1] if i + 1 < len(tok) else "")
                if not t[j + 1:]:
                    i += 1
                if ch in "LRD":
                    fwd.append(val)
                flags.add(ch)
                break
            flags.add(ch)
            j += 1
        i += 1
    return fwd, flags


def _docker_run(args):
    """(detached, name) from docker run options; stops at the image."""
    detached, name, i = False, None, 0
    while i < len(args):
        a = args[i]
        if not a.startswith("-"):
            break
        if a in ("-d", "--detach") or (re.match(r"^-[ditP]+$", a) and "d" in a):
            detached = True
        elif a == "--name" and i + 1 < len(args):
            name = args[i + 1]
            i += 1
        elif a.startswith("--name="):
            name = a.split("=", 1)[1]
        elif a in DOCKER_BOOL or re.match(r"^-[itP]+$", a) or "=" in a:
            pass
        elif re.match(r"^-[a-zA-Z]$", a) or a.startswith("--"):
            i += 1  # option with a value
        i += 1
    return detached, name


def detect(command, cwd, background, stdout="", env=None, tool_bg=None):
    """Launch candidates in one Bash command: dicts with kind, cmd, cwd, check (or 'keys' for a process
    whose pids are resolved after launch), stop, restore.
    tool_bg: the command runs as a Claude Code background task (Bash run_in_background). A segment that is
    background only because of that, not through its own `&` / nohup / setsid / disown, is marked `bgtask`:
    Claude Code itself tracks that task and re-invokes the session when it exits."""
    found, cur = [], cwd or os.getcwd()
    if tool_bg is None:
        tool_bg = background
    segs = split_cmd(command)
    if tool_bg and (DETACH_RE.search(command) or any(b for _, b in segs)):
        # Detached on purpose (nohup/setsid/disown/screen -d/tmux -d, or its own `&` anywhere in the command):
        # it outlives the task shell, so it is a real leftover, never a quiet bgtask.
        tool_bg = False
    for seg, bg in segs:
        tok, envp = _strip_prefix(_tokens(seg))
        tok = _no_redirects(tok)  # `colima start 2>&1`: a redirect is not an argument (2026-11-30: profile "2>&1")
        bgtask = tool_bg and not bg
        bg = bg or background
        if not tok:
            continue
        prog = os.path.basename(tok[0])
        if prog == "cd" and len(tok) > 1:
            d = os.path.expanduser(tok[1])
            cur = d if os.path.isabs(d) else os.path.normpath(os.path.join(cur, d))
            continue
        if prog in ("bash", "sh", "zsh") and len(tok) > 2 and tok[1] in ("-c", "-lc"):
            for r in detect(tok[2], cur, bg, stdout, tool_bg=bgtask):
                found.append(r)
            continue
        if prog == "ssh":
            fwd, flags = _ssh(tok)
            if fwd and ("N" in flags or "f" in flags or bg):
                found.append({"kind": "tunnel", "cmd": seg, "cwd": cur, "keys": _ps_keys(tok), "restore": seg})
            elif bg:
                r = {"kind": "process", "cmd": seg, "cwd": cur, "keys": _ps_keys(tok), "restore": seg}
                if bgtask and "f" not in flags:  # ssh -f forks away from the task shell
                    r["bgtask"] = True
                found.append(r)
            continue  # whatever follows the host runs on the remote machine
        if prog == "colima" and len(tok) > 1 and tok[1] == "start":
            prof = None
            for i, a in enumerate(tok[2:], 2):
                if a in ("-p", "--profile") and i + 1 < len(tok):
                    prof = tok[i + 1]
                elif a.startswith("--profile="):
                    prof = a.split("=", 1)[1]
            if prof is None and len(tok) > 2 and not tok[2].startswith("-"):
                prof = tok[2]
            prof = None if prof in (None, "default") else prof
            mark = f"_lima/colima-{prof}/" if prof else "_lima/colima/"
            p_arg = f" -p {shlex.quote(prof)}" if prof else ""
            found.append({"kind": "vm", "cmd": seg, "cwd": cur, "check": {"ps": mark},
                          "stop": f"colima stop{p_arg}", "restore": f"colima start{p_arg}"})
            continue
        if prog == "limactl" and len(tok) > 2 and tok[1] == "start" and not tok[2].startswith("-"):
            name = os.path.splitext(os.path.basename(tok[2]))[0]
            found.append({"kind": "vm", "cmd": seg, "cwd": cur, "check": {"ps": f"_lima/{name}/"},
                          "stop": f"limactl stop {shlex.quote(name)}", "restore": seg})
            continue
        if prog == "orbctl" and tok[1:2] == ["start"]:
            found.append({"kind": "vm", "cmd": seg, "cwd": cur, "check": {"ps": "OrbStack Helper"},
                          "stop": "orbctl stop", "restore": "orbctl start"})
            continue
        if prog == "open" and "-a" in tok and any(re.match(r"^Docker( Desktop)?(\.app)?$", a) for a in tok):
            found.append({"kind": "vm", "cmd": seg, "cwd": cur, "check": {"ps": "com.docker.backend"},
                          "stop": "osascript -e 'quit app \"Docker\"'", "restore": seg})
            continue
        if prog == "brew" and len(tok) > 3 and tok[1] == "services" and tok[2] in ("start", "run", "restart"):
            name = tok[3]
            found.append({"kind": "service", "cmd": seg, "cwd": cur, "check": {"ps": f"/{name.split('@')[0]}"},
                          "stop": f"brew services stop {shlex.quote(name)}", "restore": f"brew services start {shlex.quote(name)}"})
            continue
        if prog == "kubectl" and "port-forward" in tok:
            found.append({"kind": "tunnel", "cmd": seg, "cwd": cur, "keys": _ps_keys(tok), "restore": seg})
            continue
        compose, head = None, None
        if prog == "docker" and tok[1:2] == ["compose"]:
            compose, head = tok[2:], "docker compose"
        elif prog == "docker-compose":
            compose, head = tok[1:], "docker-compose"
        if compose is not None:
            if "up" not in compose:
                continue
            k = compose.index("up")
            opts, upargs = compose[:k], compose[k + 1:]
            detached = any(a in ("-d", "--detach") or re.match(r"^-[a-zA-Z]*d[a-zA-Z]*$", a) for a in upargs)
            if not (detached or bg):
                continue
            name, projdir = envp.get("COMPOSE_PROJECT_NAME") or (env or {}).get("COMPOSE_PROJECT_NAME"), cur
            files = []
            for i, a in enumerate(opts):
                if a in ("-p", "--project-name") and i + 1 < len(opts):
                    name = opts[i + 1]
                elif a.startswith("--project-name="):
                    name = a.split("=", 1)[1]
                elif a == "--project-directory" and i + 1 < len(opts):
                    projdir = os.path.normpath(os.path.join(cur, os.path.expanduser(opts[i + 1])))
                elif a in ("-f", "--file") and i + 1 < len(opts):
                    files.append(os.path.normpath(os.path.join(cur, os.path.expanduser(opts[i + 1]))))
            if files and "--project-directory" not in opts:
                projdir = os.path.dirname(files[0])
            found.append({"kind": "compose", "cmd": seg, "cwd": cur, "compose_dir": projdir,
                          "compose_name": _compose_name(name) if name else None,
                          "restore": f"cd {shlex.quote(cur)} && {head} {' '.join(shlex.quote(o) for o in opts)} up -d".replace("  ", " ")})
            continue
        if prog == "docker" and (tok[1:2] == ["run"] or tok[1:3] == ["container", "run"]):
            args = tok[2:] if tok[1] == "run" else tok[3:]
            detached, name = _docker_run(args)
            if detached:
                if not name:
                    ids = re.findall(r"\b([0-9a-f]{64})\b", stdout or "")
                    name = ids[-1][:12] if ids else None
                if name:
                    found.append({"kind": "container", "cmd": seg, "cwd": cur, "check": {"container": name},
                                  "stop": f"docker stop {shlex.quote(name)}", "restore": seg})
            elif bg:
                r = {"kind": "container", "cmd": seg, "cwd": cur, "keys": _ps_keys(tok), "restore": seg}
                if name:
                    r["stop_extra"] = f"docker stop {shlex.quote(name)}"
                found.append(r)
            continue
        if bg and prog not in TRIVIAL:
            r = {"kind": "process", "cmd": seg, "cwd": cur, "keys": _ps_keys(tok), "restore": seg}
            if bgtask:
                r["bgtask"] = True
            found.append(r)
    return found


def resolve(r, probe, t):
    """Turn a candidate into a ledger row, or None when there is nothing live to track."""
    if "keys" in r:
        if r.get("cwd"):
            r["restore"] = f"cd {shlex.quote(r['cwd'])} && {r['restore']}"
        keys = r.pop("keys")
        cands = [p for p in probe.ps() if p["age"] <= LAUNCH_WINDOW_S and any(k in p["cmd"] for k in keys)]
        root = probe.session_root()
        if root is not None:
            # Only this session's processes (or ones a nohup/setsid launch reparented to launchd): an identical
            # command another session started a minute ago must never end up in this entry's kill list.
            mine = probe.descendants([root])
            cands = [p for p in cands if p["pid"] in mine or p["ppid"] == 1]
        roots = [p["pid"] for p in cands]
        if not roots:
            return None  # already exited (or never started): nothing to clean up
        pids = sorted(probe.descendants(roots))
        bp = probe.by_pid()
        r["check"] = {"pids": [[pid, round(bp[pid]["start"], 1)] for pid in pids if pid in bp]}
        stop = "kill " + " ".join(str(p) for p in pids)
        r["stop"] = (r.pop("stop_extra") + "; " + stop) if r.get("stop_extra") else stop
        return r
    if r["kind"] == "compose":
        rows = probe.docker()
        name = r.pop("compose_name")
        d = r.pop("compose_dir")
        if not name and rows:
            # The real project name: a compose file's `name:` or .env can differ from the folder name.
            match = sorted({x["project"] for x in rows if x["project"] and x["dir"] and os.path.normpath(x["dir"]) == d})
            name = match[0] if len(match) == 1 else None
        name = name or _compose_name(os.path.basename(d))
        if not name:
            return None
        r["check"] = {"compose": name}
        r["stop"] = f"docker compose -p {shlex.quote(name)} stop"
        return r
    return r


def uses_docker(command):
    """The command runs something in the Docker VM: docker / compose / colima itself, or a script that does
    (test-linux.sh). Text that is not run (commit messages, heredoc bodies) and commands sent over ssh do not count."""
    for seg, _ in split_cmd(command):
        tok, _env = _strip_prefix(_tokens(seg))
        tok = _no_redirects(tok)
        if not tok:
            continue
        prog = os.path.basename(tok[0])
        if prog in DOCKER_USE_PROGS:
            args, remote, i = [], False, 1
            while i < len(tok):
                x = tok[i]
                if x.startswith("-"):
                    flag, _, val = x.partition("=")
                    if flag in DOCKER_VALUE_FLAGS and not val and i + 1 < len(tok):
                        i += 1
                        val = tok[i]
                    if flag in ("-c", "--context", "-H", "--host") and prog == "docker" and not args and \
                            val and val not in LOCAL_DOCKER_CONTEXTS:
                        remote = True
                else:
                    args.append(x)
                i += 1
            if remote or "DOCKER_HOST" in _env or _env.get("DOCKER_CONTEXT", "colima") not in LOCAL_DOCKER_CONTEXTS:
                continue  # another Docker engine, not the shared VM
            args = args or ["--version"]
            if prog in ("colima", "limactl"):
                if args[0] in ("start", "shell", "ssh"):
                    return True
                continue
            if prog == "lima":
                if args[0] not in ("ls", "list", "info", "--version"):
                    return True
                continue
            if args[0] in DOCKER_LOOK or (prog == "docker-compose" and args[0] in DOCKER_LOOK_SUB) or (
                    args[0] in DOCKER_LOOK_OBJ and (len(args) < 2 or args[1] in DOCKER_LOOK_SUB)):
                continue
            return True
        if prog.endswith(DOCKER_USE_SCRIPTS):
            return True
        if prog in ("bash", "sh", "zsh"):
            if len(tok) > 2 and tok[1] in ("-c", "-lc"):
                if uses_docker(tok[2]):
                    return True
            elif len(tok) > 1 and os.path.basename(tok[1]).endswith(DOCKER_USE_SCRIPTS):
                return True
    return False


def record_use(data, state, probe):
    """A session that runs something in a Docker VM another session started becomes one of its users."""
    sid = data.get("session_id")
    if not sid:
        return
    for s in state.values():
        if s.get("kind") != "vm" or s["status"] != "running" or s.get("session") == sid or sid in (s.get("users") or {}):
            continue
        if alive(s, probe) is True:
            append({"ev": "use", "id": s["id"], "session": sid, "transcript": data.get("transcript_path")})
            s.setdefault("users", {})[sid] = data.get("transcript_path")


def on_post_tool(data):
    if data.get("tool_name") != "Bash":
        return
    ti = data.get("tool_input") or {}
    cmd = ti.get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        return
    tr = data.get("tool_response")
    stdout = tr.get("stdout", "") if isinstance(tr, dict) else (tr if isinstance(tr, str) else "")
    stderr = tr.get("stderr", "") if isinstance(tr, dict) else ""
    out_all = f"{stdout}\n{stderr}" if isinstance(stdout, str) and isinstance(stderr, str) else ""
    cands = detect(cmd, data.get("cwd"), bool(ti.get("run_in_background")), stdout if isinstance(stdout, str) else "")
    # Starting something that already ran is not this session's launch (the owner or another session owns it).
    if re.search(r"already running", out_all, re.I):
        cands = [c for c in cands if c["kind"] != "vm"]
    if out_all.strip() and re.search(r"\bRunning\b", out_all) and not re.search(r"\b(Started|Created|Recreated|Starting|Creating)\b", out_all):
        cands = [c for c in cands if c["kind"] != "compose"]
    probe, t, state = None, now(), None
    try:
        if uses_docker(cmd):
            probe, state = Probe(), load()
            record_use(data, state, probe)
    except Exception:
        probe, state = None, None  # a bad use record must never cost the launch record below
    if not cands:
        return
    probe = probe or Probe()
    state = state if state is not None else load()
    for c in cands:
        r = resolve(c, probe, t)
        if not r:
            continue
        if any(s["status"] == "running" and s.get("check") == r["check"] for s in state.values()):
            continue
        r.update({"ev": "launch", "id": new_id(), "session": data.get("session_id"),
                  "transcript": data.get("transcript_path")})
        append(r)
        state[r["id"]] = dict(r, status="running")


# ---------- Stop ----------

def kept(s, t):
    u = s.get("keep_until")
    return isinstance(u, (int, float)) and u > t


def reminded_since_keep(s, sid):
    """This session was already reminded of the entry, and no keep has run out since (a keep given after the
    reminder that has now expired earns one more reminder)."""
    last = (s.get("reminded_at") or {}).get(sid)
    if last is None:
        return sid in (s.get("reminded") or [])
    u = s.get("keep_until")
    return not (isinstance(u, (int, float)) and u > last)


def own_claims(state, sid, t):
    """Compose projects and containers this session's running entries stand for. A kept one is work that goes
    on, so it is not counted: it holds the VM like anyone else's container."""
    projects, containers = set(), set()
    for s in state.values():
        if s.get("session") == sid and s["status"] == "running" and not kept(s, t):
            c = s.get("check") or {}
            if c.get("compose"):
                projects.add(c["compose"])
            if c.get("container"):
                containers.add(c["container"])
    return projects, containers


def others_active(s, sid, t):
    """Another session that started or used this VM wrote its transcript within OTHERS_ACTIVE_S."""
    tps = [] if s.get("session") == sid else [s.get("transcript")]
    tps += [tp for u, tp in (s.get("users") or {}).items() if u != sid]
    for tp in tps:
        try:
            if tp and t - os.path.getmtime(tp) < OTHERS_ACTIVE_S:
                return True
        except OSError:
            pass
    return False


def foreign_containers(rows, projects, names):
    return [c for c in rows if c["project"] not in projects and not any(
        k and (c["name"] == k or (len(k) >= 12 and c["id"].startswith(k[:12]))) for k in names)]


def on_stop(data):
    if data.get("stop_hook_active"):
        return None
    sid = data.get("session_id")
    if not sid:
        return None
    state = load()
    mine = [s for s in state.values() if s["status"] == "running" and
            (s.get("session") == sid or (s.get("kind") == "vm" and sid in (s.get("users") or {})))]
    if not mine:
        return None
    probe, t, todo = Probe(), now(), []
    for s in mine:
        a = alive(s, probe)
        if a is False:
            append({"ev": "gone", "id": s["id"], "session": sid})
            continue
        if a is None or kept(s, t) or reminded_since_keep(s, sid):
            continue
        if s.get("kind") == "vm":
            # Shared VM: while something that is not this session's own unkept compose/container entry runs in
            # it (another session's tests, this session's own docker run), or another of its sessions was active
            # in the last OTHERS_ACTIVE_S (between two test runs), stopping it would cut that work. Wait without
            # using up the reminder: the session still active last is reminded at its own turn end. Sessions
            # that went quiet with the VM held are left to the scan (STALE).
            rows = probe.docker()
            if rows is None or foreign_containers(rows, *own_claims(state, sid, t)) or others_active(s, sid, t):
                continue
        if s.get("bgtask") and t - s.get("t", t) < BGTASK_QUIET_S:
            # A Claude Code background task: the harness re-invokes this session when it exits, so ending the
            # turn while it runs is the normal way to wait. Blocking here only bought a full-context extra turn
            # (2026-11-30: 17 blocks on `cut`, `rm -rf`, `git fetch` inside background commands). Past
            # BGTASK_QUIET_S it is blocked as before, and STALE still reports it once the session goes idle.
            continue
        todo.append(s)
    if not todo:
        return None
    for s in todo:
        append({"ev": "reminded", "id": s["id"], "session": sid})
    lines = [f"- {s['id']} {s['kind']}: {s['cmd'][:120]} (started {ago(t - s['t'])} ago"
             + ("" if s.get("session") == sid else " by another session; this session used it")
             + f"; stop: `{s['stop']}`)" for s in todo]
    vm_note = ("\nA Docker VM is shared: right before `colima stop`, run `docker ps`; stop it only if nothing of another "
               "session runs in it." if any(s.get("kind") == "vm" for s in todo) else "")
    return ("This session started or used these and they are still running:\n" + "\n".join(lines) + vm_note +
            f"\nIf the work that needed them is done, stop each with its stop command and record `{SELF} stopped <id>` "
            f"(the restore command is kept). If the owner still needs one (a server they are looking at, a long job), record "
            f"`{SELF} keep <id> --why '<reason>' --for <time>`. Say in the closing message what stays running and why.")


# ---------- scan (SessionStart / UserPromptSubmit / CLI) ----------

def _within(inner, outer):
    """inner is outer or below it."""
    try:
        return os.path.commonpath([os.path.abspath(inner), os.path.abspath(outer)]) == os.path.abspath(outer)
    except ValueError:
        return False


def owner_active(s, t, idle_vm=False):
    """The session that started it, or any session recorded as its user, wrote its transcript recently.
    A VM whose keep ran out and that runs no container uses the shorter EXPIRED_KEEP_ACTIVE_S window."""
    u = s.get("keep_until")
    window = EXPIRED_KEEP_ACTIVE_S if (idle_vm and isinstance(u, (int, float)) and u <= t) else ACTIVE_S
    for tp in [s.get("transcript")] + list((s.get("users") or {}).values()):
        try:
            if tp and t - os.path.getmtime(tp) < window:
                return True
        except OSError:
            pass
    return False


# A headless browser whose Playwright client died (MCP server killed, app crash) is reparented to launchd and keeps
# its renderer, GPU and network helpers running for good: its control pipe went with the parent, so nothing can
# drive it again. Playwright's temp profile marks it; a live one always has its node client as parent.
HEADLESS_ORPHAN_RE = re.compile(r"--user-data-dir=\S*playwright_chromiumdev_profile-")
HEADLESS_ORPHAN_MIN_S = 60


def _env_text(pid):
    """Command line plus environment of a process, or "" when macOS hides the environment (Google Chrome does)."""
    raw = _fake("env.txt")
    if raw is None:
        raw = _run(["ps", "-Eww", "-o", "command=", "-p", str(pid)], 2) or ""
    else:
        raw = next((l.split(" ", 1)[1] for l in raw.splitlines() if l.startswith(f"{pid} ")), "")
    return raw if re.search(r"\s(?:HOME|PATH)=", " " + raw) else ""


def _session_transcripts(sid):
    """The session's transcript and its subagents' (a session that waits for an agent writes only there)."""
    root = os.path.expanduser("~/.claude/projects/*/")
    return glob.glob(f"{root}{sid}.jsonl") + glob.glob(f"{root}{sid}/subagents/**/*.jsonl", recursive=True)


def _wrote_recently(paths, t, within=ACTIVE_S):
    for tp in paths:
        try:
            if t - os.path.getmtime(tp) < within:
                return True
        except OSError:
            pass
    return False


def starter(p, probe, state, t, session_id=None):
    """Who started this process: "active" (a Claude session in use, or an entry somebody keeps), "inactive" (a session
    that is closed and quiet for ACTIVE_S, or open and quiet for QUIET_S), "claude" (Claude, session unknown) or None
    (unknown). From the ledger, else from the session id the process inherited in its environment."""
    for s in state.values():
        if s["status"] == "running" and any(pid == p["pid"] and abs(start - p["start"]) <= START_TOL_S
                                            for pid, start in (s.get("check") or {}).get("pids") or []):
            if kept(s, t) or s.get("session") == session_id or owner_active(s, t):
                return "active"
            break
    else:
        s = None
    text = _env_text(p["pid"])
    sids = re.findall(r"\sCLAUDE_CODE_SESSION_ID=([0-9a-f-]{36})(?=\s|$)", text)
    if not sids:
        if s:
            return "inactive"
        return "claude" if "/.claude/shell-snapshots/" in p["cmd"] or re.search(r"\sCLAUDECODE=1", text) else None
    sid = sids[-1]  # the environment follows the command line
    if sid == session_id:
        return "active"
    files = _session_transcripts(sid)
    if _wrote_recently(files, t):
        return "active"
    if p["age"] < ACTIVE_S or _wrote_recently(files, t, QUIET_S):
        # Its Claude process still runs: the chat waits for an answer or a long job, or goes on under a new session id
        # (/clear), which its MCP servers never learn.
        m = re.findall(r"\sCLAUDE_PID=(\d+)|/cc-socks/(\d+)\.sock", text)
        bp = probe.by_pid()
        if any(int(a or b) in bp and re.search(r"(?:^|/)claude(?:\.exe)?(?= -|$)", bp[int(a or b)]["cmd"]) for a, b in m):
            return "active"
    return "inactive" if files or s else "claude"


def forgotten(p, who):
    """Nobody's any more: its session is gone or quiet; an unknown starter needs a dead parent and ACTIVE_S of age."""
    return who == "inactive" or (who != "active" and p["ppid"] == 1 and p["age"] > ACTIVE_S)


def _headless_orphan(ppid, cmd):
    return ppid == 1 and "--headless" in cmd and "--type=" not in cmd and bool(HEADLESS_ORPHAN_RE.search(cmd))


def reap_headless(probe, state, t, session_id=None):
    """Terminate forgotten orphaned Playwright headless browsers (main process; its helpers exit with it). Returns the
    ones actually signalled; each is re-read just before the kill, since the ps snapshot may be seconds old. One whose
    session is still in use is left alone and not reported: that session may be about to clean up or look at it."""
    cands = [p for p in probe.ps() if p["age"] > HEADLESS_ORPHAN_MIN_S and _headless_orphan(p["ppid"], p["cmd"])
             and forgotten(p, starter(p, probe, state, t, session_id))]
    fake = os.environ.get("RESOURCE_FAKE_DIR")
    done = []
    for p in cands:
        if fake:
            with open(os.path.join(fake, "killed.txt"), "a") as f:
                f.write(f"{p['pid']}\n")
            done.append(p)
            continue
        now_ps = _run(["ps", "-o", "ppid=,command=", "-p", str(p["pid"])], 3)
        parts = (now_ps or "").strip().split(None, 1)
        if len(parts) < 2 or not parts[0].isdigit() or not _headless_orphan(int(parts[0]), parts[1]):
            continue
        try:
            os.kill(p["pid"], 15)
            done.append(p)
        except OSError:
            pass
    return done


def scan(session_id=None, cwd=None, full=False):
    """Report text, or None when nothing needs attention (full=True: report whatever runs)."""
    probe, t = Probe(), now()
    state = load()
    stale, kept_l, active_l, paused_l = [], [], [], []
    claimed_projects, claimed_containers, claimed_pids, vm_claimed = set(), set(), set(), False
    for s in state.values():
        if s["status"] == "paused":
            # Only entries of this folder or a folder above it: a session in ~/work is not shown every subproject's.
            if t - (s.get("paused_at") or 0) < PAUSED_SHOW_S and cwd and s.get("cwd") and _within(cwd, s["cwd"]):
                paused_l.append(s)
            continue
        if s["status"] != "running":
            continue
        a = alive(s, probe)
        if a is False:
            append({"ev": "gone", "id": s["id"]})
            continue
        c = s.get("check") or {}
        claimed_projects.add(c.get("compose"))
        claimed_containers.add(c.get("container"))
        if "pids" in c:
            claimed_pids |= probe.descendants([pid for pid, _ in c["pids"]])
        if s["kind"] == "vm":
            vm_claimed = True
        vm_empty = s["kind"] == "vm" and probe.docker() == []
        if kept(s, t):
            kept_l.append(s)
        elif s.get("session") == session_id or session_id in (s.get("users") or {}) or owner_active(s, t, vm_empty) \
                or a is None:
            active_l.append(s)
        else:
            stale.append(s)

    vms = probe.docker_vm()
    containers = probe.docker()
    docker_known = containers is not None
    containers = containers or []
    unknown_ct = [c for c in containers if c["project"] not in claimed_projects and
                  not any(k and (c["name"] == k or c["id"].startswith(k[:12])) for k in claimed_containers)]
    orphans = [p for p in probe.ps() if p["ppid"] == 1 and "/.claude/shell-snapshots/" in p["cmd"]
               and p["age"] > ORPHAN_MIN_S and p["pid"] not in claimed_pids]
    pool = [p for p in probe.ps() if p["ppid"] == 1 and re.search(r"spawn_main|resource_tracker|loky", p["cmd"])]
    reaped = reap_headless(probe, state, t, session_id)
    servers = []
    bp = probe.by_pid()
    for pid, addrs in probe.listeners().items():
        p = bp.get(pid)
        if not p or pid in claimed_pids or any(k in p["cmd"] for k in IGNORE_LISTEN):
            continue
        exe = p["cmd"].split(" ")[0]
        # From a Claude shell whose session process is gone; a live session's Stop hook covers its own.
        from_claude = any("/.claude/shell-snapshots/" in c for c in probe.ancestors_cmd(p["ppid"])) \
            and not probe.has_live_claude_ancestor(p["ppid"])
        stray = p["ppid"] == 1 and INTERPRETERS.match(os.path.basename(exe)) and not exe.startswith(NOT_OURS_PREFIX)
        if from_claude or stray:
            servers.append((p, sorted(set(addrs))[:2]))
    # Only a process that Claude started is marked; one without a trace of Claude may be the owner's own program.
    left = {}
    for p in orphans + pool + [p for p, _ in servers]:
        # One ps call each: past the budget the rest stays unmarked (nothing is stopped on a guess).
        who = starter(p, probe, state, t, session_id) if time.time() - t < SCAN_BUDGET_S else None
        left[p["pid"]] = who is not None and forgotten(p, who)
    mark = lambda p: "; FORGOTTEN" if left[p["pid"]] else ""
    key = lambda kind, p: f"{kind}:{p['pid']}:{_h(p['cmd'])}" + (":forgotten" if left[p["pid"]] else "")
    idle_vm = bool(vms) and docker_known and not containers
    # Optional probes stop once SCAN_BUDGET_S is spent, so the hook ends well inside its 15 s timeout.
    in_budget = lambda: time.time() - t < SCAN_BUDGET_S
    seen = noticed() if not full else {}
    fresh = lambda k, gap=NOTICE_S: full or t - seen.get(k, 0) >= gap

    if not full:
        # Repeats are rate-limited, so every new session does not say the same thing again.
        stale = [s for s in stale if fresh("stale:" + s["id"], STALE_NOTICE_S)]
        idle_vm = idle_vm and fresh("idle-vm", STALE_NOTICE_S)
        unknown_ct = [c for c in unknown_ct if fresh("ct:" + c["name"])]
        orphans = [p for p in orphans if fresh(key("orphan", p))]
        servers = [(p, a) for p, a in servers if fresh(key("srv", p))]
        pool = pool if pool and fresh("pool:" + ",".join(f"{p['pid']}{'f' if left[p['pid']] else ''}" for p in pool)) else []
        if not (stale or unknown_ct or orphans or pool or servers or idle_vm or reaped):
            return None

    reap_line = (f"Terminated {len(reaped)} orphaned headless browser(s) left by a dead Playwright client "
                 f"(pids {' '.join(str(p['pid']) for p in reaped[:8])}); nothing to do.") if reaped else ""
    if reaped and not full and not (stale or unknown_ct or orphans or pool or servers or idle_vm):
        return reap_line
    out = []
    head = "Long-running resources on this machine"
    sw = swap_mb()
    if sw is not None:
        head += f" (swap used {sw / 1024:.1f} GB)"
    out.append(head + ":")
    if vms:
        if not docker_known:
            state_txt = "docker CLI did not answer, containers unknown"
        else:
            state_txt = "IDLE, no containers" if not containers else f"{len(containers)} container(s)"
        mb = probe.vm_mb() if in_budget() else 0
        out.append(f"- Docker VM running {ago(max(p['age'] for p in vms))}" + (f", VMs use {mb} MB" if mb else "") +
                   f", {state_txt}" + ("" if vm_claimed else "; started outside the ledger"))
    for s in stale:
        out.append(f"- STALE {s['id']} {s['kind']}: {s['cmd'][:100]} (owner session inactive, started {ago(t - s['t'])} ago; stop: `{s['stop']}`)")
    for c in unknown_ct:
        where = f" ({c['dir']})" if c["dir"] else ""
        out.append(f"- container {c['name']} [{c['image']}] {c['status']}{where}; not in the ledger")
    for p in orphans:
        out.append(f"- orphaned Claude shell pid {p['pid']}, {ago(p['age'])}, {p['rss'] // 1024} MB: {p['cmd'][-100:]}; not in the ledger{mark(p)}")
    for group in ([p for p in pool if left[p["pid"]]], [p for p in pool if not left[p["pid"]]]):
        if group:
            out.append(f"- {len(group)} orphaned process-pool worker(s) (spawn_main/loky): pids "
                       f"{' '.join(str(p['pid']) for p in group[:8])}{mark(group[0])}")
    if reaped:
        out.append("- " + reap_line)
    for p, addrs in servers[:6]:
        out.append(f"- server pid {p['pid']} on {', '.join(addrs)}, {ago(p['age'])}: {p['cmd'][:100]}; not in the ledger{mark(p)}")
    if full or stale:
        for s in active_l:
            out.append(f"- in use {s['id']} {s['kind']}: {s['cmd'][:80]} (owner session active)")
        for s in kept_l:
            out.append(f"- kept {s['id']} until {iso(s['keep_until'])}: {s.get('keep_why') or ''}")
    for s in paused_l[:3]:
        out.append(f"- paused {s['id']} {s['kind']} for this folder; restore: `{s.get('restore')}`")
    out.append(
        "Per CLAUDE.md 'Clean up processes you started': pause a STALE entry this task does not need with its stop "
        f"command (data stays) and record `{SELF} stopped <id>`; an IDLE Docker VM the ledger started gets its stop "
        "command. Outside the ledger: stop what is marked FORGOTTEN (left by a Claude session that is closed, or "
        "silent for a day) without asking and report it; the rest (the owner's own programs, a live session's process, a "
        f"container, an IDLE VM) only name once, or `{SELF} add ... --why` it if it stays.")
    if not full:
        mark_noticed(["stale:" + s["id"] for s in stale] + (["idle-vm"] if idle_vm else []) +
                     ["ct:" + c["name"] for c in unknown_ct] +
                     [key("orphan", p) for p in orphans] +
                     [key("srv", p) for p, _ in servers] +
                     (["pool:" + ",".join(f"{p['pid']}{'f' if left[p['pid']] else ''}" for p in pool)] if pool else []))
    return "\n".join(out)


def _h(text):
    import hashlib
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:10]


def _state_file(suffix):
    return ledger_path() + suffix


def noticed():
    try:
        with open(_state_file(".noticed"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def mark_noticed(keys):
    if not keys:
        return
    try:
        os.makedirs(os.path.dirname(ledger_path()), exist_ok=True)
        with open(_state_file(".lock"), "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            d, t = noticed(), now()
            d = {k: v for k, v in d.items() if t - v < 7 * 86400}
            for k in keys:
                d[k] = t
            tmp = _state_file(f".noticed.{os.getpid()}")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f)
            os.replace(tmp, _state_file(".noticed"))
    except OSError:
        pass


def throttle_ok(touch_only=False):
    p = _state_file(".lastscan")
    if not touch_only:
        try:
            if now() - os.path.getmtime(p) < THROTTLE_S:
                return False
        except OSError:
            pass
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(iso(now()))
    except OSError:
        pass
    return True


# ---------- CLI ----------

def parse_for(v):
    m = re.match(r"^(\d+(?:\.\d+)?)([mhd])$", v or "")
    if not m:
        raise SystemExit(f"bad --for {v!r}: use like 30m, 4h, 2d")
    return now() + float(m.group(1)) * {"m": 60, "h": 3600, "d": 86400}[m.group(2)]


def cli(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="resource-ledger.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan")
    pl = sub.add_parser("list")
    pl.add_argument("--all", action="store_true")
    pk = sub.add_parser("keep")
    pk.add_argument("id")
    pk.add_argument("--why", required=True)
    pk.add_argument("--for", dest="for_")
    pk.add_argument("--until")
    pf = sub.add_parser("forget")
    pf.add_argument("id")
    ps_ = sub.add_parser("stopped")
    ps_.add_argument("id")
    ps_.add_argument("--restore")
    pa = sub.add_parser("add")
    pa.add_argument("--kind", required=True)
    pa.add_argument("--pid", type=int)
    pa.add_argument("--check-ps")
    pa.add_argument("--check-compose")
    pa.add_argument("--check-container")
    pa.add_argument("--stop", required=True)
    pa.add_argument("--restore", required=True)
    pa.add_argument("--why", required=True)
    pa.add_argument("--for", dest="for_")
    a = ap.parse_args(argv)
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    state = load()
    if a.cmd == "scan":
        print(scan(sid, os.getcwd(), full=True) or "nothing running")
        return 0
    if a.cmd == "list":
        t = now()
        for s in state.values():
            if a.all or s["status"] == "running":
                extra = f"  kept until {iso(s['keep_until'])}" if kept(s, t) and s["status"] == "running" else ""
                how = f"stop: {s.get('stop')}" if s["status"] == "running" else f"restore: {s.get('restore')}"
                print(f"{s['id']} {s['status']:7} {s['kind']:9} {iso(s['t'])} {s['cmd'][:80]!r}\n    {how}{extra}")
        return 0
    if a.cmd in ("keep", "stopped", "forget"):
        if a.id not in state:
            print(f"unknown id {a.id}", file=sys.stderr)
            return 1
        if a.cmd == "keep":
            until = parse_for(a.for_) if a.for_ else (dt.datetime.fromisoformat(a.until).timestamp() if a.until else parse_for("4h"))
            append({"ev": "keep", "id": a.id, "why": a.why, "until": until, "session": sid})
            print(f"{a.id} kept until {iso(until)}")
        elif a.cmd == "stopped":
            append({"ev": "stopped", "id": a.id, "restore": a.restore, "session": sid})
            print(f"{a.id} paused; restore: {a.restore or state[a.id].get('restore')}")
        else:
            append({"ev": "gone", "id": a.id, "session": sid})
            print(f"{a.id} forgotten")
        return 0
    if a.cmd == "add":
        probe = Probe()
        if a.pid:
            bp = probe.by_pid()
            if a.pid not in bp:
                print(f"no process {a.pid}", file=sys.stderr)
                return 1
            pids = sorted(probe.descendants([a.pid]))
            check = {"pids": [[p, round(bp[p]["start"], 1)] for p in pids if p in bp]}
        elif a.check_compose:
            check = {"compose": a.check_compose}
        elif a.check_container:
            check = {"container": a.check_container}
        elif a.check_ps:
            check = {"ps": a.check_ps}
        else:
            print("one of --pid / --check-compose / --check-container / --check-ps is required", file=sys.stderr)
            return 1
        rid = new_id()
        append({"ev": "launch", "id": rid, "kind": a.kind, "cmd": a.restore, "cwd": os.getcwd(), "check": check,
                "stop": a.stop, "restore": a.restore, "session": sid, "adopted": True})
        append({"ev": "keep", "id": rid, "why": a.why, "until": parse_for(a.for_ or "24h"), "session": sid})
        print(rid)
        return 0
    return 1


def hook():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    if not isinstance(data, dict):
        return
    ev = data.get("hook_event_name")
    if ev == "PostToolUse":
        on_post_tool(data)
    elif ev == "Stop":
        reason = on_stop(data)
        if reason:
            print(json.dumps({"decision": "block", "reason": reason}))
    elif ev == "SessionStart" or (ev == "UserPromptSubmit" and throttle_ok()):
        if ev == "SessionStart":
            throttle_ok(touch_only=True)
        text = scan(data.get("session_id"), data.get("cwd"))
        if text:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": ev, "additionalContext": text}}))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(cli(sys.argv[1:]))
    try:
        hook()
    except Exception:
        pass
    sys.exit(0)
