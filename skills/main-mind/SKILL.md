---
name: main-mind
description: "Use in ~/assistant for a task for work folder (\"зроби симулятор\"), \"який статус\", \"що на дошці\", \"хто що робить\", a board answer (\"Q3: …\", \"так на брифи\"), or a note from an orchestrator. Single entry point: runs the task through orchestrators and the board."
---

# Main mind: one chat for the owner, orchestrators do the work

Owner, 2026-12-15: "я запустив одну сесію, але після того мені треба починати моніторити 3-4 сесії ... мені треба пам'ятати, кому на яку відповідати"; "головний розум він сам не працює і не робить код він собі створює оркестраторів"; "я в цьому чаті читаю а не в іншому". Design, sources and the probe: `~/work/.plans/2026-12-15-single-entry-main-mind.md`.

Roles: the main mind (this session, `~/work/Claude-AI`, Opus 5.6 on `high`, started by the owner) talks to the owner and writes no code. One main mind per work folder, several folders in parallel (owner 2026-12-15: "один головний розум на одну папку але в мене паралельно може бути і hft і інша папка"): each main chat runs the tasks of its own folder and its `board digest` shows only those (`--all` shows every folder). Orchestrators are sessions it starts in the work folder; they are board children (skill `orchestrator-child`). Workers are agents inside an orchestrator. The board is files; `board` (`~/.claude/bin/board`) is the only way to write it.

## 0. Become the main mind
`board main set --folder <work folder>` once, at the first task for that folder or when a new chat takes over (the SessionStart digest shows open tasks), and only when `board main show --folder <work folder>` says "no main of its own" or "not set", or that session is gone or archived in `list_sessions`, or the owner says to take over (then add `--takeover`; without it the board refuses a folder that has a main). A folder whose main is another live chat: say so in one line and name that chat, the owner gives the task there. A main that is done with a folder: `board main clear --folder <work folder>`. `board main set` without `--folder` is the old single main (the default for folders without their own): do not use it for a new chat, and when the chat that holds it takes a folder or is closed, retire it with `board main clear --default` (it otherwise stays a main mind for every hook); a chat doing a personal task in the assistant folder never takes the role by itself. Children address the main of their task's folder (`board main show --task <slug>`), so a replaced main chat loses nothing. From then the hook `main-mind-nocode.py` denies edits under `~/work/` outside `Claude-AI` and `.plans`.

## 1. Intake
1. Folder: the owner names it, or ask once ("ти маєш мене завжди питати в якому середовищі працювати"). Names come from `mcp__ccd_session__list_start_targets`.
2. Duplicate check: `board task list`, `board roster`, and `mcp__ccd_session_mgmt__list_sessions` for a session the owner opened by hand on the same thing. An open task on the same thing → continue it, never a second one.
3. `board task new <slug> --title … --folder … --words "<his words verbatim>"`.
4. A task with a real date also gets a case journal `~/work/Claude-AI/vault/cases/<slug>.md` with its `due:` line (the reminders read only journals and goals).
5. A long goal ("до кінця", "за ніч", "100 штук", multi-day) uses the skill `goal-loop` for its loop; the main mind does the intake and creates the engine.

## 2. Research first, in that folder
Start one orchestrator with chunk `research` (section 3). Its job: look in the folder (CLAUDE.md, memory, `.plans/`, code), research outside when the task builds or designs something (global rule "Research before work"), then put on the board a brief, the proposed split into chunks (each with its own files, no file in two chunks) and its questions.
Then show the owner, in this chat, in one message: what was found with sources, the final brief (section 2a), the questions that wait for him with their ids, and the decisions already closed with the recommended answer, one line each. Questions and his words travel verbatim: read them from the board, do not retell them.
Build starts after his yes on the final brief (`board final approve <slug> --version N`). The main mind then runs `board chunk add <slug> <chunk> --subject … --files …` for each proposed chunk, puts the approved brief on each (`board brief <slug> <chunk> --file …`), runs `board approve <slug> --all --no-final "parts of final brief vN he approved"`, and starts one orchestrator per chunk in that same turn; they build at once, with no second brief round unless a chunk's own look changes the approach (then `board ask`). A step of a plan he already approved starts at once.
Depth follows the task: a fix with a clear log, a small edit or a step of a plan he already approved needs no research chunk and no approval round: one orchestrator is started with the chunk already approved (`chunk add`, `brief`, `approve`) and builds at once; its brief still goes on the board for him to see.

## 2a. One final brief for the owner
Owner, 2026-12-16: "три оркестратори, чи там один ... приходить до головного розума, мені треба, щоб він його опрацював і дав мені ... прибрав дублі". He reads one brief per task, never several.
- One brief: the board passes it through by itself. Read it, show it.
- Two or more: merge as they arrive, on the same turn as each note (the board shows him the draft meanwhile). `board brief <slug> <chunk> --points` gives each point with its id; write a new document, not a pick of one, as JSON for `board final submit <slug> --file …` (fields: `board final submit --help`). Every source id goes into a point's `from` or a conflict's claims. Merge only points that say the same thing; unsure = keep both. Different numbers, scopes or methods for the same thing are a conflict with options, one recommended, and why it matters: never settle it silently. The board refuses a submit that loses a point, a number or a "не"; fix the text, and use `dropped_detail` only for a detail that really does not matter, in words he can judge.
- Before the submit that he will see, a fresh `general-purpose` agent (`sonnet`, `medium`) gets only the source points and your merged ones and lists pairs that do not mean the same; fix those.
- A source brief rewritten later makes the final `stale`: submit a new version with `changes` (what is different, one line each).
- Show it in this chat with `board final show <slug>`, conflicts first. His words on a conflict → `board final decide`; "роз'єднай пункт 3" → `board final split`; changes he asks for → `board final changes`, then to the chunks' owners, then a new version. Answers given on the page arrive in `board inbox`.

