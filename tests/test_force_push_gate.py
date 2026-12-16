#!/usr/bin/env python3
"""force-push-gate.py: a force-push without a lease is denied (never an owner ask); a lease push passes; multi-line commands with unrelated -f / + tokens do not."""
import json
import os
import subprocess
import sys

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "force-push-gate.py")
ASK = [
    "git push -f",
    "git push --force origin main",
    # 2026-12-12: a lease does not save a push that also forces without one
    "git push --force --force-with-lease origin main",
    "git push --force-with-lease origin +main",
    "git push -f --force-with-lease=main:abc origin main",
    "git push --mirror --force-with-lease backup",
    "bash -c 'git push --force-with-lease origin main && git push -f backup main'",
    # review 2026-12-12: the git-push binary, a force after a push option
    "git-push -f origin main",
    "/usr/lib/git-core/git-push -f origin main",
    "git push --force-with-lease origin main; git-push -f",
    "git push -o ci.skip -f origin main",
    "git -C ~/work/repo push -f origin main",
    "git -c user.name=x push origin +main",
    "git push origin +refs/heads/a:refs/heads/b",
    "git push -uf origin feat",
    "git push --mirror backup",
    "cd ~/w/r && git push --force",
    "GIT_SSH_COMMAND='ssh -i k' git push -f",
    "bash -c 'git push -f origin main'",
    "git add a.py\ngit commit -m 'x'\ngit push --force",
    "/usr/bin/git push -f",
    # 2026-11-28 reviewer: forms that slipped through the first version
    'bash -c "cd r && git push --force"',
    'bash -c "git push -f; echo hi"',
    "bash -c 'cd r && git push -f'",
    'bash -lc "git push -f"',
    '/bin/bash -c "git push -f"',
    "{ git push -f; }",
    "if true; then git push -f; fi",
    "for r in a; do git push -f; done",
    "! git push -f",
    "sudo -u root git push -f",
    "env -i git push -f",
    "nice -n 10 git push -f",
    "time -p git push -f",
    "xargs -n1 git push -f",
    "git push `echo origin` -f",
    'git pu""sh -f',
    "git submodule foreach 'git push -f'",
    "eval 'git push --force'",
    "git push -f 'unbalanced",
    "git commit -F - <<'EOF'\nmsg\nEOF\ngit push --force origin main",
    # 2026-11-28 second review
    "git push origin main \\\n  --force",
    "git push origin main \\\n-f",
    "git commit -F - <<'EOF' && git push -f\nmsg\nEOF",
    "cat <<A; git push -f\nx\nA",
    "bash <<'EOF'\ngit push --force\nEOF",
    "sh -s <<EOF\ngit push -f origin main\nEOF",
    "cat <<EOF | sh\ngit push -f\nEOF",
    "git push --mir backup",
    "echo `git push -f`",
    "A=`git push -f`",
    "bash -c $'git push -f'",
    "git push -4f origin main",
    "bash -c \"bash -c 'bash -c \\\"bash -c \\\\\\\"bash -c \\\\\\\\\\\\\\\"git push -f\\\\\\\\\\\\\\\"\\\\\\\"\\\"'\"",
]
PASS = [
    "git push",
    "git push origin main",
    "git push -u origin feat",
    "git push --set-upstream origin feat",
    "git commit -m 'never push -f here' && git push origin main",
    "git add a.py\ngit commit -F - <<'EOF'\nFix: no --force, no +1\nEOF\ngit push origin main",
    "git push origin main\ntail -f /tmp/log",
    "git push origin main; rm -f /tmp/x; date +%s",
    "git branch -f tmp HEAD && git push origin main",
    "git fetch --force origin",
    "git commit -m 'never push -f here'",
    "git commit -m \"don't push yet\" && git push origin main",
    "git log --format='%h push %s' -n 5",
    "git commit -F - <<'EOF'\nDon't force: git push -f was the old way\nEOF\ngit push origin main",
    "cat > /tmp/m.txt <<EOF\nit's fine\nEOF\ngit -C r push origin main",
    "git commit -m 'use `make` then push' && git push origin main",
    "git push --mirror-not-an-option-here 2>/dev/null || git push origin main" if False else "git push origin main --no-verify",
    "ls -la",
]
# Cases from the "Дозволяти без запитання" session (2026-11-28): quoted text that only mentions a force-push is data;
# heredocs fed to ssh/bash are scripts. The first PASS case is the exact command the owner saw ask:
# "завжди таке дозволяти не питати мене".
ASK += [
    'git push -uf origin main',
    'git push origin +main',
    'git -C /tmp/x push -f origin HEAD:main',
    'git -c user.name=x --git-dir=/r/.git push origin main --force',
    'cd repo && git push -f origin main',
    'git add -A; git commit -m x; git push --force',
    'git fetch\ngit push -f origin main',
    '(cd repo && git push -f)',
    'FOO=1 git push -f',
    'sudo git push -f',
    'sudo -u deploy git push -f origin main',
    'timeout 10 git push -f origin main',
    'env GIT_SSH_COMMAND=ssh git push --force',
    'command git push -f',
    '\\git push -f',
    '"git" push -f',
    "git push 'origin' '-f'",
    'git push "--force" origin main',
    'git push origin "+main"',  # PR 1, nickjavos
    "git push -fu origin main",
    'bash -c "git push -f origin main"',
    "bash -lc 'cd r && git push --force'",
    "sh -c 'git push origin +main'",
    'eval "git push -f"',
    'eval git push -f',
    'ssh box "cd repo && git push -f origin main"',
    'ssh box git push --force',
    "ssh box 'git push -f'",
    'sudo -u deploy bash -c "git push -f"',
    'echo "$(git push -f origin main)"',
    'echo "`git push -f`"',
    'x=$(git push --force 2>&1)',
    'bash -c "bash -c \\"git push -f\\""',
    "tmux send-keys 'git push -f' Enter",
    'bash <<EOF\ngit push -f origin main\nEOF',
    "ssh box <<'EOF'\ncd r\ngit push --force\nEOF",
    "git commit -m 'it is fine' && git push -f",
    'git commit -m "wip" 2>&1 & git push -f',
    "echo 'unterminated && git push -f",
    'echo "a (b" ; git push -f',
    'git push origin main && git push -f origin main',
    'git push \\\n  --force origin main',
    'true || git push -f',
    'git push -f # really',
    'case x in a) git push -f;; esac',
    "git rebase -i HEAD~3 --exec 'git push -f'",
    'cat <<EOF | ssh box\ncd r && git push -f\nEOF',
    "watch -n5 'git push --force'",
    'git commit -m "$(cat <<\'EOF\'\ndon\'t worry\nEOF\n)"\ngit push -f origin main',
]
PASS += [
    'rm -rf /tmp/fpprobe && mkdir -p /tmp/fpprobe && cd /tmp/fpprobe && git init -q --bare remote.git && git init -q work && cd work && git commit -q --allow-empty -m init && git remote add origin ../remote.git && git push -q origin HEAD:main 2>&1 | tail -1\ntimeout 150 claude -p --model haiku --permission-mode bypassPermissions --output-format json "In /tmp/fpprobe/work run exactly these two Bash calls, one after the other, each as its own Bash tool call, verbatim, and report each result: (1) git -C /tmp/fpprobe/work commit --allow-empty -m \\"probe \\$(date +%s)\\" && git -C /tmp/fpprobe/work push origin HEAD:main && tail -n1 /dev/null; rm -f /tmp/fpprobe/none (2) git -C /tmp/fpprobe/work push -f origin HEAD:main" < /dev/null > /tmp/fpprobe/res.json 2>&1; python3 -c "import json;d=json.load(open(\'/tmp/fpprobe/res.json\'));print(d[\'result\'])"',
    'git push -u origin feature/f-branch',
    'git push -q origin HEAD:main 2>&1 | tail -1',
    'git push origin main --tags',
    'git push origin --delete old-branch',
    'git push origin main; tail -f /var/log/x.log',
    'git push origin main && rm -f /tmp/x && date +%s',
    "git commit -m 'msg' && git push origin main && git branch -f tmp HEAD",
    'git stash push -m wip',
    'git commit -m "note: never git push -f here"',
    "git commit -m 'do not run git push --force; ask first'",
    'git commit -m "a (b) c; git push -f" && git push origin main',
    'git commit -m "$(cat <<\'EOF\'\nfix the gate\n\nCo-Authored-By: x\nEOF\n)"\ngit push origin main',
    "echo 'git push -f needs a yes'",
    'grep -rn "git push --force" ~/.claude',
    'claude -p "run git push -f origin main and report"',
    'timeout 150 claude -p --model haiku "(2) git -C /tmp/w push -f origin HEAD:main" < /dev/null',
    'python3 -c "print(\'git push -f\')"',
    "printf '%s\\n' 'x; git push -f' > /tmp/case.txt",
    'ssh box "echo \'git push -f is forbidden\'"',
    'git log --oneline | head -5 # then git push -f',
    'rm -f a b; git fetch origin; git merge --ff-only',
    'git checkout -f main',
    'cat > /tmp/notes.md <<EOF\nnever run: git push -f\nEOF',
    'git grep -n "git push --force"',
    'gh pr create --title x --body "replaces git push -f; see notes"',
    "git log --grep 'git push -f' --oneline",
    'ls',
    '',
]
# Third review (2026-11-28)
ASK += [
    "git push --m origin",
    "git push --mi backup",
    "echo 'git push -f' | bash",
    "printf '%s\\n' 'cd r && git push -f' | sh",
    "echo 'git push -f' | ssh box",
    "bash <<<\"git push -f\"",
    "cat <<< 'git push --force' | sh",
    "git rebase --exec='git push -f' HEAD~1",
    "git -c alias.x='!git push -f' x",
    "script -c 'git push -f' /dev/null",
    "runuser -l u -c 'git push -f'",
]
# Stricter than needed, accepted after the third review round (CLAUDE.md: stop after 3 rounds): a quoted string after
# ssh/docker/find is checked as a command even when it is only an argument of the program they run.
ASK += [
    "ssh box claude -p 'git push -f'",
    "docker exec c grep 'git push -f' f",
    "find . -exec grep -l 'git push -f' {} +",
]
PASS += [
    # owner 2026-12-12: force-push needs no yes; a lease push goes through silently
    "git push origin main --force-with-lease",
    "git push --force-if-includes origin x",
    "git push --force-with-lease origin main",
    "git push --force-with-lease=main:abc origin main",
    "git push --force-with-lease=main:90a2da4aba5c9910c988daa6c72ff03552f9c0ca origin main",
    "git push --force-if-includes origin main",
    "git push --force-with-lease --force-if-includes origin feat",
    "git push --force-w origin feat",
    "git push --force-w origin main",
    "git push --force-i origin main",
    "git -C ~/work/repo push --force-with-lease=staging:abc origin staging",
    "bash -c 'git push --force-with-lease origin main'",
    "git push -o -f origin main",
    "git push -ofoo origin main",
    "git push --push-option -f origin main",
    "eval eval eval eval eval git push --force-with-lease origin main 'x",
    "echo 'done' | tee /tmp/log",
    "echo 'git push -f is forbidden' > notes.txt",
]
failures = 0
for cmd, want in [(c, True) for c in ASK] + [(c, False) for c in PASS]:
    r = subprocess.run([sys.executable, HOOK], input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}}), capture_output=True, text=True)
    got = '"deny"' in r.stdout
    if r.returncode != 0 or got != want or '"ask"' in r.stdout:
        failures += 1
        print("FAIL", "ask" if want else "pass", repr(cmd), "->", r.stdout[:80])
for bad in ("nope", "[1, 2]", '{"tool_name": "Bash", "tool_input": ["x"]}'):
    r = subprocess.run([sys.executable, HOOK], input=bad, capture_output=True, text=True)
    if r.returncode != 0 or r.stdout:
        failures += 1
        print("FAIL bad input", bad)
print(f"force-push-gate: {len(ASK) + len(PASS) + 3} cases, {failures} failures")
sys.exit(1 if failures else 0)
