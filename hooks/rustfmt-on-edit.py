#!/usr/bin/env python3
"""PostToolUse hook: rustfmt a .rs file right after Claude edits it.

Formats ONLY the edited file: its content goes through rustfmt on stdin, so `mod x;`
children are not touched (rustfmt on a path would follow them). Edition comes from the
nearest Cargo.toml that sets one (package or [workspace.package]); rustfmt.toml is found
from the file's directory. Never blocks or fails a session: any error exits 0, a rustfmt
error (e.g. a syntax error the next edit will fix) is reported on stderr.
"""
import json
import os
import re
import subprocess
import sys

EDITION = re.compile(r'^\s*edition\s*=\s*"(\d{4})"', re.M)


def edition_for(path):
    d = os.path.dirname(os.path.abspath(path))
    found_crate = False
    while d != os.path.dirname(d):
        cargo = os.path.join(d, "Cargo.toml")
        if os.path.exists(cargo):
            found_crate = True
            m = EDITION.search(open(cargo, encoding="utf-8", errors="replace").read())
            if m:
                return m.group(1)
        d = os.path.dirname(d)
    return "2021" if found_crate else None


def main():
    data = json.load(sys.stdin)
    path = (data.get("tool_input") or {}).get("file_path") or ""
    if not path.endswith(".rs") or not os.path.isfile(path):
        return
    edition = edition_for(path)
    rustfmt = os.path.expanduser("~/.cargo/bin/rustfmt")
    if edition is None or not os.path.exists(rustfmt):
        return
    src = open(path, encoding="utf-8").read()
    r = subprocess.run(
        [rustfmt, "--edition", edition, "--emit", "stdout"],
        input=src, capture_output=True, text=True, timeout=20,
        cwd=os.path.dirname(os.path.abspath(path)),
    )
    if r.returncode != 0:
        sys.stderr.write(f"rustfmt-on-edit: rustfmt failed on {path}: {r.stderr.strip()[:300]}\n")
        return
    if r.stdout and r.stdout != src:
        with open(path, "w", encoding="utf-8") as f:
            f.write(r.stdout)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # never break the session
        sys.stderr.write(f"rustfmt-on-edit: skipped ({type(e).__name__}: {e})\n")
    sys.exit(0)