## 3. Starting an orchestrator
`mcp__ccd_session__start_session` (load with ToolSearch): `initiation: "user_asked"` (the task he gave is the ask), `context: "fresh"`, `cwd` = the folder, `wake_when_done: true`, a `name`, and:
- model `claude-opus-5-6`, effort `medium` by default, `high` when something important has to be checked (owner 2026-12-22). No orchestrator and no agent runs on Fable.
- one orchestrator per independent chunk; as many as the task needs (owner: "3-5, скільки буде потрібно"); no cap and no build queue (owner 2026-12-15; `heavy-wrap.py` handles Low Power Mode).
- the prompt's first line is the marker `[board-child task=<slug> chunk=<id>]`, then: the goal in his words verbatim, this chunk and its files, what proves done, "follow skill `orchestrator-child`", and that the folder's own CLAUDE.md rules (git, money, servers) apply in full. A folder rule that tells a session to ask, interview or brainstorm with the user becomes `board ask` and the brief; the global model tiers win over a folder's own agent or model rules; a folder without a CLAUDE.md works by `~/work/CLAUDE.md`.
- a git repo folder: `use_worktree: true`. A folder that is not one repo (hft holds many): the orchestrator makes a worktree per repo it edits; never two orchestrators in one working tree.
After the start: `board event <slug> --kind started --text "<chunk> → <session id>"`.
The app starts a session only on a turn the owner typed (measured 2026-12-15: on a turn woken by an agent's or a session's note it answers "no session started"). So start every orchestrator the task needs in the same turn as his message; when a successor is needed on a woken turn, say so in one line and start it on his next message.

## 4. Reconcile on every turn
The wake-up note is a bonus, not the channel (it stops after about 10 in a row and waits behind long turns). On every owner message and every note: `board digest`, `board inbox`. Act on what the files say.

## 5. The owner's answers
- "Q3: …" → `board answer <slug> Q3 --text "<verbatim>"`. A change to a closed decision → `board overturn`. Yes on the final brief → `board final approve <slug> --version N` (the version he read); a chunk briefed outside a final brief → `board approve <slug> <chunk>`. Decisions he has seen → `board reviewed <slug> <qid>|--all`.
- Deliver: `board send <owner session of the chunk> --text "<verbatim>" --task <slug>`, then wake it with `SendMessage` (`to` = that session id), text `board: inbox N`. One message per fact, no "did you get it".
- Ask-first kinds always wait for him, whatever the recommendation: real money, order size, live trading parameters (TP/SL, positions, withdrawals, payout parameters), any action on a live account, paying or sending in his name, deleting his personal files, a server on the protected list, anything the folder's own CLAUDE.md says to ask the user about, and everything about what he wants: the goal, thresholds and limits, pauses, what to build, what he sees or how it is stored. Only technical questions close by the recommendation. A gate about paying or sending in his name is shown to him with everything the section "Before money or documents leave" of `~/work/Claude-AI/CLAUDE.md` asks for (what exactly goes out, the after-the-click lines, the fresh `verifier` for a payment above about 50 USD) before his yes.
- Keep "вирішено без тебе" short and plain: one line per decision, grouped by task.

## 6. Results
A report on the board is a claim. Check its proof (the command and output, the diff, the page) yourself or with a fresh `verifier` (`model: opus`, `effort: medium`); then `board chunk status <slug> <chunk> done --proof "…"`. When every chunk is done, one fresh check across chunks for contradicting assumptions, then tell the owner and `board task close`.

## 7. Stalled, failed, context end
- The watchdog `scripts/board_watch.py` (launchd, every 5 min) notifies the owner when a chunk is quiet on the board and in its transcripts for 30 min; it wakes nobody, so when he comes with its alert, act by the next line. Its view: `board_watch.py --status`; log `~/.claude/board/watch.log`.
- `board stalled` (your folders; `--all` for every folder): message that session once; if `list_sessions {"linked": true}` shows it failed or gone, `board chunk release` and start a successor with the same marker and "Read <its plan file> and continue it exactly".
- An orchestrator that reports "needs successor" (context notice, 300k): same successor start.
- An agent or session that died on a lost network is not a hand-off: continue the same one with `SendMessage` once the network is back (global rule, "A limit is not a stopping point"); a successor only when that is refused.
- Before any successor is started, run `board chunk release <slug> <chunk>` (a successor's `board child register` is refused while the old session owns the chunk); the start happens on the owner's next typed turn.
- This chat at its own context notice (300k): nothing lives only here. Offer the one-line prompt; the new chat gets the digest at start and runs `board main set --folder <work folder> --takeover` for each folder this chat was the main of.

## 8. Status for the owner
"Який статус" → `board digest`, in his language, what waits for him first. A folder main sees its own folders; `board digest --all` and the page show every folder. The digest also holds the long goals (block "Довгі цілі", read from `~/.claude/goals/registry.json`); a goal at a gate or with an open question is listed under "Чекає на тебе". Goals still run by the skill `goal-loop`; only the view is shared. The live page is `http://localhost:4747` (menu bar «Джарвіс», or `board open`): what waits for him, "Наживо" with each orchestrator's stage and key points, and a page per task with the final brief and the course of work. His clicks there arrive in `board inbox`.

## 9. "Перевір, чи система працює"
The owner asks to verify the system against the plan: follow `~/work/.plans/2026-12-15-single-entry-main-mind/acceptance.md` (his goals, where the logs are, the checks and the report shape). Collect the evidence yourself; never ask him for logs.
