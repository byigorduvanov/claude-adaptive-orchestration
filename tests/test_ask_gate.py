#!/usr/bin/env python3
"""ask-gate.py: a mid-task AskUserQuestion with a Recommended option is denied; up-front and exception questions pass."""
import json
import os
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "ask-gate.py")
failures = 0


def check(ok, what):
    global failures
    if not ok:
        failures += 1
        print("FAIL", what)


def transcript(calls, prompt_after=False):
    fd, p = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps({"type": "user", "message": {"content": "зроби фічу"}}) + "\n")
        for name, inp in calls:
            f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "x", "name": name, "input": inp}]}}) + "\n")
            f.write(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "x", "content": "ok"}]}}) + "\n")
        if prompt_after:
            f.write(json.dumps({"type": "user", "message": {"content": "<task-notification>agent done</task-notification>"}}) + "\n")
            f.write(json.dumps({"type": "user", "message": {"content": "нова задача"}}) + "\n")
    return p


def ask(transcript_path, question, labels):
    inp = {"tool_name": "AskUserQuestion", "tool_use_id": "cur", "transcript_path": transcript_path,
           "tool_input": {"questions": [{"question": question, "header": "h", "multiSelect": False,
                                         "options": [{"label": l, "description": "d"} for l in labels]}]}}
    r = subprocess.run([sys.executable, HOOK], input=json.dumps(inp), capture_output=True, text=True)
    return r.returncode, "deny" in r.stdout


looked = transcript([("Bash", {"command": "ls"}), ("Read", {"file_path": "/a"})])
edited = transcript([("Read", {"file_path": "/a"}), ("Edit", {"file_path": "/a/b.py"})])
many = transcript([("Bash", {"command": "ls"})] * 16)
bash_write = transcript([("Bash", {"command": "sed -i s/a/b/ x.py"})])
tmp_log = transcript([("Bash", {"command": "make test > /tmp/log 2>&1"})])
plan_write = transcript([("Write", {"file_path": "/Users/me/work/.plans/2026-11-28-x.md", "content": "goal"})])
worktree_edit = transcript([("Edit", {"file_path": "/r/.claude/worktrees/x/src/main.py"})])
src_memory = transcript([("Edit", {"file_path": "/r/internal/memory/pool.go"})])
bash_plan = transcript([("Bash", {"command": "cat > ~/work/.plans/2026-11-28-x.md <<'EOF'\ngoal\nEOF"})])
new_prompt = transcript([("Edit", {"file_path": "/a/b.py"})], prompt_after=True)
# 2026-12-07 replay (2aa6f345, 87321179): a `>` inside quoted SQL or a heredoc body is not a redirect.
sql_dq = transcript([("Bash", {"command": "ssh box \"sudo -u postgres psql -d statistics -At -c \\\"select source, count(distinct token) from trades where created_at>now()-interval '60 days' group by 1\\\"\""})])
sql_sq = transcript([("Bash", {"command": "ssh box 'psql -c \"select count(*) from trades t where t.created_at > now()\"' 2>&1 | head"})])
heredoc_py = transcript([("Bash", {"command": "python3 - <<'EOF'\nrows = [r for r in post if r['off'] >= start and r['spread'] > 0.5]\nprint(len(rows))\nEOF"})])
heredoc_write = transcript([("Bash", {"command": "cat > src/x.py <<'EOF'\nx = 1\nEOF"})])
quoted_target = transcript([("Bash", {"command": "echo \"a b\" > \"out/my file.txt\""})])
export = transcript([("Bash", {"command": "ssh box \"sudo -u postgres psql -q\" < /tmp/la_export.sql > data/raw/market_trades.csv"})])

