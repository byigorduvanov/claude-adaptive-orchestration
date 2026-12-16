"""Tests for board_watch.py, each on its own temp board, transcripts folder and app folder.

Run: python3 -m unittest discover -s ~/.claude/skills/main-mind/tests -p 'test_watch.py'
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

WATCH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "board_watch.py")
NOW = 1_800_000_000.0
MIN = 60


class WatchCase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="watch-test-")
        self.board, self.sink = os.path.join(self.d, "board"), os.path.join(self.d, "sink")
        self.env = dict(os.environ, BOARD_ROOT=self.board, BOARD_WATCH_SINK=self.sink,
                        BOARD_WATCH_PROJECTS=os.path.join(self.d, "projects"), BOARD_WATCH_APP=os.path.join(self.d, "app"))
        self.env.pop("BOARD_WATCH_MINUTES", None)
        self.put("board/tasks/t/task.json", {"slug": "t", "title": "Симулятор", "status": "open", "folder": "/x"})
        self.put("board/children.json", {"cc1": {"session": "local_kid", "task": "t", "chunk": "core"}})
        self.chunk()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def put(self, rel, obj):
        f = os.path.join(self.d, rel)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "w") as h:
            h.write(obj if isinstance(obj, str) else json.dumps(obj) + "\n")
        return f

    def chunk(self, age=120, **kw):
        c = {"id": "core", "subject": "Ядро", "status": "in_progress", "owner": "local_kid", "updated": self.ts(age)}
        self.put("board/tasks/t/chunks.json", [dict(c, **kw)])

    def ts(self, age):
        return dt.datetime.fromtimestamp(NOW - age * MIN).astimezone().isoformat()

    def transcript(self, rel, age):
        f = self.put("projects/p/" + rel, "{}\n")
        os.utime(f, (NOW - age * MIN,) * 2)

    def tick(self, at=0, rc=0):
        r = subprocess.run([sys.executable, WATCH], env=dict(self.env, BOARD_WATCH_NOW=str(NOW + at * MIN)),
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, rc, r.stderr)

    def alerts(self):
        try:
            with open(self.sink) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    def test_quiet_alerts_once(self):
        for at in (0, 5, 10):
            self.tick(at)
        self.assertEqual(self.alerts(), ["Оркестратор мовчить 120 хв | Симулятор: Ядро"])

    def test_under_threshold_is_silent_then_alerts(self):
        self.chunk(age=26)
        self.tick()
        self.assertEqual(self.alerts(), [])
        self.tick(5)
        self.assertEqual(len(self.alerts()), 1)

    def test_working_session_that_does_not_write_to_the_board(self):
        self.transcript("cc1.jsonl", 3)
        self.tick()
        self.assertEqual(self.alerts(), [])

    def test_working_agent_inside_the_session(self):
        self.transcript("cc1.jsonl", 90)
        self.transcript("cc1/subagents/agent-a.jsonl", 2)
        self.tick()
        self.assertEqual(self.alerts(), [])

    def test_session_found_through_the_app_record(self):
        self.put("board/children.json", {})
        self.put("app/a/b/local_kid.json", {"cliSessionId": "cc9"})
        self.transcript("cc9.jsonl", 1)
        self.tick()
        self.assertEqual(self.alerts(), [])

    def test_second_silence_alerts_again(self):
        self.tick()
        self.chunk(age=-5)  # moved 5 min after the first alert
        for at in range(5, 45, 5):
            self.tick(at)
        self.assertEqual(len(self.alerts()), 2)

    def test_sleep_restarts_the_clock(self):
        self.chunk(age=5)
        self.tick()
        for at in range(480, 510, 5):  # eight hours later
            self.tick(at)
        self.assertEqual(self.alerts(), [])
        self.tick(510)
        self.assertEqual(len(self.alerts()), 1)

    def test_finished_and_unowned_chunks_are_ignored(self):
        for kw in ({"status": "done"}, {"status": "review"}, {"status": "briefed"}, {"status": "approved", "owner": None}):
            self.chunk(**kw)
            self.tick()
        self.assertEqual(self.alerts(), [])

    def test_closed_task_is_ignored(self):
        self.put("board/tasks/t/task.json", {"slug": "t", "title": "x", "status": "done"})
        self.tick()
        self.assertEqual(self.alerts(), [])

    def test_wording(self):
        self.chunk(status="blocked")
        self.tick()
        self.put("app/a/b/local_kid.json", {"isArchived": True})
        self.chunk(age=100)
        self.tick(5)
        self.put("board/tasks/t/decisions.jsonl", {"id": "Q1", "chunk": "core", "status": "waiting-owner"})
        self.chunk(age=90)
        self.tick(10)
        a = self.alerts()
        self.assertIn("заблокована", a[0])
        self.assertIn("закрито", a[1])
        self.assertIn("відповіді (Q1)", a[2])

    def test_broken_board_is_reported_once_a_day(self):
        self.put("board/tasks/t/chunks.json", [1])
        self.tick(rc=1)
        self.tick(5, rc=1)
        self.assertEqual(len(self.alerts()), 1)
        self.assertIn("зламався", self.alerts()[0])


if __name__ == "__main__":
    unittest.main()
