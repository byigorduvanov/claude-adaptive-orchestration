#!/usr/bin/env python3
"""Everything the weekly run has to know about the setup, as one list, so nothing is judged from memory. Reads only,
except --mark. (2026-12-27, owner: "перевір чи він все бачить ... може бути таке шо він не бачит шос або не враховує
чогось нового або тимчасового".)

    python3 inventory.py --out /tmp/self-improve-<date>             write setup.md + setup-batches.txt
    python3 inventory.py --mark <file> [<file> ...]                 record files as read today (after reading them)

setup.md sections: rule files (every CLAUDE.md, contract, rules/, settings, hook, skill, agent, scheduled task, launchd
job, memory index, standing decisions) with a status:
  NEW      never read by a weekly run           CHANGED  content differs from what was read last
  DUE      read more than 35 days ago (the 12 oldest per run)    ok
then hook wiring faults, temporary items (`expires:` and "until <date>" lines, past or within 14 days) and plan files of
the window that hold open or undecided points. setup-batches.txt groups NEW / CHANGED / DUE files for readers.
State: ~/.claude/self-improve/reviewed.json  {path under ~: {"sha": ..., "date": ...}}
"""
import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import re

HOME = os.path.expanduser("~")
C = os.path.join(HOME, ".claude")
STATE = os.path.join(C, "self-improve", "reviewed.json")
SKIP = re.compile(r"/(node_modules|worktrees|archive|backups|synced|\.wt-[^/]+)/|\.bak")
DUE_DAYS, DUE_MAX, SOON, BATCH = 35, 12, 14, 60000
DATE = r"(20\d\d-\d\d-\d\d)"
EXPIRES = re.compile(r"^\W*expires\W+" + DATE, re.I)
UNTIL = re.compile(r"\b(?:until|till|valid to|через|до)\s+(?:\w{2,9}\s+)?" + DATE, re.I)
OPEN = re.compile(r"\bOPEN[,:]|\b(undecided|waiting for (?:the owner|his)|only on his (?:word|yes)|without his yes)\b|чека(?:є|ють) (?:на )?(?:твого|власника|рішення)")


def rel(p):
    return os.path.relpath(p, HOME)


def globs(*pats):
    out = []
    for p in pats:
        out += glob.glob(os.path.join(HOME, p), include_hidden=True) if "include_hidden" in glob.glob.__code__.co_varnames else glob.glob(os.path.join(HOME, p))
    return sorted({p for p in out if os.path.isfile(p) and not SKIP.search(p)})


def files():
    """kind -> files. A new place for rules goes here, or the weekly run does not see it."""
    lv = ["", "*/", "*/*/"]  # ~/work itself, its projects, repos inside a project
    return {
        "rules": globs(".claude/CLAUDE.md", ".claude/rules/*.md", *[f"work/{x}CLAUDE.md" for x in lv], *[f"work/{x}CLAUDE.local.md" for x in lv],
                       *[f"work/{x}AGENTS.md" for x in lv], *[f"work/{x}.claude/rules/*.md" for x in lv], *[f"work/{x}.claude/task-contract.md" for x in lv]),
        "settings": globs(".claude/settings.json", ".claude/settings.local.json", *[f"work/{x}.claude/settings.json" for x in lv], *[f"work/{x}.mcp.json" for x in lv]),
        "hooks": globs(".claude/hooks/*.py", ".claude/hooks/*.sh", ".claude/bagmode/*.py", *[f"work/{x}.claude/hooks/*" for x in lv], *[f"work/{x}.claude/scripts/*.py" for x in lv]),
        "skills": globs(".claude/skills/*/SKILL.md", *[f"work/{x}.claude/skills/*/SKILL.md" for x in lv]),
        "agents and commands": globs(".claude/agents/*.md", ".claude/commands/*.md", *[f"work/{x}.claude/agents/*.md" for x in lv], *[f"work/{x}.claude/commands/*.md" for x in lv]),
        "scheduled tasks": globs(".claude/scheduled-tasks/*/SKILL.md", "Library/LaunchAgents/local.*.plist", "Library/LaunchAgents/com.claude*.plist"),
        "memory and decisions": globs(".claude/projects/*/memory/MEMORY.md", ".claude/protected-servers.txt", "assistant/vault/profile/*.md", ".claude/goals/registry.json"),
    }


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()[:16]


