#!/usr/bin/env python3
"""delete-gate.py: terminating a server on the protected list is refused (deny, never an owner prompt); any other
server goes through; ids the hook cannot read are refused; files, git and Docker are never touched."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HOOK = os.environ.get("DELETE_GATE_HOOK") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "delete-gate.py")
tdir = tempfile.mkdtemp(prefix="dg-test-")
LIST = os.path.join(tdir, "protected-servers.txt")
with open(LIST, "w") as f:
    f.write("# Protected servers\n"
            "i-0ddddddddddddddd4  trading-prod-az4\n"
            "i-0ccccccccccccccc3  books-recorder-xl   # recorder\n"
            "# i-0bbbbbbbbbbbbbbb2 a commented-out id stays protected\n"
            "203.0.113.10  stats-db\n")
ENV = dict(os.environ, PROTECTED_SERVERS=LIST, CLAUDE_CONFIG_DIR=tdir)
P, Q, R = "i-0ddddddddddddddd4", "i-0ccccccccccccccc3", "i-0bbbbbbbbbbbbbbb2"  # protected
A, B = "i-0aaaaaaaaaaaaaaa1", "i-0123456789abcdef0"  # not on the list
T = "aws ec2 terminate-instances --instance-ids "

DENY = [
    # protected ids, alone or next to deletable ones, in any spelling the shell joins
    T + P,
    T + R,
    "aws --region ap-northeast-1 ec2 terminate-instances --instance-ids " + Q,
    T + A + " " + P,
    T + A + "," + P,
    T + A + " i-0dddd\"\"ddddddddddd4",
    T + A + " i-0dddd\\\nddddddddddd4",
    "aws ec2 terminate\\\n-instances --instance-ids " + P,
    T + A + " \"" + P + "\"",
    T + P.upper().replace("I-", "i-"),
    "export AWS_PROFILE=staging; " + T + A + " --output text; " + T + P,
    "op run -- " + T + P,
    "python3 -m awscli ec2 terminate-instances --instance-ids " + P,
    "watch " + T + P,
    "sudo " + T + P,
    T + P + " && echo --dry-run",
    # a terminate hidden in a string, heredoc, pipe into a shell or alias: every id in the call counts
    "bash -c '" + T + P + "'",
    "ssh box '" + T + P + "'",
    "bash <<'EOF'\n" + T + P + "\nEOF",
    "echo '" + T + P + "' | sh",
    "shopt -s expand_aliases; alias t='" + T + P + "'; t",
    T + A + "; ssh box '" + T + P + "'",
    T + A + "; bash -c 'aws ec2 describe-instances --instance-ids " + P + "; " + T + B + "'",
    # ids the hook cannot read, or none at all
    T + "$(aws ec2 describe-instances --filters Name=tag:run,Values=x --query 'R[].I[].InstanceId' --output text)",
    "IDS=$(cat ids.txt); " + T + "$IDS",
    "cat ids.txt | xargs " + T.strip(),
    "aws ec2 terminate-instances --cli-input-json file://t.json",
    T + A + " i-{0ddddddddddddddd4,0bbbbbbbbbbbbbbb2}",
    T + A + " `cat more.txt`",
    "for i in " + P + "; do " + T + "$i; done",
    "aws ec2 terminate-instances",
    # review 2026-12-12: a terminate stored in a variable, run by env -S or python, a built command word, a comment
    # or quoted --dry-run, a contradicting --no-dry-run, ANSI-C quoting that drifts the scanner's quote state
    "X='" + T + P + "'; $X",
    "env -S '" + T + P + "'",
    "python3 -c \"import subprocess; subprocess.run(['aws','ec2','terminate-instances','--instance-ids','" + P + "'])\"",
    "aws ec2 terminate-${X:-instances} --instance-ids " + P,
    "aws ec2 terminate-$(echo instances) --instance-ids " + P,
    "aws ec2 $'\\x74erminate-instances' --instance-ids " + P,
    "C=terminate; aws ec2 ${C}-instances --instance-ids " + P,
    T + P + " # --dry-run",
    T + P + " --query 'x --dry-run'",
    "aws ec2 terminate-instances --dry-run --no-dry-run --instance-ids " + P,
    "echo $'\\'' ; " + T + P + " ; echo \\'",
    "echo 'terminate-instances sent' | sh; aws ec2 describe-instances --instance-ids " + P,
    "bash <<'EOF'\naws ec2 terminate-${X:-instances} --instance-ids " + P + "\nEOF",
    # re-check 2026-12-12: commands that run strings are not text commands
    "git -c alias.t='!aws ec2 terminate-instances --instance-ids " + P + "' t",
    "awk 'BEGIN{system(\"aws ec2 terminate-instances --instance-ids " + P + "\")}'",
    "echo x | sed 'e aws ec2 terminate-instances --instance-ids " + P + "'",
    T + P + " < /dev/null",
    "AWS_PROFILE=$X " + T + P,
]
PASS = [
    # review 2026-12-12: `$`, `{`, `<` or backticks outside the ids of the terminate command are not hidden ids
    T + A + " --query 'TerminatingInstances[].{Id:InstanceId}'",
    T + A + " --query=TerminatingInstances[].{Id:InstanceId} --output text",
    T + A + " && echo \"done $(date)\"",
    "cd $HOME; " + T + A,
    T + A + "; echo 'cost $5'",
    T + A + "; aws ec2 describe-instances --instance-ids " + A + " --query 'Reservations[].Instances[].{id:InstanceId}'",
    T + A + " --query 'x[?a==`1`]'",
    T + A + "; echo 'terminate-instances sent'; aws ec2 describe-instances --instance-ids " + P,
    T + P + " --dry-run 2>&1 | tail -3",
    "aws ec2 describe-instances --filters Name=instance-state-name,Values=terminated --region $AWS_REGION",
    # re-check 2026-12-12: false denies of a literal unlisted id, file names, mentions in strings with no id
    T + A + " </dev/null",
    "AWS_PROFILE=$X " + T + A,
    "claude -p 'explain how aws ec2 terminate-instances is gated'",
    "rm scripts/ec2/terminate-instances.sh",
    "python3 tools/ec2/terminate-instances.py --help",
    T + A + "; echo $'a'",
    T + "i-0164164164164164a; echo $'x'",
    T + A + " && echo \"terminated$(date)\"",
    T + A + "; echo 'terminate(1)'",
    T + A + " > terminate-instances.log; aws ec2 describe-instances --instance-ids " + P,
    "sudo ls /root; git commit -m 'about aws ec2 terminate-instances " + P + "'",
    # text fed to python or written to a file is not run, even with a built command word in it
    "python3 - <<'EOF'\ncases = ['aws ec2 terminate-${X:-instances} --instance-ids " + P + "']\nEOF",
    "cat > t.py <<'EOF'\nT = \"aws ec2 $'\\x74erminate-instances' --instance-ids " + P + "\"\nEOF",
    # not on the list: our probe boxes, anyone's test boxes
    T + A,
    T + A + " " + B,
    T + A + "," + B,
    T + A + " --region ap-northeast-1 --query 'TerminatingInstances[].[InstanceId,CurrentState.Name]' --output text",
    "aws ec2 terminate-instances --region $AWS_REGION --instance-ids " + A,
    "op run -- " + T + A + " --region ap-northeast-1 2>&1 | tail -3",
    "ssh box '" + T + A + "'",
    # 2026-12-11: a describe of the recorder next to the teardown terminates nothing
    "export AWS_PROFILE=staging AWS_REGION=ap-northeast-1; " + T + A + " " + B + " --output text; ssh rec 'systemctl --user is-active x; rm -f /tmp/p.py'; sleep 20; aws ec2 describe-instances --instance-ids " + A + " --output text; aws ec2 describe-instances --instance-ids " + Q + " --output text; cd /tmp && git worktree list",
    # dry runs and mentions are not teardowns
    "aws ec2 terminate-instances --dry-run --instance-ids " + P,
    "aws ec2 describe-instances --instance-ids " + P,
    "python3 - <<'EOF'\nnote = 'aws ec2 terminate-instances with $(…) ids " + P + "'\nEOF",
    "cat > notes.md <<'EOF'\naws ec2 terminate-instances --instance-ids $IDS\nEOF",
    "grep -rn terminate-instances notes/",
    "git commit -m 'gate: aws ec2 terminate-instances of " + P + " is refused'",
    # files, git, Docker: never this hook's business
    "rm -rf ~/work/some-project", "rm -rf /tmp/x", "git reset --hard origin/main", "git clean -fdx",
    "docker system prune -af --volumes", "colima delete -f", "ssh box 'rm -rf /srv/data'", "ls -la", "",
]
SFR = "aws ec2 cancel-spot-fleet-requests --spot-fleet-request-ids sfr-73fbd2ce-aa30-494c-8788-1cee4EXAMPLE"
FL = "aws ec2 delete-fleets --fleet-ids fleet-12a34b55-67cd-8ef9-ba9b-9208dEXAMPLE"
# 2027-01-01: a fleet cancel that also terminates, a teardown in a string git runs, glued redirections, shifts
DENY += [
    SFR + " --terminate-instances",
    SFR + " --terminate-instances>log",
    SFR + " --terminate-inst",
    FL + " --terminate-instances",
    "aws --region x ec2 cancel-spot-fleet-requests --terminate-instances --spot-fleet-request-ids $ID",
    "sudo " + SFR + " --terminate-instances",
    SFR + " \\\n  --terminate-instances",
    SFR + " \"--terminate-instances\"",
    "ssh box '" + SFR + " --terminate-instances'",
    "bash -c '" + SFR + " --terminate-instances'",
    "echo '" + SFR + " --terminate-instances' | sh",
    "bash <<'EOF'\n" + SFR + " --terminate-instances\nEOF",
    "X=$(" + SFR + " --terminate-instances)",
    SFR + " --dry-run --no-dry-run --terminate-instances",
    "aws ec2 cancel-spot-fleet-requests --cli-input-json file://x.json",
    SFR + " --no-terminate-instances; " + SFR + " --terminate-instances",
    T + A + "; " + SFR + " --terminate-instances",
    "git -c core.pager=\"" + SFR + " --terminate-instances\" log",
    "git -c core.pager=\"" + T + P + "\" log",
    "git -c core.pager='" + T + P + "' log",
    "git -C /r -c user.name=x -c core.pager='" + T + P + "' log",
    "git -c core.sshCommand='" + T + P + "' fetch",
    "git -c core.editor='" + T + P + "' commit",
    "git -c alias.x='!" + T + P + "' x",
    "git -c Alias.x='!" + T + P + "' x",
    "git config core.pager '" + T + P + "'; git log",
    "git rebase -x '" + T + P + "' HEAD~1",
    "git rebase --exec='" + T + P + "' HEAD~1",
    "git submodule foreach '" + T + P + "'",
    "git bisect run " + T + P,
    "git fetch --upload-pack='" + T + P + "' o",
    "GIT_PAGER='" + T + P + "' git log",
    "GIT_SSH_COMMAND='" + T + P + "' git fetch",
    "git -c core.pager='" + T + "$ID' log",
    T + P + ">/dev/null",
    T + A + ">log " + P,
    "echo $((1<<2))\n" + T + P,
    "(( x<<=1 ))\n" + T + P,
    # the round that tried to break the fix
    "X='" + SFR + " --terminate-instances'; $X",
    "echo sfr-1 | xargs aws ec2 cancel-spot-fleet-requests --terminate-instances --spot-fleet-request-ids",
    SFR + " --terminate-instances # --dry-run",
    "git grep -O'" + T + P + "' x",
    "git -c core.pager=\"bash -c '" + T + P + "'\" log",
]
PASS += [
    SFR,
    SFR + " --no-terminate-instances",
    SFR + " --no-terminate-instances>log",
    FL + " --no-terminate-instances",
    SFR + " --terminate-instances --dry-run",
    "ssh box '" + SFR + " --no-terminate-instances'",
    "echo '" + SFR + " --terminate-instances'",
    "git commit -m 'gate: " + SFR + " --terminate-instances is refused'",
    "cat > n.md <<'EOF'\n" + SFR + " --terminate-instances\nEOF",
    "grep -rn 'cancel-spot-fleet-requests --terminate-instances' docs/ec2 ec2",
    "grep -rn 'ec2 delete-fleets --fleet-ids fleet-0abc --terminate-instances' .",
    "rg '" + T + P + "' .",
    "claude -p 'how is aws ec2 cancel-spot-fleet-requests --terminate-instances gated'",
    "aws ec2 describe-spot-fleet-requests --query 'x[?State==`terminated`]'",
    "git -c core.pager=\"" + T + A + "\" log",
    "git -c core.pager=cat log --grep '" + T + P + "'",
    "git -c user.name=x commit -m '" + T + P + "'",
    "git commit -m 'git -c core.pager=\"" + T + P + "\" log is refused'",
    "git commit -m 'rebase --exec: " + T + P + "'",
    "GIT_AUTHOR_NAME=x git commit -m '" + T + P + "'",
    "git log --grep='" + T + P + "'",
    T + A + ">/dev/null",
    T + A + ">log 2>&1",
    T + A + " > >(tee log)",
    T + A + " >log-$(date +%s).txt",
    "echo $((1<<2))\n" + T + A,
    "echo $((1<<2)); cat > n.md <<EOF\n" + T + P + "\nEOF",
]
failures = 0


def run(cmd, env=ENV):
    data = {"tool_name": "Bash", "tool_input": {"command": cmd}}
    return subprocess.run([sys.executable, HOOK], input=json.dumps(data), capture_output=True, text=True, env=env)


for cases, want in ((DENY, True), (PASS, False)):
    for cmd in cases:
        r = run(cmd)
        got = '"deny"' in r.stdout
        if r.returncode != 0 or got != want or '"ask"' in r.stdout:
            failures += 1
            print("FAIL", "deny" if want else "pass", repr(cmd), "->", (r.stdout or r.stderr)[:200])
# a missing list refuses every terminate (fail closed), and the reason names the list
r = run(T + A, dict(ENV, PROTECTED_SERVERS=os.path.join(tdir, "nope.txt")))
if '"deny"' not in r.stdout or "nope.txt" not in r.stdout:
    failures += 1
    print("FAIL missing list ->", r.stdout[:200])
# an emptied list refuses every terminate too
EMPTY = os.path.join(tdir, "empty.txt")
with open(EMPTY, "w") as f:
    f.write("# nothing here\n")
r = run(T + A, dict(ENV, PROTECTED_SERVERS=EMPTY))
if '"deny"' not in r.stdout:
    failures += 1
    print("FAIL empty list ->", r.stdout[:200])
# the deny reason tells the session what to do, and the hook never prompts the owner
r = run(T + P)
if "protected-server list" not in r.stdout or "never terminate" not in r.stdout:
    failures += 1
    print("FAIL reason ->", r.stdout[:200])
for bad in ("nope", "[1, 2]", '{"tool_name": "Bash", "tool_input": ["x"]}', '{"tool_name": "Bash", "tool_input": {"command": "rm -rf /tmp/x"}, "cwd": 5}'):
    r = subprocess.run([sys.executable, HOOK], input=bad, capture_output=True, text=True, env=ENV)
    if r.returncode != 0 or r.stdout:
        failures += 1
        print("FAIL bad input", bad, r.stdout[:80], r.stderr[-200:])
shutil.rmtree(tdir)
print(f"delete-gate: {len(DENY) + len(PASS) + 7} cases, {failures} failures")
sys.exit(1 if failures else 0)
