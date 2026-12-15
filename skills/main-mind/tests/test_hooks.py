"""Tests for the board hooks (board-spec.md section 3). Run: python3 -m unittest <this file> -v

Each test uses a temp BOARD_ROOT and feeds stdin JSON to the hook scripts as Claude Code would.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.normpath(os.path.join(HERE, "..", "..", "..", "hooks"))
INSTALLED = HOOKS == os.path.expanduser("~/.claude/hooks")
# The hooks as they were before the board (2026-12-15): a session that is no child, main mind or unattended run
# must get byte-identical output from the new ones.
BASELINE = os.path.join(HERE, "baseline")
BOARD_CHILD = os.path.join(HOOKS, "board-child.py")
NOCODE = os.path.join(HOOKS, "main-mind-nocode.py")
TASK_CONTRACT = os.path.join(HOOKS, "task-contract.py")
ASK_GATE = os.path.join(HOOKS, "ask-gate.py")
PHONE = os.path.expanduser("~/.claude/bagmode/phone_hook.py")
# the tests exercise the notice logic at a fixed limit, whatever the hook's current default is
os.environ["TASK_CONTRACT_CONTEXT_LIMIT"] = "250000"
HOME = os.path.expanduser("~")

CHILD = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
MAIN = "33333333-3333-4333-8333-333333333333"


class HookCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="board-hooks-")
        self.root = os.path.join(self.tmp, "board")
        os.makedirs(self.root)
        self.write("children.json", {CHILD: {"session": "local_child", "task": "demo", "chunk": "c1", "registered": "2026-12-15T10:00:00+07:00"}})
        self.write("main.json", {"session": "local_main", "cc_session": MAIN, "since": "2026-12-15T10:00:00+07:00"})
        self.transcript = os.path.join(self.tmp, "t.jsonl")
        open(self.transcript, "w").close()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, name, obj):
        with open(os.path.join(self.root, name), "w", encoding="utf-8") as f:
            json.dump(obj, f)

    def make_task(self, slug):
        d = os.path.join(self.root, "tasks", slug)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "task.json"), "w", encoding="utf-8") as f:
            json.dump({"slug": slug, "status": "open"}, f)

    def kids(self):
        with open(os.path.join(self.root, "children.json")) as f:
            return json.load(f)

    def run_hook(self, script, payload, env_extra=None, raw=None):
        env = dict(os.environ, BOARD_ROOT=self.root)
        env.pop("CLAUDE_CODE_HOST_SESSION_ID", None)
        env.update(env_extra or {})
        t0 = time.monotonic()
        p = subprocess.run(["python3", script], input=raw if raw is not None else json.dumps(payload),
                           capture_output=True, text=True, env=env, timeout=10)
        self.assertLess(time.monotonic() - t0, 1.0, f"{script} too slow")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stderr, "")
        return p.stdout

    def prompt(self, sid, text="fix the bug", cwd=None):
        return {"session_id": sid, "hook_event_name": "UserPromptSubmit", "prompt": text,
                "transcript_path": self.transcript, "cwd": cwd or self.tmp}

    def tool(self, sid, name, inp, cwd=None):
        return {"session_id": sid, "hook_event_name": "PreToolUse", "tool_name": name, "tool_input": inp,
                "tool_use_id": "toolu_x", "transcript_path": self.transcript, "cwd": cwd or self.tmp}

    def decision(self, out):
        if not out.strip():
            return None
        h = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(h["hookEventName"], "PreToolUse")
        return h["permissionDecision"], h["permissionDecisionReason"]


class BoardChildPrompt(HookCase):
    def test_child_gets_contract(self):
        out = self.run_hook(BOARD_CHILD, self.prompt(CHILD))
        self.assertIn("You are a board child for task demo, chunk c1.", out)
        self.assertIn("no AskUserQuestion", out)
        self.assertIn("board inbox", out)
        self.assertLess(len(out.strip().splitlines()), 8)

    def test_non_child_gets_nothing(self):
        self.assertEqual(self.run_hook(BOARD_CHILD, self.prompt(OTHER)), "")

    def test_no_board_root_gets_nothing(self):
        shutil.rmtree(self.root)
        self.assertEqual(self.run_hook(BOARD_CHILD, self.prompt(OTHER)), "")

    def test_marker_registers(self):
        self.make_task("pay-fix")
        text = "[board-child task=pay-fix chunk=c2]\nRead the brief and go."
        out = self.run_hook(BOARD_CHILD, self.prompt(OTHER, text), {"CLAUDE_CODE_HOST_SESSION_ID": "local_new"})
        self.assertIn("task pay-fix, chunk c2", out)
        with open(os.path.join(self.root, "children.json")) as f:
            kids = json.load(f)
        self.assertEqual(kids[OTHER]["session"], "local_new")
        self.assertEqual((kids[OTHER]["task"], kids[OTHER]["chunk"]), ("pay-fix", "c2"))
        self.assertTrue(kids[OTHER]["registered"])
        self.assertIn(CHILD, kids)  # existing children kept
        self.assertTrue(os.path.exists(os.path.join(self.root, ".lock")))
        # next prompt without the marker: still a child
        self.assertIn("task pay-fix, chunk c2", self.run_hook(BOARD_CHILD, self.prompt(OTHER)))

    def test_marker_creates_missing_children_json(self):
        os.remove(os.path.join(self.root, "children.json"))
        self.make_task("t1")
        self.run_hook(BOARD_CHILD, self.prompt(OTHER, "[board-child task=t1 chunk=a]"))
        with open(os.path.join(self.root, "children.json")) as f:
            self.assertEqual(json.load(f)[OTHER]["task"], "t1")

    def test_marker_for_missing_task_registers_nothing(self):
        # review 2026-12-15 item 1: a pasted marker for a task that does not exist made the session a child for good
        out = self.run_hook(BOARD_CHILD, self.prompt(OTHER, "[board-child task=nope chunk=a]\ngo"))
        self.assertEqual(out, "")
        self.assertNotIn(OTHER, self.kids())
        self.assertEqual(self.run_hook(BOARD_CHILD, self.prompt(OTHER)), "")
        shutil.rmtree(self.root)  # no board at all: nothing created
        self.assertEqual(self.run_hook(BOARD_CHILD, self.prompt(OTHER, "[board-child task=t1 chunk=a]")), "")
        self.assertFalse(os.path.exists(os.path.join(self.root, "children.json")))

    def test_main_mind_is_never_a_child(self):
        # review 2026-12-15 item 1: a marker quoted in the main mind's prompt, or a stale children.json entry
        self.make_task("demo")
        out = self.run_hook(BOARD_CHILD, self.prompt(MAIN, "[board-child task=demo chunk=c1]\nlook at this"))
        self.assertEqual(out, "")
        self.assertNotIn(MAIN, self.kids())
        kids = self.kids()
        kids[MAIN] = {"session": "local_main", "task": "demo", "chunk": "c1"}
        self.write("children.json", kids)
        self.assertEqual(self.run_hook(BOARD_CHILD, self.prompt(MAIN)), "")
        self.assertEqual(self.run_hook(BOARD_CHILD, self.tool(MAIN, "mcp__ccd_session__start_session", {"initiation": "offer"})), "")
        self.assertNotIn("Board child", self.run_hook(TASK_CONTRACT, self.prompt(MAIN)))
        self.assertNotIn("Board child", self.run_hook(TASK_CONTRACT, self.prompt(MAIN, "[board-child task=demo chunk=c1]")))
        q = {"questions": [{"question": "Which account?", "header": "Acct", "options": [{"label": "x", "description": ""}]}]}
        self.assertEqual(self.run_hook(ASK_GATE, self.tool(MAIN, "AskUserQuestion", q)), "")

    def test_marker_mentioned_inline_is_not_a_marker(self):
        text = "the marker looks like `[board-child task=x chunk=y]` in a brief"
        self.assertEqual(self.run_hook(BOARD_CHILD, self.prompt(OTHER, text)), "")
        with open(os.path.join(self.root, "children.json")) as f:
            self.assertNotIn(OTHER, json.load(f))

    def test_broken_json(self):
        for script in (BOARD_CHILD, NOCODE, TASK_CONTRACT, ASK_GATE):
            self.assertEqual(self.run_hook(script, None, raw="{not json"), "", script)

    def test_corrupt_children_json(self):
        with open(os.path.join(self.root, "children.json"), "w") as f:
            f.write("{oops")
        self.assertEqual(self.run_hook(BOARD_CHILD, self.prompt(CHILD)), "")
        self.assertEqual(self.run_hook(BOARD_CHILD, self.tool(CHILD, "mcp__ccd_session__start_session", {"initiation": "offer"})), "")

    def test_corrupt_children_json_not_overwritten(self):
        # review 2026-12-15 item 8: a corrupt children.json was read as {} and replaced, losing every child
        self.make_task("t1")
        with open(os.path.join(self.root, "children.json"), "w") as f:
            f.write("{oops")
        out = self.run_hook(BOARD_CHILD, self.prompt(OTHER, "[board-child task=t1 chunk=a]"))
        self.assertIn("task t1, chunk a", out)  # contract still printed for this prompt
        with open(os.path.join(self.root, "children.json")) as f:
            self.assertEqual(f.read(), "{oops")


class BoardChildStartSession(HookCase):
    NAME = "mcp__ccd_session__start_session"

    def test_child_cards_denied(self):
        for initiation in ("own_initiative", "offer"):
            d = self.decision(self.run_hook(BOARD_CHILD, self.tool(CHILD, self.NAME, {"initiation": initiation, "prompt": "x"})))
            self.assertEqual(d[0], "deny", initiation)
            self.assertIn("board", d[1].lower())

    def test_child_user_asked_allowed(self):
        self.assertEqual(self.run_hook(BOARD_CHILD, self.tool(CHILD, self.NAME, {"initiation": "user_asked", "prompt": "x"})), "")

    def test_non_child_card_allowed(self):
        self.assertEqual(self.run_hook(BOARD_CHILD, self.tool(OTHER, self.NAME, {"initiation": "own_initiative"})), "")

    def test_other_tool_ignored(self):
        self.assertEqual(self.run_hook(BOARD_CHILD, self.tool(CHILD, "Bash", {"initiation": "offer"})), "")


class MainMindNoCode(HookCase):
    def edit(self, sid, path, name="Edit"):
        key = "notebook_path" if name == "NotebookEdit" else "file_path"
        return self.decision(self.run_hook(NOCODE, self.tool(sid, name, {key: path})))

    def test_main_code_edit_denied(self):
        for name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            d = self.edit(MAIN, os.path.join(HOME, "work/hft/x.go"), name)
            self.assertEqual(d[0], "deny", name)
            self.assertIn("Main mind writes no code", d[1])

    def test_main_tilde_and_relative_denied(self):
        self.assertEqual(self.edit(MAIN, "~/work/hft/x.go")[0], "deny")
        p = self.tool(MAIN, "Write", {"file_path": "x.go"}, cwd=os.path.join(HOME, "work/hft"))
        self.assertEqual(self.decision(self.run_hook(NOCODE, p))[0], "deny")

    def test_main_allowed_paths(self):
        for path in ("work/Claude-AI/vault/log/2026-12-15.md", "work/.plans/x.md", ".claude/skills/main-mind/SKILL.md"):
            self.assertIsNone(self.edit(MAIN, os.path.join(HOME, path)), path)
        self.assertIsNone(self.edit(MAIN, "/tmp/x.go"))

    def test_lookalike_prefix_denied(self):
        self.assertEqual(self.edit(MAIN, os.path.join(HOME, "work/Claude-AI-evil/x.py"))[0], "deny")

    def test_case_insensitive_paths(self):
        # review 2026-12-15 item 2: ~/Work/hft/x.go was allowed and ~/work/claude-ai/x.md denied (APFS ignores case)
        for path in ("Work/hft/x.go", "WORK/HFT/x.go", "work/claude-ai-evil/x.py", "work/Claude-AI/../hft/x.go"):
            self.assertEqual(self.edit(MAIN, os.path.join(HOME, path))[0], "deny", path)
        for path in ("work/claude-ai/x.md", "Work/Claude-AI/vault/x.md", "work/.PLANS/x.md", "WORK/claude-AI"):
            self.assertIsNone(self.edit(MAIN, os.path.join(HOME, path)), path)
        self.assertEqual(self.edit(MAIN, "~/Work/hft/x.go")[0], "deny")
        p = self.tool(MAIN, "Write", {"file_path": "x.go"}, cwd=os.path.join(HOME, "Work/hft"))
        self.assertEqual(self.decision(self.run_hook(NOCODE, p))[0], "deny")
        link = os.path.join(self.tmp, "lnk")
        os.symlink(os.path.join(HOME, "Work", "hft"), link)
        self.assertEqual(self.edit(MAIN, os.path.join(link, "x.go"))[0], "deny")

    def test_non_main_never_denied(self):
        for sid in (OTHER, CHILD, ""):
            self.assertIsNone(self.edit(sid, os.path.join(HOME, "work/hft/x.go")), sid)

    def test_no_main_json(self):
        os.remove(os.path.join(self.root, "main.json"))
        self.assertIsNone(self.edit(MAIN, os.path.join(HOME, "work/hft/x.go")))


class TaskContract(HookCase):
    def test_child_gets_board_line(self):
        out = self.run_hook(TASK_CONTRACT, self.prompt(CHILD))
        self.assertTrue(out.strip().splitlines()[-1].startswith("Board child:"))

    def test_child_line_covers_interview_and_fresh_session(self):
        # audit 2026-12-15 item 17: contract items 6 and 7 (interview, fresh session, clean prompt) map to the board
        line = self.run_hook(TASK_CONTRACT, self.prompt(CHILD)).strip().splitlines()[-1]
        self.assertTrue(line.startswith("Board child:"))
        for part in ("interview the owner", "fresh session", "clean prompt", "`board ask`",
                     'board report <slug> <chunk> --status blocked --result "needs successor: <plan file>"'):
            self.assertIn(part, line)

    def test_marker_child_gets_board_line(self):
        self.make_task("a")
        out = self.run_hook(TASK_CONTRACT, self.prompt(OTHER, "[board-child task=a chunk=b]\ngo"))
        self.assertIn("Board child:", out)

    def test_context_notice_for_child(self):
        # review 2026-12-15 item 4: a child got the "offer an own_initiative card, tell the owner" notice
        usage = {"type": "assistant", "message": {"usage": {"input_tokens": 1000, "cache_creation_input_tokens": 0,
                                                            "cache_read_input_tokens": 260000}}}
        with open(self.transcript, "w") as f:
            f.write(json.dumps(usage, separators=(",", ":")) + "\n")
        out = self.run_hook(TASK_CONTRACT, self.prompt(CHILD))
        self.assertIn("Context is 261k tokens, over the owner's 250k limit.", out)
        self.assertIn("Context / Status / Next", out)
        self.assertIn('board report demo c1 --status blocked --result "needs successor: <plan file path>"', out)
        self.assertIn("orchestrator-child", out)
        self.assertNotIn("own_initiative", out)
        self.assertNotIn("start_session", out)
        # a non-child still gets the old notice, byte-identical
        new = self.run_hook(TASK_CONTRACT, self.prompt(OTHER))
        self.assertIn("own_initiative", new)
        self.assertEqual(new, self.run_hook(os.path.join(BASELINE, "task-contract.py"), self.prompt(OTHER)))

    def test_marker_for_missing_task_is_not_a_child(self):
        out = self.run_hook(TASK_CONTRACT, self.prompt(OTHER, "[board-child task=nope chunk=b]\ngo"))
        self.assertNotIn("Board child", out)
        self.assertEqual(out, self.run_hook(os.path.join(BASELINE, "task-contract.py"), self.prompt(OTHER, "[board-child task=nope chunk=b]\ngo")))

    def test_non_child_byte_identical_to_backup(self):
        claude_ai = os.path.join(HOME, "work/Claude-AI")
        cases = [self.prompt(OTHER), self.prompt(OTHER, cwd=claude_ai), self.prompt("", "hello"),
                 self.prompt(OTHER, "<task-notification>x"), {"prompt": "no session id"}]
        for payload in cases:
            new = self.run_hook(TASK_CONTRACT, payload)
            old = self.run_hook(os.path.join(BASELINE, "task-contract.py"), payload)
            self.assertEqual(new, old, payload)
            self.assertNotIn("Board child", new)
        shutil.rmtree(self.root)  # no board at all
        self.assertEqual(self.run_hook(TASK_CONTRACT, self.prompt(OTHER)), self.run_hook(os.path.join(BASELINE, "task-contract.py"), self.prompt(OTHER)))


class AskGate(HookCase):
    Q = {"questions": [{"question": "Which layout?", "header": "Layout",
                        "options": [{"label": "A (Recommended)", "description": "a"}, {"label": "B", "description": "b"}]}]}

    def mid_task_transcript(self):
        with open(self.transcript, "w") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "do it"}}) + "\n")
            f.write(json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": "/x/y.py"}}]}}) + "\n")

    def test_child_denied(self):
        plain = {"questions": [{"question": "Which account?", "header": "Acct", "options": [{"label": "x", "description": ""}]}]}
        d = self.decision(self.run_hook(ASK_GATE, self.tool(CHILD, "AskUserQuestion", plain)))
        self.assertEqual(d[0], "deny")
        self.assertIn("Board child: the owner is not asked here.", d[1])
        self.assertIn("board ask demo c1 --question", d[1])

    def test_non_child_byte_identical_to_backup(self):
        plain = {"questions": [{"question": "Which account?", "header": "Acct", "options": [{"label": "x", "description": ""}]}]}
        for setup in (False, True):
            if setup:
                self.mid_task_transcript()
            for inp in (plain, self.Q):
                payload = self.tool(OTHER, "AskUserQuestion", inp)
                new = self.run_hook(ASK_GATE, payload)
                self.assertEqual(new, self.run_hook(os.path.join(BASELINE, "ask-gate.py"), payload))
        # sanity: the mid-task Recommended case really is a deny in both, so the comparison is not vacuous
        self.assertEqual(self.decision(self.run_hook(ASK_GATE, self.tool(OTHER, "AskUserQuestion", self.Q)))[0], "deny")
        self.assertEqual(self.run_hook(ASK_GATE, self.tool(OTHER, "AskUserQuestion", plain)), "")


def usage_line(tokens):
    return json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": 1000, "cache_creation_input_tokens": 0,
                                                                  "cache_read_input_tokens": tokens - 1000}}},
                      separators=(",", ":")) + "\n"


def user_line(text):
    return json.dumps({"type": "user", "message": {"content": text}}) + "\n"


class Fixes20261215b(HookCase):
    """One test per item of the 2026-12-15b fix list."""
    Q = AskGate.Q

    def transcript_lines(self, *lines):
        with open(self.transcript, "w") as f:
            f.write("".join(lines))

    # item 1: main-mind variant of the context-limit notice
    def test_item1_main_mind_context_notice(self):
        self.transcript_lines(user_line("go"), usage_line(261000))
        out = self.run_hook(TASK_CONTRACT, self.prompt(MAIN))
        self.assertIn("Context is 261k tokens, over the owner's 250k limit. Main mind", out)
        self.assertIn("on the board and in the task file", out)
        self.assertIn("since the previous notice", out)
        self.assertIn('"Read <task file> and continue it exactly, end to end."', out)
        self.assertIn("code block", out)
        self.assertIn("Do NOT offer or start a session card", out)
        self.assertIn("Orchestrators the current task needs may still be started", out)
        self.assertIn("board main set", out)
        self.assertNotIn('context \"fresh\"', out)
        self.assertNotIn("dismiss_task", out)
        # repeat after 50k
        notice = {"type": "attachment", "attachment": {"type": "hook_success", "content": "Context is 261k tokens, over the owner's 250k limit."}}
        self.transcript_lines(user_line("go"), json.dumps(notice) + "\n", usage_line(312000))
        out = self.run_hook(TASK_CONTRACT, self.prompt(MAIN))
        self.assertIn("(repeat; previous notice at 261k). Main mind", out)
        self.assertNotIn("dismiss_task", out)
        # child and ordinary variants unchanged
        self.assertIn("board report demo c1", self.run_hook(TASK_CONTRACT, self.prompt(CHILD)))
        new = self.run_hook(TASK_CONTRACT, self.prompt(OTHER))
        self.assertIn("own_initiative", new)
        self.assertEqual(new, self.run_hook(os.path.join(BASELINE, "task-contract.py"), self.prompt(OTHER)))

    # item 2: a board child never pings the phone
    @unittest.skipUnless(os.path.exists(PHONE), "the bag-mode phone hook is not part of this repo")
    def test_item2_phone_hook_skips_children(self):
        fake = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(fake, ".claude", "bagmode"))
        os.makedirs(os.path.join(fake, ".claude", "bin"))
        pushed = os.path.join(self.tmp, "pushed.txt")
        cli = os.path.join(fake, ".claude", "bin", "bag-mode")
        with open(cli, "w") as f:
            f.write(f'#!/bin/sh\necho PUSH >> "{pushed}"\n')
        os.chmod(cli, 0o755)
        env = {"HOME": fake, "BAGMODE_PHONE_FORCE": "1", "BAGMODE_SETTLE": "0"}
        self.make_task("mk")
        marker_tr = os.path.join(self.tmp, "marker.jsonl")
        with open(marker_tr, "w") as f:
            f.write(user_line("[board-child task=mk chunk=a]\ngo"))
        events = [
            {"hook_event_name": "Stop", "last_assistant_message": "done", "background_tasks": []},
            {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_input": self.Q},
            {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "ls"}},
            {"hook_event_name": "Notification", "notification_type": "elicitation_dialog", "message": "fill"},
        ]
        for ev in events:
            for sid, tr in ((CHILD, self.transcript), (OTHER, marker_tr)):
                self.assertEqual(self.run_hook(PHONE, dict(ev, session_id=sid, transcript_path=tr, cwd=self.tmp), env), "")
        time.sleep(0.4)
        self.assertFalse(os.path.exists(pushed), "a board child pinged the phone")
        # sanity: an ordinary session and the main mind still push, so the check above is not vacuous
        for sid in (OTHER, MAIN):
            self.run_hook(PHONE, dict(events[0], session_id=sid, transcript_path=self.transcript, cwd=self.tmp), env)
        def count():
            if not os.path.exists(pushed):
                return 0
            with open(pushed) as f:
                return len(f.read().splitlines())
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and count() < 2:
            time.sleep(0.05)
        self.assertEqual(count(), 2)

    # item 3a: .plans folders of any workspace and ~/work/CLAUDE.md are writable by the main mind
    def test_item3a_nocode_plans_and_work_claude_md(self):
        for path in ("work/hft/.plans/x.md", "work/proj2/.plans/sub/y.md", "work/CLAUDE.md", "work/.plans/z.md"):
            self.assertEqual(self.run_hook(NOCODE, self.tool(MAIN, "Write", {"file_path": os.path.join(HOME, path)})), "", path)
        for path in ("work/hft/CLAUDE.md", "work/hft/x/.plans-evil/a.md", "work/hft/src/x.go"):
            d = self.decision(self.run_hook(NOCODE, self.tool(MAIN, "Write", {"file_path": os.path.join(HOME, path)})))
            self.assertEqual(d[0], "deny", path)

    # item 3b: Bash guard for the main mind
    def test_item3b_nocode_bash_guard(self):
        deny = ["echo x > ~/work/hft/a.go", "echo x >> $HOME/work/hft/a.go", "cat <<'EOF' > ~/work/hft/a.go\nhi\nEOF",
                "sed -i '' 's/a/b/' ~/work/hft/x.go", "perl -pi -e 's/a/b/' ~/work/hft/x.go", "cp /tmp/a ~/work/hft/",
                "mv a ~/work/proj2/b", "rm -rf ~/work/proj2/build", "touch ~/work/hft/x", "mkdir -p ~/work/newrepo",
                "echo hi | tee -a ~/work/hft/log", "git -C ~/work/hft commit -m x", "cd ~/work/hft && git add .",
                "cd ~/work/hft\ngit push", "git -C ~/work/hft checkout -b f", "git -C ~/work/hft switch -c f",
                "git -C ~/work/hft stash", "git -C ~/work/hft reset --hard", "cd ~/work/hft && echo x > a.go"]
        allow = ["cat ~/work/hft/CLAUDE.md", "ls ~/work/hft", "grep -rn x ~/work/hft", "git -C ~/work/hft log -5",
                 "cd ~/work/hft && git status && git diff", 'echo "> ~/work/hft/a.go"',
                 "cat > /tmp/x <<'EOF'\necho x > ~/work/hft/a.go\nrm -rf ~/work/hft\nEOF",
                 "echo x > ~/work/hft/.plans/p.md", "echo x > ~/work/CLAUDE.md", "cp a ~/work/Claude-AI/x",
                 "cat ~/work/hft/a.go > /tmp/x 2>&1", "git -C ~/work/hft stash list", "git -C ~/work/hft checkout main",
                 "git commit -m 'echo > ~/work/hft/y'", "echo 'unbalanced", "rm $X/foo"]
        claude_ai = os.path.join(HOME, "work/Claude-AI")
        for cmd in deny:
            d = self.decision(self.run_hook(NOCODE, self.tool(MAIN, "Bash", {"command": cmd}, cwd=claude_ai)))
            self.assertEqual(d and d[0], "deny", cmd)
            self.assertEqual(d[1], "Main mind writes no code: give this change to an orchestrator (skill `main-mind`).")
        for cmd in allow:
            self.assertEqual(self.run_hook(NOCODE, self.tool(MAIN, "Bash", {"command": cmd}, cwd=claude_ai)), "", cmd)
        for sid in (OTHER, CHILD, ""):
            self.assertEqual(self.run_hook(NOCODE, self.tool(sid, "Bash", {"command": deny[0]}, cwd=claude_ai)), "", sid)
        if INSTALLED:  # the wiring in the live settings.json; a clone has none to check
            with open(os.path.expanduser("~/.claude/settings.json")) as f:
                pre = json.load(f)["hooks"]["PreToolUse"]
            self.assertEqual(pre[-1], {"matcher": "Bash", "hooks": [{"type": "command", "command": NOCODE, "timeout": 5}]})

    # item 4: no mid-task Recommended deny for the main mind
    def test_item4_ask_gate_main_mind_not_denied(self):
        AskGate.mid_task_transcript(self)
        self.assertEqual(self.run_hook(ASK_GATE, self.tool(MAIN, "AskUserQuestion", self.Q)), "")
        self.assertEqual(self.decision(self.run_hook(ASK_GATE, self.tool(OTHER, "AskUserQuestion", self.Q)))[0], "deny")

    # item 5: unattended runs
    def test_item5_unattended_run(self):
        first = "[unattended-run goal=g1]\nWorking folder: ~/work/x. Run one goal-loop run."
        # ask-gate: marker in the transcript's first user message -> deny with the fixed text
        self.transcript_lines(user_line(first), user_line("later"))
        d = self.decision(self.run_hook(ASK_GATE, self.tool(OTHER, "AskUserQuestion", {"questions": []})))
        self.assertEqual(d, ("deny", "Unattended run: nobody answers here. Write the question into the goal file as the skill "
                                     "`goal-loop` says, set the goal `waiting-owner`, and end the run."))
        # task-contract: from the prompt (first prompt, empty transcript) and from the transcript
        for lines, text in (([usage_line(261000)], first), ([user_line(first), usage_line(261000)], "go on")):
            self.transcript_lines(*lines)
            out = self.run_hook(TASK_CONTRACT, self.prompt(OTHER, text))
            self.assertIn("Unattended run (goal g1)", out)
            self.assertIn("goal file", out)
            self.assertNotIn("start_session", out)
            self.assertNotIn("code block", out)
        # the marker in a later prompt, or not on its own line, changes nothing
        for lines, text in (([user_line("hi"), usage_line(261000)], first),
                            ([user_line("see [unattended-run goal=g1] inline"), usage_line(261000)], "x")):
            self.transcript_lines(*lines)
            p = self.prompt(OTHER, text)
            self.assertEqual(self.run_hook(TASK_CONTRACT, p), self.run_hook(os.path.join(BASELINE, "task-contract.py"), p))
            q = self.tool(OTHER, "AskUserQuestion", self.Q)
            self.assertEqual(self.run_hook(ASK_GATE, q), self.run_hook(os.path.join(BASELINE, "ask-gate.py"), q))

    # item 6: child detection from the transcript marker; lock wait 2 s
    def test_item6_transcript_marker_child(self):
        self.make_task("tm")
        self.transcript_lines(user_line("[board-child task=tm chunk=c9]\nRead the brief."), user_line("next"))
        d = self.decision(self.run_hook(ASK_GATE, self.tool(OTHER, "AskUserQuestion", {"questions": []})))
        self.assertEqual(d[0], "deny")
        self.assertIn("board ask tm c9", d[1])
        d = self.decision(self.run_hook(BOARD_CHILD, self.tool(OTHER, "mcp__ccd_session__start_session", {"initiation": "offer"})))
        self.assertEqual(d[0], "deny")
        self.assertEqual(self.run_hook(BOARD_CHILD, self.tool(OTHER, "mcp__ccd_session__start_session", {"initiation": "user_asked"})), "")
        # the main mind with the same transcript, or a marker for a missing task: not a child
        self.assertEqual(self.run_hook(BOARD_CHILD, self.tool(MAIN, "mcp__ccd_session__start_session", {"initiation": "offer"})), "")
        self.assertEqual(self.run_hook(ASK_GATE, self.tool(MAIN, "AskUserQuestion", {"questions": []})), "")
        self.transcript_lines(user_line("[board-child task=nope chunk=c9]\ngo"))
        self.assertEqual(self.run_hook(BOARD_CHILD, self.tool(OTHER, "mcp__ccd_session__start_session", {"initiation": "offer"})), "")
        q = self.tool(OTHER, "AskUserQuestion", {"questions": []})
        self.assertEqual(self.run_hook(ASK_GATE, q), self.run_hook(os.path.join(BASELINE, "ask-gate.py"), q))

    def test_item6_lock_wait_two_seconds(self):
        import fcntl
        import threading
        self.make_task("lk")
        lk = open(os.path.join(self.root, ".lock"), "a")
        fcntl.flock(lk, fcntl.LOCK_EX)
        threading.Timer(0.7, lambda: fcntl.flock(lk, fcntl.LOCK_UN)).start()
        try:
            self.run_hook(BOARD_CHILD, self.prompt(OTHER, "[board-child task=lk chunk=a]"))
        finally:
            time.sleep(0.05)
            lk.close()
        self.assertEqual(self.kids()[OTHER]["task"], "lk")  # with the old 0.5 s wait this registration was skipped


class FolderMains(HookCase):
    """A folder's main mind (mains.json) is a main mind for every hook, next to the default one (main.json)."""
    FM = "44444444-4444-4444-8444-444444444444"

    def setUp(self):
        super().setUp()
        self.write("mains.json", {"folders": {os.path.join(HOME, "work/hft"): {
            "session": "local_fm", "cc_session": self.FM, "since": "2026-12-15T17:00:00+07:00"}}})
        self.make_task("demo")

    def test_nocode_applies_to_a_folder_main(self):
        for sid in (self.FM, MAIN):
            d = self.decision(self.run_hook(NOCODE, self.tool(sid, "Edit", {"file_path": os.path.join(HOME, "work/hft/x.go")})))
            self.assertEqual(d and d[0], "deny", sid)
        self.assertEqual(self.run_hook(NOCODE, self.tool(OTHER, "Edit", {"file_path": os.path.join(HOME, "work/hft/x.go")})), "")

    def test_folder_main_alone_without_main_json(self):
        os.remove(os.path.join(self.root, "main.json"))
        d = self.decision(self.run_hook(NOCODE, self.tool(self.FM, "Edit", {"file_path": os.path.join(HOME, "work/hft/x.go")})))
        self.assertEqual(d and d[0], "deny")

    def test_folder_main_is_never_a_child(self):
        marker = "[board-child task=demo chunk=c1]\nlook at this"
        self.assertEqual(self.run_hook(BOARD_CHILD, self.prompt(self.FM, marker)), "")
        self.assertNotIn("Board child", self.run_hook(TASK_CONTRACT, self.prompt(self.FM, marker)))
        kids = self.kids()
        kids[self.FM] = {"session": "local_fm", "task": "demo", "chunk": "c1"}
        self.write("children.json", kids)
        q = {"questions": [{"question": "Which account?", "header": "Acct", "options": [{"label": "x", "description": ""}]}]}
        self.assertEqual(self.run_hook(ASK_GATE, self.tool(self.FM, "AskUserQuestion", q)), "")

    def test_broken_mains_json_changes_nothing(self):
        with open(os.path.join(self.root, "mains.json"), "w") as f:
            f.write("{not json")
        self.assertEqual(self.run_hook(NOCODE, self.tool(self.FM, "Edit", {"file_path": os.path.join(HOME, "work/hft/x.go")})), "")
        d = self.decision(self.run_hook(NOCODE, self.tool(MAIN, "Edit", {"file_path": os.path.join(HOME, "work/hft/x.go")})))
        self.assertEqual(d and d[0], "deny")


if __name__ == "__main__":
    unittest.main()
