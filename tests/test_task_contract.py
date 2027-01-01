#!/usr/bin/env python3
"""Runs task-contract.py as a subprocess, the way Claude Code does. Usage: python3 tests/test_task_contract.py"""
import os
import subprocess
import sys

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "task-contract.py")
import importlib.util as _ilu
_spec = _ilu.spec_from_file_location("task_contract", HOOK); _tc = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_tc)
BRIEF = _tc.BRIEF_LINE
CASES = [
    ('{"prompt":"fix this"}', True),
    ('{"prompt":"<system-reminder>ctx</system-reminder>fix this"}', True),
    ('{"prompt":"<pasted_content id=\\"x\\">log</pasted_content>"}', True),
    ('{"prompt":"<task-notification>x"}', False),
    ('{"prompt":"<side-sessions-event>x"}', False),
    ('{"prompt":"<ci-monitor-event>x"}', False),
    ('{"prompt":"[Artifact comment sent to Claude]"}', False),
    ('{"prompt":"<local-command-stdout>x"}', False),
    ('{"prompt":"<system-reminder>\\n[SYSTEM NOTIFICATION - NOT USER INPUT]"}', False),
    ("broken", False),
]
failures = 0
for stdin, expected in CASES:
    r = subprocess.run([sys.executable, HOOK], input=stdin, capture_output=True, text=True)
    got = r.stdout.startswith("Task contract") and "\n7. " in r.stdout
    if r.returncode != 0 or got != expected or (not expected and r.stdout):
        failures += 1
        print("FAIL", stdin, "exit", r.returncode, repr(r.stdout[:40]))

# context-size reminder: fires only past the limit, never on app events
import json, tempfile
def transcript(tokens, sidechain_tokens=None):
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    f.write(json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": 2, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": tokens - 1002}}}, separators=(",", ":")) + "\n")
    if sidechain_tokens:
        f.write(json.dumps({"isSidechain": True, "message": {"usage": {"input_tokens": 2, "cache_creation_input_tokens": 0, "cache_read_input_tokens": sidechain_tokens}}}, separators=(",", ":")) + "\n")
    f.close()
    return f.name
CTX = [
    ("fix this", transcript(420000), True),
    ("fix this", transcript(90000), False),
    ("fix this", transcript(290000), False),
    ("fix this", transcript(310000), True),
    ("fix this", transcript(299999), False),  # the limit is 300k since 2026-12-15 (was 250k)
    ("fix this", transcript(300000), True),
    ("fix this", transcript(200000), True, "150000"),
    ("fix this", transcript(90000, sidechain_tokens=400000), False),
    ("fix this", "/nonexistent.jsonl", False),
    ("<task-notification>x", transcript(420000), False),
]
for prompt, path, expected, *limit in CTX:
    env = {k: v for k, v in os.environ.items() if k != "TASK_CONTRACT_CONTEXT_LIMIT"}
    if limit:
        env["TASK_CONTRACT_CONTEXT_LIMIT"] = limit[0]
    r = subprocess.run([sys.executable, HOOK], input=json.dumps({"prompt": prompt, "transcript_path": path}), capture_output=True, text=True, env=env)
    got = "Offer no new chat" in r.stdout and "Context is" in r.stdout and "start_session" not in r.stdout  # save and go on (2026-12-22)
    if r.returncode != 0 or got != expected:
        failures += 1
        print("FAIL context", prompt, path, "exit", r.returncode, repr(r.stdout[-80:]))
# per-project contract: .claude/task-contract.md at or above cwd replaces the code contract
proj = tempfile.mkdtemp(); os.makedirs(os.path.join(proj, ".claude")); os.makedirs(os.path.join(proj, "sub"))
empty = tempfile.mkdtemp(); os.makedirs(os.path.join(empty, ".claude"))
open(os.path.join(proj, ".claude", "task-contract.md"), "w").write("Own contract\n1. rule\n")
open(os.path.join(empty, ".claude", "task-contract.md"), "w").write("")
OWN = [
    (os.path.join(proj, "sub"), "Own contract\n1. rule\n"),
    (empty, ""),
    (tempfile.mkdtemp(), None),
]
for cwd, expected in OWN:
    r = subprocess.run([sys.executable, HOOK], input=json.dumps({"prompt": "fix this", "cwd": cwd}), capture_output=True, text=True)
    # the brief reminder follows any printed contract (2026-12-14); an empty contract file prints nothing at all
    brief = BRIEF in r.stdout
    ok = (r.stdout.startswith("Task contract") and brief) if expected is None else (r.stdout == "" if expected == "" else r.stdout.startswith(expected) and brief)
    if r.returncode != 0 or not ok:
        failures += 1
        print("FAIL project contract", cwd, "exit", r.returncode, repr(r.stdout[:60]))
# default contract is for any code repo: no trading words (trading repos carry their own .claude/task-contract.md)
r = subprocess.run([sys.executable, HOOK], input=json.dumps({"prompt": "fix this", "cwd": tempfile.mkdtemp()}), capture_output=True, text=True)
for word in ("trade", "exchange", "order size", "tick"):
    if word in r.stdout.lower():
        failures += 1
        print("FAIL default contract mentions", word)
