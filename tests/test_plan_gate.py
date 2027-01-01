#!/usr/bin/env python3
"""plan-gate.py: worker agents are blocked until the session has written a .plans/ file."""
import json
import os
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "plan-gate.py")
failures = 0
checks = 0


def run(tool, kind, transcript):
    inp = {"tool_name": tool, "tool_input": {"subagent_type": kind, "prompt": "x"}, "transcript_path": transcript}
    r = subprocess.run([sys.executable, HOOK], input=json.dumps(inp), capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


def check(ok, what):
    global failures, checks
    checks += 1
    if not ok:
        failures += 1
        print("FAIL", what)


def transcript(*calls):
    fd, p = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps({"type": "user", "message": {"content": "do the big task"}}) + "\n")
        for name, inp in calls:
            f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t", "name": name, "input": inp}]}}) + "\n")
    return p


empty = transcript(("Bash", {"command": "ls"}), ("Agent", {"subagent_type": "general-purpose"}))
first = transcript(("Bash", {"command": "ls"}))
bash_read = transcript(("Bash", {"command": "ls ~/w/.plans/ && cat ~/w/.plans/old.md"}), ("Agent", {"subagent_type": "general-purpose"}))
read_only = transcript(("Read", {"file_path": "/w/.plans/old.md"}), ("Agent", {"subagent_type": "general-purpose"}))
written = transcript(("Write", {"file_path": "/w/.plans/2026-11-17-x.md", "content": "goal"}), ("Agent", {"subagent_type": "general-purpose"}))
via_bash = transcript(("Bash", {"command": "cat > ~/w/.plans/2026-11-17-x.md <<'EOF'\ngoal\nEOF"}), ("Agent", {"subagent_type": "general-purpose"}))

code, out = run("Agent", "general-purpose", first)
check(out == "", f"the first agent of a session is free ({out[:60]})")
code, out = run("Agent", "general-purpose", bash_read)
check('"deny"' in out, "ls/cat of .plans through Bash is not writing a plan")
code, out = run("Agent", "Explore", empty)
check(out == "", "Explore (read-only search) is exempt")
code, out = run("Agent", "general-purpose", empty)
check(code == 0 and '"deny"' in out and "Plan file first" in out, f"no plan file -> deny ({out[:80]})")
code, out = run("Agent", "general-purpose", read_only)
check('"deny"' in out, "reading an old plan file is not writing one")
code, out = run("Agent", "general-purpose", written)
check(out == "", f"plan file written -> allowed ({out[:80]})")
code, out = run("Agent", "general-purpose", via_bash)
check(out == "", "plan file written through Bash -> allowed")
for cmd in ("echo goal >.plans/a.md", "cat >.plans/a.md <<'EOF'\ngoal\nEOF", "echo more >>.plans/a.md"):
    glued = transcript(("Bash", {"command": cmd}), ("Agent", {"subagent_type": "general-purpose"}))
    code, out = run("Agent", "general-purpose", glued)
    check(out == "", f"redirect glued to a relative .plans path is a plan write: {cmd[:30]}")
    os.remove(glued)
for cmd in ("echo x > my.plans/a.md", "cat .plans/a.md > /tmp/o"):
    notplan = transcript(("Bash", {"command": cmd}), ("Agent", {"subagent_type": "general-purpose"}))
    code, out = run("Agent", "general-purpose", notplan)
    check('"deny"' in out, f"not a plan write: {cmd}")
    os.remove(notplan)
for kind in ("money-reviewer", "reviewer", "verifier", "web-fetch"):
    code, out = run("Agent", kind, empty)
    check(out == "", f"{kind} is exempt")
code, out = run("Bash", "", empty)
check(out == "", "other tools are not touched")
code, out = run("Agent", "general-purpose", "/nonexistent/t.jsonl")
check(out == "", "missing transcript never blocks")
# Review 2026-11-17
explore_then = transcript(("Agent", {"subagent_type": "Explore"}))
code, out = run("Agent", "general-purpose", explore_then)
check(out == "", "an earlier exempt agent (Explore) does not count: the first worker is still free")
for cmd in ("mkdir -p .plans && cat > .plans/2026-11-17-x.md <<'E'\ngoal\nE", "cp /tmp/p.md ~/work/hft/.plans/x.md",
            "python3 -c \"open('/w/.plans/x.md','w').write('g')\""):
    t = transcript(("Bash", {"command": cmd}), ("Agent", {"subagent_type": "general-purpose"}))
    code, out = run("Agent", "general-purpose", t)
    check(out == "", f"plan written via Bash counts: {cmd[:40]}")
    os.remove(t)
