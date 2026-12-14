#!/usr/bin/env python3
"""reply-language.py: English closing text after the owner's Ukrainian words is blocked once; other cases pass."""
import json
import os
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "reply-language.py")
failures = 0


def check(ok, what):
    global failures
    if not ok:
        failures += 1
        print("FAIL", what)


def run(prompt, reply, active=False, extra_after=None):
    fd, p = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps({"type": "user", "message": {"content": prompt}}) + "\n")
        if extra_after:  # hook feedback is an isMeta user line in real transcripts
            meta = isinstance(extra_after, str) and extra_after.startswith("Stop hook feedback")
            f.write(json.dumps({"type": "user", "isMeta": meta, "message": {"content": extra_after}}) + "\n")
        f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": reply}]}}) + "\n")
    r = subprocess.run([sys.executable, HOOK], input=json.dumps({"transcript_path": p, "stop_hook_active": active}), capture_output=True, text=True)
    return r.returncode, '"block"' in r.stdout


EN = "Done: the export has exactly one entry point now. It reads the queue and writes the report. Nothing is committed yet."
UA = "Готово: експорт тепер має одну точку входу. Він читає чергу і пише звіт. Нічого не закомічено."
cases = [
    ("продовжуй", EN, False, None, True, "English after 'продовжуй' is blocked"),
    ("продовжуй", UA, False, None, False, "Ukrainian reply passes"),
    ("продовжуй", EN, True, "Stop hook feedback:\nLanguage rule (CLAUDE.md): the owner wrote in Ukrainian", False, "stop_hook_active after its own block: never loops"),
    ("продовжуй", EN, True, "Stop hook feedback:\nThe owner's attachments were copied to documents/inbox/x. File them now.", True, "stop_hook_active after another hook's block: still checked (e3162801)"),
    ("продовжуй", EN, True, [{"type": "tool_result", "tool_use_id": "t1", "content": "grep: Language rule (CLAUDE.md): the owner wrote"}], True, "a tool result quoting the reason is not its own block: still checked"),
    ("продовжуй", UA, True, "Stop hook feedback:\nThe owner's attachments were copied to documents/inbox/x. File them now.", False, "another hook's block, Ukrainian reply: passes"),
    ("continue please with the work", EN, False, None, False, "owner wrote English: passes"),
    ("<pasted_content id=1>Background: English brief from another session about the export job and its tests</pasted_content>", EN, False, None, False, "only a pasted English brief: passes"),
    ("напиши це англійською для партнера", EN, False, None, False, "owner asked for English: passes"),
    ("перевір ще раз", "API Error: Can't reach the API server — check your internet or DNS (ENOTFOUND) and retry", False, None, False, "harness error line: passes"),
    ("зроби звіт", "Готово: `make check passed in 12s` див. https://example.com/run/1 та ~/work/app/report.md", False, None, False, "Ukrainian prose with code, URL and path passes"),
    ("продовжуй", EN, False, "<task-notification>agent finished</task-notification>", True, "a task-notification is not the owner's words: still blocked"),
    ("зроби це", "Failed to authenticate. API Error: 403 Attention Required! | Cloudflare blocked this request from the client", False, None, False, "auth error line: passes"),
    ("ок", EN, False, None, False, "too few Cyrillic letters to judge: passes"),
    ("переклади на english: привіт друже", EN, False, None, False, "'на english' asks for English: passes"),
    ("<ide_selection>The user selected lines 1-40 from main.go: func main() { fmt.Println(hello world) } and more code here</ide_selection>поясни цей код", EN, False, None, True, "IDE context is stripped: still blocked"),
]
for prompt, reply, active, extra, want, what in cases:
    code, blocked = run(prompt, reply, active, extra)
    check(code == 0 and blocked == want, f"{what}: exit {code}, blocked {blocked}")
r = subprocess.run([sys.executable, HOOK], input="{}", capture_output=True, text=True)
check(r.returncode == 0 and not r.stdout, "no transcript: silent exit 0")
print(f"reply-language: {len(cases) + 1} cases, {failures} failures")
sys.exit(1 if failures else 0)
