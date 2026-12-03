#!/usr/bin/env node
// stdio wrapper around `@playwright/mcp --extension` (the owner's real Chrome).
//
// Why: in extension mode every MCP session gets its own new tab and can see only the tabs it created, so it can
// never reuse the owner's open tab. Measured 2026-12-03 on @playwright/mcp 0.0.86: `browser_tabs action=close`
// closes a tab, but `browser_close` ("No open tabs") and the end of the session (SIGTERM / stdin EOF) leave every
// tab open. Parallel sessions therefore pile up duplicates (3 Telegram Web tabs).
//
// What it does, nothing else:
// - `browser_close` from the client: closes every tab of this session first, then forwards the call.
// - the client goes away (stdin EOF, SIGTERM, SIGINT, SIGHUP): closes every tab of this session, then stops the server.
// Tabs are closed only while this session holds a live browser connection (a browser call answered since the last
// `browser_close`): any tool call after `browser_close` reconnects, and reconnecting opens a connect tab in Chrome.
// Usage: node pw-ext-mcp.mjs [@playwright/mcp args...]   (the package spec comes first, as for npx)
import { spawn } from 'node:child_process';

const args = process.argv.slice(2);
const child = spawn('npx', args.length ? args : ['@playwright/mcp@latest', '--extension'], { stdio: ['pipe', 'pipe', 'inherit'] });
child.stdout.setEncoding('utf8');
process.stdin.setEncoding('utf8');
child.stdin.on('error', () => {});
process.stdout.on('error', () => {});

const OWN = 'pwwrap-';
const NO_CONNECTION = /did not connect|Extension not connected|disconnected before initialization|Extension disconnected/;
const pending = new Map(); // our own request ids -> resolve
const clientBrowserCalls = new Map(); // client id of a browser_* call (not browser_close) -> epoch it was sent in
let epoch = 0, nextId = 0, connected = false, shuttingDown = false, outBuf = '', inBuf = '';

const text = (m) => (m?.result?.content || []).map((c) => c.text || '').join('\n');

child.stdout.on('data', (d) => {
  outBuf += d;
  let i;
  while ((i = outBuf.indexOf('\n')) >= 0) {
    const line = outBuf.slice(0, i);
    outBuf = outBuf.slice(i + 1);
    let msg;
    try { msg = JSON.parse(line); } catch { msg = null; }
    if (msg && typeof msg.id === 'string' && msg.id.startsWith(OWN)) {
      pending.get(msg.id)?.(msg);
      pending.delete(msg.id);
      continue; // answers to our own calls, late ones included, never reach the client
    }
    if (msg && msg.id !== undefined && clientBrowserCalls.has(msg.id)) {
      const sentIn = clientBrowserCalls.get(msg.id);
      clientBrowserCalls.delete(msg.id);
      // An answer to a call sent before the last browser_close says nothing about the connection now.
      if (sentIn === epoch && !NO_CONNECTION.test(text(msg) + (msg.error?.message || ''))) connected = true;
    }
    process.stdout.write(line + '\n');
  }
});

function exitAfterFlush(code) {
  if (process.stdout.writableLength === 0) process.exit(code);
  process.stdout.once('drain', () => process.exit(code));
  setTimeout(() => process.exit(code), 2000).unref();
}
child.on('close', (code) => exitAfterFlush(code ?? 0));

function call(name, args2, ms = 8000) {
  return new Promise((resolve) => {
    const id = `${OWN}${++nextId}`;
    const t = setTimeout(() => { pending.delete(id); resolve(null); }, ms);
    pending.set(id, (m) => { clearTimeout(t); resolve(m); });
    child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method: 'tools/call', params: { name, arguments: args2 } }) + '\n');
  });
}

async function waitForClientCalls(ms) {
  const until = Date.now() + ms;
  while (clientBrowserCalls.size && Date.now() < until) await new Promise((r) => setTimeout(r, 50));
}

async function closeAllTabs(waitMs) {
  await waitForClientCalls(waitMs);
  if (!connected) return;
  for (let i = 0; i < 30; i++) {
    const r = await call('browser_tabs', { action: 'close' });
    if (!r || r.error || r.result?.isError || /No open tabs/.test(text(r))) break;
  }
}

async function shutdown() {
  if (shuttingDown) return;
  shuttingDown = true;
  const hard = setTimeout(() => { child.kill('SIGTERM'); exitAfterFlush(0); }, 15000);
  await closeAllTabs(5000);
  clearTimeout(hard);
  child.kill('SIGTERM');
  setTimeout(() => exitAfterFlush(0), 3000).unref();
}

let queue = Promise.resolve();
process.stdin.on('data', (d) => {
  inBuf += d;
  let i;
  const lines = [];
  while ((i = inBuf.indexOf('\n')) >= 0) {
    lines.push(inBuf.slice(0, i));
    inBuf = inBuf.slice(i + 1);
  }
  // One queue keeps the client's order, also across chunks, while browser_close waits for its tab closes.
  queue = queue.then(async () => {
    for (const line of lines) {
      if (shuttingDown) return;
      let msg;
      try { msg = JSON.parse(line); } catch { msg = null; }
      const name = msg?.method === 'tools/call' ? msg.params?.name : undefined;
      if (name === 'browser_close') {
        await closeAllTabs(30000);
        connected = false;
        epoch++;
      } else if (typeof name === 'string' && name.startsWith('browser_') && msg.id !== undefined) {
        clientBrowserCalls.set(msg.id, epoch);
      }
      child.stdin.write(line + '\n');
    }
  });
});
process.stdin.on('end', () => { queue = queue.then(shutdown); });
for (const s of ['SIGTERM', 'SIGINT', 'SIGHUP']) process.on(s, shutdown);
