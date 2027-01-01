#!/usr/bin/env python3
"""Every hook is executable and runs when executed directly, the way settings.json calls it.

2026-11-28: a `cp -p` sync from 644 sources left three hooks non-executable; Claude Code got exit 126 and the hooks
were silently off in every session. Tests that ran `python3 hook.py` did not notice.
Also checks the installed copies in ~/.claude/hooks when they exist.
"""
import glob
import os
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks")
failures = 0
# *_lib.py is a module the hooks import (unattended_lib.py), never run by settings.json
paths = sorted(p for p in glob.glob(os.path.join(ROOT, "*.py")) if not p.endswith("_lib.py"))
installed = [p for p in (os.path.join(os.path.expanduser("~/.claude/hooks"), os.path.basename(x)) for x in paths) if os.path.exists(p)]
for p in paths + installed:
    if not os.access(p, os.X_OK):
        failures += 1
        print("FAIL not executable:", p)
        continue
    r = subprocess.run([p], input="{}", capture_output=True, text=True, timeout=10)
    if r.returncode != 0:
        failures += 1
        print("FAIL direct exec exit", r.returncode, p, r.stderr[-200:])
print(f"hook-modes: {len(paths) + len(installed)} files, {failures} failures")
sys.exit(1 if failures else 0)
