#!/usr/bin/env python3
"""Runs skills/setup-self-improve/scripts/collect.py on a fake HOME. Usage: python3 tests/test_collect.py"""
import json
import os
import subprocess
import sys
import tempfile
import time

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "setup-self-improve", "scripts", "collect.py")
failures = 0


def check(ok, what):
    global failures
    if not ok:
        failures += 1
        print("FAIL", what)


home = tempfile.mkdtemp()
now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
proj = os.path.join(home, ".claude", "projects", "-Users-me-work-app")
os.makedirs(os.path.join(proj, "s1", "subagents"))
lines = [
    {"type": "user", "isSidechain": False, "timestamp": now, "cwd": "/Users/me/work/app",
     "message": {"role": "user", "content": "<system-reminder>ctx</system-reminder>ні, не так, я ж казав без gate"}},
    {"type": "assistant", "isSidechain": False, "timestamp": now, "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "Skill", "input": {"skill": "used-skill"}},
        {"type": "tool_use", "id": "t2", "name": "AskUserQuestion", "input": {"questions": [{"question": "Which account?"}]}},
        {"type": "text", "text": "Done, proof below."}]}},
    {"type": "user", "isSidechain": False, "timestamp": now, "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t2", "content": "User answered: acc-2"}]}},
    {"type": "assistant", "isSidechain": False, "timestamp": now, "message": {"content": [
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {}},
        {"type": "tool_use", "id": "b2", "name": "Agent", "input": {}},
        {"type": "tool_use", "id": "b3", "name": "Edit", "input": {}},
        {"type": "tool_use", "id": "t9", "name": "AskUserQuestion", "input": {"questions": [
            {"question": "352 or 384?", "options": [{"label": "352 (Recommended)"}, {"label": "384"}]}]}}]}},
    {"type": "user", "isSidechain": False, "timestamp": now, "message": {"content": "<task-notification>x</task-notification>"}},
    {"type": "custom-title", "customTitle": "Fix the gate"},
    "not json at all",
]
with open(os.path.join(proj, "s1.jsonl"), "w") as f:
    for x in lines:
        f.write((json.dumps(x) if isinstance(x, dict) else x) + "\n")
with open(os.path.join(proj, "s1", "subagents", "a.jsonl"), "w") as f:
    f.write(json.dumps({"isSidechain": True, "timestamp": now, "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"command": "cat ~/.claude/skills/sub-skill/SKILL.md"}}]}}) + "\n")
# an observer transcript must be ignored
obs = os.path.join(home, ".claude", "projects", "-Users-me--claude-mem-observer-sessions")
os.makedirs(obs)
open(os.path.join(obs, "o.jsonl"), "w").write(json.dumps({"type": "user", "timestamp": now, "message": {"content": "observer prompt"}}) + "\n")
for name, age_days in (("used-skill", 90), ("sub-skill", 90), ("dead-skill", 90), ("new-skill", 0)):
    d = os.path.join(home, ".claude", "skills", name)
    os.makedirs(d)
    p = os.path.join(d, "SKILL.md")
    open(p, "w").write(f"---\nname: {name}\ndescription: x\n---\n")
    t = time.time() - age_days * 86400
    os.utime(p, (t, t))

# 2026-11-28 review: a temp-dir probe is not an owner session; an English reply to a Ukrainian prompt and
# "No response requested." are counted; a harness error line is not a language miss; a Cyrillic look-alike letter in a folder name is folded to Latin.
def write(proj_dir, sid, cwd, pairs):
    os.makedirs(proj_dir, exist_ok=True)
    with open(os.path.join(proj_dir, sid + ".jsonl"), "w") as f:
        for pr, rp in pairs:
            f.write(json.dumps({"type": "user", "timestamp": now, "cwd": cwd, "message": {"content": pr}}) + "\n")
            f.write(json.dumps({"type": "assistant", "timestamp": now, "message": {"content": [{"type": "text", "text": rp}]}}) + "\n")


write(os.path.join(home, ".claude", "projects", "-private-var-folders-x-T-tmp-abc"), "probe", "/private/var/folders/x/T/tmp.abc", [("ok?", "ok")])
write(os.path.join(home, ".claude", "projects", "-Users-me-work-cas"), "s2", "/Users/me/work/\u0421laude-AI", [
    ("продовжуй", "Done: the export has exactly one entry point now. It reads the queue and writes the report."),
    ("Yes, add it", "No response requested."),
    ("перевір ще раз будь ласка", "API Error: Can't reach the API server — check your internet or DNS (ENOTFOUND) and retry later please"),
    ("Background: an English brief pasted by another session asks to finish the work", "All agents have finished and every test passes now, nothing is committed yet."),
    ("зроби звіт", "Готово: `make check` passed, see https://example.com/run/1 and ~/work/app/report.md for details."),
])

out = os.path.join(home, "out")
r = subprocess.run([sys.executable, SCRIPT, "--days", "7", "--out", out], capture_output=True, text=True, env=dict(os.environ, HOME=home))
check(r.returncode == 0, f"exit {r.returncode} {r.stderr[-300:]}")
summary = json.load(open(os.path.join(out, "summary.json")))
check(summary["sessions"] == 2, f"sessions {summary['sessions']} (observer and temp-dir probe must be skipped)")
check(summary["unused"] == ["dead-skill"], f"unused {summary['unused']} (used, subagent-used and new skills are not unused)")
dig = open(os.path.join(out, "digests", "s1.md")).read()
check("я ж казав без gate" in dig and "system-reminder" not in dig, "owner prompt kept, reminder stripped")
check("task-notification" not in dig, "app events are not owner prompts")
check("Which account?" in dig and "acc-2" in dig, "AskUserQuestion Q/A in digest")
check("Skills used: used-skill" in dig and "Done, proof below." in dig, "skills and last reply in digest")
check(open(os.path.join(out, "batches.txt")).read().count("batch ") >= 1, "batches written")
check((summary["early_asks"], summary["mid_asks"], summary.get("mid_recommended"), summary["agents"]) == (1, 1, 1, 1),
      f"asks early/mid/mid_rec/agents {summary.get('early_asks')}/{summary.get('mid_asks')}/{summary.get('mid_recommended')}/{summary.get('agents')} (before any edit = early, after an Edit = mid, with a Recommended option)")
check(summary["mid_ask_sessions"] == ["s1"], f"mid_ask_sessions {summary.get('mid_ask_sessions')}")
check(summary.get("english_replies") == 1 and summary.get("english_reply_sessions") == ["s2"],
      f"english_replies {summary.get('english_replies')} (only the English reply to 'продовжуй'; not the API error, not the English brief, not Ukrainian prose with code/paths)")
check(summary.get("no_response") == 1 and summary.get("no_response_sessions") == ["s2"], f"no_response {summary.get('no_response')}")
check("/Users/me/work/Claude-AI" in open(os.path.join(out, "sessions.md")).read(), "Cyrillic look-alike letter in a folder name folded to Latin")
print(f"collect: 13 checks, {failures} failed")
sys.exit(1 if failures else 0)
