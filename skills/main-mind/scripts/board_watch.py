#!/usr/bin/env python3
"""Board watchdog: tells the owner when an orchestrator went quiet. No model call, never kills or messages a session.

Run by launchd every 5 minutes:
  board_watch.py            one check; alerts once per silence
  board_watch.py --status   print every watched chunk and its silence; sends and saves nothing

Quiet = no board event or report AND no write to the transcript of any session of the chunk (its agents included)
for 30 min (BOARD_WATCH_MINUTES). Time the Mac slept does not count: after a gap between checks the clock restarts.
Mac notification always; the phone too while bag mode is on (the same switch as bagmode/phone_hook.py).
Idea: the mechanical daemon of Gas Town (30 min threshold, alert instead of kill).
"""
import datetime as dt
import glob
import json
import os
import subprocess
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board as B  # noqa: E402

HOME = os.path.expanduser("~")
MINUTES = float(os.environ.get("BOARD_WATCH_MINUTES") or 30)
GAP_S = 12 * 60  # checks run every 5 min; a longer gap means the Mac slept or the watchdog was off
PROJECTS = os.environ.get("BOARD_WATCH_PROJECTS") or os.path.join(HOME, ".claude/projects")
APP = os.environ.get("BOARD_WATCH_APP") or os.path.join(HOME, "Library/Application Support/Claude/claude-code-sessions")
SINK = os.environ.get("BOARD_WATCH_SINK")  # tests: append alerts to this file instead of sending them


def state_path():
    return B.p("watch.json")


def app_record(sid):
    for f in glob.glob(os.path.join(APP, "*", "*", glob.escape(sid) + ".json")):
        r = B.read_json(f, {})
        if isinstance(r, dict):
            return r
    return {}


def transcript_time(cc):
    """Newest write to a session's transcript or its agents' transcripts (epoch seconds, 0 = none found)."""
    best = 0.0
    base = os.path.join(PROJECTS, "*", glob.escape(cc))
    for f in glob.glob(base + ".jsonl") + glob.glob(base + "/subagents/**/*.jsonl", recursive=True):
        try:
            best = max(best, os.path.getmtime(f))
        except OSError:
            pass
    return best


def watched(now):
    """[{key, title, subject, status, last, gone, question}] for every chunk that should be moving."""
    children = B.read_json(B.p("children.json"), {})
    rows = []
    for t in B.open_tasks():
        slug = t["slug"]
        events = B.read_jsonl(os.path.join(B.tdir(slug), "events.jsonl"))
        reports = B.read_jsonl(os.path.join(B.tdir(slug), "reports.jsonl"))
        waiting = [d for d in B.load_decisions(slug) if d.get("status") == "waiting-owner"]
        for c in B.load_chunks(slug):
            owner = c.get("owner")
            if not owner or c.get("status") not in ("in_progress", "approved", "blocked"):
                continue
            kids = {cc: k.get("session") for cc, k in children.items()
                    if isinstance(k, dict) and (k.get("session") == owner
                                                or (k.get("task") == slug and k.get("chunk") == c["id"]))}
            sessions = {owner} | {s for s in kids.values() if s}
            stamps = [c.get("updated")] + [e.get("ts") for e in events if e.get("who") in sessions]
            stamps += [r.get("ts") for r in reports if r.get("chunk") == c["id"]]
            times = [x.timestamp() for x in (B.parse_ts(s or "") for s in stamps) if x]
            rec = app_record(owner)
            ccs = set(kids) | ({rec["cliSessionId"]} if rec.get("cliSessionId") else set())
            times += [transcript_time(cc) for cc in ccs]
            rows.append({"key": "%s/%s" % (slug, c["id"]), "title": t.get("title") or slug,
                         "subject": c.get("subject") or c["id"], "status": c["status"],
                         "last": min(max(times or [0.0]), now), "gone": bool(rec.get("isArchived")),
                         "question": next((d.get("id") for d in waiting if d.get("chunk") == c["id"]), None)})
    return rows


def message(r, minutes):
    what = "%s: %s" % (r["title"], r["subject"])
    if r["question"]:
        return "Чекає твоєї відповіді (%s)" % r["question"], what
    if r["gone"]:
        return "Сесію закрито, а робота не завершена", what
    if r["status"] == "blocked":
        return "Робота заблокована вже %d хв" % minutes, what
    return "Оркестратор мовчить %d хв" % minutes, what


def bag_on():
    sys.path.insert(0, os.path.join(HOME, ".claude/bagmode"))
    import phone_hook
    return phone_hook.enabled()


def send(title, body):
    """True when the Mac or the phone took it."""
    if SINK:
        with open(SINK, "a", encoding="utf-8") as f:
            f.write("%s | %s\n" % (title, body))
        return True
    ok = False
    script = "on run a\ndisplay notification (item 2 of a) with title (item 1 of a) sound name \"Glass\"\nend run"
    try:
        r = subprocess.run(["osascript", "-e", script, title, body[:180]], capture_output=True, text=True, timeout=15)
        ok = r.returncode == 0
        if not ok:
            print("mac notification failed: %s" % r.stderr.strip()[:200], file=sys.stderr)
    except Exception as e:
        print("mac notification failed: %s" % e, file=sys.stderr)
    try:
        if bag_on():
            subprocess.run([os.path.join(HOME, ".claude/bin/bag-mode"), "push", "%s\n%s" % (title, body), "3"],
                           capture_output=True, timeout=40)
            ok = True
    except Exception as e:
        print("phone push failed: %s" % e, file=sys.stderr)
    return ok


def check(now, st):
    """One pass: returns the new state; alerts each silence once."""
    prev = st.get("last_tick")
    awake = st.get("awake_since") or 0
    if prev and not 0 <= now - prev <= GAP_S:
        awake = now
    old, alerted = st.get("alerted") or {}, {}
    for r in watched(now):
        quiet = (now - max(r["last"], awake)) / 60
        if old.get(r["key"]) == r["last"]:
            alerted[r["key"]] = r["last"]
        elif quiet >= MINUTES:
            title, body = message(r, (now - r["last"]) / 60)
            if send(title, body):
                alerted[r["key"]] = r["last"]
                print("%s alert %s: %s" % (B.now(), r["key"], title))
    return {"last_tick": now, "awake_since": awake, "alerted": alerted, "last_error": st.get("last_error")}


def main(argv):
    now = float(os.environ.get("BOARD_WATCH_NOW") or dt.datetime.now().timestamp())
    if "--status" in argv:
        st = B.read_json(state_path(), {})
        tick = st.get("last_tick")
        print("last check: %s" % (dt.datetime.fromtimestamp(tick).strftime("%d.%m %H:%M") if tick else "never"))
        for r in watched(now):
            print("%s [%s] quiet %d min%s" % (r["key"], r["status"], (now - r["last"]) / 60,
                                              ", alerted" if (st.get("alerted") or {}).get(r["key"]) == r["last"] else ""))
        return 0
    if not os.path.isdir(B.root()):
        return 0
    st = B.read_json(state_path(), {})
    try:
        st = check(now, st)
    except Exception:
        traceback.print_exc()
        # a broken watchdog must not be silent: one notice a day
        if now - (st.get("last_error") or 0) > 86400 and send("Сторож дошки зламався", "Лог: ~/.claude/board/watch.log"):
            st["last_error"] = now
        B.write_json(state_path(), st)
        return 1
    B.write_json(state_path(), st)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
