#!/usr/bin/env python3
"""PreToolUse on Agent: no worker agents before this session has written a plan file.

Owner 2026-11-17: when Claude starts agents, the work must live in a file the agents read and write
(`.plans/<date>-<slug>.md`, see CLAUDE.md Orchestration), not only in the conversation.
A lone agent is free: the gate starts with the second Agent call of a session (several started in one message count
together), because one quick search does not need a file and two or more workers is the "big task" signal.
The session passes once a Write/Edit/MultiEdit targeted a `/.plans/…` path, or a Bash call redirected or tee'd into one.
Reading (`ls`, `cat`, Read) does not count.

Exempt: agents that only read (owner 2027-01-01; 8 false denials in a week's logs):
- the read-only types in EXEMPT, and a custom type whose definition gives it no way to edit files;
- any other type whose prompt says the whole task is read-only and asks for no write except a report in /tmp or .plans/.
Anything unclear is a writer. A reader told so only by its prompt still counts as an earlier agent, so a misread prompt
never frees the writer that comes after it.
Exits 0 always; a block is a JSON `deny` with the reason, which Claude sees and acts on.
"""
import json
import os
import re
import sys

EXEMPT = {"Explore", "Plan", "scout", "money-reviewer", "critical-reviewer", "reviewer", "verifier", "web-fetch", "claude-code-guide", "statusline-setup"}
# A Bash write into a plan path: redirect, tee, cp/mv/install/touch target, or python open(..., 'w'); relative paths too.
PLANS = r"""(?:^|[\s"'=/(])\.plans/"""
BASH_WRITE = re.compile(r"""(?:>>?|\btee(?:\s+-a)?)\s*["']?(?:[^\s"'|;&]*/)?\.plans/"""
                        r"""|\b(?:cp|mv|install|touch)\b[^|;&]*""" + PLANS
                        + r"""|open\([^)]*\.plans/[^)]*['"][wa]""")
REASON = (
    "Plan file first (CLAUDE.md Orchestration): before starting agents that write, have a plan file: write `.plans/<YYYY-MM-DD>-<slug>.md` "
    "at the workspace top, outside any git repo (goal, what proves done, the owner's answers, steps todo/doing/done). "
    "Then give each agent that path and have it put long output in `.plans/<slug>/<agent>.md`, returning the path and one line per finding. "
    "Then start the agent again. An agent that only reads needs no plan file: say `Read-only task.` at the start of its prompt."
)

# ---- reader or writer? ----
HEAD = 400  # the task-level "read-only" stands at the start of a brief; further down it is about one file or step
START = r"(?:^|[.!?:\n]\s*)"
# The whole task is called read-only. "Read-only look first", "(read only)" after a path and "read-only question" do not match.
DECLARED = re.compile(
    START + r"(?:strictly |fully )?read[- ]only(?: (?:code|docs?|documentation|web|static|log|data|prod|public))*"
    r"(?: (?:task|research|review|investigation|audit|trac\w+|analysis|study|check|exploration|lookup|search|inventory|collection|verification|reader)\b|\s*(?:[.,:;(]| on | in |$))"
    r"|" + START + r"(?:[\w-]+ ){0,3}(?:research|investigation|audit|review|analysis|lookup|task)\b[^.\n]{0,40}\bread[- ]only\b(?! (?:at first|first|look|step))"
    r"|" + START + r"(?:[\w-]+ ){0,2}(?:research|reading|analysis|investigation) only\b"
    r"|\byou are a (?:strictly )?read[- ]only\b", re.I)
# A ban on any write, wherever it stands. "Do not edit any files outside src/" is a scope, so the ban must end there.
BANNED = re.compile(
    r"\b(?:(?:do not|don't|never|must not) (?:edit|change|modify|write|touch|create)(?:(?:,| or|, or) (?:edit|change|modify|write|create|delete|commit|push))*"
    r" (?:any(?:thing| files?| code| repo files?)|files?|code)|(?:write|edit|change|modify) (?:no files?|nothing)|no (?:code|file) changes)"
    r"\s*(?:[.;,!)]|$|\n| and\b| or\b)", re.I)
NOT_BAN = re.compile(r"^[\s,;]*(?:except|outside|other than|apart from|until|unless|but\b|else)", re.I)
ACT = (r"(?:fix|implement|build|add|create|edit|modify|change|update|refactor|rename|remove|delete|commit|push|merge|rebase|deploy|"
       r"redeploy|restart|bump|install|place|cancel|send (?:an?|the|one) (?:test )?(?:order|signal|message|email)|apply|port|rewrite|migrate|revert|finish|continue|patch|replace|move|wire|extend|land|ship|open a pr|"
       r"write (?:the |a |an )?(?:code|tests?|failing|fix|script|hook|migration|function|module|implementation|patch))")
