#!/usr/bin/env python3
"""Deterministic input for the weekly setup-self-improve run. Reads only; writes into --out.

    python3 collect.py --out /tmp/self-improve-2026-11-16        (window: since the last finished run, at least 7 days)

Writes:
  sessions.md         one line per owner session of the window (newest first) with its digest path
  digests/<id>.md     compact digest: owner prompts, AskUserQuestion Q/A, skills used, assistant's last text per turn
  batches.txt         digest paths grouped into reader batches (~BATCH_CHARS each)
  scheduled.md        runs no owner prompt started (scheduled tasks) and every session that ended on an API error (DIED)
  skill-usage.md      every installed skill with its last use (hook log + all transcripts), unused 30+ days flagged
  summary.json        counts, for the report

Session sources: ~/.claude/self-improve/sessions.jsonl (hook) plus every transcript under ~/.claude/projects
modified in the window (the hook log is new, transcripts are the history). Scratch and observer transcripts are skipped;
subagent transcripts count for skill usage only. Usage of a skill = a Skill tool call, a /<skill> command, or a tool
call that reads `skills/<name>/`. Last use is only as old as the oldest kept transcript (see summary.json).
"""
import argparse
import datetime as dt
import glob
import json
import os
import re

HOME = os.path.expanduser("~")
PROJECTS = os.path.join(HOME, ".claude", "projects")
STATE = os.path.join(HOME, ".claude", "self-improve")
SKIP_DIRS = ("-private-tmp", "-claude-mem", "observer-sessions")
AGENT_ROOTS = [os.path.join(HOME, ".claude", "agents")] + glob.glob(os.path.join(HOME, "work", ".claude", "agents")) + glob.glob(os.path.join(HOME, "work", "*", ".claude", "agents"))
SKILL_ROOTS = [os.path.join(HOME, ".claude", "skills")] + sorted(
    set(glob.glob(os.path.join(HOME, "work", "*", ".claude", "skills")) + glob.glob(os.path.join(HOME, "work", "*", "*", ".claude", "skills"))))
# Same kinds as NOT_OWNER in hooks/state-keeper.py. 2026-12-27: compaction summaries (43), scheduled-task prompts (60) and
# agent messages of two weeks were counted as the owner's words.
SYSTEM_PREFIXES = ("<task-notification", "<side-sessions-event", "<ci-monitor-event", "[Artifact comment", "<local-command",
                   "[SYSTEM NOTIFICATION", "Caveat:", "<command-message", "[Request interrupted", "<scheduled-task",
                   "<agent-message", "<cross-session-message", "<teammate-message", "[Cross-session", "[Your previous response had",
                   "[Usage limit", "[Earlier usage-limit", "[Image: ", "Another Claude session sent", "This session is being continued",
                   "Base directory for this skill")
SCHEDULED = re.compile(r'<scheduled-task name="([^"]+)"')
TAG = re.compile(r"<(system-reminder|antml:[a-z_]+)>.*?</\1>", re.S)
BATCH_CHARS = 60000
PROMPT_MAX = 6000   # the owner's own words; the middle of a longer message is cut, never its end (his last points are there)
PASTE_MAX = 400     # a pasted block is data, its start is enough
REPLY_MAX = 500
PROBE_TITLES = re.compile(r"^(Context probe|Measurement probe)", re.I)
# Headless probes and benchmark arms run from temp dirs: not owner sessions (2026-11-28 review: 9 of 119).
TEMP_CWD = re.compile(r"^(/private)?/(var/folders|tmp)/")
# 2026-11-28 review: 3 sessions ran from a folder whose name had a Cyrillic "С" in a Latin word; fold such
# look-alike letters back to Latin inside a path part that also has Latin letters.
HOMOGLYPHS = str.maketrans("АВЕКМНОРСТХаеорсухі", "ABEKMHOPCTXaeopcyxi")


def fold_cwd(cwd):
    if not cwd:
        return cwd
    parts = [x.translate(HOMOGLYPHS) if re.search(r"[A-Za-z]", x) and re.search(r"[\u0400-\u04FF]", x) else x for x in cwd.split("/")]
    return "/".join(parts)