# once per session: later prompts get one line; only a compaction prints the full text again;
# the context notice repeats every 50k past the limit (owner 2026-12-04; was 150k)
def hist(*events, tokens=90000, after_compact=False):
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    for e in events:
        if e == "contract":
            f.write(json.dumps({"attachment": {"type": "hook_success", "hookEvent": "UserPromptSubmit", "content": "Task contract (ignore for a plain question or conversation):\n1. x"}}) + "\n")
        elif e == "compact":
            f.write(json.dumps({"type": "system", "subtype": "compact_boundary"}) + "\n")
        elif e.startswith("notice"):
            f.write(json.dumps({"attachment": {"type": "hook_success", "content": f"Context is {e[6:]}k tokens, over the owner's 350k limit."}}) + "\n")
    f.write(json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": 2, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": tokens - 1002}}}, separators=(",", ":")) + "\n")
    if after_compact:
        f.write(json.dumps({"type": "system", "subtype": "compact_boundary"}) + "\n")
    f.close()
    return f.name
LONG = "зроби " + "дуже детальну задачу з багатьма кроками " * 10
ONCE = [
    ("продовжуй", hist(), "full", False),
    ("продовжуй", hist("contract"), "short", False),
    ("продовжуй", hist("contract", "compact"), "full", False),
    (LONG, hist("contract"), "short", False),  # a long prompt no longer re-prints (2026-11-30: 21x in one planning chat)
    ("продовжуй", hist("contract", "notice400", tokens=420000), "short", False),
    ("продовжуй", hist("contract", "notice400", tokens=560000), "short", True),
    ("продовжуй", hist("contract", "notice400", "compact", tokens=380000), "full", True),
    ("продовжуй", hist("contract", "notice400", tokens=440000), "short", False),  # under the 50k step: silent
    ("продовжуй", hist("contract", "notice400", tokens=460000), "short", "repeat"),  # 50k step (owner 2026-12-04; was 150k)
    ("продовжуй", hist("contract", "notice400", tokens=300000), "short", "first"),  # /rewind shrank it: first notice again
    ("продовжуй", hist("contract", tokens=420000, after_compact=True), "full", False),  # compacted since the last request
]
for prompt, path, want, notice in ONCE:
    env = {k: v for k, v in os.environ.items() if k != "TASK_CONTRACT_CONTEXT_LIMIT"}
    r = subprocess.run([sys.executable, HOOK], input=json.dumps({"prompt": prompt, "transcript_path": path}), capture_output=True, text=True, env=env)
    got = "full" if "\n7. " in r.stdout else "short" if "still applies" in r.stdout else "none"
    if got != "none" and BRIEF not in r.stdout:  # brief reminder on every owner prompt (2026-12-14)
        got += "-nobrief"
    has_notice = "over the owner's" in r.stdout  # first and repeat notices share this header (repeat text changed 2026-12-04)
    kind = ("repeat" if "(repeat; previous notice at" in r.stdout else "first") if has_notice else False
    if r.returncode != 0 or got != want or (has_notice != notice if isinstance(notice, bool) else kind != notice):
        failures += 1
        print("FAIL once", prompt[:20], want, notice, "->", got, has_notice)
# a session that moves between folders with different contracts gets the new folder's full text once
other = tempfile.mkdtemp(); os.makedirs(os.path.join(other, ".claude"))
open(os.path.join(other, ".claude", "task-contract.md"), "w").write("Trading task contract (ignore for a plain question or conversation):\n1. trade id\n7. x\n")
moved = hist("contract")
r = subprocess.run([sys.executable, HOOK], input=json.dumps({"prompt": "fix this", "cwd": other, "transcript_path": moved}), capture_output=True, text=True)
if "trade id" not in r.stdout or BRIEF not in r.stdout:
    failures += 1
    print("FAIL moved into a folder with its own contract: got", repr(r.stdout[:60]))
# over the limit an unattended goal-loop run gets its own notice; an ordinary chat gets the save notice
for first, want in (("[unattended-run goal=g1]\nRun one goal-loop run.", True), ("see [unattended-run goal=g1] inline", False)):
    p = tempfile.mkstemp(suffix=".jsonl")[1]
    with open(p, "w") as f:
        f.write(json.dumps({"type": "user", "message": {"content": first}}) + "\n")
        f.write(json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": 2, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 419000}}}, separators=(",", ":")) + "\n")
    env = {k: v for k, v in os.environ.items() if k != "TASK_CONTRACT_CONTEXT_LIMIT"}
    r = subprocess.run([sys.executable, HOOK], input=json.dumps({"prompt": "далі", "transcript_path": p}), capture_output=True, text=True, env=env)
    if ("Unattended run (goal g1)" in r.stdout) != want or "over the owner's" not in r.stdout or r.stderr:
        failures += 1
        print("FAIL unattended", want, repr(r.stdout[-200:]), r.stderr[-200:])
EXTRA = 4
print(f"{len(CASES) + len(CTX) + len(OWN) + len(ONCE) + EXTRA} cases, {failures} failures")
sys.exit(1 if failures else 0)
