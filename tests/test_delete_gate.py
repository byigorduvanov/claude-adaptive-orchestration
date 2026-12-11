#!/usr/bin/env python3
"""delete-gate.py: terminating an EC2 server this session did not launch asks; files, git and Docker never do."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HOOK = os.environ.get("DELETE_GATE_HOOK") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "delete-gate.py")
HOME = os.path.expanduser("~")
PROJ = HOME + "/work/some-project"  # a non-scratch cwd; nothing is read there

# A session transcript that launched i-0aaaaaaaaaaaaaaa1 with tag Run=probe-1207 and key pair probe-key.
# Outside temp folders: git checks skip a repo under /tmp, /var/folders and $TMPDIR, so the fixtures live in ~/.cache.
os.makedirs(os.path.join(HOME, ".cache"), exist_ok=True)
tdir = tempfile.mkdtemp(prefix="dg-test-", dir=os.path.join(HOME, ".cache"))
# A fake config dir: the hook reads every transcript under $CLAUDE_CONFIG_DIR/projects for other sessions' launches.
cfg = os.path.join(tdir, "cfg")
os.makedirs(os.path.join(cfg, "projects", "proj"))
ENV = dict(os.environ, CLAUDE_CONFIG_DIR=cfg)
transcript = os.path.join(cfg, "projects", "proj", "sess.jsonl")
# Another of our sessions (a different transcript) launched i-0eeeeeeeeeeeeeee5 with its own tag and key pair.
with open(os.path.join(cfg, "projects", "proj", "other.jsonl"), "w") as f:
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "o1", "name": "Bash", "input": {"command": "aws ec2 run-instances --image-id ami-0123456789 --key-name other-key --tag-specifications 'ResourceType=instance,Tags=[{Key=Run,Value=other-1210}]'"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "o1", "content": '{"Instances": [{"InstanceId": "i-0eeeeeeeeeeeeeee5"}]}'}]}}) + "\n")
    # a grep that only mentions run-instances, and a launch call that also lists every box: neither makes ids ours
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "g1", "name": "Bash", "input": {"command": "grep -n run-instances notes.md"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "g1", "content": "12: aws ec2 run-instances -> i-0f00f00f00f00f00f"}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "l2", "name": "Bash", "input": {"command": "aws ec2 run-instances --image-id ami-1 --key-name other-key && aws ec2 describe-instances"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "l2", "content": "i-0eeeeeeeeeeeeeee6 i-0abcabcabcabcabc7"}]}}) + "\n")
    # malformed lines must not switch the check off
    f.write(json.dumps({"message": "aws ec2 run-instances"}) + "\n")
    f.write(json.dumps(["run-instances", 1]) + "\n")
    f.write("{not json run-instances\n")
    # a launch call whose describe is filtered by the launch's own key pair: its ids are ours
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "l3", "name": "Bash", "input": {"command": "IDS=$(aws ec2 describe-instances --filters Name=tag:Role,Values=probe Name=key-name,Values=own-key --output text); ID=$(aws ec2 run-instances --image-id ami-1 --key-name own-key --query 'Instances[].InstanceId' --output text); echo $IDS $ID"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "l3", "content": "i-0111111111111111a i-0222222222222222b"}]}}) + "\n")
    # launch, then describe the launched box by its variable: ours; describe by a variable from a file: not ours
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "l4", "name": "Bash", "input": {"command": "ID=$(aws ec2 run-instances --image-id ami-1 --key-name own-key --query 'Instances[0].InstanceId' --output text); aws ec2 wait instance-running --instance-ids $ID; aws ec2 describe-instances --instance-ids $ID --output text"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "l4", "content": "i-0333333333333333c 10.0.0.1"}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "l5", "name": "Bash", "input": {"command": "X=$(cat ids.txt); aws ec2 run-instances --image-id ami-1 --key-name own-key; aws ec2 describe-instances --instance-ids $X"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "l5", "content": "i-0444444444444444d i-0555555555555555e"}]}}) + "\n")
    # 2026-12-11: `--output text` puts each id after a tab or a newline; json.dumps of that hid every one of them
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "l6", "name": "Bash", "input": {"command": "launch(){ aws ec2 run-instances --image-id ami-1 --count $2 --key-name own-key --query 'Instances[].[InstanceId,PrivateIpAddress]' --output text; }; launch a 2"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "l6", "content": [{"type": "text", "text": "--- az4\ni-0666666666666666f\t10.0.0.1\ni-0777777777777777a\t10.0.0.2"}]}]}}) + "\n")
    # review 2026-12-11: ssh in a launch call (a heredoc or stdin can run aws remotely), a describe by a variable read
    # back from the launch's tee file (tee -a, other files, read before the launch) and a reassigned launch variable:
    # none proves the printed ids are ours
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "l7", "name": "Bash", "input": {"command": "aws ec2 run-instances --image-id ami-1 --key-name own-key --query 'Instances[].[InstanceId]' --output text | tee ab-box.txt; scp -q rec:bin ./b; ssh rec 'cat /etc/x | grep -E \"Exec|User\"; ulimit -n'; ID=$(cut -f1 ab-box.txt); aws ec2 describe-instances --instance-ids $ID --output text"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "l7", "content": "i-0888888888888888b\n1.2.3.4\trunning"}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "l8", "name": "Bash", "input": {"command": "aws ec2 run-instances --image-id ami-1 --key-name own-key --output text | tee ab.txt; ssh rec 'aws ec2 describe-instances --output text'"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "l8", "content": "i-0999999999999999c\ni-0f0f0f0f0f0f0f0f1"}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "l9", "name": "Bash", "input": {"command": "aws ec2 run-instances --image-id ami-1 --key-name own-key --output text | tee ab.txt; ID=$(cut -f1 old-boxes.txt); aws ec2 describe-instances --instance-ids $ID --output text"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "l9", "content": "i-0aaaaaaaaaaaaaaa9\ni-0f0f0f0f0f0f0f0f2"}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "l10", "name": "Bash", "input": {"command": "aws ec2 run-instances --image-id ami-1 --key-name own-key --output text | tee -a boxes.txt; ID=$(cat boxes.txt); aws ec2 describe-instances --instance-ids $ID --output text"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "l10", "content": "i-0f0f0f0f0f0f0f0f3"}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "l11", "name": "Bash", "input": {"command": "ID=$(aws ec2 run-instances --image-id ami-1 --key-name own-key --query 'Instances[0].InstanceId' --output text); ID=$(cat old.txt); aws ec2 describe-instances --instance-ids $ID --output text"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "l11", "content": "i-0f0f0f0f0f0f0f0f4"}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "l12", "name": "Bash", "input": {"command": "aws ec2 run-instances --image-id ami-1 --key-name own-key --output text; ssh rec <<'EOF'\naws ec2 describe-instances --output text\nEOF"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "l12", "content": "i-0f0f0f0f0f0f0f0f5"}]}}) + "\n")
with open(transcript, "w") as f:
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "aws ec2 run-instances --image-id ami-0123456789 --key-name probe-key --tag-specifications 'ResourceType=instance,Tags=[{Key=env,Value=staging},{Key=Run,Value=probe-1207}]'"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": '{"Instances": [{"InstanceId": "i-0aaaaaaaaaaaaaaa1"}]}'}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "aws ec2 describe-instances"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "content": "i-0bbbbbbbbbbbbbbb2 running"}]}}) + "\n")
    # a describe pinned to the run's own tag plus key pair lists a box launched by a script (output not captured)
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "t3", "name": "Bash", "input": {"command": "R=probe-1207; aws ec2 describe-instances --filters \"Name=tag:Run,Values=$R\" Name=key-name,Values=probe-key"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "t3", "content": "i-0ccccccccccccccc3 running"}]}}) + "\n")
    # a tag-only describe (the 2026-11-17 failure): what it lists is not proven ours
    f.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": "t4", "name": "Bash", "input": {"command": "aws ec2 describe-instances --filters Name=tag:Run,Values=probe-1207"}}]}}) + "\n")
    f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": "t4", "content": "i-0ddddddddddddddd4 running"}]}}) + "\n")

# Two git repos: one with uncommitted and untracked changes, one clean.
dirty = os.path.join(tdir, "dirty")
clean = os.path.join(tdir, "clean")
for d in (dirty, clean):
    os.makedirs(d)
    subprocess.run(f"git init -q && git -c user.email=a@b -c user.name=t commit -q --allow-empty -m i && echo a > f && git add f && git -c user.email=a@b -c user.name=t commit -q -m f", shell=True, cwd=d, check=True)
with open(os.path.join(dirty, "f"), "w") as f:
    f.write("changed\n")
with open(os.path.join(dirty, "new.txt"), "w") as f:
    f.write("untracked\n")
# Temp folder fixtures. Isolated (nothing outside temp to lose): a dirty full copy and a detached linked worktree of
# that copy. Not isolated: a detached linked worktree of the dirty repo (shared refs),
# a temp symlink to the dirty repo, a `cp -R` of a linked worktree of the dirty repo (its `.git` file
# points at the original's git dir), and a linked worktree in temp that sits on a branch of the owner's repo.
ttmp = os.path.realpath(tempfile.mkdtemp(prefix="dg-test-tmp-", dir="/tmp"))
tcopy = os.path.join(ttmp, "copy")
shutil.copytree(dirty, tcopy, symlinks=True)
tdet = os.path.join(ttmp, "detached")
subprocess.run(f"git -C {dirty} worktree add -q --detach {tdet} && echo x >> {tdet}/f", shell=True, check=True)
tdetin = os.path.join(ttmp, "detached-in")
subprocess.run(f"git -C {tcopy} worktree add -q --detach {tdetin} && echo x >> {tdetin}/f", shell=True, check=True)
tlink = os.path.join(ttmp, "link")
os.symlink(dirty, tlink)
wt = os.path.join(tdir, "wt")
subprocess.run(f"git -C {dirty} worktree add -q {wt} -b side && echo x >> {wt}/f", shell=True, check=True)
twtcopy = os.path.join(ttmp, "wtcopy")
shutil.copytree(wt, twtcopy, symlinks=True)
tbranch = os.path.join(ttmp, "branch")
subprocess.run(f"git -C {dirty} worktree add -q {tbranch} -b side2 && echo x >> {tbranch}/f", shell=True, check=True)

ASK = [  # (command, cwd)
    ("aws ec2 terminate-instances --instance-ids i-0123456789abcdef0", PROJ),
    ("aws --region ap-northeast-1 ec2 terminate-instances --instance-ids i-0bbbbbbbbbbbbbbb2", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0aaaaaaaaaaaaaaa1 i-0bbbbbbbbbbbbbbb2", PROJ),
    ("aws ec2 terminate-instances --instance-ids $(aws ec2 describe-instances --filters Name=tag:Run,Values=probe-1207 --query 'R[].I[].InstanceId' --output text)", PROJ),
    ("aws ec2 terminate-instances --instance-ids $(aws ec2 describe-instances --filters Name=tag:Project,Values=shared Name=key-name,Values=probe-key --output text)", PROJ),
    ("IDS=$(cat ids.txt); aws ec2 terminate-instances --instance-ids $IDS", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0ddddddddddddddd4", PROJ),
    ("TAG=$(cat /tmp/tag); aws ec2 terminate-instances --instance-ids $(aws ec2 describe-instances --filters \"Name=tag:Run,Values=$TAG\" Name=key-name,Values=probe-key --output text)", PROJ),
    ("aws ec2 terminate-instances --instance-ids $(aws ec2 describe-instances --filters Name=tag:env,Values=staging Name=key-name,Values=probe-key --output text)", PROJ),
    ("aws ec2 terminate-instances --instance-ids $(aws ec2 describe-instances --filters Name=tag:Run,Values=probe-1207 Name=key-name,Values=someone-elses-key --output text)", PROJ),
    ("aws ec2 terminate-instances --instance-ids $(aws ec2 describe-instances --filters Name=tag:Run,Values=probe-1207 Name=launch-time,Values=2020* --output text)", PROJ),
    # one of ours plus one nobody here launched; a describe with another session's tag but a foreign key pair
    ("aws ec2 terminate-instances --instance-ids i-0eeeeeeeeeeeeeee5 i-0ddddddddddddddd4", PROJ),
    ("aws ec2 terminate-instances --instance-ids $(aws ec2 describe-instances --filters Name=tag:Run,Values=other-1210 Name=key-name,Values=foreign-key --output text)", PROJ),
    # ids from a describe are not launches: tear a script-launched box down by its literal id after one yes
    ("aws ec2 terminate-instances --instance-ids $(aws ec2 describe-instances --filters Name=tag:Run,Values=other-1210 Name=key-name,Values=other-key --output text)", PROJ),
    ("aws ec2 terminate-instances --instance-ids $(aws ec2 describe-instances --filters Name=tag:Run,Values=probe-1207 Name=key-name,Values=probe-key --query 'R[].I[].InstanceId' --output text)", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0ccccccccccccccc3", PROJ),
    ("TAG=probe-1207; aws ec2 terminate-instances --instance-ids $(aws ec2 describe-instances --filters \"Name=tag:Run,Values=$TAG\" Name=key-name,Values=probe-key --output text)", PROJ),
    # a mention of run-instances is not a launch; a launch call that also lists boxes does not make them ours
    ("aws ec2 terminate-instances --instance-ids i-0f00f00f00f00f00f", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0abcabcabcabcabc7", PROJ),
    # ids hidden behind a variable, a file or xargs; a foreign id next to ours, even comma-joined
    ("aws ec2 terminate-instances --instance-ids $(cat /tmp/ids.txt); aws ec2 describe-instances --filters Name=tag:Run,Values=probe-1207 Name=key-name,Values=probe-key", PROJ),
    ("cat ids.txt | xargs aws ec2 terminate-instances --instance-ids", PROJ),
    ("aws ec2 terminate-instances --cli-input-json file://t.json", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0aaaaaaaaaaaaaaa1,i-0ddddddddddddddd4", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0aaaaaaaaaaaaaaa1 i-0dddd\"\"ddddddddddd4", PROJ),
    # other wrappers and CLIs
    ("op run -- aws ec2 terminate-instances --instance-ids i-0ddddddddddddddd4", PROJ),
    ("python3 -m awscli ec2 terminate-instances --instance-ids i-0ddddddddddddddd4", PROJ),
    ("watch aws ec2 terminate-instances --instance-ids i-0ddddddddddddddd4", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0555555555555555e", PROJ),
    # round-2 review: a joined line, braces, a dry run elsewhere in the call, a heredoc fed to bash
    ("aws ec2 terminate\\\n-instances --instance-ids i-0ddddddddddddddd4", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0aaaaaaaaaaaaaaa1 i-0dddd\\\nddddddddddd4", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0aaaaaaaaaaaaaaa1 i-{0ddddddddddddddd4,0bbbbbbbbbbbbbbb2}", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0ddddddddddddddd4 && echo --dry-run", PROJ),
    ("bash <<'EOF'\naws ec2 terminate-instances --instance-ids i-0ddddddddddddddd4\nEOF", PROJ),
    # the same, run through another shell or host
    ("bash -c 'aws ec2 terminate-instances --instance-ids i-0123456789abcdef0'", PROJ),
    ("ssh box 'aws ec2 terminate-instances --instance-ids i-0123456789abcdef0'", PROJ),
    ("sudo aws ec2 terminate-instances --instance-ids i-0bbbbbbbbbbbbbbb2", PROJ),
    # 2026-12-11: ssh that runs aws or a variable from another file makes a launch call's ids unproven
    ("aws ec2 terminate-instances --instance-ids i-0f0f0f0f0f0f0f0f1", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0f0f0f0f0f0f0f0f2", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0888888888888888b", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0f0f0f0f0f0f0f0f3", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0f0f0f0f0f0f0f0f4", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0f0f0f0f0f0f0f0f5", PROJ),
    # a terminate piped into a shell or behind an alias is run, not just mentioned
    ("echo 'aws ec2 terminate-instances --instance-ids i-0ddddddddddddddd4' | sh", PROJ),
    ("shopt -s expand_aliases; alias t='aws ec2 terminate-instances --instance-ids i-0ddddddddddddddd4'; t", PROJ),
    # only terminate commands count, but every terminate does; one hidden in a string makes every id count
    ("aws ec2 terminate-instances --instance-ids i-0666666666666666f; aws ec2 terminate-instances --instance-ids i-0ddddddddddddddd4", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0666666666666666f; ssh box 'aws ec2 terminate-instances --instance-ids i-0ddddddddddddddd4'", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0666666666666666f; bash -c 'aws ec2 describe-instances --instance-ids i-0ddddddddddddddd4; aws ec2 terminate-instances --instance-ids i-0777777777777777a'", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0666666666666666f \"i-0ddddddddddddddd4\"", PROJ),
]
PASS = [
    # 2026-12-11: our own launches printed as `--output text`, and a describe of a box that stays next to the teardown
    ("aws ec2 terminate-instances --instance-ids i-0666666666666666f i-0777777777777777a", PROJ),
    ("export AWS_PROFILE=staging AWS_REGION=ap-northeast-1; aws ec2 terminate-instances --instance-ids i-0666666666666666f i-0777777777777777a --query 'TerminatingInstances[].[InstanceId,CurrentState.Name]' --output text; ssh rec 'systemctl --user is-active x; rm -f /tmp/p.py'; sleep 20; aws ec2 describe-instances --instance-ids i-0666666666666666f --output text; aws ec2 describe-instances --instance-ids i-0ddddddddddddddd4 --output text; cd /tmp && git worktree list", PROJ),
    ("rm -rf /tmp/x", PROJ),
    ("rm -rf /tmp/x /private/tmp/y", PROJ),
    ("rm -rf \"$TMPDIR/probe\"", PROJ),
    ("rm -rf $tmpdir", PROJ),
    ("rm -rf \"${SCRATCH}/a\"", PROJ),
    ("rm -rf /var/folders/ab/cd/T/x", PROJ),
    ("rm -rf ~/work/hft-wt/repo-slug", PROJ),
    ("rm -rf ~/work/.plans/2026-12-09-x/", PROJ),
    ("rm -rf target", PROJ),
    ("rm -rf node_modules dist build", PROJ),
    ("rm -rf ./pkg/__pycache__ .pytest_cache", PROJ),
    ("rm -rf foo.egg-info", PROJ),
    ("cd /tmp && rm -rf work", PROJ),
    ("rm -f notes.txt", PROJ),
    ("rm file.txt", PROJ),
    ("rm -f ~/work/some-project/a.log", PROJ),
    ("ssh box 'rm -rf /tmp/capture'", PROJ),
    ("grep -rn 'rm -rf' .", PROJ),
    ("echo 'never rm -rf ~/x'", PROJ),
    ("git commit -m 'rm -rf old dir; git reset --hard was wrong'", PROJ),
    ("claude -p 'run rm -rf ~/work/x and report'", PROJ),
    ("mv ~/.claude/skills/old ~/.claude/archive/2026-12-09/.claude/skills/old", PROJ),
    ("git clean -fd", clean),
    ("git clean -n", dirty),
    ("git clean -fdn", dirty),
    ("git reset --hard", clean),
    (f"git -C {clean} reset --hard origin/main", PROJ),
    ("git reset --soft HEAD~1", dirty),
    ("git reset HEAD f", dirty),
    ("git checkout main", dirty),
    ("git checkout -b feat", dirty),
    ("git checkout -- .", clean),
    ("git restore --staged f", dirty),
    ("git status", dirty),
    ("docker ps -a", PROJ),
    ("docker rm -f web", PROJ),
    ("docker compose down", PROJ),
    ("docker volume ls", PROJ),
    ("colima stop", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0aaaaaaaaaaaaaaa1", PROJ),
    ("op run -- aws ec2 terminate-instances --instance-ids i-0aaaaaaaaaaaaaaa1 --region ap-northeast-1 2>&1 | tail -3", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0aaaaaaaaaaaaaaa1,i-0eeeeeeeeeeeeeee5", PROJ),
    ("aws ec2 terminate-instances --dry-run --instance-ids i-0ddddddddddddddd4", PROJ),
    # mentions, not teardowns: text fed to python or written to a file, a grep, a commit message
    ("python3 - <<'EOF'\nnote = 'asks on aws ec2 terminate-instances with $(…) ids i-0ddddddddddddddd4'\nEOF", PROJ),
    ("cat > notes.md <<'EOF'\naws ec2 terminate-instances --instance-ids $IDS\nEOF", PROJ),
    ("grep -rn terminate-instances notes/", PROJ),
    ("git commit -m 'gate: aws ec2 terminate-instances asks for foreign ids'", PROJ),
    ("aws ec2 terminate-instances --region $AWS_REGION --instance-ids i-0aaaaaaaaaaaaaaa1", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0111111111111111a i-0222222222222222b", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0333333333333333c", PROJ),
    # launched by another of our sessions (owner 2026-12-10: ours may go without asking)
    ("aws ec2 terminate-instances --instance-ids i-0eeeeeeeeeeeeeee5", PROJ),
    ("aws ec2 terminate-instances --instance-ids i-0aaaaaaaaaaaaaaa1 i-0eeeeeeeeeeeeeee5", PROJ),
    ("aws ec2 terminate-instances --dry-run --instance-ids i-0123456789abcdef0", PROJ),
    ("aws ec2 describe-instances --instance-ids i-0123456789abcdef0", PROJ),
    ("T=$(mktemp -d); cp a $T/; rm -rf $T", PROJ),
    ("T=$(mktemp -d) && rm -rf \"${T:?}\"", PROJ),
    ("S=/private/tmp/claude-501/x/scratchpad; W=$S/prodcheck; rm -rf $W", PROJ),
    ("rm -rf /tmp/cp-$$", PROJ),
    ("rm -rf /tmp/ql$f", PROJ),
    ("rm -rf .playwright-mcp", PROJ),
    ("rm -rf ~/Library/Caches/pip ~/.cache/go-build .venv", PROJ),
    ("rm -rf /tmp/x 2>/dev/null || true", PROJ),
    ("for v in 1 2; do T=$(mktemp -d); echo $v > $T/a; rm -rf $T; done", PROJ),
    ("if [ -d /tmp/x ]; then cd /tmp && rm -rf x; fi", PROJ),
    ("rm -rf /tmp/x > /dev/null", PROJ),
    ("rm -rf /tmp/x 2> /dev/null", PROJ),
    ("find /tmp/x -name '*.log' | xargs rm -f", PROJ),
    ("git checkout main", clean),
    ("git checkout HEAD f", clean),
    # an existing isolated repo in a temp folder: a full copy, or a detached linked worktree of one
    ("git checkout -- f", tcopy),
    (f"git -C {tcopy} reset --hard", PROJ),
    (f"cd {tcopy} && git clean -fdx && git restore .", PROJ),
    (f"go vet ./... && cd {tcopy} && git checkout -q HEAD -- f && go test ./...", PROJ),
    (f"git -C {tcopy} reset --hard > /dev/null 2>&1", PROJ),
    (f"git -C {tdetin} checkout -f -B tmpbranch HEAD", PROJ),
    ("git reset --hard HEAD~0", tcopy),
    ("git switch -f -c tmp2 HEAD", tcopy),
    (f"cd {tdetin} && git reset --hard", PROJ),
    (f"cd {tcopy} && git checkout -q HEAD -- . && go test ./... 2>&1 | tail -5", PROJ),
    ("git switch main", dirty),
    ("git checkout -b feat2", dirty),
    ("ssh box rm -rf /tmp/x", PROJ),
    ("docker run --rm -v /tmp/w:/w alpine rm -rf /w/data", PROJ),
    ("rm -rf .svelte-kit .nuxt", PROJ),
    ("ls -la", PROJ),
    ("", PROJ),
    # file, git and Docker commands: not asked since 2026-12-10 (owner: ask only about global things)
    ("rm -rf ~/work/some-project", PROJ),
    ("rm -rf src", PROJ),
    ("rm -r data/", PROJ),
    ("rm -Rf ~/Documents/x", PROJ),
    ("rm --recursive --force old", PROJ),
    ("rm -fr /Users/someone/stuff", PROJ),
    ("rm -rf /tmp/x ~/notes", PROJ),
    ("rm -rf /tmp", PROJ),
    ("rm -rf \"$DIR\"", PROJ),
    ("rm -rf $(cat list)", PROJ),
    ("cd ~/work && rm -rf some-project", None),
    ("sudo rm -rf /opt/app", PROJ),
    ("timeout 5 rm -rf repo", PROJ),
    ("bash -c 'rm -rf ~/work/x'", PROJ),
    ("ssh box 'rm -rf /home/ubuntu/data'", PROJ),
    ("ssh box 'cd app && rm -rf logs'", PROJ),
    ("find . -name keep -exec rm -rf {} +", PROJ),
    ("docker exec c rm -rf /data", PROJ),
    ("echo ok; rm -rf docs", PROJ),
    ("bash <<'EOF'\nrm -rf ~/work/x\nEOF", PROJ),
    ("echo 'rm -rf ~/x' | sh", PROJ),
    ("rm -rf ~/work/hft-wt", PROJ),
    ("rm -rf ~/.plans", PROJ),
    ("rm -rf 'unbalanced ~/x", PROJ),
    (f"git -C {dirty} clean -fd", PROJ),
    ("git clean -fdx", dirty),
    (f"git -C {dirty} reset --hard", PROJ),
    ("git reset --hard origin/main", dirty),
    (f"cd {dirty} && git reset --hard HEAD", PROJ),
    ("git checkout -- .", dirty),
    ("git checkout .", dirty),
    ("git checkout -- f", dirty),
    ("git checkout -f main", dirty),
    ("git restore .", dirty),
    ("git restore f", dirty),
    ("git restore --staged --worktree f", dirty),
    ("ssh box 'cd repo && git reset --hard origin/main'", PROJ),
    ("git checkout -- f", tlink),
    (f"cd {tlink} && git reset --hard", PROJ),
    (f"cd /tmp/../{dirty} && git reset --hard", PROJ),
    (f"git --work-tree={dirty} checkout -- .", tcopy),
    (f"git --git-dir={dirty}/.git --work-tree {dirty} reset --hard", tcopy),
    (f"GIT_WORK_TREE={dirty} git checkout -- .", tcopy),
    (f"export GIT_DIR={dirty}/.git; cd {tcopy} && git reset --hard", PROJ),
    (f"git -C {twtcopy} checkout -q HEAD -- f", PROJ),
    (f"cd {twtcopy} && git reset --hard", PROJ),
    (f"git -C {tbranch} reset --hard HEAD~0", PROJ),
    (f"rm -rf /tmp/rls-old && cp -R {wt} /tmp/rls-old && cd /tmp/rls-old && git checkout -q main -- f; rm -rf /tmp/rls-old", PROJ),
    (f"rm -rf {tcopy} && cp -R {wt} {tcopy} && git -C {tcopy} reset --hard", PROJ),
    (f"echo 'gitdir: {dirty}/.git' > {tcopy}/.git && git -C {tcopy} reset -q --hard", PROJ),
    (f"git -C {tcopy} config core.worktree {dirty} && git -C {tcopy} reset -q --hard", PROJ),
    (f"printf 'gitdir: {dirty}/.git' | tee {tcopy}/.git && git -C {tcopy} reset --hard", PROJ),
    (f"sed -i '' s/a/b/ {tcopy}/.git/config && git -C {tcopy} reset --hard", PROJ),
    (f". ./swap.sh && git -C {tcopy} reset --hard", PROJ),
    (f"git -C {tcopy} con''fig core.work''tree {dirty} && git -C {tcopy} reset -q --hard", PROJ),
    (f"git -C {tdet} checkout -- f", PROJ),
    (f"cd {tdet} && git reset --hard", PROJ),
    (f"git -C {tdet} checkout -f -B side HEAD", PROJ),
    (f"Y=DIR; export GIT_$Y={dirty}/.git; git -C {tcopy} reset --hard", PROJ),
    (f"export $'\\x47IT_WORK_TREE'={dirty}; git reset --hard", tcopy),
    (f"cd {tcopy} && git status && builtin cd {dirty} && git reset --hard", PROJ),
    (f"cd {tcopy} && git status && command cd {dirty} && git reset --hard", PROJ),
    (f"c=c; ${{c}}d {dirty}; git reset --hard", tcopy),
    (f"git() {{ command git -C {dirty} \"$@\"; }}; git reset --hard", tcopy),
    (f"function git {{ command git -C {dirty} \"$@\"; }}; git reset --hard", tcopy),
    (f"git -C {tcopy} reset --hard --recurse-submodules", PROJ),
    (f"sudo -D {dirty} git reset --hard", tcopy),
    (f"sudo --chdir={dirty} git reset --hard", tcopy),
    (f"find {dirty} -maxdepth 1 -name .git -execdir git reset --hard \\;", tcopy),
    (f"cd {tcopy}; cd -; git reset --hard", dirty),
    (f"cd /tmp/nope-dg; git reset --hard", dirty),
    (f"cd {tcopy}; git reset --hard", dirty),
    (f"(cd {tcopy} && true); git reset --hard", dirty),
    (f"cd {tcopy}; pushd {dirty}; git reset --hard", PROJ),
    (f"true || cd {tcopy} && git reset --hard", dirty),
    (f"! cd /tmp/nope-dg && git reset --hard", dirty),
    (f"git -C {dirty} -C . reset --hard", tcopy),
    (f"git -c core.worktree={dirty} -C {tcopy} reset --hard", PROJ),
    (f"git --config-env=core.worktree=W -C {tcopy} reset --hard", PROJ),
    (f"find {dirty} -maxdepth 0 -exec git -C {{}} reset --hard \\;", tcopy),
    (f"tmp={dirty}; git -C \"$tmp\" reset --hard", PROJ),
    (f"git -C {ttmp}/link/.. reset --hard", PROJ),
    (f"ssh box 'cd {tcopy} && git reset --hard'", PROJ),
    (f"docker run -v {dirty}:{tcopy} img sh -c 'cd {tcopy} && git reset --hard'", PROJ),
    ("git -C \"$REPO\" reset --hard", PROJ),
    ("docker volume rm pgdata", PROJ),
    ("docker volume prune -f", PROJ),
    ("docker system prune -af --volumes", PROJ),
    ("docker image prune -a", PROJ),
    ("docker rmi postgres:16", PROJ),
    ("docker compose down -v", PROJ),
    ("docker-compose -f x.yml down --volumes", PROJ),
    ("colima delete -f", PROJ),
    ("D=~/work/some-project; rm -rf $D", PROJ),
    ("D=$(pwd); rm -rf \"$D\"", PROJ),
    ("rm -rf \"$D/sub\"", PROJ),
    ("rm -rf /tmp/", PROJ),
    ("rm -rf ~/work/some-project 2>/dev/null", PROJ),
    ("for d in a b; do rm -rf ~/work/$d; done", PROJ),
    ("if true; then rm -rf src; fi", PROJ),
    (f"if true; then git -C {dirty} reset --hard; fi", PROJ),
    ("{ rm -rf data; }", PROJ),
    ("find ~/.Trash -mindepth 1 -exec rm -rf -- {} +", PROJ),
    ("rm -rf build/../src", PROJ),
    ("rm -rf node_modules/../..", PROJ),
    ("rm -rf $TEMPLATE_DIR", PROJ),
    ("rm -rf ~", PROJ),
    ("rm -rf /", PROJ),
    ("rm -rf ..", HOME + "/work/hft-wt/repo-x"),
    ("rm -rf /tmp/../Users/someone", PROJ),
    ("TMP=~/work/some-project; rm -rf $TMP", PROJ),
    ("find ~/work -name x -type d | xargs rm -rf", PROJ),
    ("find . -print0 | xargs -0 rm -r", PROJ),
    ("docker run --rm -v $PWD:/w alpine rm -rf /w/data", PROJ),
    ("docker run --rm -v ~/work:/w alpine rm -rf /w/data", PROJ),
    ("ssh box rm -rf /srv/data", PROJ),
    ("ssh -i key -p 22 box rm -rf /srv/data", PROJ),
    ("git checkout f", dirty),
    ("git checkout HEAD f", dirty),
    ("git switch -f main", dirty),
    ("git switch --discard-changes main", dirty),
    ("git checkout -fq main", dirty),
    ("git clean -fd -e keep", dirty),
    ("colima -p x delete", PROJ),
    ("colima --profile x delete", PROJ),
    ("docker --context c volume rm x", PROJ),
    ("docker -H tcp://h volume rm x", PROJ),
    ("docker compose down -tv 1", PROJ),
    ("rm -rf ~/work/.plans/*", PROJ),
    ("rm -rf ~/Documents/Taxes/dist", PROJ),
    ("rm -rf ~/src/app/target-2024-data", PROJ),
]
failures = 0
for cases, want in ((ASK, True), (PASS, False)):
    for cmd, cwd in cases:
        data = {"tool_name": "Bash", "tool_input": {"command": cmd}, "transcript_path": transcript}
        if cwd:
            data["cwd"] = cwd
        r = subprocess.run([sys.executable, HOOK], input=json.dumps(data), capture_output=True, text=True, env=ENV)
        got = '"ask"' in r.stdout
        if r.returncode != 0 or got != want:
            failures += 1
            print("FAIL", "ask" if want else "pass", repr(cmd), "cwd", cwd, "->", (r.stdout or r.stderr)[:160])
for bad in ("nope", "[1, 2]", '{"tool_name": "Bash", "tool_input": ["x"]}', '{"tool_name": "Bash", "tool_input": {"command": "rm -rf /tmp/x"}, "cwd": 5}'):
    r = subprocess.run([sys.executable, HOOK], input=bad, capture_output=True, text=True, env=ENV)
    if r.returncode != 0 or r.stdout:
        failures += 1
        print("FAIL bad input", bad, r.stdout[:80], r.stderr[-200:])
shutil.rmtree(tdir)
shutil.rmtree(ttmp)
print(f"delete-gate: {len(ASK) + len(PASS) + 4} cases, {failures} failures")
sys.exit(1 if failures else 0)