code, out = run("Agent", "Plan", empty)
check(out == "", "Plan (read-only designer) is exempt")
# the current call is already in the transcript; the hook gets its tool_use_id and must not count itself
fd, cur = tempfile.mkstemp(suffix=".jsonl")
with os.fdopen(fd, "w") as f:
    f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "me", "name": "Agent", "input": {"subagent_type": "general-purpose"}}]}}) + "\n")
r = subprocess.run([sys.executable, HOOK], input=json.dumps({"tool_name": "Agent", "tool_use_id": "me", "tool_input": {"subagent_type": "general-purpose"}, "transcript_path": cur}), capture_output=True, text=True)
check(r.stdout.strip() == "", "a lone agent does not count itself")
os.remove(cur); os.remove(explore_then)

# Readers need no plan file (owner 2027-01-01: 8 false denials in a week). Prompts below are shortened real ones.
def ask(prompt, want_deny, what, kind="general-purpose", home=None, cwd=None, **extra):
    inp = {"tool_name": "Agent", "tool_input": dict({"subagent_type": kind, "prompt": prompt}, **extra), "transcript_path": empty, "cwd": cwd}
    e = dict(os.environ, HOME=home) if home else None
    r = subprocess.run([sys.executable, HOOK], input=json.dumps(inp), capture_output=True, text=True, env=e)
    check(r.returncode == 0 and ('"deny"' in r.stdout) == want_deny, f"{'writer' if want_deny else 'reader'}: {what}")


for prompt, what in (
    ("Research task, read-only: read source code and docs on GitHub and the web. Install nothing, log in nowhere. Report: sources list.", "research task, read-only"),
    ("Docs research, read-only, no code changes. Question, per venue: is there a minimum notional? Return at most 20 lines.", "docs research, no code changes"),
    ("You are a translation checker. Compare two translations and report every error. Do not rewrite style. Output at most 25 lines. Do not edit any files.", "'do not edit any files' at the end"),
    ("Research only, a gap-filling pass over a cloned repo at /var/folders/x/repo. Never install, build or run anything. Write no files, no subagents.", "research only, write no files"),
    ("[board-child task=x chunk=prod0] STRICTLY READ-ONLY on prod: read code, logs, metrics. No config change, no restart, no deploy.", "board child, strictly read-only"),
    ("You are a read-only reader of session digests. Read every digest listed. Read-only, except the one output file named below.\nWrite one TSV line per session to the output file /tmp/si/batch-8.out.md.", "its only file is a report in /tmp"),
    ("Research task (read-only, web only; do not sign up anywhere).\nOutput: write the full table to /w/.plans/agensi/b.md (create the folder if needed).", "its only file is a report in .plans"),
    ("Read-only inventory, change nothing. Output per repo: push interval, build/test commands, commit 3ff7e23 or later.", "nouns that look like orders"),
    ("Read-only investigation. Do not edit, commit, or switch branches in any repo. Find why the fix in commit abc was reverted, and how they deploy and push.", "talks about fixes and commits without asking for them"),
):
    ask(prompt, False, what)
