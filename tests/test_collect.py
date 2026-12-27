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
        {"type": "tool_use", "id": "b2", "name": "Agent", "input": {"description": "Read digests", "prompt": "Read these\nfiles"}},
        {"type": "tool_use", "id": "b3", "name": "Edit", "input": {}},
        {"type": "tool_use", "id": "t9", "name": "AskUserQuestion", "input": {"questions": [
            {"question": "352 or 384?", "options": [{"label": "352 (Recommended)"}, {"label": "384"}]}]}}]}},
    {"type": "user", "isSidechain": False, "timestamp": now, "message": {"content": "<task-notification>x</task-notification>"}},
    # 2026-12-07: quoted SQL with `>` is not an edit (the question after it is early); a question the ask-gate
    # denied never reached the owner (denied_asks, not mid_recommended).
    {"type": "user", "isSidechain": False, "timestamp": now, "message": {"content": "нова задача: порахуй трейди"}},
    {"type": "assistant", "isSidechain": False, "timestamp": now, "message": {"content": [
        {"type": "tool_use", "id": "q1", "name": "Bash", "input": {"command": "ssh box \"psql -c \\\"select count(*) from trades where created_at>now()-interval '60 days'\\\"\""}},
        {"type": "tool_use", "id": "t10", "name": "AskUserQuestion", "input": {"questions": [
            {"question": "Which venues?", "options": [{"label": "All six (Recommended)"}, {"label": "Two"}]}]}}]}},
    {"type": "user", "isSidechain": False, "timestamp": now, "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t10", "content": "User answered: All six"}]}},
    {"type": "assistant", "isSidechain": False, "timestamp": now, "message": {"content": [
        {"type": "tool_use", "id": "e2", "name": "Edit", "input": {}},
        {"type": "tool_use", "id": "t11", "name": "AskUserQuestion", "input": {"questions": [
            {"question": "Window 60 s or 10 min?", "options": [{"label": "60 s (Recommended)"}, {"label": "10 min"}]}]}}]}},
    {"type": "user", "isSidechain": False, "timestamp": now, "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t11", "content": "PreToolUse:AskUserQuestion hook error: Mid-task question with a (Recommended) option: take it"}]}},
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
            if isinstance(rp, tuple):  # (model, text): an app-written line such as "<synthetic>"
                f.write(json.dumps({"type": "assistant", "timestamp": now, "message": {"model": rp[0], "content": [{"type": "text", "text": rp[1]}]}}) + "\n")
            else:
                f.write(json.dumps({"type": "assistant", "timestamp": now, "message": {"content": [{"type": "text", "text": rp}]}}) + "\n")


write(os.path.join(home, ".claude", "projects", "-private-var-folders-x-T-tmp-abc"), "probe", "/private/var/folders/x/T/tmp.abc", [("ok?", "ok")])
write(os.path.join(home, ".claude", "projects", "-Users-me-work-cas"), "s2", "/Users/me/work/\u0421laude-AI", [
    ("продовжуй", "Done: the export has exactly one entry point now. It reads the queue and writes the report."),
    ("Yes, add it", "No response requested."),
    ("перевір ще раз будь ласка", "API Error: Can't reach the API server — check your internet or DNS (ENOTFOUND) and retry later please"),
    ("Background: an English brief pasted by another session asks to finish the work", "All agents have finished and every test passes now, nothing is committed yet."),
    ("зроби звіт", "Готово: `make check` passed, see https://example.com/run/1 and ~/work/app/report.md for details."),
    ("продовжуй тест", ("<synthetic>", "No response requested.")),
])
# s3: reply-language installed before this English reply (a real hook miss); an app-written API error after an
# English reply stays the turn's last text, so it is not a language miss (reviewer 2026-11-30).
write(os.path.join(home, ".claude", "projects", "-Users-me-work-cas"), "s3", "/Users/me/work/cas", [
    ("зроби це будь ласка", "Done: the export has exactly one entry point now. It reads the queue and writes the report."),
    ("продовжуй будь ласка", "Done: the export has exactly one entry point now. It reads the queue and writes the report."),
])
with open(os.path.join(home, ".claude", "projects", "-Users-me-work-cas", "s3.jsonl"), "a") as f:
    f.write(json.dumps({"type": "assistant", "timestamp": now, "message": {"model": "<synthetic>", "content": [{"type": "text", "text": "API Error: boom, the server went away and the request could not finish"}]}}) + "\n")
# 2026-11-30 audit: ask-gate installed after the mid-task question (hit = baseline), reply-language not installed (hit counts).
os.makedirs(os.path.join(home, ".claude", "hooks"))
gate = os.path.join(home, ".claude", "hooks", "ask-gate.py")
open(gate, "w").write("#")
os.utime(gate, (time.time() + 3600, time.time() + 3600))
lang_hook = os.path.join(home, ".claude", "hooks", "reply-language.py")
open(lang_hook, "w").write("#")
os.utime(lang_hook, (time.time() - 3600, time.time() - 3600))

for name, age_days in (("dead-agent", 90), ("new-agent", 0)):
    p = os.path.join(home, ".claude", "agents", name + ".md")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write("---\nname: x\n---\n")
    os.utime(p, (time.time() - age_days * 86400,) * 2)
# a forked session repeats its parent's Agent call: one call
write(os.path.join(home, ".claude", "projects", "-private-var-folders-x-T-tmp-fork"), "fork", "/private/var/folders/x/T/tmp.f", [])
with open(os.path.join(home, ".claude", "projects", "-private-var-folders-x-T-tmp-fork", "fork.jsonl"), "w") as f:
    f.write(json.dumps(lines[3]) + "\n")

