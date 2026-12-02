#!/usr/bin/env python3
"""Tests for hooks/heavy-wrap.py + bin/heavy with a fake pmset (no root, no real Low Power Mode change).

Run: python3 tests/test_heavy_wrap.py   (uses the copies in this repo; HEAVY_HOOK / HEAVY_BIN override)
Ends with "<n> failures". macOS only (ps -o lstart, zsh).
"""
import json
import os
import subprocess
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.environ.get("HEAVY_HOOK", os.path.join(ROOT, "hooks", "heavy-wrap.py"))
HEAVY = os.environ.get("HEAVY_BIN", os.path.join(ROOT, "bin", "heavy"))

T = tempfile.mkdtemp(prefix="heavytest.")
FAKE = os.path.join(T, "pmset")
with open(FAKE, "w") as f:
    f.write("""#!/bin/bash
D=${FAKE_DIR:?}
if [ "$1" = "-g" ]; then printf 'Battery Power:\\n lowpowermode         %s\\nAC Power:\\n lowpowermode         %s\\n' "$(cat $D/b)" "$(cat $D/c)"; exit 0; fi
case "$1" in -a) echo $3>$D/b; echo $3>$D/c;; -b) echo $3>$D/b;; -c) echo $3>$D/c;; esac
""")
os.chmod(FAKE, 0o755)
ENV = dict(os.environ, FAKE_DIR=T, HEAVY_PMSET=FAKE, HEAVY_SUDO="", HEAVY_STATE_DIR=os.path.join(T, "state"))
fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f": got {got!r} want {want!r}"))


def lpm(b=None, c=None):
    if b is not None:
        open(os.path.join(T, "b"), "w").write(f"{b}\n")
        open(os.path.join(T, "c"), "w").write(f"{c}\n")
    return open(os.path.join(T, "b")).read().strip() + " " + open(os.path.join(T, "c")).read().strip()


def hook(cmd):
    out = subprocess.run([HOOK], input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "x"}}),
                         capture_output=True, text=True, env=ENV).stdout
    return json.loads(out)["hookSpecificOutput"]["updatedInput"]["command"] if out.strip() else None


def sh(script, **kw):
    return subprocess.run(["zsh", "-c", script], capture_output=True, text=True, env=ENV, **kw)


# --- which commands are heavy
lpm(1, 1)
YES = ["cargo build --release", "cd monolith_rust && scripts/test-linux.sh", "~/sdk/go1.27.1/bin/go test ./...",
       "cd x && PATH=$PATH:/go/bin go build ./... && go vet ./...", "pnpm build", "pnpm install", "docker compose up -d",
       "docker compose -f ci.yml run tests", "python3 scripts/run_backtest.py --days 30", "python3 -m pytest tests/",
       "make test", "make", "timeout 600 cargo test -p foo", "cargo +nightly build", "npx tsc --noEmit",
       "uv run python sweep_exits.py", "RUSTFLAGS=-g cargo b", "git pull && cargo build 2>&1 | tail -5",
       "python3 - <<'EOF'\nprint(1)\nEOF\ncargo test", "make build | grep -n error", "cat <<<x && cargo build"]
NO = ["git status", 'echo "cargo build"', "ssh box 'cd x && cargo build'", "grep -rn 'go test' .", "cat Makefile",
      "gh pr view 5", "python3 -c 'print(1)'", "pmset -g custom", "go version", "cargo fmt", "heavy cargo build",
      "python3 tools/fetch_data.py", 'git commit -m "wip; make it work"', 'echo "a && cargo build"',
      "git commit -F - <<'EOF'\nMake X faster\nGo test later\ncargo build fix\nEOF",
      "python3 - <<'EOF'\n# cd /x && cargo test\nEOF", "docker compose logs -f", "docker compose ps", "make -n deploy",
      "./make-release.sh", "go run ./cmd/tool", "Make test", "cargo build \\", "cargo build &",
      "docker compose ps | grep up", "docker compose logs -f web; echo build"]
bad = [c for c in YES if not (hook(c) or "").count("--begin $$\n" + c + "\n__heavy_rc=$?")]
bad += [c for c in NO if hook(c) is not None]
check(f"hook table {len(YES)} heavy / {len(NO)} not", bad, [])
lpm(0, 0)
check("LPM off, no job: command untouched", hook("cargo build"), None)


def wrapped(cmd):
    lpm_now = lpm()
    lpm(1, 1)
    w = hook(cmd)
    lpm(*lpm_now.split())
    return w.replace(w.split(" --begin", 1)[0], HEAVY)  # point at the copy under test


# --- wrapper behaviour
lpm(1, 0)
r = sh(f"{HEAVY} -c 'echo $(cat $FAKE_DIR/b)$(cat $FAKE_DIR/c); exit 7'")
check("manual -c: off inside, rc kept, per-profile restore", (r.stdout.strip(), r.returncode, lpm()), ("00", 7, "1 0"))

lpm(1, 1)
r = sh(wrapped("cd /tmp && cargo build 2>/dev/null; echo in:$(cat $FAKE_DIR/b); false") + "\npwd")
check("rewritten command: same shell (cd carries), LPM off inside, restored", (r.stdout.split(), lpm()), (["in:0", "/tmp"], "1 1"))

lpm(1, 1)
r = sh(wrapped("cargo build 2>/dev/null; exit 3"))
time.sleep(3.5)
check("exit inside: rc kept, watcher restores", (r.returncode, lpm()), (3, "1 1"))

