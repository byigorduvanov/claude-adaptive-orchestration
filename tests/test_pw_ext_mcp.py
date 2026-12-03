#!/usr/bin/env python3
"""bin/pw-ext-mcp.mjs against a fake `npx` MCP server that behaves like @playwright/mcp 0.0.86 --extension:
browser_close and exit leave tabs open, browser_tabs close closes one, any call after browser_close reconnects
(which in real Chrome opens a connect tab). No real browser is touched."""
import json
import os
import subprocess
import sys
import tempfile
import time

WRAP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin", "pw-ext-mcp.mjs")
FAKE = r'''
const fs = require('fs'); const log = process.env.FAKE_LOG; let tabs = 0, connects = 0, live = false, buf = '';
const out = (id, text, isError) => process.stdout.write(JSON.stringify({jsonrpc: '2.0', id, result: {content: [{type: 'text', text}], isError}}) + '\n');
process.stdin.setEncoding('utf8');
process.stdin.on('data', d => { buf += d; let i; while ((i = buf.indexOf('\n')) >= 0) { const l = buf.slice(0, i); buf = buf.slice(i + 1); handle(JSON.parse(l)); } });
process.stdin.on('end', () => { fs.appendFileSync(log, JSON.stringify({end: true, tabs, connects}) + '\n'); process.exit(0); });
process.on('SIGTERM', () => { fs.appendFileSync(log, JSON.stringify({term: true, tabs, connects}) + '\n'); process.exit(0); });
function handle(m) {
  const name = m.params && m.params.name; fs.appendFileSync(log, JSON.stringify({id: m.id, method: m.method, name}) + '\n');
  if (m.method !== 'tools/call') { if (m.id !== undefined) out(m.id, 'ok'); return; }
  if (name !== 'browser_close' && !live) { live = true; connects++; tabs++; }
  if (name === 'browser_navigate') return out(m.id, 'navigated');
  if (name === 'browser_tabs') { if (tabs === 0) return out(m.id, 'Tab undefined not found', true); tabs--; return out(m.id, tabs ? `- 0: tab` : 'No open tabs. Navigate to a URL to create one.'); }
  if (name === 'browser_close') { live = false; return out(m.id, 'No open tabs. Navigate to a URL to create one.'); }
  if (name === 'big') { const t = 'Привіт, світ — '.repeat(30000); process.stdout.write(JSON.stringify({jsonrpc: '2.0', id: m.id, result: {content: [{type: 'text', text: t}]}}) + '\n'); return; }
  if (name === 'browser_slow_late') { setTimeout(() => process.stdout.write(JSON.stringify({jsonrpc: '2.0', id: 'pwwrap-999', result: {}}) + '\n'), 10); return out(m.id, 'ok'); }
  out(m.id, 'ok');
}
'''
failures = 0
tmp = tempfile.mkdtemp()
with open(os.path.join(tmp, "fake-mcp.js"), "w") as f:
    f.write(FAKE)
npx = os.path.join(tmp, "npx")
with open(npx, "w") as f:
    f.write(f'#!/bin/sh\nexec node "{tmp}/fake-mcp.js"\n')
os.chmod(npx, 0o755)


def check(ok, what):
    global failures
    if not ok:
        failures += 1
        print("FAIL", what)


def run(calls, end="eof"):
    log = os.path.join(tmp, f"log-{time.time_ns()}.jsonl")
    env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"], FAKE_LOG=log)
    p = subprocess.Popen(["node", WRAP, "@playwright/mcp@latest", "--extension"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
    msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}]
    msgs += [{"jsonrpc": "2.0", "id": i + 1, "method": "tools/call", "params": {"name": n, "arguments": {}}} for i, n in enumerate(calls)]
    p.stdin.write("".join(json.dumps(m) + "\n" for m in msgs).encode())
    p.stdin.flush()
    time.sleep(0.6)
    if end == "eof":
        p.stdin.close()
    else:
        p.send_signal(15)
    out = p.stdout.read().decode()
    p.wait(timeout=20)
    seen = [json.loads(l) for l in open(log)] if os.path.exists(log) else []
    replies = [json.loads(l) for l in out.splitlines() if l.strip()]
    return seen, replies


def wrapper_calls(seen):
    return [s for s in seen if isinstance(s.get("id"), str)]


def final(seen):
    return next((s for s in reversed(seen) if "tabs" in s), {})


seen, replies = run(["browser_navigate", "browser_tabs_dummy"])
check(final(seen).get("tabs") == 0, f"session end closes the session's tabs: {final(seen)}")
check(all(isinstance(r.get("id"), int) for r in replies), "own call answers never reach the client")
check([r["id"] for r in replies] == [0, 1, 2], f"client gets every answer, in order: {[r['id'] for r in replies]}")

seen, _ = run(["browser_navigate", "browser_close"])
check(final(seen).get("tabs") == 0 and final(seen).get("connects") == 1, f"browser_close closes tabs, exit does not reconnect: {final(seen)}")
check(not any(s.get("name") == "browser_tabs" for s in seen[seen.index(next(s for s in seen if s.get("name") == "browser_close")):]),
      "no tab calls after browser_close (they would reconnect and open a connect tab)")

seen, _ = run([])
check(not wrapper_calls(seen) and final(seen).get("connects") == 0, f"unused session: no calls, no connect: {seen}")

seen, _ = run(["browser_navigate"], end="term")
check(final(seen).get("tabs") == 0, f"SIGTERM closes the session's tabs: {final(seen)}")

seen, replies = run(["big"])
big = next((r for r in replies if r.get("id") == 1), {})
txt = big.get("result", {}).get("content", [{}])[0].get("text", "")
check(txt == "Привіт, світ — " * 30000, f"large non-ASCII answer intact ({len(txt)} chars)")

seen, replies = run(["browser_slow_late"])
check(not any(isinstance(r.get("id"), str) for r in replies), "late own-id answer is swallowed")

print(f"pw-ext-mcp: 9 cases, {failures} failures")
sys.exit(1 if failures else 0)
