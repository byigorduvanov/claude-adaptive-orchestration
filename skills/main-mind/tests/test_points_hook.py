"""Tests for hooks/board-points.py (contract 2026-12-16 board-pane-redesign, section 4), run against the stage copy.

Run: python3 -m unittest discover -s <stage>/main-mind/tests -p 'test_points_hook.py' -v
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_UP = os.path.dirname(os.path.dirname(HERE))  # a stage or repo copy keeps hooks/ one or two levels up; installed: ~/.claude/hooks
HOOK = next((h for h in (os.path.join(d, "hooks", "board-points.py") for d in (_UP, os.path.dirname(_UP)))
             if os.path.exists(h)), os.path.expanduser("~/.claude/hooks/board-points.py"))

KID = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
MAIN = "33333333-3333-4333-8333-333333333333"


def iso(minutes_ago=0):
    return (datetime.datetime.now().astimezone() - datetime.timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")


class PointsHook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="board-points-")
        self.root = os.path.join(self.tmp, "board")
        os.makedirs(os.path.join(self.root, "tasks", "t1"))
        self.write("main.json", {"session": "local_main", "cc_session": MAIN})
        self.write("children.json", {KID: {"session": "local_kid", "task": "t1", "chunk": "c1", "registered": iso(10)}})
        self.write("tasks/t1/task.json", {"slug": "t1", "status": "open"})
        self.set_chunk("in_progress")
        self.transcript = os.path.join(self.tmp, "t.jsonl")
        with open(self.transcript, "w") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "hello"}}) + "\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, name, obj):
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(obj if isinstance(obj, str) else json.dumps(obj))

    def set_chunk(self, status, stages=None):
        c = {"id": "c1", "status": status, "owner": "local_kid"}
        if stages:
            c["stages"] = stages
        self.write("tasks/t1/chunks.json", [c])

    def add_point(self, minutes_ago=0):
        with open(os.path.join(self.root, "tasks", "t1", "points.jsonl"), "a") as f:
            f.write(json.dumps({"ts": iso(minutes_ago), "chunk": "c1", "kind": "found", "text": "x"}) + "\n")

    def state_path(self, sid=KID):
        return os.path.join(self.root, "nudge", sid + ".json")

    def state(self, sid=KID):
        with open(self.state_path(sid)) as f:
            return json.load(f)

    def patch_state(self, **kw):
        s = self.state()
        s.update(kw)
        with open(self.state_path(), "w") as f:
            json.dump(s, f)

    def run_hook(self, event="PostToolUse", sid=KID, tool="Bash", host=None, **extra):
        payload = {"hook_event_name": event, "session_id": sid, "transcript_path": self.transcript}
        if event == "PostToolUse":
            payload["tool_name"] = tool
        payload.update(extra)
        env = dict(os.environ, BOARD_ROOT=self.root)
        env.pop("CLAUDE_CODE_HOST_SESSION_ID", None)
        if host:
            env["CLAUDE_CODE_HOST_SESSION_ID"] = host
        t0 = time.monotonic()
        r = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), env=env, capture_output=True,
                           text=True, timeout=20)
        self.elapsed = time.monotonic() - t0
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        return r.stdout

    def calls(self, n, **kw):
        return [self.run_hook(**kw) for _ in range(n)]

    # ---- who is a child
    def test_non_child_exits_fast(self):
        times = []
        for _ in range(5):
            self.assertEqual(self.run_hook(sid=OTHER), "")
            times.append(self.elapsed)
            self.assertEqual(self.run_hook("Stop", sid=OTHER), "")
        self.assertFalse(os.path.exists(os.path.join(self.root, "nudge")))
        best = min(times)
        sys.stderr.write("\n[non-child PostToolUse: best %.0f ms, worst %.0f ms] " % (best * 1000, max(times) * 1000))
        self.assertLess(best, 0.5)

    def test_marker_child_counts_and_main_never(self):
        os.remove(os.path.join(self.root, "children.json"))
        with open(self.transcript, "w") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "[board-child task=t1 chunk=c1]\ngo"}}) + "\n")
        self.run_hook(sid=OTHER, host="local_kid")
        self.assertEqual(self.state(OTHER)["calls"], 1)
        self.assertEqual(self.run_hook(sid=MAIN), "")
        self.assertFalse(os.path.exists(self.state_path(MAIN)))

    def test_other_tools_not_counted(self):
        self.run_hook(tool="Read")
        self.assertFalse(os.path.exists(self.state_path()))
        self.run_hook(tool="Edit")
        self.assertEqual(self.state()["calls"], 1)

    # ---- PostToolUse nudge
    def test_8_minutes_and_12_calls(self):
        outs = self.calls(11)
        self.assertEqual(outs, [""] * 11)
        out = self.run_hook()
        ctx = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(ctx["hookEventName"], "PostToolUse")
        self.assertIn("~/.claude/bin/board point t1 c1 --kind", ctx["additionalContext"])
        self.assertIn("Ukrainian", ctx["additionalContext"])
        self.assertIn("stages t1 c1 --set", ctx["additionalContext"])
        # throttle: at most once per 5 minutes
        self.assertEqual(self.calls(5), [""] * 5)
        self.patch_state(last_nudge=time.time() - 301)
        self.assertNotEqual(self.run_hook(), "")

    def test_calls_without_minutes(self):
        self.write("children.json", {KID: {"session": "local_kid", "task": "t1", "chunk": "c1", "registered": iso(2)}})
        self.assertEqual(self.calls(20), [""] * 20)

    def test_point_resets_and_stages_not_asked_when_set(self):
        self.set_chunk("in_progress", [{"name": "a", "started": iso(), "done": None}, {"name": "b"}])
        self.calls(11)
        self.add_point(1)
        self.assertEqual(self.run_hook(), "")
        self.assertEqual(self.state()["calls"], 1)
        self.patch_state(base=time.time() - 600, calls=11)
        out = json.loads(self.run_hook())["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("--set", out)

    def test_research_states_and_silent_states(self):
        for st in ("pending", "briefed"):
            self.set_chunk(st)
            if os.path.exists(self.state_path()):
                os.remove(self.state_path())
            self.assertNotEqual(self.calls(12)[-1], "", st)
        for st in ("approved", "done", "failed"):
            self.set_chunk(st)
            if os.path.exists(self.state_path()):
                os.remove(self.state_path())
            self.assertEqual(self.calls(13), [""] * 13, st)
            self.assertEqual(self.run_hook("Stop"), "", st)
        self.set_chunk("in_progress")
        self.write("tasks/t1/task.json", {"slug": "t1", "status": "done"})
        self.assertEqual(self.calls(13), [""] * 13)
        self.assertEqual(self.run_hook("Stop"), "")

    # ---- Stop
    def test_stop_blocks_once_after_5_calls_without_point(self):
        self.set_chunk("in_progress", [{"name": "a", "started": iso(), "done": None}, {"name": "b"}])
        self.calls(4)
        self.assertEqual(self.run_hook("Stop"), "")  # 4 calls: fine
        self.calls(5)
        d = json.loads(self.run_hook("Stop"))
        self.assertEqual(d["decision"], "block")
        self.assertIn("board point t1 c1", d["reason"])
        self.assertEqual(self.run_hook("Stop", stop_hook_active=True), "")
        self.calls(5)
        self.add_point(0)
        self.assertEqual(self.run_hook("Stop"), "")  # a point in this turn

    def test_stop_in_progress_without_stages(self):
        d = json.loads(self.run_hook("Stop"))
        self.assertIn("stages t1 c1 --set", d["reason"])
        self.assertEqual(self.run_hook("Stop"), "")  # the previous Stop blocked: not again
        self.assertNotEqual(self.run_hook("Stop"), "")
        self.assertEqual(self.run_hook("Stop", stop_hook_active=True), "")
        self.set_chunk("briefed")
        self.assertEqual(self.run_hook("Stop"), "")


    def test_mode_755(self):
        self.assertEqual(os.stat(HOOK).st_mode & 0o777, 0o755)

    def test_silent_when_owner_is_another_session_or_none(self):
        for owner in ("local_someone_else", None):
            c = {"id": "c1", "status": "in_progress", "owner": owner}
            self.write("tasks/t1/chunks.json", [c])
            self.assertEqual(self.calls(13), [""] * 13, owner)
            self.assertEqual(self.run_hook("Stop"), "", owner)

    # ---- broken files
    def test_corrupt_files(self):
        os.makedirs(os.path.join(self.root, "nudge"), exist_ok=True)
        with open(self.state_path(), "w") as f:
            f.write("{not json")
        self.run_hook()
        self.assertEqual(self.state()["calls"], 1)
        with open(self.state_path(), "w") as f:
            f.write('{"calls": "x", "base": null}')
        self.run_hook()
        self.assertEqual(self.state()["calls"], 1)
        self.write("tasks/t1/chunks.json", "[{]")
        self.assertEqual(self.run_hook(), "")
        self.write("children.json", "{broken")
        self.assertEqual(self.run_hook(), "")
        self.assertEqual(self.run_hook("Stop"), "")
        env = dict(os.environ, BOARD_ROOT=self.root)
        for raw in ("", "not json", "[1]", '{"hook_event_name": "Stop", "session_id": "../../x"}'):
            r = subprocess.run([sys.executable, HOOK], input=raw, env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""), raw)


if __name__ == "__main__":
    unittest.main()