# ...but not "install nothing", "change no files", "create the folder" of the report, or the nouns "push interval", "build/test commands".
NOT_ACT = (r"(?!/|\s+(?:no|nothing|none|it\)|the (?:folder|directory)\b|(?:/private)?/tmp/|"
           r"(?:frequency|timing|intervals?|levels?|ids?|rates?|times?|speed|lag|history|hash(?:es)?|messages?|sha|[0-9a-f]{7,40})\b))")
LEAD = (r"(?:(?:\d+[.)]|[-*(]|then|and|also|next|first|finally|now|please|so|after(?: that|wards?)|(?:when|once)[^,]{0,40},|at the end|you (?:must|should|will|may)|(?:your|the) (?:task|job|goal) is to|"
        r"(?:task|goal|job|step \w+)\s*:)[\s,]*)*")
ORDER = re.compile(r"^\W*" + LEAD + ACT + r"\b" + NOT_ACT, re.I)
# Mid-sentence the same words are often nouns, so there the verb needs an object ("fix it", "update the config") or a "then".
ORDER_MID = re.compile(r"(?:\bthen|\band|,|\bto)\s+(?:then\s+|also\s+)?(?:(?:commit|implement|refactor)\b" + NOT_ACT + r"|" + ACT
                       + r"\s+(?:it|them|this|that|these|those|the|all|any|every|each|an?)\b(?!\))(?! (?:folder|directory)\b))"
                       r"|\bthen\s+" + ACT + r"\b" + NOT_ACT
                       + r"|\bsed -i|\bgit (?:-C \S+ )?(?:add|commit|push|merge|rebase|apply)\b|\bscript (?:that|which|to) (?:re)?(?:writes?|edits?|changes?)\b", re.I)
# The same orders in Ukrainian and Russian (the owner's own words quoted in a brief come with a negation or stand in quotes).
ORDER_UK = re.compile(r"(?:^\W*|[,;]\s*|\b(?:і|й|та|и|потім|далі|тоді|потом|затем)\s+)(?:виправ|полагодь|пофікс|закоміть|запуш|задеплой|перезапусти|додай|зміни|створи|онови|видали|прибери|перепиши|"
                      r"реалізуй|впровадь|напиши (?:код|тест|скрипт|функці|хук)|встанови|постав|исправь|почини|добавь|измени|создай|обнови|удали|перепиши|реализуй|установи)\w*\b", re.I)
NEGATED = re.compile(r"\b(?:no|not|never|nothing|without|don't|doesn't|how|why|whether|who|what|which)\b", re.I)
WRITER_ROLE = re.compile(r"\byou are (?:the|a|an) (?:[\w-]+ ){0,3}(?:writer|implementer|developer|builder|fixer)\b", re.I)
SAVE = re.compile(r"\b(?:write|save|put|append|store|output|dump|record)\b", re.I)
PATH = re.compile(r"(?<![\w:/.])(?:~|\.{1,2})?/?[\w.@{}<>-]*(?:/[\w.@{}<>*-]+)+")
REAL_PATH = re.compile(r"\.\w{1,5}$|^[~/].*/.*/")  # "push/response" and "/schedule" are not files
REPORT_PATH = re.compile(r"^(?:/private)?/tmp/|(?:^|/)\.plans/")


def reads_only(prompt):
    """The prompt calls the whole task read-only and orders no write besides a report in /tmp or .plans/."""
    text = re.sub(r"^\s*\[board-child[^\]]*\]\s*", "", prompt or "")
    banned = any(not NOT_BAN.match(text[m.end():]) for m in BANNED.finditer(text))
    if not (banned or DECLARED.search(text[:HEAD])) or WRITER_ROLE.search(text):
        return False
    for clause in re.split(r"(?<=[.;:!?])\s+|\n+|\s[\u2014\u2013]\s", text):
        if ORDER.match(clause):
            return False
        m = ORDER_UK.search(clause)
        if m and not re.search(r"\b(?:не|нічого|ничего|без)\b", clause[:m.end()], re.I):
            return False
        m = ORDER_MID.search(clause)
        if m and not NEGATED.search(clause[:m.start()]):
            return False
        m = SAVE.search(clause)
        if m and not NEGATED.search(clause[:m.start()]):
            if any(REAL_PATH.search(p) and not REPORT_PATH.search(p) for p in (x.rstrip(".") for x in PATH.findall(clause[m.end():]))):
                return False
    return True