cases = [
    (looked, "Which cap?", ["352 (Recommended)", "384"], False, "up-front question after looking passes"),
    (edited, "Which cap?", ["352 (Recommended)", "384"], True, "after an Edit, Recommended option is denied"),
    (edited, "Яка межа?", ["352 (Рекомендовано)", "384"], True, "Ukrainian Recommended label is denied too"),
    (many, "Which cap?", ["352 (Recommended)", "384"], True, "after 16 tool calls it is mid-task"),
    (bash_write, "Which cap?", ["352 (Recommended)", "384"], True, "sed -i counts as an edit"),
    (tmp_log, "Which cap?", ["352 (Recommended)", "384"], False, "a log redirect into /tmp is not an edit"),
    (edited, "Which cap?", ["352", "384"], False, "mid-task without a Recommended option passes (owner-only choice)"),
    (edited, "Teardown the box i-0abc now?", ["Terminate (Recommended)", "Keep"], False, "teardown question passes"),
    (edited, "Видалити старі гілки?", ["Так, видалити (Рекомендовано)", "Ні"], False, "deletion question passes"),
    (edited, "Що робити в живій 17s, якщо немає капи?", ["Безпечний набір (Рекомендовано)", "Пропустити"], False, "live-trading parameter question passes"),
    (edited, "Бонуси коштують 50.5 % прибутку. Що зменшуємо?", ["Нічого (Рекомендовано)", "Бонуси"], True, "fcc766d3: needless mid-task question is denied"),
    (edited, "Яку пропозицію обрати?", ["Перша (Рекомендовано)", "Друга"], True, "'пропозиція' is not 'позиція': denied"),
    (edited, "Sort order: by date or name?", ["Date (Recommended)", "Name"], True, "'sort order' is not an order: denied"),
    (edited, "Close the position now?", ["Close (Recommended)", "Hold"], False, "position question passes"),
    (plan_write, "Which cap?", ["352 (Recommended)", "384"], False, "writing the plan file first is not a mid-task edit"),
    (worktree_edit, "Which cap?", ["352 (Recommended)", "384"], True, "edit inside .claude/worktrees is a code edit"),
    (src_memory, "Which cap?", ["352 (Recommended)", "384"], True, "edit in src/memory is a code edit"),
    (bash_plan, "Which cap?", ["352 (Recommended)", "384"], False, "plan written via Bash is planning"),
    (edited, "Wipe the staging DB?", ["Wipe (Recommended)", "Keep"], False, "wipe question passes"),
    (edited, "Скільки грошей виділити?", ["100 (Рекомендовано)", "50"], False, "money amount question passes"),
    (new_prompt, "Which cap?", ["352 (Recommended)", "384"], False, "a new owner prompt resets the count; a task-notification does not count as one"),
    (sql_dq, "Which cap?", ["352 (Recommended)", "384"], False, "2aa6f345: `created_at>now()` inside a quoted psql query is not an edit"),
    (sql_sq, "Which cap?", ["352 (Recommended)", "384"], False, "a `>` inside single-quoted SQL is not an edit"),
    (heredoc_py, "Which cap?", ["352 (Recommended)", "384"], False, "a comparison inside a python heredoc is not an edit"),
    (heredoc_write, "Which cap?", ["352 (Recommended)", "384"], True, "cat > file <<EOF is still an edit"),
    (quoted_target, "Which cap?", ["352 (Recommended)", "384"], True, "a redirect into a quoted path is still an edit"),
    (export, "Which cap?", ["352 (Recommended)", "384"], True, "a redirect after a quoted ssh command is still an edit"),
    (edited, "Що робити, коли приходить сигнал по монеті, для якої трейдер НЕ встиг заздалегідь підготувати й перевірити покупку?", ["Пропускати (Recommended)", "Повільний запасний вхід"], False, "87321179: what the live trader does at a signal (покупка, вхід) passes"),
    (edited, "Які вхідні дані брати для звіту?", ["CSV (Recommended)", "JSON"], True, "'вхідні дані' is not a trade entry: denied"),
    ("/nonexistent.jsonl", "Which cap?", ["352 (Recommended)", "384"], False, "no transcript: never block"),
]
for path, q, labels, want_deny, what in cases:
    code, denied = ask(path, q, labels)
    check(code == 0 and denied == want_deny, f"{what}: exit {code}, denied {denied}")
bad = tempfile.mkstemp(suffix=".jsonl")[1]
open(bad, "w").write(json.dumps({"type": "assistant", "message": "oops"}) + "\n" + json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "x", "name": "Bash", "input": "ls"}]}}) + "\n")
inp = {"tool_name": "AskUserQuestion", "tool_use_id": "cur", "transcript_path": bad, "tool_input": {"questions": [{"question": "Which cap?", "options": [{"label": "352 (Recommended)"}]}]}}
r = subprocess.run([sys.executable, HOOK], input=json.dumps(inp), capture_output=True, text=True)
check(r.returncode == 0 and not r.stderr, f"malformed transcript lines: exit {r.returncode}, no traceback")
r = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True)
check(r.returncode == 0 and not r.stdout, "bad input: silent exit 0")
# an unattended goal-loop run (marker line in the first prompt) is always denied; a marker quoted inline or sent later is not
def first_prompt(*texts):
    fd, p = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        for t in texts:
            f.write(json.dumps({"type": "user", "message": {"content": t}}) + "\n")
    return p
MARK = "[unattended-run goal=g1]"
runs = [((MARK + "\nRun one goal-loop run.",), True, "marker line in the first prompt"),
        (("<task-notification>x</task-notification>", MARK), True, "an app event before the first prompt is skipped"),
        (("see " + MARK + " inline",), False, "marker quoted inside a line"),
        (("зроби фічу", MARK), False, "marker in a later prompt")]
for texts, want, what in runs:
    code, denied = ask(first_prompt(*texts), "Which source?", ["A", "B"])
    check(code == 0 and denied == want, f"unattended, {what}: exit {code}, denied {denied}")
print(f"ask-gate: {len(cases) + 2 + len(runs)} cases, {failures} failures")
sys.exit(1 if failures else 0)
