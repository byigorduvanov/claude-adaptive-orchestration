#!/usr/bin/env python3
"""Runs skills/setup-self-improve/scripts/inventory.py on a fake HOME. Usage: python3 tests/test_inventory.py"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "setup-self-improve", "scripts", "inventory.py")
failures = checks = 0


def check(ok, what):
    global failures, checks
    checks += 1
    if not ok:
        failures += 1
        print("FAIL", what)


home = tempfile.mkdtemp()
today = dt.date.today()
day = lambda n: (today + dt.timedelta(days=n)).isoformat()


def put(path, text, mode=0o644):
    p = os.path.join(home, path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w", encoding="utf-8").write(text)
    os.chmod(p, mode)


def run(*a):
    r = subprocess.run([sys.executable, SCRIPT, *a], capture_output=True, text=True, env=dict(os.environ, HOME=home))
    check(r.returncode == 0, f"exit {r.returncode} {r.stderr[-300:]}")
    return r.stdout


def setup():
    run("--out", os.path.join(home, "out"))
    return open(os.path.join(home, "out", "setup.md"), encoding="utf-8").read(), open(os.path.join(home, "out", "setup-batches.txt"), encoding="utf-8").read()


put(".claude/CLAUDE.md", f"# Rules\nFreeze deploys until {day(5)}\nOld limit until {day(-90)}\n")
put("work/app/CLAUDE.md", "# App\n")
put("work/app/.claude/worktrees/x/CLAUDE.md", "# copy\n")
put("work/app-copy/CLAUDE.md", "# App\n")
put("work/app/.claude/skills/ship/SKILL.md", f"---\nname: ship\nexpires: {day(-2)}\n---\n")
put(".claude/scheduled-tasks/weekly/SKILL.md", "run\n")
put(".claude/projects/-w-app/memory/note.md", f"---\n  expires: {day(60)}\n---\n")
put(".claude/hooks/good.py", "import helper_lib\n", 0o755)
put(".claude/hooks/helper_lib.py", "x = 1\n")
put(".claude/hooks/off.py", "x = 1\n", 0o644)
put(".claude/hooks/orphan.py", "x = 1\n", 0o755)
put(".claude/hooks/via_python.py", "x = 1\n", 0o644)
put(".claude/settings.json", json.dumps({"hooks": {"Stop": [{"hooks": [
    {"command": f"{home}/.claude/hooks/good.py"}, {"command": f"{home}/.claude/hooks/off.py"}, {"command": f"{home}/.claude/hooks/gone.py"},
    {"command": f"f={home}/.claude/hooks/via_python.py; python3 \"$f\""}]}]}}))
put("work/.plans/a.md", "Edits ~/.claude/hooks/x.py\nOPEN: rule 4, waiting for the owner\n")
put("work/.plans/b.md", "A trading plan. OPEN: buy\n")

md, batches = setup()
check("NEW     .claude/CLAUDE.md" in md and "NEW     work/app/.claude/skills/ship/SKILL.md" in md, "rules and project skills listed as NEW")
check("worktrees" not in md, "worktree copies skipped")
check("work/app-copy/CLAUDE.md" in md and batches.count("CLAUDE.md") == 2, "an identical file in another checkout is listed but read once")
check("scheduled-tasks" in md and "scheduled-tasks" not in batches, "scheduled tasks listed, not batched")
faults = md.split("## Hook wiring faults")[1].split("## Temporary")[0]
check("off.py" in faults and "gone.py" in faults and "orphan.py" in faults, f"not executable, missing and unregistered hooks found: {faults}")
check("good.py" not in faults and "helper_lib" not in faults and "via_python" not in faults, f"working hooks are not faults: {faults}")
temp = md.split("## Temporary")[1].split("## Plans")[0]
check("PAST 2 d" in temp and "in 5 d" in temp and day(-90) not in temp and day(60) not in temp, f"past and near dates only: {temp}")
plans = md.split("## Plans")[1]
check("a.md" in plans and "waiting for the owner" in plans and "b.md" not in plans, f"open points of setup plans only: {plans}")
run("--mark", ".claude/CLAUDE.md", "work/app/CLAUDE.md")
run("--date", day(-40), "--mark", "work/app/.claude/skills/ship/SKILL.md")
put("work/app/CLAUDE.md", "# App v2\n")
md, batches = setup()
check("ok      .claude/CLAUDE.md" in md and "CHANGED work/app/CLAUDE.md" in md and "DUE     work/app/.claude/skills/ship/SKILL.md" in md, "marked file ok, edited one CHANGED, one read 40 days ago DUE")
check(" .claude/CLAUDE.md" not in batches and "work/app/CLAUDE.md" in batches, "only what must be read is batched")
print(f"inventory: {checks} checks, {failures} failed")
sys.exit(1 if failures else 0)
