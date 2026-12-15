#!/usr/bin/env python3
"""Per-session metrics from raw Claude Code transcripts (main thread + subagents). No model calls.

Usage: metrics.py <digests_dir> <out.tsv>
Session ids come from digest file names; transcripts are found under ~/.claude/projects.
Token columns: in_eq = input + 1.25*cache_write + 0.1*cache_read + 5*output (same weights as docs/RESULTS.md).
"""
import glob, json, os, sys, collections
from datetime import datetime

dig_dir, out = sys.argv[1], sys.argv[2]
ids = [os.path.basename(f)[:-3] for f in glob.glob(os.path.join(dig_dir, "*.md"))]
idx = {}
for f in glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")):
    idx[os.path.basename(f)[:-6]] = f

CONTRACT_HEAD = "Task contract (ignore for a plain question"
SHORT_LINE = "Task contract: the one given earlier"


def usage_of(d):
    m = d.get("message") or {}
    u = m.get("usage") if isinstance(m, dict) else None
    return u or {}


def scan(path, main=True):
    r = collections.Counter()
    seen_msg = set()
    ts = []
    peak = 0
    with open(path, errors="ignore") as fh:
        for line in fh:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            t = d.get("timestamp")
            if t:
                ts.append(t)
            typ = d.get("type")
            if typ == "assistant":
                m = d.get("message") or {}
                mid = m.get("id")
                u = usage_of(d)
                if u and mid not in seen_msg:
                    seen_msg.add(mid)
                    r["inp"] += u.get("input_tokens", 0)
                    r["cw"] += u.get("cache_creation_input_tokens", 0)
                    r["cr"] += u.get("cache_read_input_tokens", 0)
                    r["out"] += u.get("output_tokens", 0)
                    r["requests"] += 1
                    ctx = u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                    peak = max(peak, ctx)
                for c in m.get("content") or []:
                    if isinstance(c, dict) and c.get("type") == "tool_use":
                        r["tools"] += 1
                        n = c.get("name", "")
                        if n in ("Agent", "Task"):
                            r["agents"] += 1
                            mdl = (c.get("input") or {}).get("model") or "inherit"
                            r["agent_" + mdl] += 1
                        if n == "AskUserQuestion":
                            r["asks"] += 1
                        if n in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                            r["edits"] += 1
                        if n == "Skill":
                            r["skills"] += 1
            if main and '"attachment":{"type":"hook_success","hookName":"UserPromptSubmit"' in line:
                if CONTRACT_HEAD in line:
                    r["contract_full"] += 1
                elif SHORT_LINE in line:
                    r["contract_short"] += 1
    r["peak"] = peak
    return r, ts


def dur_min(ts):
    try:
        a = datetime.fromisoformat(min(ts).replace("Z", "+00:00"))
        b = datetime.fromisoformat(max(ts).replace("Z", "+00:00"))
        return round((b - a).total_seconds() / 60, 1)
    except Exception:
        return 0


cols = ["sid", "cwd", "start", "dur_min", "requests", "tools", "edits", "agents", "agent_models", "asks", "skills",
        "contract_full", "contract_short", "peak_ctx_k", "main_in_eq_k", "sub_in_eq_k", "total_in_eq_k", "out_k"]
rows = []
for sid in ids:
    p = idx.get(sid)
    if not p:
        continue
    r, ts = scan(p)
    sub = collections.Counter()
    for sf in glob.glob(os.path.join(p[:-6], "subagents", "*.jsonl")):
        s, _ = scan(sf, main=False)
        sub.update({k: v for k, v in s.items() if k != "peak"})
    eq = lambda c: c["inp"] + 1.25 * c["cw"] + 0.1 * c["cr"] + 5 * c["out"]
    cwd = ""
    with open(p, errors="ignore") as fh:
        for line in fh:
            if '"cwd"' in line:
                try:
                    cwd = json.loads(line).get("cwd", "")
                except ValueError:
                    pass
                if cwd:
                    break
    am = ",".join(f"{k[6:]}:{v}" for k, v in r.items() if k.startswith("agent_"))
    rows.append([sid[:8], cwd.replace(os.path.expanduser("~/work"), "~w"), min(ts)[:16] if ts else "", dur_min(ts), r["requests"],
                 r["tools"], r["edits"], r["agents"], am, r["asks"], r["skills"], r["contract_full"], r["contract_short"],
                 r["peak"] // 1000, int(eq(r) / 1000), int(eq(sub) / 1000), int((eq(r) + eq(sub)) / 1000),
                 (r["out"] + sub["out"]) // 1000])
rows.sort(key=lambda x: x[2])
with open(out, "w") as f:
    f.write("\t".join(cols) + "\n")
    for row in rows:
        f.write("\t".join(map(str, row)) + "\n")
print(f"sessions={len(rows)} of {len(ids)} -> {out}")