def load(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def wiring(hooks):
    """Hook files nobody runs, and commands that point at a missing or non-executable file."""
    cmds, bare = "", ""  # bare: commands with no interpreter in them, where the file itself must be executable
    for p in globs(".claude/settings.json", ".claude/settings.local.json", "work/.claude/settings.json", "work/*/.claude/settings.json", "work/*/*/.claude/settings.json"):
        for groups in (load(p).get("hooks") or {}).values():
            for h in (h for g in groups for h in g.get("hooks", [])):
                cmd = str(h.get("command", "")) + "\n"
                cmds += cmd
                bare += "" if re.search(r"\b(?:python3?|bash|sh)\s", cmd) else cmd
    sources = {p: open(p, encoding="utf-8", errors="ignore").read() for p in hooks}
    out = []
    for p in hooks:
        name = os.path.basename(p)
        if "/scripts/" in p or name in cmds:
            continue
        stem = os.path.splitext(name)[0]
        if not any(re.search(r"\b" + re.escape(stem) + r"\b", s) for q, s in sources.items() if q != p):
            out.append(f"not registered and not used by another hook: {rel(p)}")
    for path in sorted(set(re.findall(r"(/[^\s\"'\\]+\.(?:py|sh))", cmds))):
        if "$" in path:
            continue
        if not os.path.exists(path):
            out.append(f"registered but missing: {path}")
        elif path in bare and not os.access(path, os.X_OK):
            out.append(f"registered but not executable (silently off): {path}")
    return out


def temporary(rule_files, today):
    notes = globs(".claude/projects/*/memory/*.md", "assistant/vault/*/*.md", ".claude/skills/*/references/*.md")
    out = []
    for p in sorted(set(rule_files) | set(notes)):
        if not p.endswith(".md") or "/vault/log/" in p:
            continue
        for n, line in enumerate(open(p, encoding="utf-8", errors="ignore"), 1):
            m = EXPIRES.match(line) or (UNTIL.search(line) if p in rule_files else None)
            if not m:
                continue
            try:
                left = (dt.date.fromisoformat(m.group(1)) - today).days
            except ValueError:
                continue
            if left <= SOON and (EXPIRES.match(line) or left >= -30):  # an older "until <date>" is history, not a live limit
                out.append((left, f"{'PAST ' + str(-left) + ' d' if left < 0 else 'in ' + str(left) + ' d'} | {rel(p)}:{n} | {line.strip()[:160]}"))
    return [t for _, t in sorted(out)]


def open_plans(days, today):
    out = []
    for p in sorted(globs("work/.plans/*.md", "work/*/.plans/*.md"), key=os.path.getmtime, reverse=True):
        if (today - dt.date.fromtimestamp(os.path.getmtime(p))).days > days:
            continue
        text = open(p, encoding="utf-8", errors="ignore").read()
        if not re.search(r"\.claude/|CLAUDE\.md|\bhook|\bskill|settings\.json", text):
            continue  # only plans that touch the setup
        hits = [x.strip()[:200] for x in text.splitlines() if OPEN.search(x) and "/pull/" not in x][-4:]
        if hits:
            out.append(f"- {rel(p)}" + "".join(f"\n    {h}" for h in hits))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--mark", nargs="+")
    ap.add_argument("--date", default=dt.date.today().isoformat(), help="with --mark: the day the files were read")
    a = ap.parse_args()
    today = dt.date.today()
    seen = load(STATE)
    if a.mark:
        for p in a.mark:
            p = os.path.join(HOME, p) if not os.path.isabs(os.path.expanduser(p)) else os.path.expanduser(p)
            seen[rel(p)] = {"sha": sha(p), "date": a.date}
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        tmp = STATE + ".tmp"
        json.dump(seen, open(tmp, "w", encoding="utf-8"), indent=0, sort_keys=True, ensure_ascii=False)
        os.replace(tmp, STATE)
        print(f"marked={len(a.mark)} total={len(seen)}")
        return
    if not a.out:
        ap.error("--out or --mark")
    os.makedirs(a.out, exist_ok=True)
    last = load(os.path.join(C, "self-improve", "state.json")).get("last_run") or today.isoformat()
    days = max(7, (today - dt.date.fromisoformat(last)).days + 1)
    groups = files()
    status = {}
    for p in (p for g in groups.values() for p in g):
        s = seen.get(rel(p))
        status[p] = "NEW" if not s else "CHANGED" if s["sha"] != sha(p) else "ok"
    old = sorted((seen[rel(p)]["date"], p) for p, st in status.items() if st == "ok" and (today - dt.date.fromisoformat(seen[rel(p)]["date"])).days > DUE_DAYS)
    for _, p in old[:DUE_MAX]:
        status[p] = "DUE"
    lines = [f"# Setup inventory {today} (last finished run {last})", ""]
    for kind, ps in groups.items():
        lines.append(f"## {kind}: {len(ps)}")
        for p in ps:
            lines.append(f"- {status[p]:8}{rel(p)}  {os.path.getsize(p) // 1024}k  modified {dt.date.fromtimestamp(os.path.getmtime(p))}")
        lines.append("")
    faults, temp, plans = wiring(groups["hooks"]), temporary([p for g in ("rules", "skills", "agents and commands", "scheduled tasks") for p in groups[g]], today), open_plans(days, today)
    lines += [f"## Hook wiring faults: {len(faults)}", *[f"- {x}" for x in faults], "",
              f"## Temporary items past or ending within {SOON} days: {len(temp)}", *[f"- {x}" for x in temp], "",
              f"## Plans of the last {days} days that touch the setup: {len(plans)} (a point waiting for the owner is not yours to decide)", *plans]
    open(os.path.join(a.out, "setup.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    # Scheduled tasks are not batched: which ones are enabled only the app knows (tool list_scheduled_tasks).
    # A copy of the same file in another checkout is read once.
    todo, shas = [], {}
    for p, st in status.items():
        if st != "ok" and p not in groups["scheduled tasks"] and shas.setdefault(sha(p), p) == p:
            todo.append(p)
    batches, cur, size = [], [], 0
    for p in todo:
        n = os.path.getsize(p)
        if cur and size + n > BATCH:
            batches.append(cur)
            cur, size = [], 0
        cur.append(p)
        size += n
    if cur:
        batches.append(cur)
    with open(os.path.join(a.out, "setup-batches.txt"), "w", encoding="utf-8") as f:
        for i, b in enumerate(batches, 1):
            f.write(f"batch {i}: " + " ".join(rel(p) for p in b) + "\n")
    count = {k: sum(st == k for st in status.values()) for k in ("NEW", "CHANGED", "DUE", "ok")}
    print(" ".join(f"{k}={v}" for k, v in count.items()), f"files={len(status)} to_read={len(todo)} batches={len(batches)} hook_faults={len(faults)} temporary={len(temp)} plans={len(plans)} -> {a.out}/setup.md")


if __name__ == "__main__":
    main()