CYR = re.compile(r"[\u0400-\u04FF]")
LAT = re.compile(r"[A-Za-z]")
PASTED = re.compile(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", re.S)
# Harness lines (errors, limits) are not Claude's prose.
HARNESS_REPLIES = ("API Error", "Failed to authenticate", "You've hit your", "No response requested", "Prompt is too long", "Credit balance")
DEAD_ENDS = ("API Error", "Failed to authenticate", "You've hit your", "Prompt is too long", "Credit balance")
HARNESS_RE = re.compile(r"requires usage credits|out of usage credits")
# 2026-11-30 audit: every "No response requested." of the week to 11-30 (7 of 7) was written by the app itself
# (model "<synthetic>") when it resumed a session that an app restart had cut mid-tool-call, not by Claude ignoring
# the owner. Those are counted as `restarts`; `no_response` keeps only a real model's reply.
SYNTHETIC = "<synthetic>"
# The hook each per-turn miss is enforced by: a hit older than the installed hook file is the baseline it was
# written against, not a hole in it (2026-11-30: all 4 mid_recommended and both english_replies predated their hooks).
HOOKS = {"mid_recommended": "ask-gate.py", "english_replies": "reply-language.py"}
TAG_CMD = re.compile(r"<(command-[a-z]+|ide_[a-z_]+)>.*?</\1>", re.S)
WANTS_ENGLISH = re.compile(r"англійськ|английск|\benglish\b|по-английски", re.I)
CODE = re.compile(r"```.*?```|`[^`\n]*`|https?://\S+|\S+/\S+", re.S)


def lang_miss(prompt, reply):
    """True when the owner wrote mostly Cyrillic (own words, pasted blocks removed) and the reply prose is mostly Latin."""
    if not reply or reply.lstrip().startswith(HARNESS_REPLIES) or HARNESS_RE.search(reply[:300]) or WANTS_ENGLISH.search(prompt):
        return False
    own = PASTED.sub("", TAG_CMD.sub("", prompt))
    c, l = len(CYR.findall(own)), len(LAT.findall(own))
    if c < 5 or c < l:
        return False
    prose = CODE.sub("", reply)
    rc, rl = len(CYR.findall(prose)), len(LAT.findall(prose))
    return rl >= 40 and rl > 4 * rc


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(x.get("text", "") for x in content if isinstance(x, dict) and x.get("type") == "text")
    return ""


def owner_prompt(d):
    """Text the owner typed, or None for tool results, meta lines and app events."""
    if d.get("type") != "user" or d.get("isSidechain") or d.get("isMeta"):
        return None
    content = (d.get("message") or {}).get("content")
    if isinstance(content, list) and any(isinstance(x, dict) and x.get("type") == "tool_result" for x in content):
        return None
    t = TAG.sub("", text_of(content)).strip()
    if not t or t.lstrip().startswith(SYSTEM_PREFIXES):
        return None
    return t


def skills_in(d):
    """Skill names a transcript line shows in use."""
    out = []
    content = (d.get("message") or {}).get("content")
    if isinstance(content, list):
        for x in content:
            if not isinstance(x, dict) or x.get("type") != "tool_use":
                continue
            inp = x.get("input") or {}
            if x.get("name") == "Skill" and isinstance(inp, dict) and isinstance(inp.get("skill"), str):
                out.append(inp["skill"].split(":")[-1].lstrip("/"))
            else:
                out += re.findall(r"skills/([a-z0-9][a-z0-9-]+)/", json.dumps(inp))
    t = text_of(content) if d.get("type") == "user" else ""
    out += re.findall(r"<command-name>/?([a-z0-9:-]+)</command-name>", t)
    return [s.split(":")[-1] for s in out]


# Mid-task = after the first file edit since the owner's prompt, or after MID_ASK_CALLS tool calls.
# Measured 2026-11-17: up-front questions came after 2-9 calls of looking first, mid-task ones after 26-140.
MID_ASK_CALLS = 15
EDITS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
# writes to real files only: redirects into /tmp, /dev or a $VAR (temp logs) do not count
# Same as hooks/ask-gate.py: a `>` inside a quoted string or a heredoc body (SQL, inline Python) is not a redirect.
HEREDOC = re.compile(r"(<<-?\s*(['\"]?)(\w+)\2[^\n]*\n)(?:.*?\n)?[ \t]*\3[ \t]*(?=\n|$)", re.S)
QUOTED = re.compile(r"\"(?:\\.|[^\"\\])*\"|'[^']*'")
ASK_DENIED = "PreToolUse:AskUserQuestion hook error"
# Same as hooks/ask-gate.py: writing the plan file, memory or a skill is planning, not a mid-task edit.
PLANNING_PATHS = re.compile(r"/\.plans/|/\.claude/(?!worktrees/)(?:projects/[^/]+/memory/|skills/|CLAUDE\.md|self-improve/)")


def shell_only(cmd):
    if len(cmd) > 20000:
        return cmd
    return QUOTED.sub("Q", HEREDOC.sub(lambda m: m.group(1), cmd))


BASH_EDIT = re.compile(r"\bsed\s+-i|(?<![<>&0-9])>>?\s*(?![\s&>]|/tmp|/private/tmp|/dev/|\$)\S|\btee\s+(?:-a\s+)?(?!/tmp|/dev/|\$)\S|\bgit\s+(?:commit|apply)\b")


def parse(path):
    """One pass over a transcript: digest pieces and skill uses with dates."""
    prompts, turns, asks, uses, title, cwd, first, last = [], [], [], [], None, None, None, None
    pending_ask = {}
    last_reply = None
    calls_since_prompt, early_asks, mid_asks, agents = 0, 0, 0, 0
    edited, mid_recommended = False, 0
    briefs = []  # Agent calls: (tool_use id, time, type, description, start of the prompt)
    mid_rec_at, restarts, reply_ts, turn_ts = [], 0, "", []
    task, last_text = None, ""  # scheduled task that started the session; the very last text, to see a run that died
    ask_kind, denied_asks = {}, 0  # tool_use id -> (mid?, recommended?, stamp), to take back a question the ask-gate denied
    try:
        f = open(path, encoding="utf-8", errors="ignore")
    except OSError:
        return None
    with f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            ts = d.get("timestamp")
            if d.get("isSidechain"):
                uses += [(s, (ts or "")[:10]) for s in skills_in(d)]
                continue
            if ts:
                first = first or ts
                last = ts
            cwd = cwd or d.get("cwd")
            if d.get("type") == "custom-title":
                title = d.get("customTitle")
            for s in skills_in(d):
                uses.append((s, (ts or "")[:10]))
            if d.get("type") == "user" and not task and not prompts:
                m = SCHEDULED.search(text_of((d.get("message") or {}).get("content"))[:400])
                task = m.group(1) if m else None
            p = owner_prompt(d)
            if p is not None:
                if not prompts:
                    last_reply = None  # text written before the owner's first words answers a scheduled prompt, not him
                if prompts:  # one reply slot per prompt, empty when Claude wrote no text, so prompts and turns stay paired
                    turns.append(last_reply or "")
                    turn_ts.append(reply_ts if last_reply else "")
                    last_reply = None
                prompts.append(p)
                calls_since_prompt, edited = 0, False
                continue
            msg = d.get("message") or {}
            content = msg.get("content")
            if (d.get("type") == "assistant" and isinstance(content, list) and msg.get("model") == SYNTHETIC
                    and text_of(content).strip().rstrip(".") == "No response requested"):
                restarts += bool(prompts)  # the app's own line after a restart cut the turn: not Claude's reply
                continue
            if d.get("type") == "assistant" and isinstance(content, list):
                for x in content:
                    if not isinstance(x, dict):
                        continue
                    if x.get("type") == "text" and x.get("text", "").strip():
                        last_reply = last_text = x["text"].strip()
                        reply_ts = ts or ""
                    if x.get("type") == "tool_use":
                        calls_since_prompt += 1
                        agents += x.get("name") == "Agent"
                        inp = x.get("input") or {}
                        if x.get("name") == "Agent":
                            briefs.append((x.get("id"), ts or "", str(inp.get("subagent_type") or "general-purpose"),
                                           *(" ".join(str(inp.get(k) or "").split()) for k in ("description", "prompt"))))
                        planning = (PLANNING_PATHS.search(str(inp.get("file_path", ""))) if x.get("name") in EDITS else
                                    PLANNING_PATHS.search(str(inp.get("command", ""))) and not re.search(r"\bsed\s+-i|\bgit\s+(?:commit|apply)", str(inp.get("command", ""))))
                        edited = edited or (not planning and x.get("name") in EDITS) or (
                            not planning and x.get("name") == "Bash" and bool(BASH_EDIT.search(shell_only(str((x.get("input") or {}).get("command", "")).replace("2>&1", "").replace(">/dev/null", "")))))
                    if x.get("type") == "tool_use" and x.get("name") == "AskUserQuestion":
                        # CLAUDE.md: questions go in the first reply, after looking, before changing anything.
                        if edited or calls_since_prompt > MID_ASK_CALLS:
                            mid_asks += 1
                            labels = json.dumps((x.get("input") or {}).get("questions") or [], ensure_ascii=False)
                            rec = "Recommended" in labels or "Рекоменд" in labels
                            if rec:
                                mid_recommended += 1
                                mid_rec_at.append((ts or "", x.get("id") or ""))
                            ask_kind[x.get("id")] = (True, rec, (ts or "", x.get("id") or ""))
                        else:
                            early_asks += 1
                            ask_kind[x.get("id")] = (False, False, None)
                        qs = (x.get("input") or {}).get("questions") or []
                        pending_ask[x.get("id")] = [q.get("question", "") for q in qs if isinstance(q, dict)]
            if d.get("type") == "user" and isinstance(content, list):
                for x in content:
                    if (isinstance(x, dict) and x.get("type") == "tool_result" and x.get("tool_use_id") in ask_kind
                            and ASK_DENIED in text_of(x.get("content"))):
                        mid, rec, stamp = ask_kind.pop(x["tool_use_id"])  # the hook worked: the owner never saw this question
                        denied_asks += 1
                        mid_asks -= mid
                        early_asks -= not mid
                        if rec:
                            mid_recommended -= 1
                            mid_rec_at.remove(stamp)
                        pending_ask.pop(x["tool_use_id"], None)
                        continue
                    if isinstance(x, dict) and x.get("type") == "tool_result" and x.get("tool_use_id") in pending_ask:
                        asks.append((pending_ask.pop(x["tool_use_id"]), TAG.sub("", text_of(x.get("content")))[:600]))
    if prompts:
        turns.append(last_reply or "")
        turn_ts.append(reply_ts if last_reply else "")
    cwd = fold_cwd(cwd)
    lang_at = [t for pr, rp, t in zip(prompts, turns, turn_ts) if lang_miss(pr, rp)]  # stamped with the reply, which the hook judged
    english_replies = len(lang_at)
    no_response = sum(rp.strip().rstrip(".") == "No response requested" for rp in turns)
    return {"prompts": prompts, "turns": turns, "asks": asks, "uses": uses, "title": title, "cwd": cwd, "first": first, "last": last,
            "early_asks": early_asks, "mid_asks": mid_asks, "mid_recommended": mid_recommended, "denied_asks": denied_asks, "agents": agents, "briefs": briefs,
            "task": task, "last_text": last_text, "died": last_text.startswith(DEAD_ENDS),
            "english_replies": english_replies, "no_response": no_response, "restarts": restarts,
            "hits_at": {"mid_recommended": mid_rec_at, "english_replies": [(t, "") for t in lang_at]}}


def cut(s, n):
    s = s.strip()
    return s if len(s) <= n else s[:n] + f" …[+{len(s) - n} chars]"


def cut_words(s):
    """The owner's message: pasted blocks shortened, then the middle cut if it is still too long."""
    s = PASTED.sub(lambda m: cut(m.group(0), PASTE_MAX), s).strip()
    if len(s) <= PROMPT_MAX:
        return s
    head = PROMPT_MAX * 2 // 3
    return f"{s[:head]}\n…[+{len(s) - PROMPT_MAX} chars cut here, full text in the transcript]…\n{s[head - PROMPT_MAX:]}"


def digest(sid, path, p):
    lines = [f"# {p['title'] or sid}", f"cwd: {p['cwd']}  ·  {p['first']} → {p['last']}  ·  transcript: {path}", ""]
    used = sorted({s for s, _ in p["uses"]})
    if used:
        lines.append("Skills used: " + ", ".join(used))
    for qs, ans in p["asks"]:
        lines.append(f"AskUserQuestion: {' | '.join(qs)}\n  → {cut(ans, 600)}")
    lines.append("")
    for i, pr in enumerate(p["prompts"]):
        lines.append(f"## Owner {i + 1}\n{cut_words(pr)}")
        if i < len(p["turns"]) and p["turns"][i]:
            lines.append(f"### Claude's last text in that turn\n{cut(p['turns'][i], REPLY_MAX)}")
    return "\n".join(lines) + "\n"


def installed_skills():
    out = {}
    for root in SKILL_ROOTS:
        for md in glob.glob(os.path.join(root, "*", "SKILL.md")):
            name = os.path.basename(os.path.dirname(md))
            out.setdefault(name, []).append(md)
    return out


def write_agents(path, calls, since, cutoff):
    """agents.md: every agent type with its calls, types nobody called since cutoff, and the week's briefs by type."""
    last, week = {}, {}
    for sid, at, kind, desc, prompt in calls.values():
        last[kind] = max(last.get(kind, ""), at[:10])
        if at >= since:
            week.setdefault(kind, []).append((desc, sid, prompt))
    defined = {}
    for root in AGENT_ROOTS:
        for md in glob.glob(os.path.join(root, "*.md")):
            defined[os.path.basename(md)[:-3]] = md
    with open(path, "w", encoding="utf-8") as f:
        f.write("# Agent types\n\n")
        for k in sorted(set(defined) | set(week)):
            old = k in defined and last.get(k, "") < cutoff and dt.datetime.fromtimestamp(os.path.getmtime(defined[k])).strftime("%Y-%m-%d") < cutoff
            f.write(f"- {k}: {len(week.get(k, []))} calls in the window; last {last.get(k) or 'never seen'}; {defined.get(k, 'built-in')}{'  UNUSED' if old else ''}\n")
        for k in sorted(week, key=lambda k: -len(week[k])):
            f.write(f"\n## {k}\n")
            for desc, sid, prompt in sorted(week[k], key=lambda r: r[0].lower()):
                f.write(f"- {desc[:80]} | {sid[:8]} | {prompt[:120]}\n")


def window_days(asked):
    """--days, or everything since the last finished run: a run that died must not lose its week (2026-12-22 died twice
    on a network error; a fixed 7 days on 12-28 would have skipped 12-14..12-21)."""
    if asked:
        return asked
    try:
        last = dt.date.fromisoformat(json.load(open(os.path.join(STATE, "state.json"), encoding="utf-8"))["last_run"])
    except (OSError, ValueError, KeyError, TypeError):
        return 7
    return min(max(7, (dt.date.today() - last).days + 1), 45)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=None, help="default: since state.json last_run, at least 7")
    ap.add_argument("--out", required=True)
    ap.add_argument("--unused-days", type=int, default=30)
    a = ap.parse_args()
    a.days = window_days(a.days)
    now = dt.datetime.now()
    since = now - dt.timedelta(days=a.days)
    os.makedirs(os.path.join(a.out, "digests"), exist_ok=True)

    hook_paths = set()
    try:
        for line in open(os.path.join(STATE, "sessions.jsonl"), encoding="utf-8"):
            try:
                hook_paths.add(json.loads(line)["transcript_path"])
            except (ValueError, KeyError, TypeError):
                pass
    except OSError:
        pass

    all_paths = [p for p in glob.glob(os.path.join(PROJECTS, "*", "*.jsonl")) if not any(s in p.split(os.sep)[-2] for s in SKIP_DIRS)]
    sub_paths = glob.glob(os.path.join(PROJECTS, "*", "*", "subagents", "**", "*.jsonl"), recursive=True)
    oldest = min((os.path.getmtime(p) for p in all_paths), default=now.timestamp())
    last_use = {}
    agent_calls = {}  # by tool_use id: a forked session repeats its parent's calls
    rows, runs = [], []
    asks_total = {"early_asks": 0, "mid_asks": 0, "mid_recommended": 0, "denied_asks": 0, "agents": 0, "english_replies": 0, "no_response": 0, "restarts": 0}
    mid_sessions, lang_sessions, no_response_sessions, restart_sessions = [], [], [], []
    hook_dir = os.path.join(HOME, ".claude", "hooks")
    hook_since = {}
    for k, name in HOOKS.items():
        try:
            hook_since[k] = dt.datetime.fromtimestamp(os.path.getmtime(os.path.join(hook_dir, name)), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        except OSError:
            hook_since[k] = None  # no hook installed: every hit is a miss of the text rule
    after_hook = {k: [] for k in HOOKS}
    seen_hits = set()
    window = {p for p in all_paths if os.path.getmtime(p) >= since.timestamp()} | {p for p in hook_paths if os.path.exists(p) and os.path.getmtime(p) >= since.timestamp()}
    for path in all_paths:
        p = parse(path)
        if not p:
            continue
        for call_id, *rest in p["briefs"]:
            agent_calls.setdefault(call_id or (path, len(agent_calls)), (os.path.basename(path)[:-6], *rest))
        for s, day in p["uses"]:
            day = day or dt.datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d")
            last_use[s] = max(last_use.get(s, ""), day)
        if path in window and (p["task"] or p["died"]) and not TEMP_CWD.match(p["cwd"] or ""):
            runs.append((p["last"] or "", p["task"] or "-", "DIED" if p["died"] else "ended", os.path.basename(path)[:-6], " ".join(p["last_text"].split())[:300]))
        if path in window and p["prompts"] and (p["last"] or "9") >= since.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M") and not PROBE_TITLES.search(p["title"] or "") and not TEMP_CWD.match(p["cwd"] or ""):
            sid = os.path.basename(path)[:-6]
            dpath = os.path.join(a.out, "digests", sid + ".md")
            body = digest(sid, path, p)
            open(dpath, "w", encoding="utf-8").write(body)
            rows.append((p["last"] or "", sid, p["cwd"], p["title"], len(p["prompts"]), len(body), dpath))
            for k in asks_total:
                asks_total[k] += p[k]
            if p["mid_asks"]:
                mid_sessions.append(sid)
            if p["english_replies"]:
                lang_sessions.append(sid)
            if p["no_response"]:
                no_response_sessions.append(sid)
            if p["restarts"]:
                restart_sessions.append(sid)
            for k, stamps in p["hits_at"].items():
                # a hit with no timestamp counts as after the hook: a miss report errs toward showing it
                # a forked or continued session repeats its parent's transcript: one question (same tool_use id) is one hit
                for t, ask_id in stamps:
                    if (not hook_since[k] or not t or t[:19] >= hook_since[k]) and not (ask_id and (k, ask_id) in seen_hits):
                        seen_hits.add((k, ask_id))
                        after_hook[k].append(f"{sid} {t[:16] or '?'}")
    for path in sub_paths:
        p = parse(path)
        for s, day in (p or {}).get("uses", []):
            day = day or dt.datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d")
            last_use[s] = max(last_use.get(s, ""), day)
    try:
        for line in open(os.path.join(STATE, "skill-usage.jsonl"), encoding="utf-8"):
            try:
                r = json.loads(line)
                s = r["skill"].split(":")[-1]
                last_use[s] = max(last_use.get(s, ""), r["date"][:10])
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
    except OSError:
        pass

    rows.sort(reverse=True)
    with open(os.path.join(a.out, "sessions.md"), "w", encoding="utf-8") as f:
        f.write(f"# Owner sessions {since:%Y-%m-%d} → {now:%Y-%m-%d}: {len(rows)}\n\n")
        for last, sid, cwd, title, n, size, dpath in rows:
            f.write(f"- {last[:16]}  {cwd}  «{title or '-'}»  prompts={n}  {size // 1000}k  {dpath}\n")
    runs.sort(reverse=True)
    with open(os.path.join(a.out, "scheduled.md"), "w", encoding="utf-8") as f:
        f.write("# Scheduled runs of the window, and any session that ended on an API error\n\n")
        for last, task, state, sid, text in runs:
            f.write(f"- {last[:16]}  {task}  {state}  {sid}  {text}\n")
    batches, cur, size = [], [], 0
    for r in sorted(rows, key=lambda r: (r[2] or "", r[0])):
        if cur and size + r[5] > BATCH_CHARS:
            batches.append(cur); cur, size = [], 0
        cur.append(r[6]); size += r[5]
    if cur:
        batches.append(cur)
    with open(os.path.join(a.out, "batches.txt"), "w") as f:
        for i, b in enumerate(batches, 1):
            f.write(f"batch {i}: " + " ".join(b) + "\n")

    skills = installed_skills()
    cutoff = (now - dt.timedelta(days=a.unused_days)).strftime("%Y-%m-%d")
    write_agents(os.path.join(a.out, "agents.md"), agent_calls, since.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M"), cutoff)
    unused = []
    with open(os.path.join(a.out, "skill-usage.md"), "w", encoding="utf-8") as f:
        f.write(f"# Skill usage (history from {dt.datetime.fromtimestamp(oldest):%Y-%m-%d}; unused = no use since {cutoff})\n\n")
        for name in sorted(skills):
            created = min(dt.datetime.fromtimestamp(os.path.getmtime(m)) for m in skills[name]).strftime("%Y-%m-%d")
            lu = last_use.get(name, "")
            flag = ""
            if (not lu or lu < cutoff) and created < cutoff:
                flag = "  UNUSED"
                unused.append(name)
            f.write(f"- {name}: last use {lu or 'never seen'}; SKILL.md modified {created}; {', '.join(skills[name])}{flag}\n")
    summary = {"window_days": a.days, "sessions": len(rows), "scheduled_runs": sum(t != "-" for _, t, *_ in runs), "died": [f"{t} {sid} {last[:16]}" for last, t, st, sid, _ in runs if st == "DIED"], "batches": len(batches), "skills": len(skills), "unused": unused,
               "history_from": dt.datetime.fromtimestamp(oldest).strftime("%Y-%m-%d"), "hook_sessions_logged": len(hook_paths),
               **asks_total, "mid_ask_sessions": mid_sessions,
               "english_reply_sessions": lang_sessions, "no_response_sessions": no_response_sessions,
               "restart_sessions": restart_sessions, "hook_installed": hook_since,
               **{k + "_after_hook": v for k, v in after_hook.items()}}
    json.dump(summary, open(os.path.join(a.out, "summary.json"), "w"), indent=1)
    print(f"window_days={a.days} died={len(summary['died'])} sessions={len(rows)} batches={len(batches)} skills={len(skills)} unused={len(unused)} early_asks={asks_total['early_asks']} mid_asks={asks_total['mid_asks']} mid_recommended={asks_total['mid_recommended']} denied_asks={asks_total['denied_asks']} agents={asks_total['agents']} english_replies={asks_total['english_replies']} no_response={asks_total['no_response']} restarts={asks_total['restarts']} mid_recommended_after_hook={len(after_hook['mid_recommended'])} english_replies_after_hook={len(after_hook['english_replies'])} history_from={summary['history_from']} -> {a.out}")


if __name__ == "__main__":
    main()