# 2026-12-27: a scheduled run is not the owner's words and one that died on an API error is reported; the end of a long
# message of his survives; a window with no --days starts at the last finished run.
sch = os.path.join(home, ".claude", "projects", "-Users-me-work-sch")
os.makedirs(sch)
with open(os.path.join(sch, "s4.jsonl"), "w") as f:
    for x in ({"type": "user", "timestamp": now, "cwd": "/Users/me/work/sch", "message": {"content": '<scheduled-task name="weekly" file="x"> run it'}},
              {"type": "assistant", "timestamp": now, "message": {"model": "<synthetic>", "content": [{"type": "text", "text": "API Error: Can't reach the API server"}]}}):
        f.write(json.dumps(x) + "\n")
long_dir = os.path.join(home, ".claude", "projects", "-Users-me-work-long")
write(long_dir, "s5", "/Users/me/work/long", [("початок " + "слово " * 3000 + "ОСТАННІЙ ПУНКТ", "Зроблено."),
                                              ("This session is being continued from a previous conversation. Summary", "Продовжую.")])

out = os.path.join(home, "out")
r = subprocess.run([sys.executable, SCRIPT, "--days", "7", "--out", out], capture_output=True, text=True, env=dict(os.environ, HOME=home))
check(r.returncode == 0, f"exit {r.returncode} {r.stderr[-300:]}")
summary = json.load(open(os.path.join(out, "summary.json")))
check(summary["sessions"] == 4, f"sessions {summary['sessions']} (observer, temp-dir probe and a pure scheduled run must be skipped)")
check(summary["unused"] == ["dead-skill"], f"unused {summary['unused']} (used, subagent-used and new skills are not unused)")
dig = open(os.path.join(out, "digests", "s1.md")).read()
check("я ж казав без gate" in dig and "system-reminder" not in dig, "owner prompt kept, reminder stripped")
check("task-notification" not in dig, "app events are not owner prompts")
check("Which account?" in dig and "acc-2" in dig, "AskUserQuestion Q/A in digest")
check("Skills used: used-skill" in dig and "Done, proof below." in dig, "skills and last reply in digest")
check(open(os.path.join(out, "batches.txt")).read().count("batch ") >= 1, "batches written")
check((summary["early_asks"], summary["mid_asks"], summary.get("mid_recommended"), summary["agents"]) == (2, 1, 1, 1),
      f"asks early/mid/mid_rec/agents {summary.get('early_asks')}/{summary.get('mid_asks')}/{summary.get('mid_recommended')}/{summary.get('agents')} (before any edit = early, after an Edit = mid, with a Recommended option)")
check(summary.get("denied_asks") == 1, f"denied_asks {summary.get('denied_asks')} (the ask-gate deny is the hook working, not a mid-task question)")
check(summary["mid_ask_sessions"] == ["s1"], f"mid_ask_sessions {summary.get('mid_ask_sessions')}")
check(summary.get("english_replies") == 2 and sorted(summary.get("english_reply_sessions")) == ["s2", "s3"],
      f"english_replies {summary.get('english_replies')} (s2: only the English reply to 'продовжуй'; not the API error, not the English brief, not Ukrainian prose with code/paths; s3: the first turn only, the second ends in an app API error)")
check(summary.get("no_response") == 1 and summary.get("no_response_sessions") == ["s2"], f"no_response {summary.get('no_response')} (the app's <synthetic> line is not counted)")
check(summary.get("restarts") == 1 and summary.get("restart_sessions") == ["s2"], f"restarts {summary.get('restarts')} (<synthetic> 'No response requested.' after an app restart)")
check(summary.get("mid_recommended_after_hook") == [], f"mid_recommended_after_hook {summary.get('mid_recommended_after_hook')} (hit older than the installed ask-gate)")
check(len(summary.get("english_replies_after_hook") or []) == 2,
      f"english_replies_after_hook {summary.get('english_replies_after_hook')} (reply-language installed an hour before both hits: both count)")
check("/Users/me/work/Claude-AI" in open(os.path.join(out, "sessions.md")).read(), "Cyrillic look-alike letter in a folder name folded to Latin")
ag = open(os.path.join(out, "agents.md")).read()
check("general-purpose: 1 calls" in ag and "Read digests | " in ag and "| Read these files" in ag, f"agent briefs, a fork counted once: {ag}")
check([l for l in ag.splitlines() if l.endswith("UNUSED")] and "dead-agent" in [l for l in ag.splitlines() if l.endswith("UNUSED")][0]
      and ag.count("UNUSED") == 1, f"only the old uncalled agent type is UNUSED: {ag}")
runs = open(os.path.join(out, "scheduled.md")).read()
check("weekly  DIED  s4" in runs and len(summary["died"]) == 2, f"died runs listed (s3 and s4 end on an API error): {summary['died']}")
long_dig = open(os.path.join(out, "digests", "s5.md")).read()
check("ОСТАННІЙ ПУНКТ" in long_dig and "початок" in long_dig and len(long_dig) < 8000, "the end of a long message is kept, the middle cut")
check("being continued" not in long_dig, "a compaction summary is not the owner's words")
si = os.path.join(home, ".claude", "self-improve")
os.makedirs(si, exist_ok=True)
for last_days, want in ((3, 7), (13, 14), (400, 45)):
    json.dump({"last_run": time.strftime("%Y-%m-%d", time.localtime(time.time() - last_days * 86400))}, open(os.path.join(si, "state.json"), "w"))
    r = subprocess.run([sys.executable, SCRIPT, "--out", out], capture_output=True, text=True, env=dict(os.environ, HOME=home))
    check(f"window_days={want} " in r.stdout, f"last finished run {last_days} days ago: want {want} days, got {r.stdout[:40]} {r.stderr[-200:]}")
print(f"collect: 25 checks, {failures} failed")
sys.exit(1 if failures else 0)
