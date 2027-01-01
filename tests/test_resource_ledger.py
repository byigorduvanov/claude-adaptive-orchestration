#!/usr/bin/env python3
"""resource-ledger.py: launches are recorded by pid or container, Stop reminds once, a scan reports
stale and unknown things only, and a failed probe never marks things gone."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "resource-ledger.py")
spec = importlib.util.spec_from_file_location("rl", HOOK)
rl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rl)
failures = 0
count = 0


def check(ok, what):
    global failures, count
    count += 1
    if not ok:
        failures += 1
        print("FAIL", what)


def short(r):
    if "keys" in r:
        return (r["kind"], "keys", r["keys"][0])
    if r["kind"] == "compose":
        return ("compose", r["compose_name"], r["compose_dir"])
    return (r["kind"], r["check"])


# ---- detection: (command, run_in_background, expected) ----
D = [
    ("colima start --cpu 4 --memory 3", False, [("vm", {"ps": "_lima/colima/"})]),
    ("colima start -p big", False, [("vm", {"ps": "_lima/colima-big/"})]),
    ("colima start 2>&1 | tail -4", False, [("vm", {"ps": "_lima/colima/"})]),
    ("limactl start default", False, [("vm", {"ps": "_lima/default/"})]),
    ("open -a Docker", False, [("vm", {"ps": "com.docker.backend"})]),
    ("cd /w/shop && docker compose up -d", False, [("compose", None, "/w/shop")]),
    ("docker compose -f infra/dc.yml -p My_Proj up -d postgres", False, [("compose", "my_proj", "/w/infra")]),
    ("COMPOSE_PROJECT_NAME=zed docker compose up -d", False, [("compose", "zed", "/w")]),
    ("docker compose up", False, []),
    ("docker compose up", True, [("compose", None, "/w")]),
    ("docker compose ps && docker compose logs -f api", False, []),
    ("docker run -d --name pg -e A=1 postgres:16", False, [("container", {"container": "pg"})]),
    ("docker run --restart always -d --name pg2 postgres:16", False, [("container", {"container": "pg2"})]),
    ("docker run -dit -p 80:80 nginx", False, []),  # no name and no id in stdout: nothing to track
    ("docker run --rm alpine sh -c 'sleep 1; echo -d'", False, []),
    ("timeout 900 docker run --rm -v /src:/src:ro -w /src rust:1 bash -c 'cargo test'", True,
     [("container", "keys", "docker run --rm -v /src:/src:ro -w /src rust:1 bash -c cargo test")]),
    ("docker run --rm alpine echo hi", False, []),
    ("ssh -N -L 5432:localhost:5432 db-box", False, [("tunnel", "keys", "ssh -N -L 5432:localhost:5432 db-box")]),
    ("ssh -NL5432:localhost:5432 db-box", False, [("tunnel", "keys", "ssh -NL5432:localhost:5432 db-box")]),
    ("ssh -fN -D 1080 proxy-box", False, [("tunnel", "keys", "ssh -fN -D 1080 proxy-box")]),
    ("ssh box 'cd app && docker compose up -d'", False, []),
    ("ssh box docker compose up -d", False, []),
    ("ssh -i key.pem box \"nohup ./run.sh > log 2>&1 &\"", False, []),
    ("ssh h true; docker compose up -d", False, [("compose", None, "/w")]),
    ("ssh box pm2 logs api", True, [("process", "keys", "ssh box pm2 logs api")]),
    ("npm run dev -- --port 5173", True, [("process", "keys", "npm run dev -- --port 5173")]),
    ("npm run dev &\nsleep 3; curl -s localhost:5173", False, [("process", "keys", "npm run dev")]),
    ("python3 s.py & echo ok", False, [("process", "keys", "python3 s.py")]),
    ("(cd app && npm run dev) &", False, [("process", "keys", "npm run dev")]),
    ("cd /tmp && python3 -m http.server 8765 --bind 127.0.0.1", True,
     [("process", "keys", "python3 -m http.server 8765 --bind 127.0.0.1")]),
    ("python3 -m http.server 8000 > /tmp/srv.log 2>&1 &", False, [("process", "keys", "python3 -m http.server 8000")]),
    ("FOO=1 nohup ./worker --loop > w.log 2>&1 & disown", False, [("process", "keys", "./worker --loop")]),
    ("bash -c 'docker compose up -d'", False, [("compose", None, "/w")]),
    ("time env A=1 nohup ./srv --port 9 &", False, [("process", "keys", "./srv --port 9")]),
    # text that is not a launch
    ("git commit -m 'fix; docker compose up -d'", False, []),
    ("git commit -m \"x; colima start --cpu 4\"", False, []),
    ("gh pr create --body \"steps:\ndocker compose up -d\ncolima start\"", False, []),
    ("python3 - <<'EOF'\nx = 'FOO=1 nohup ./w > l 2>&1 & disown'\nprint(1)\nnohup ./x &\nEOF", False, []),
    ("cat > run.sh <<EOF\nnohup ./server &\ncolima start\nEOF\nchmod +x run.sh", False, []),
    ("echo 'a & b' && grep -c x f  # docker compose up -d &", False, []),
    ("git commit -m \"$(cat <<'EOF'\nfix: 5\" pipe\n\ndocker compose up -d\nEOF\n)\" && git log -1", False, []),
    ("make test 2>&1 | tail -n 20", False, []),
    ("ls &>/dev/null", False, []),
    ("sleep 30", True, []),
    ("kubectl -n prod port-forward svc/api 8080:80", False, [("tunnel", "keys", "kubectl -n prod port-forward svc/api 8080:80")]),
    ("brew services start postgresql@16", False, [("service", {"ps": "/postgresql"})]),
]
for cmd, bg, want in D:
    got = [short(r) for r in rl.detect(cmd, "/w", bg)]
    check(got == want, f"detect {cmd!r} bg={bg}:\n   got  {got}\n   want {want}")
r = rl.detect("docker run -d nginx 2>&1", "/w", False, "Digest: sha256:" + "b" * 64 + "\n" + "a" * 64 + "\n")
check([x["check"] for x in r] == [{"container": "a" * 12}], f"docker run -d: container id is the last 64-hex line: {r}")
r = rl.detect("cd /w/shop && docker compose -f dc.yml up -d", "/w", False)[0]
check(r["restore"] == "cd /w/shop && docker compose -f dc.yml up -d", f"compose restore: {r['restore']!r}")
check(rl.split_cmd("a && b &\nc | d; e 2>&1 &") == [("a", False), ("b", True), ("c", False), ("d", False), ("e 2>&1", True)],
      f"split_cmd: {rl.split_cmd('a && b &' + chr(10) + 'c | d; e 2>&1 &')}")


# ---- lifecycle through the hook process ----
tmp = tempfile.mkdtemp()
fake = os.path.join(tmp, "fake")
os.makedirs(fake)
env = dict(os.environ, RESOURCE_LEDGER=os.path.join(tmp, "state", "res.jsonl"), RESOURCE_FAKE_DIR=fake)
HA = "4392 1 03-19:49:36 103000 /Users/x/.local/bin/limactl hostagent --pidfile /Users/x/.colima/_lima/colima/ha.pid colima\n"
VMP = "4402 1 03-19:49:26 401200 /System/Library/Frameworks/Virtualization.framework/Versions/A/XPCServices/com.apple.Virtualization.VirtualMachine.xpc/Contents/MacOS/com.apple.Virtualization.VirtualMachine\n"
VM = HA + VMP


def fakes(ps="", docker="", lsof=""):
    for n, v in (("ps.txt", ps), ("docker.txt", docker), ("lsof.txt", lsof)):
        with open(os.path.join(fake, n), "w") as f:
            f.write(v)


def hook(payload):
    p = subprocess.run([HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
    return p.returncode, p.stdout


def cli(*args, sid="S1"):
    p = subprocess.run([HOOK, *args], capture_output=True, text=True, env=dict(env, CLAUDE_CODE_SESSION_ID=sid))
    return p.returncode, p.stdout + p.stderr


def ctx(out):
    try:
        return json.loads(out)["hookSpecificOutput"]["additionalContext"]
    except Exception:
        return ""


def bash(sid, cmd, cwd="/w", bg=False, stdout="", tr=None):
    return hook({"hook_event_name": "PostToolUse", "tool_name": "Bash", "session_id": sid, "transcript_path": tr,
                 "cwd": cwd, "tool_input": {"command": cmd, "run_in_background": bg}, "tool_response": {"stdout": stdout}})


def ids():
    return [l.split()[0] for l in cli("list", "--all")[1].splitlines() if l.startswith("r-")]


tr_new = os.path.join(tmp, "s1.jsonl")
open(tr_new, "w").close()
tr_old = os.path.join(tmp, "s0.jsonl")
open(tr_old, "w").close()
os.utime(tr_old, (time.time() - 3 * 3600, time.time() - 3 * 3600))
# compose file declares `name: shopx`, so the project is not the folder name
DC = "abc123\tshop-db-1\tshopx\t/w/shop\tUp 2 hours\tpostgres:16\n"

fakes(ps=VM, docker=DC)
code, out = bash("S1", "docker compose up -d", cwd="/w/shop", tr=tr_new)
check(code == 0 and out == "", "PostToolUse records silently")
bash("S1", "docker compose up -d", cwd="/w/shop", tr=tr_new)
code, listing = cli("list")
check(listing.count("\n    stop:") == 1 and "docker compose -p shopx stop" in listing,
      f"one entry, real project name from the working_dir label: {listing!r}")
rid = ids()[0]

code, out = hook({"hook_event_name": "Stop", "session_id": "S1"})
check('"block"' in out and rid in out, f"Stop blocks while it runs: {out[:200]}")
code, out = hook({"hook_event_name": "Stop", "session_id": "S1"})
check(out == "", "Stop reminds once per entry")
code, out = hook({"hook_event_name": "Stop", "session_id": "S2"})
check(out == "", "another session's Stop is not blocked by S1's entry")
code, out = hook({"hook_event_name": "SessionStart", "session_id": "S2", "cwd": "/w"})
check(ctx(out) == "", f"owner active, VM busy, container claimed: SessionStart silent: {ctx(out)!r}")

# docker CLI fails: nothing is marked gone, VM is not called idle
fakes(ps=VM, docker="FAIL")
code, out = hook({"hook_event_name": "Stop", "session_id": "S1"})
code, out = hook({"hook_event_name": "SessionStart", "session_id": "S2b", "cwd": "/w"})
check("IDLE" not in ctx(out), f"failed docker probe: VM not idle: {ctx(out)!r}")
code, listing = cli("list")
check(rid in listing, "failed docker probe: entry still running")
fakes(ps=VM, docker=DC)

# owner goes inactive -> stale for a new session, then rate-limited
with open(env["RESOURCE_LEDGER"]) as f:
    rows = [json.loads(l) for l in f]
rows[0]["transcript"] = tr_old
with open(env["RESOURCE_LEDGER"], "w") as f:
    f.write("".join(json.dumps(r) + "\n" for r in rows))
code, out = hook({"hook_event_name": "SessionStart", "session_id": "S3", "cwd": "/w"})
check("STALE " + rid in ctx(out), f"inactive owner -> STALE: {ctx(out)[:300]!r}")
code, out = hook({"hook_event_name": "SessionStart", "session_id": "S3b", "cwd": "/w"})
check(ctx(out) == "", f"STALE repeated within 6h: silent: {ctx(out)!r}")

code, msg = cli("keep", rid, "--why", "owner is testing the shop UI", "--for", "2h", sid="S3")
check(code == 0 and "kept until" in msg, f"keep works: {msg!r}")

# stopped -> paused with restore; VM now idle
code, msg = cli("stopped", rid, sid="S4")
check(code == 0 and "paused" in msg and "docker compose up -d" in msg, f"stopped keeps restore: {msg!r}")
code, listing = cli("list", "--all")
check("restore: cd /w/shop && docker compose up -d" in listing, f"list --all shows restore: {listing!r}")
fakes(ps=VM, docker="")
code, out = hook({"hook_event_name": "SessionStart", "session_id": "S5", "cwd": "/w/shop"})
c = ctx(out)
check("IDLE, no containers" in c and "started outside the ledger" in c and "restore: `cd /w/shop && docker compose up -d`" in c,
      f"idle VM reported + paused restore: {c!r}")
check(rl._within("/w/shop/api", "/w/shop") and not rl._within("/w", "/w/shop") and not rl._within("/w/shopping", "/w/shop"),
      "paused entries: this folder or below only, by path parts")
try:
    os.remove(env["RESOURCE_LEDGER"] + ".noticed")  # let the idle VM fire again, so the output is not empty
except FileNotFoundError:
    pass
code, out = hook({"hook_event_name": "SessionStart", "session_id": "S5c", "cwd": "/w"})
check("IDLE" in ctx(out) and "restore:" not in ctx(out), f"session in the parent folder: report, but no paused restore lines: {ctx(out)!r}")
cli("forget", rid)

# unknown container, orphan shell, server from a Claude shell: once per day; homebrew daemon never
ORPH = "15581 1 00:40:00 3312 /bin/zsh -c source /Users/x/.claude/shell-snapshots/snapshot-zsh-1.sh && eval 'docker run --rm rust:1 cargo test'\n"
SRV = ("900 1 01:00:00 3000 /bin/zsh -c source /Users/x/.claude/shell-snapshots/snapshot-zsh-2.sh && eval 'npm run dev'\n"
       "901 900 01:00:00 50000 node /w/app/node_modules/.bin/vite\n"
       "950 1 2-00:00:00 9000 /opt/homebrew/opt/redis/bin/redis-server 127.0.0.1:6379\n")
fakes(ps=VM + ORPH + SRV, docker="ffff\tother-redis\tother\t/w/other\tUp 3 days\tredis:7\n",
      lsof="p901\nn127.0.0.1:5173\np950\nn127.0.0.1:6379\n")
code, out = hook({"hook_event_name": "SessionStart", "session_id": "S7", "cwd": "/w"})
c = ctx(out)
check("other-redis" in c and "orphaned Claude shell pid 15581" in c and "server pid 901" in c and "950" not in c,
      f"unknown things reported, homebrew daemon not: {c!r}")
code, out = hook({"hook_event_name": "SessionStart", "session_id": "S8", "cwd": "/w"})
check(ctx(out) == "", f"same unknown things within a day: silent: {ctx(out)!r}")
code, msg = cli("scan")
check("other-redis" in msg, "CLI scan always shows everything")

# a background server launched by a session: pids recorded, claimed (not reported as unknown), stop is kill <pid>
SRV2 = ("700 699 00:00:03 3000 /bin/zsh -c source /Users/x/.claude/shell-snapshots/snapshot-zsh-3.sh && eval 'npm run dev -- --port 5174'\n"
        "701 700 00:00:02 9000 npm run dev -- --port 5174\n"
        "702 701 00:00:02 50000 node /w/app/node_modules/.bin/vite --port 5174\n"
        "800 1 05:00:00 9000 npm run dev -- --port 5174\n"  # an older identical one: someone else's
        "699 1 01:00:00 9000 /Applications/Claude.app/claude-code/claude --output-format stream-json\n"
        "599 1 01:00:00 9000 /Applications/Claude.app/claude-code/claude --output-format stream-json\n"
        "601 599 00:01:00 3000 npm run dev -- --port 5174\n")  # another session's, started a minute ago
fakes(ps=SRV2, lsof="p702\nn127.0.0.1:5174\n")
env["CLAUDE_PID"] = "699"
bash("S10", "npm run dev -- --port 5174", bg=True, tr=tr_new)
del env["CLAUDE_PID"]
code, listing = cli("list")
check("stop: kill 700 701 702" in listing and "800" not in listing and "601" not in listing,
      f"pids of this session's fresh launch only: {listing!r}")
code, out = hook({"hook_event_name": "Stop", "session_id": "S10", "stop_hook_active": True})
check(out == "", "stop_hook_active: no block")
code, out = hook({"hook_event_name": "Stop", "session_id": "S10"})
check(out == "", "fresh run_in_background server: Stop not blocked (the harness tracks it)")
code, msg = cli("scan")
check("server pid 702" not in msg, f"claimed server is not reported as unknown: {msg!r}")
# pid reused by another program later: not alive
fakes(ps="700 1 00:01:00 100 /usr/bin/other\n")
hook({"hook_event_name": "Stop", "session_id": "S10"})
code, listing = cli("list")
check("kill 700" not in listing, f"pid reuse with a different start time: entry gone: {listing!r}")

# starting what already runs is not this session's launch
fakes(ps=VM, docker=DC)
before = len(ids())
bash("S12", "colima start", tr=tr_new, stdout="")
hook({"hook_event_name": "PostToolUse", "tool_name": "Bash", "session_id": "S12", "transcript_path": tr_new, "cwd": "/w/shop",
      "tool_input": {"command": "docker compose up -d"},
      "tool_response": {"stdout": "", "stderr": " Container shop-db-1  Running\n"}})
check(len(ids()) == before + 1, f"compose already running: not recorded; colima start recorded: {ids()}")
hook({"hook_event_name": "PostToolUse", "tool_name": "Bash", "session_id": "S12", "transcript_path": tr_new, "cwd": "/w",
      "tool_input": {"command": "colima start -p two"}, "tool_response": {"stdout": "", "stderr": "colima [profile=two] is already running"}})
check(len(ids()) == before + 1, "colima already running: not recorded")
for i in ids()[before:]:
    cli("forget", i)

# a background job that already finished: not recorded at all
fakes(ps="")
before = len(ids())
bash("S9", "npm run build", bg=True, tr=tr_new)
check(len(ids()) == before, "finished background job: no record")

# add: adopted, kept, not stale, needs --why
fakes(ps=VM, docker="ffff\tother-redis\tother\t/w/other\tUp 3 days\tredis:7\n")
code, msg = cli("add", "--kind", "compose", "--check-compose", "other", "--stop", "docker compose -p other stop",
                "--restore", "cd /w/other && docker compose up -d")
check(code != 0, "add without --why is refused")
code, rid2 = cli("add", "--kind", "compose", "--check-compose", "other", "--stop", "docker compose -p other stop",
                 "--restore", "cd /w/other && docker compose up -d", "--why", "owner uses it daily", "--for", "2d")
code, out = hook({"hook_event_name": "Stop", "session_id": "S1"})
code, msg = cli("scan")
check(code == 0 and "kept " + rid2.strip() in msg and "- STALE" not in msg, f"adopted entry is kept, not stale: {msg!r}")

# UserPromptSubmit throttle (SessionStart above touched it, so reset first) and garbage input
os.remove(env["RESOURCE_LEDGER"] + ".lastscan")
os.remove(env["RESOURCE_LEDGER"] + ".noticed")
fakes(ps=VM, docker="")
code, out = hook({"hook_event_name": "UserPromptSubmit", "session_id": "S11", "cwd": "/w", "prompt": "hi"})
check("IDLE, no containers" in ctx(out), f"first UserPromptSubmit scans: {ctx(out)!r}")
os.remove(env["RESOURCE_LEDGER"] + ".noticed")
code, out = hook({"hook_event_name": "UserPromptSubmit", "session_id": "S11", "cwd": "/w", "prompt": "hi"})
check(out == "", "second UserPromptSubmit within the throttle: silent")
for bad in ("", "not json", "[]", '{"hook_event_name":"PostToolUse","tool_name":"Bash","tool_input":{"command":5}}',
            '{"hook_event_name":"Stop"}'):
    p = subprocess.run([HOOK], input=bad, capture_output=True, text=True, env=env)
    check(p.returncode == 0 and p.stdout == "", f"bad input {bad!r}: silent exit 0")

# removed on the owner's word (2026-11-30): no swap or Docker-waste reports, so no top / docker df probes
for n, v in (("swap.txt", "total = 7168.00M  used = 5761.06M  free = 1406.94M"),
             ("df.txt", '{"Reclaimable":"24.17GB (89%)","Type":"Local Volumes"}\n')):
    with open(os.path.join(fake, n), "w") as f:
        f.write(v)
try:
    os.remove(env["RESOURCE_LEDGER"] + ".noticed")
except FileNotFoundError:
    pass
fakes(ps="", docker="")
code, out = hook({"hook_event_name": "SessionStart", "session_id": "S20", "cwd": "/w"})
check(ctx(out) == "", f"full swap and Docker waste alone: silent: {ctx(out)!r}")

# Orphaned Playwright headless browsers are terminated by the scan only when they are forgotten (owner 2027-01-01):
# the session that started them is gone or quiet for 2+ hours; with an unknown starter, older than 2 hours.
# The owner's own Chrome, live clients, helpers and fresh orphans are left alone. Fake process table, no real kill.
PROF = "--user-data-dir=/var/folders/tp/x/T/playwright_chromiumdev_profile-Th1pE4"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
HELPER = "/Applications/Google Chrome.app/Contents/Frameworks/Helpers/Google Chrome Helper.app/Contents/MacOS/Google Chrome Helper"
HL = f"{CHROME} --disable-field-trial-config --headless {PROF} --remote-debugging-pipe about:blank"
killed = os.path.join(fake, "killed.txt")
home = os.path.join(tmp, "home")
SID = {k: f"{i:08d}-0000-4000-8000-000000000000" for i, k in enumerate(("live", "quiet", "busy_agents", "no_transcript", "me", "day_old"), 1)}


def session_file(name, age_s, sub_age_s=None):
    d = os.path.join(home, ".claude", "projects", "-w")
    os.makedirs(d, exist_ok=True)
    f = os.path.join(d, SID[name] + ".jsonl")
    open(f, "w").close()
    os.utime(f, (time.time() - age_s,) * 2)
    if sub_age_s is not None:
        os.makedirs(os.path.join(d, SID[name], "subagents"), exist_ok=True)
        g = os.path.join(d, SID[name], "subagents", "agent-1.jsonl")
        open(g, "w").close()
        os.utime(g, (time.time() - sub_age_s,) * 2)


session_file("live", 60); session_file("quiet", 3 * 3600); session_file("busy_agents", 3 * 3600, 30); session_file("me", 3 * 3600); session_file("day_old", 30 * 3600)


def fake_env(**by_pid):
    with open(os.path.join(fake, "env.txt"), "w") as f:
        for pid, text in by_pid.items():
            f.write(f"{pid[1:]} {text}\n")


def reap(ps, sid="S21", **by_pid):
    """(pids the scan signalled, its message) for a fake process table and fake process environments."""
    if os.path.exists(killed):
        os.remove(killed)
    fakes(ps=ps, docker="")
    fake_env(**by_pid)
    old = env.get("HOME")
    env["HOME"] = home
    try:
        out = hook({"hook_event_name": "SessionStart", "session_id": sid, "cwd": "/w"})[1]
    finally:
        env["HOME"] = old
    return (open(killed).read().split() if os.path.exists(killed) else []), ctx(out)


def of(name, more=""):
    return f"HOME=/Users/x CLAUDECODE=1 CLAUDE_CODE_SESSION_ID={SID[name]} {more}"


got, c = reap(f"9001 1 03:11:00 16016 {HL}\n"
              f"9002 777 05:00:00 16016 {HL}\n"
              f"9003 1 03:11:00 9000 {HELPER} --type=renderer --headless {PROF}\n"
              f"9004 1 00:30 16016 {HL}\n"
              f"9005 1 03-01:00:00 300000 {CHROME} --user-data-dir=/Users/x/Library/Application Support/Google/Chrome\n"
              f"9006 1 02:20:00 12000 /Users/x/Library/Caches/ms-playwright/chromium_headless_shell-1255/chrome-mac/headless_shell --headless {PROF.replace('Th1pE4', 'Ab12Cd')} --remote-debugging-pipe\n"
              f"9007 1 05:00:00 12000 {CHROME} {PROF.replace('Th1pE4', 'Headful')} --remote-debugging-pipe about:blank\n")
check(got == ["9001", "9006"], f"unknown starter, parent dead, 2+ h: reaped; live/helper/fresh/owner/headful left: {got}")
check(c.startswith("Terminated 2 orphaned headless browser") and "Per CLAUDE.md" not in c, f"reap-only notice is one line: {c!r}")
got, c = reap(f"9001 1 01:50:00 16016 {HL}\n")
check(got == [] and c == "", f"unknown starter, under 2 h: left and not mentioned: {got} {c!r}")
got, c = reap(f"9001 1 05:00:00 16016 {HL}\n", p9001=of("live"))
check(got == [] and c == "", f"the starting session is active: left and not mentioned, however old: {got} {c!r}")
got, c = reap(f"9001 1 13:11 16016 {HL}\n", p9001=of("quiet"))
check(got == ["9001"], f"the starting session is quiet for 3 h: reaped: {got}")
got, c = reap(f"9001 1 05:00:00 16016 {HL}\n", p9001=of("busy_agents"))
check(got == [], f"the session's subagent is working: left: {got}")
got, c = reap(f"9001 1 05:00:00 16016 {HL}\n", sid=SID["me"], p9001=of("me"))
check(got == [], f"this session's own browser after a resume (old transcript): left: {got}")
got, c = reap(f"9001 1 01:00:00 16016 {HL}\n9011 1 05:00:00 16016 {HL}\n", p9001=of("no_transcript"), p9011=of("no_transcript"))
check(got == ["9011"], f"a session id with no transcript is an unknown starter: only past 2 h: {got}")
got, c = reap(f"9001 1 00:20:00 16016 {HL}\n699 1 05:00:00 9000 /Applications/Claude.app/x/claude --output-format stream-json\n",
              p9001=of("quiet", "CLAUDE_CODE_MESSAGING_SOCKET=/tmp/cc-socks/699.sock"))
check(got == [], f"young browser of a running Claude process whose session id changed (/clear): left: {got}")
got, c = reap(f"9001 1 03:00:00 16016 {HL}\n699 1 05:00:00 9000 /Applications/Claude.app/x/claude --output-format stream-json\n",
              p9001=of("quiet", "CLAUDE_PID=699"))
check(got == [], f"open session quiet for 3 h (it waits for an answer or a long job): left: {got}")
got, c = reap(f"9001 1 31:00:00 16016 {HL}\n699 1 40:00:00 9000 /Users/x/Library/Application Support/Claude/a/claude --args-from-env\n",
              p9001=of("day_old", "CLAUDE_PID=699"))
check(got == ["9001"], f"open session silent for over a day: reaped: {got}")
got, c = reap(f"9001 1 03:00:00 16016 {HL}\n699 1 05:00:00 9000 /Users/x/Library/Application Support/Claude/a/claude --args-from-env\n",
              p9001=of("quiet", "CLAUDE_PID=699"))
check(got == [], f"the same for a desktop-app session: left: {got}")
# the ledger knows the starter even when the environment does not
def ledger_row(rid, pid, age_s, transcript):
    with open(env["RESOURCE_LEDGER"], "a") as f:
        f.write(json.dumps({"ev": "launch", "id": rid, "kind": "process", "cmd": "node shot.js", "cwd": "/w", "session": "SX", "transcript": transcript,
                            "check": {"pids": [[pid, time.time() - age_s]]}, "stop": f"kill {pid}", "restore": "x", "t": time.time() - age_s}) + "\n")
ledger_row("r-hl1", 9021, 3 * 3600, tr_new)
got, c = reap(f"9021 1 03:00:00 16016 {HL}\n")
check(got == [], f"ledger: owner session active: left: {got}")
ledger_row("r-hl2", 9022, 3 * 3600, tr_old)
cli("keep", "r-hl2", "--why", "long soak", "--for", "2h", sid="SX")
got, c = reap(f"9022 1 03:00:00 16016 {HL}\n")
check(got == [], f"ledger: kept: left: {got}")
cli("forget", "r-hl1"); cli("forget", "r-hl2")

# Other leftovers are only reported, each marked so that a live session's or the owner's own process is not stopped.
SNAP = "/bin/zsh -c source /Users/x/.claude/shell-snapshots/snapshot-zsh-9.sh && eval 'node job.js'"
got, c = reap(f"9101 1 03:00:00 3312 {SNAP} a\n9102 1 03:00:00 3312 {SNAP} b\n9103 1 01:00:00 3312 {SNAP} c\n"
              "9104 1 05:00:00 3312 node /Users/x/blog/server.js\n"
              "9105 1 05:00:00 3312 python3 -c from multiprocessing.spawn import spawn_main; spawn_main(1)\n",
              p9101=of("quiet"), p9102=of("live"), p9104="HOME=/Users/x TERM_PROGRAM=Apple_Terminal", p9105=of("live"))
by = {pid: next((l for l in c.splitlines() if pid in l), "") for pid in ("9101", "9102", "9103", "9104", "9105")}
check(got == [], "only headless browsers are stopped by the hook itself")
check("FORGOTTEN" in by["9101"], f"shell of a quiet session: FORGOTTEN: {by['9101']!r}")
check(by["9102"] and "FORGOTTEN" not in by["9102"], f"shell of a live session: not marked: {by['9102']!r}")
check(by["9103"] and "FORGOTTEN" not in by["9103"], f"unknown starter, 1 h: not marked: {by['9103']!r}")
check("FORGOTTEN" not in by["9104"], f"the owner's own server: not marked: {by['9104']!r}")
check("FORGOTTEN" not in by["9105"], f"pool worker of a live session: not marked: {by['9105']!r}")
last = c.splitlines()[-1]
check("Never remove" not in last and "after the owner's yes" not in last and "FORGOTTEN" in last and "only name" in last and len(last) < 620,
      f"closing note: forgotten leftovers stopped and reported, the owner's programs only named, short: {len(last)} {last!r}")
fake_env()
fakes(ps="9104 1 05:00:00 3312 node /Users/x/blog/server.js\n", lsof="p9104\nn127.0.0.1:4000\n")
fake_env(p9104="HOME=/Users/x TERM_PROGRAM=Apple_Terminal")
c = cli("scan")[1]
check("server pid 9104" in c and "FORGOTTEN" not in next(l for l in c.splitlines() if "9104" in l), f"the owner's server is named, not marked: {c!r}")
fake_env()
fakes(ps="", docker="", lsof="")

# The real environment read and the real signal, on children this test starts itself; the process table is cut down to them.
import signal
def orphan_child(name):
    code = ("import os,sys,subprocess\n"
            "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)','--headless',sys.argv[1]],start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\nprint(p.pid)")
    e = dict(os.environ, HOME=home, CLAUDECODE="1", CLAUDE_CODE_SESSION_ID=SID[name])
    e.pop("CLAUDE_PID", None); e.pop("CLAUDE_CODE_MESSAGING_SOCKET", None)
    return int(subprocess.run([sys.executable, "-c", code, PROF], capture_output=True, text=True, env=e).stdout)
kids = {n: orphan_child(n) for n in ("quiet", "live")}
saved = {k: os.environ.get(k) for k in ("HOME", "RESOURCE_FAKE_DIR")}
os.environ["HOME"] = home; os.environ.pop("RESOURCE_FAKE_DIR", None)
try:
    probe = rl.Probe()
    probe._ps = [dict(p, age=300) for p in rl.Probe().ps() if p["pid"] in kids.values()]
    check(len(probe._ps) == 2 and all(p["ppid"] == 1 for p in probe._ps), f"both test children are orphans: {probe._ps}")
    done = [p["pid"] for p in rl.reap_headless(probe, {}, time.time())]
    check(done == [kids["quiet"]], f"real processes: only the quiet session's child is signalled: {done} of {kids}")
finally:
    for k, v in saved.items():
        os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    for pid in kids.values():
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass

# ---- shared Docker VM: keep expiry re-reminds, foreign containers hold the VM reminder, users are recorded ----
import datetime as _dt
tr_a = os.path.join(tmp, "a.jsonl"); open(tr_a, "w").close()
tr_b = os.path.join(tmp, "b.jsonl"); open(tr_b, "w").close()
def age(path, seconds):
    os.utime(path, (time.time() - seconds, time.time() - seconds))
def stop(sid):
    return hook({"hook_event_name": "Stop", "session_id": sid})[1]
FOREIGN = "fff111\tpriceless_cohen\t\t\tUp 2 minutes\trust:1-bookworm\n"

fakes(ps=VM, docker="")
# gap 1: a keep that ran out earns one more reminder
env["RESOURCE_LEDGER"] = os.path.join(tmp, "state", "vm1.jsonl")
bash("A", "colima start --memory 6 > /tmp/c.log 2>&1", tr=tr_a)
vm_id = ids()[-1]
out = stop("A")
check('"block"' in out and vm_id in out and "docker ps" in out, f"VM launcher reminded, with the docker ps note: {out[:300]}")
cli("keep", vm_id, "--why", "tests", "--until", _dt.datetime.fromtimestamp(time.time() + 1.5).isoformat(), sid="A")
check(stop("A") == "", "keep still valid: silent")
time.sleep(2)
out = stop("A")
check('"block"' in out and vm_id in out, f"keep ran out: reminded again: {out[:200]}")
check(stop("A") == "", "after the second reminder: silent again")
cli("keep", vm_id, "--why", "more", "--until", _dt.datetime.fromtimestamp(time.time() + 1.5).isoformat(), sid="A")
time.sleep(2)
check('"block"' in stop("A"), "second keep ran out: reminded again")

# gap 2: a container that is not this session's own holds the VM reminder without using it up
env["RESOURCE_LEDGER"] = os.path.join(tmp, "state", "vm2.jsonl")
fakes(ps=VM, docker=FOREIGN)
bash("A", "colima start", tr=tr_a)
vm_id = ids()[-1]
check(stop("A") == "", "foreign container runs in the VM: no reminder to stop it")
fakes(ps=VM, docker="FAIL")
check(stop("A") == "", "docker CLI failed: no reminder")
fakes(ps=VM, docker="")
out = stop("A")
check('"block"' in out and vm_id in out, f"container gone: reminder comes now (was not used up): {out[:200]}")
# own compose project in the VM does not hold the reminder; both are listed
env["RESOURCE_LEDGER"] = os.path.join(tmp, "state", "vm2b.jsonl")
fakes(ps=VM, docker="")
bash("A", "colima start", tr=tr_a)
fakes(ps=VM, docker=DC)
bash("A", "docker compose up -d", cwd="/w/shop", tr=tr_a)
out = stop("A")
check('"block"' in out and "colima stop" in out and "docker compose -p shopx stop" in out,
      f"own compose only: VM and compose both reminded: {out[:300]}")
env["RESOURCE_LEDGER"] = os.path.join(tmp, "state", "vm2c.jsonl")
fakes(ps=VM, docker="")
bash("A", "colima start", tr=tr_a)
fakes(ps=VM, docker=DC)
bash("A", "docker compose up -d", cwd="/w/shop", tr=tr_a)
cid = [i for i in ids() if i != ids()[0]][0]
cli("keep", cid, "--why", "db for the owner", "--for", "24h", sid="A")
out = stop("A")
check("colima stop" not in out, f"own compose kept: VM not offered for stopping: {out[:300]}")

# gap 3: a session that only used the running VM is a user: reminded, counted as active, not as owner
env["RESOURCE_LEDGER"] = os.path.join(tmp, "state", "vm3.jsonl")
fakes(ps=VM, docker="")
bash("A", "colima start", tr=tr_a)
vm_id = ids()[-1]
cli("keep", vm_id, "--why", "A tests", "--for", "4h", sid="A")
for sid, cmd in (("B", "cd /w/mono && scripts/test-linux.sh --quiet"), ("C", "git commit -m 'docker compose up -d'"),
                 ("D", "ssh box docker ps"), ("E", "bash -c 'docker run --rm alpine true'"), ("I", "docker ps -a"), ("J", "colima list"), ("F", "colima start 2>&1"),
                 ("G", "cat <<'X'\ndocker ps\nX"), ("H", "bash scripts/test-linux.sh")):
    bash(sid, cmd, tr=tr_b, stdout="colima is already running" if sid == "F" else "")
os.environ["RESOURCE_LEDGER"] = env["RESOURCE_LEDGER"]
users = set(rl.load()[vm_id].get("users") or {})
for cmd, want in (("docker ps -a", False), ("colima list", False), ("colima status 2>&1", False), ("docker volume ls", False),
                  ("docker compose ps", False), ("docker inspect -f '{{.Name}}' x", False), ("docker system df -v", False),
                  ("colima stop", False), ("docker run --rm alpine true", True), ("docker compose up -d", True),
                  ("docker compose -f a.yml up -d", True), ("docker exec pg psql -c 1", True), ("colima ssh -- df -h", True),
                  ("timeout 900 docker run --rm rust cargo test", True), ("docker volume rm x", False),
                  ("docker compose -f ci.yml ps", False), ("docker compose -p x logs -f", False),
                  ("docker compose -f a.yml config", False), ("docker --context colima ps", False),
                  ("docker -H unix:///x ps", False), ("docker stop foo", False), ("docker compose down", False),
                  ("docker image prune -f", False), ("docker pull rust:1", False), ("lima ls", False),
                  ("lima uname -a", True), ("DOCKER_HOST=ssh://box docker run x", False),
                  ("docker --context remote run x", False), ("docker --context=colima run x", True),
                  ("docker compose -f a.yml -p x up -d", True), ("docker compose --file=a.yml run --rm t", True)):
    check(rl.uses_docker(cmd) == want, f"uses_docker({cmd!r}) == {want}")
check(users == {"B", "E", "F", "H"}, f"users: docker/colima/test-linux.sh runs only, not text or ssh: {sorted(users)}")
check(len(ids()) == 1, f"colima start on a running VM is a use, not a second launch: {ids()}")
check(stop("B") == "", "user B: VM kept by A: silent")
cli("keep", vm_id, "--why", "x", "--until", _dt.datetime.fromtimestamp(time.time() + 1).isoformat(), sid="A")
time.sleep(1.5)
age(tr_a, 20 * 60); age(tr_b, 20 * 60)  # the others quiet past OTHERS_ACTIVE_S
out = stop("B")
check('"block"' in out and vm_id in out and "by another session" in out, f"keep ran out: user B reminded: {out[:300]}")
fakes(ps=VM, docker=FOREIGN)
check(stop("E") == "", "user E: a container runs: held")
check(stop("C") == "", "C only wrote text about docker: never reminded")
fakes(ps=VM, docker="")
# A (owner) active: user E is held
age(tr_a, 60); age(tr_b, 60)
check(stop("E") == "", "owner A active within 10 min: user E held (A may be between test runs)")
age(tr_a, 20 * 60); age(tr_b, 20 * 60)
out = stop("E")
check('"block"' in out and vm_id in out, f"everyone else quiet 20 min, VM empty: user E reminded: {out[:200]}")
# scan: the VM is not STALE while any user is active; STALE once all are quiet
age(tr_a, 3 * 3600); age(tr_b, 60)
fakes(ps=VM, docker="")
code, msg = cli("scan", sid="Z")
check(f"STALE {vm_id}" not in msg, f"owner quiet, a user active: not STALE: {msg!r}")
age(tr_b, 40 * 60)
code, msg = cli("scan", sid="Z")
check(f"STALE {vm_id}" in msg, f"keep ran out, VM empty, everyone quiet 40 min: STALE: {msg!r}")
fakes(ps=VM, docker=FOREIGN)
code, msg = cli("scan", sid="Z")
check(f"STALE {vm_id}" not in msg, f"a container runs: the 2 h rule applies, not STALE yet: {msg!r}")
age(tr_b, 3 * 3600)
code, msg = cli("scan", sid="Z")
check(f"STALE {vm_id}" in msg, f"everyone quiet 3 h: STALE even with a container: {msg!r}")
# a never-kept VM: 40 min quiet is not enough (short window is only for a keep that ran out)
env["RESOURCE_LEDGER"] = os.path.join(tmp, "state", "vm4.jsonl")
os.environ["RESOURCE_LEDGER"] = env["RESOURCE_LEDGER"]
fakes(ps=VM, docker="")
open(tr_a, "w").close()
bash("A", "colima start", tr=tr_a)
age(tr_a, 40 * 60)
code, msg = cli("scan", sid="Z")
check("- STALE" not in msg, f"no keep, quiet 40 min: not STALE yet: {msg!r}")
fakes(ps="", docker="")

check(rl.parse_etime("03-19:49:26") == 3 * 86400 + 19 * 3600 + 49 * 60 + 26 and rl.parse_etime("05:24") == 324, "etime parse")
for cmd, want in (("/Users/x/Library/Application Support/Claude/claude-code/a/claude.app/Contents/MacOS/claude --args-from-env", True),
                  ("claude -p hi", True), ("/Applications/Claude.app/Contents/MacOS/Claude", False),
                  ("node /Users/x/Library/Application Support/Claude/claude", False)):
    check(rl.Probe.is_claude(cmd) is want if hasattr(rl, "Probe") else False, f"claude session process: {cmd}")
print(f"resource-ledger: {count} cases, {failures} failures")
sys.exit(1 if failures else 0)