READ_TOOLS = {"Read", "Grep", "Glob", "LS", "NotebookRead", "WebFetch", "WebSearch", "TodoWrite", "ToolSearch", "Skill"}
EDIT_TOOLS = {"Edit", "Write", "NotebookEdit"}


def frontmatter(path):
    """{key: text} of an agent definition; a YAML list becomes comma-separated text. {} when unreadable."""
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            head = f.read(20000)
    except OSError:
        return {}
    m = re.match(r"---\s*\n(.*?)\n---", head, re.S)
    out, key = {}, None
    for line in (m.group(1) if m else "").splitlines():
        k = re.match(r"([\w-]+):\s*(.*)$", line)
        if k:
            key = k.group(1)
            out[key] = k.group(2)
        elif key and line.strip():
            out[key] += ", " + line.strip().lstrip("- ")
    return out


def definition(kind, cwd):
    """The custom type's definition: .claude/agents of cwd or a folder above it, then ~/.claude/agents."""
    if not re.fullmatch(r"[\w-]+", kind):
        return {}
    d = os.path.abspath(cwd) if cwd else None
    while d:
        fm = frontmatter(os.path.join(d, ".claude", "agents", kind + ".md"))
        if fm:
            return fm
        d = os.path.dirname(d) if os.path.dirname(d) != d else None
    return frontmatter(os.path.join(os.path.expanduser("~"), ".claude", "agents", kind + ".md"))


def type_reads_only(kind, cwd):
    fm = definition(kind, cwd)
    names = lambda k: {t.split("(")[0] for t in re.findall(r"[\w*-]+(?:\([^)]*\))?", fm.get(k, ""))}
    allowed, banned = names("tools") - names("disallowedTools"), names("disallowedTools")
    if "tools" in fm and allowed and allowed <= READ_TOOLS:
        return True
    no_edit = not allowed & (EDIT_TOOLS | {"*"}) if allowed else EDIT_TOOLS <= banned
    # Bash, or an MCP tool, can still write: then the definition has to say it is read-only.
    return bool(fm) and no_edit and bool(re.search(r"\bread[- ]only\b", fm.get("description", ""), re.I))


def scan(path, current_id):
    """(plan file written?, number of other Agent calls) from the session transcript."""
    plan, agents = False, 0
    try:
        f = open(path, encoding="utf-8", errors="ignore")
    except (OSError, TypeError):
        return True, 0  # no transcript to read: never block on our own blind spot
    with f:
        for line in f:
            if '"tool_use"' not in line or (".plans/" not in line and '"Agent"' not in line):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            for x in (d.get("message") or {}).get("content") or []:
                if not (isinstance(x, dict) and x.get("type") == "tool_use"):
                    continue
                name, inp = x.get("name"), x.get("input") or {}
                if name == "Agent" and x.get("id") != current_id:
                    agents += (str(inp.get("subagent_type") or "general-purpose").split(":")[-1] not in EXEMPT)
                elif name in ("Write", "Edit", "MultiEdit") and ".plans/" in str(inp.get("file_path", "")):
                    plan = True
                elif name == "Bash" and BASH_WRITE.search(str(inp.get("command", ""))):
                    plan = True
    return plan, agents


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if data.get("tool_name") != "Agent":
        return
    inp = data.get("tool_input") or {}
    kind = str(inp.get("subagent_type") or "general-purpose").split(":")[-1]
    if kind in EXEMPT or type_reads_only(kind, data.get("cwd")):
        return
    # An own worktree is for edits; a fork carries the whole conversation, so its prompt alone does not say what it does.
    if not inp.get("isolation") and kind != "fork" and reads_only(str(inp.get("prompt") or "")):
        return
    path = data.get("transcript_path")
    # A subagent's hook input carries the parent's transcript; its own calls live in subagents/agent-<id>.jsonl.
    aid = data.get("agent_id")
    if aid and path:
        own = os.path.join(path[:-6] if path.endswith(".jsonl") else path, "subagents", f"agent-{aid}.jsonl")
        if os.path.exists(own):
            path = own
    plan, others = scan(path, data.get("tool_use_id"))
    if plan or others == 0:
        return
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": REASON}}))


if __name__ == "__main__":
    main()