for prompt, what in (
    ("Find out how the order path works and tell me.", "nothing says read-only: unclear counts as a writer"),
    ("Build the backend endpoints. Read first: plan.md (read only). Do not edit payments/.", "read-only is about one file"),
    ("Read-only look first (caps, config). Then change the config and restart.", "read-only is only the first step"),
    ("You are the writer for the exporter change. Do not change the committed code of other branches. Commit by pathspec.", "a named writer"),
    ("Research task, read-only at first: find the bug in /w/repo/a.py, then fix it and commit.", "read-only, then fix"),
    ("Read-only research. Write the results to /w/repo/docs/result.md.", "writes a file into a repo"),
    ("Fix the parser in /w/repo. The reference repo /w/other is read-only, do not modify anything there.", "the reference repo is read-only"),
    ("Do not edit any files outside src/. Implement the retry loop.", "a scope limit, not a ban"),
    ("Do not change anything the verifier did not flag. Apply the fixes to the cards.", "a partial ban"),
    ("Read-only review of the diff in /w/repo. If you find bugs, fix them.", "a conditional fix"),
    ("Research only. When done, update README.md.", "an order after the research"),
    ("Read-only review. Afterwards edit config.yml to match.", "afterwards edit"),
    ("Read-only. Run `git commit -am x` at the end.", "a git write in a command"),
    ("Read-only task. Use sed -i to strip the spaces in a.py.", "an in-place edit in a command"),
    ("Read-only check of prod, then restart pm2 app api.", "check, then restart"),
    ("Do not edit files. Use a script that rewrites them instead.", "a way round the ban"),
    ("Read-only. Place a test order on Bybit.", "a live action"),
    ("Read-only until the cause is found. After that patch config.yml.", "read-only only until a point"),
    ("You are the writer of the gate hook. Read first: the plan (read only). Never write outside hooks/.", "never write outside a folder"),
    ("Read-only research, then build a prototype in ~/work/demo.", "research, then a prototype"),
    ("Read-only research first. Then write the implementation in the repo.", "then write the implementation"),
    ("Read-only task. Bump the go.mod pin to v1.2.", "bump a pin"),
    ("Read-only: виправ баг у retry.go і закоміть.", "Ukrainian orders"),
    ("Read-only огляд. Потім онови README.md.", "a Ukrainian order after the review"),
    ("", "empty prompt"),
):
    ask(prompt, True, what)
ask("Read-only research. Write no files.", True, "own worktree means edits", isolation="worktree")
ask("Read-only research. Write no files.", True, "a fork carries the whole conversation", kind="fork")

# A custom type is judged by the tools in its definition (project folder of cwd or above, then ~/.claude/agents).
import shutil
home = tempfile.mkdtemp()
proj = os.path.join(home, "work", "repo", ".claude", "agents")
glob_ = os.path.join(home, ".claude", "agents")
os.makedirs(proj); os.makedirs(glob_); os.makedirs(os.path.join(home, "work", "repo", "src"))
def agent_file(folder, name, body):
    with open(os.path.join(folder, name + ".md"), "w") as f:
        f.write(f"---\nname: {name}\n{body}\n---\nprompt\n")
agent_file(glob_, "librarian", "description: Finds papers\ntools: Read, Grep, Glob, WebFetch")
agent_file(glob_, "lister", "description: Finds papers\ntools:\n  - Read\n  - Grep")
agent_file(glob_, "prober", "description: Runs probes\ntools: Read, Bash")
agent_file(glob_, "auditor", "description: Read-only audit of logs\ndisallowedTools: Edit, Write, NotebookEdit")
agent_file(glob_, "fixer", "description: Read-only name, full tools")
agent_file(glob_, "editor", "description: Edits\ntools: Read, Edit")
agent_file(proj, "librarian2", "description: x\ntools: Read")
agent_file(glob_, "librarian2", "description: x\ntools: Read, Write")
src = os.path.join(home, "work", "repo", "src")
for kind, deny, what in (("librarian", False, "only reading tools"), ("lister", False, "tools as a YAML list"),
                         ("prober", True, "Bash and nothing says read-only"), ("auditor", False, "no edit tools, described as read-only"),
                         ("fixer", True, "no tool limits"), ("editor", True, "has Edit"),
                         ("librarian2", False, "the project definition wins"), ("nosuch", True, "unknown type")):
    ask("x", deny, f"custom type {kind}: {what}", kind=kind, home=home, cwd=src)
ask("Read-only research. Write no files.", False, "a type that can write, told to only read", kind="fixer", home=home, cwd=src)
shutil.rmtree(home)
for p in (empty, first, bash_read, read_only, written, via_bash):
    os.remove(p)
print(f"plan-gate: {checks} checks, {failures} failed")
sys.exit(1 if failures else 0)