lpm(1, 1)
a = subprocess.Popen(["zsh", "-c", wrapped("cargo build 2>/dev/null; sleep 2")], env=ENV)
time.sleep(0.5)
sh(wrapped("go test 2>/dev/null; sleep 0.3"))
mid = lpm()
a.wait()
check("two sessions overlap: off until the last ends", (mid, lpm()), ("0 0", "1 1"))

lpm(1, 1)
a = subprocess.Popen([HEAVY, "sleep", "30"], env=ENV)
time.sleep(0.5)
a.kill()
a.wait()  # reap: an unreaped zombie still answers kill -0 (the Bash tool's parent reaps in real use)
time.sleep(3.5)
check("SIGKILL: watcher restores", lpm(), "1 1")

lpm(0, 0)
sh(f"{HEAVY} true")
check("LPM off at start: untouched, no state left", (lpm(), os.path.exists(os.path.join(T, "state", "saved"))), ("0 0", False))

lpm(1, 1)
r = subprocess.run([HEAVY, "echo", "ran"], capture_output=True, text=True, env=dict(ENV, HEAVY_SUDO="false"))
check("no sudo rights: job runs, nothing changed", (r.stdout.strip(), r.returncode, lpm()), ("ran", 0, "1 1"))

ro = os.path.join(T, "ro")
os.mkdir(ro, 0o500)
r = subprocess.run([HEAVY, "echo", "ran"], capture_output=True, text=True, timeout=10,
                   env=dict(ENV, HEAVY_STATE_DIR=os.path.join(ro, "s")))
check("unwritable state dir: no hang", (r.stdout.strip(), r.returncode), ("ran", 0))

lpm(1, 1)
lock = os.path.join(T, "state", "lock")
os.makedirs(lock, exist_ok=True)
holder = subprocess.Popen(["sleep", "999"])
open(os.path.join(lock, "pid"), "w").write(str(holder.pid))
t0 = time.time()
r = subprocess.run([HEAVY, "echo", "ran"], capture_output=True, text=True, env=ENV, timeout=15)
check("busy live lock: gives up in ~5 s, job runs, LPM untouched", (r.stdout.strip(), time.time() - t0 < 10, lpm()), ("ran", True, "1 1"))  # 50 x 0.1 s + loop cost; slower in Low Power Mode
holder.kill()
open(os.path.join(lock, "pid"), "w").write("4242424")
subprocess.run([HEAVY, "true"], env=ENV)
check("stale lock of a dead pid: taken over", (lpm(), os.path.exists(lock)), ("1 1", False))

lpm(1, 1)
once = os.path.join(T, "sudo-once")
open(once, "w").write('#!/bin/bash\n[ "$2" = "-a" ] && exec "$@"; [ -f $FAKE_DIR/failed ] && exec "$@"; touch $FAKE_DIR/failed; exit 1\n')
os.chmod(once, 0o755)
subprocess.run([HEAVY, "true"], env=dict(ENV, HEAVY_SUDO=once))
after, saved = lpm(), open(os.path.join(T, "state", "saved")).read().strip()
subprocess.run([HEAVY, "--gc"], env=dict(ENV, HEAVY_SUDO=once))
check("failed restore keeps the owner setting, --gc retries", (after, saved, lpm()), ("0 1", "1 1 1", "1 1"))

lpm(1, 1)
g = subprocess.Popen(["zsh", "-c", wrapped("cargo build 2>/dev/null; sleep 60")], env=ENV, start_new_session=True)
time.sleep(0.7)
os.killpg(g.pid, 9)
g.wait()
time.sleep(3.5)
check("process-group SIGKILL of the tool shell: watcher survives and restores", lpm(), "1 1")

lpm(1, 1)
os.makedirs(lock, exist_ok=True)
old = time.time() - 120
os.utime(lock, (old, old))
t0 = time.time()
subprocess.run([HEAVY, "true"], env=ENV, timeout=15)
check("orphan lock without pid file (>30 s old): taken over at once", (lpm(), time.time() - t0 < 2), ("1 1", True))

open(os.path.join(T, "state", "saved"), "w").write("")
lpm(0, 0)
r = subprocess.run([HEAVY, "echo", "ran"], capture_output=True, text=True, env=ENV, timeout=15)
check("empty saved file: job runs, no abort", (r.stdout.strip(), r.returncode, os.path.exists(lock)), ("ran", 0, False))

lpm(1, 0)
a = subprocess.Popen([HEAVY, "sleep", "2"], env=dict(ENV, HEAVY_SUDO="false"))  # sudo not set up yet
time.sleep(0.5)
first = lpm()
subprocess.run([HEAVY, "true"], env=ENV)  # sudo works now, other hold still running
mid = lpm()
b = subprocess.Popen([HEAVY, "sleep", "0.5"], env=ENV)
time.sleep(0.2)
mid2 = lpm()
b.wait(); a.wait()  # a still has no sudo, so its restore fails and `saved` stays; the hook's next --gc retries
subprocess.run([HEAVY, "--gc"], env=ENV)
check("a failed switch is retried by the next job while another holds (live bug 12-03)", (first, mid2, lpm()), ("1 0", "0 0", "1 0"))

subprocess.run(["pkill", "-f", f"{HEAVY} --watch"], capture_output=True)
print(f"{fails} failures")
raise SystemExit(1 if fails else 0)
