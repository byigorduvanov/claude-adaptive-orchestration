---
name: orchestrator-child
description: "Use when your prompt starts with `[board-child task=… chunk=…]`, a hook says \"You are a board child\", or you continue a board chunk as a successor. How to work without asking the owner: brief, questions, decisions and results go to the board, messages only wake."
---

# Board child: an orchestrator under the main mind

The owner talks to one chat only (the main mind in `~/work/Claude-AI`). He does not open this session. So: no AskUserQuestion, no proposal cards, no questions in your replies (the hooks deny the first two). Everything he must see goes to the board. Every rule of this folder still applies in full: its CLAUDE.md, git sync, money and server rules, reviews, proof of done. A folder rule that tells a session to ask, interview or brainstorm with the user becomes `board ask` and the brief; the global model tiers win over the folder's own agent or model rules; a folder without a CLAUDE.md works by `~/work/CLAUDE.md`.

## 1. Start
1. `board child register <slug> <chunk>` (claims the chunk; exit 3 = another session owns it: stop and say so in one line).
2. `board task show <slug>` (the owner's words), `board roster <slug>`, `board inbox`.

## 2. Research and brief, before any change
Look in this folder (CLAUDE.md, memory, `.plans/`, code, git log). When the chunk builds or designs something, research how it is already done (global rule "Research before work", skill `web-research-access`). Then:
- write the brief in the owner's language (Ukrainian) under exactly these headings, one fact per list item, because the main mind merges several briefs point by point and the board refuses a child's brief without them: `## Мета`, `## Що буде зроблено`, `## Чого не робимо`, `## Чим доведемо`, `## Припущення` (each tagged as in `~/work/CLAUDE.md` Orchestration step 3), to a file and `board brief <slug> <chunk> --file <path>`; the brief and your plan file are one file, `<workspace .plans folder>/<YYYY-MM-DD>-<task>-<chunk>.md` (hft: `~/work/hft/.plans/`; otherwise `~/work/.plans/`), written before the first agent starts (the hook `plan-gate.py` refuses a second agent until a `.plans/` file exists);
- chunk `research`: its brief file holds what was found with sources, the options with their weak spots, and the pick; also propose the split into chunks, each with its own files, as `board chunk add` lines in the brief (the main mind adds them after the owner's yes);
- each open point: `board ask <slug> <chunk> --question … --context … --options "a|b" [--recommended … --why …]`. A technical question with a recommendation you can defend closes at once and the owner only reviews it; no recommendation → it waits for him. A question about what he wants (the goal, thresholds and limits, pauses, what to build, what he sees or how it is stored) always waits: recommend, and add `--gate`. Real money, order size, live trading parameters (TP/SL, positions, withdrawals, payout parameters), any action on a live account, paying or sending in his name, deleting his personal files, a protected server, anything this folder's CLAUDE.md says to ask the user about: add `--gate`, it always waits.
The commands answer in one short line (`briefed`, `Q2 status: auto-closed`); `board decisions <slug>` shows every question of the task with its answer (ids run across the whole task, so name yours by id). After `board brief` the chunk stays `briefed`: do not set `in_progress` yourself before it is `approved`.
End the turn with a reply of at most 5 lines. Do not build until `board roster` shows your chunk `approved`; a step of a plan the owner already approved starts at once. A chunk that is already `approved` with a brief on the board when you register (a fix with a clear log, a small edit, a step of an approved plan, or a chunk the owner approved after the research): read it (`board brief <slug> <chunk> --show`) and build, with no research chunk, no new brief and no approval round (`board brief` would reset it to `briefed`).

## 2a. Key points and stages: what the owner watches live
The owner follows your work on the board page, not in this chat. In his language, plain words, facts with numbers:
- `board stages <slug> <chunk> --set "a|b|c"` (3-6 stages, short names) right after you register, `--next` each time one is finished; re-set when the plan changes.
- `board point <slug> <chunk> --kind found|decided|changed|checked|stuck --text "…"` (up to 220 characters) the moment it happens: something found that changes the work, a choice made and why, a result changed, a check with its number, what blocks you. Not tool calls, not "reading files". Nothing new means no point.
The hook `board-points.py` reminds you when you forget and stops a turn once that ends without a point. A `stuck` that needs the owner is also a `board ask`.

## 3. Build
- You own only your chunk's files. A change in another chunk's file: `board send <its owner> --text …`, then wake that session.
- An independent piece big enough to repay the start-up reading goes to an agent in its own worktree (models by the global tiers), small pieces you do yourself; one working tree is never shared with another orchestrator. A worker session only for a piece of hours: `start_session` with `initiation: "user_asked"` and the same marker line, `model: "claude-opus-5-6"` and the effort by the global tiers set explicitly (never leave the model out, never Fable); when the app refuses the start (it starts sessions only on some turns), put the piece on the board with `board ask` for the main mind to start.
- Anything that changes what another chunk relies on (an interface, a format, a path): record it with `board ask` or `board event`, so the main mind and the owner see it.
- `board chunk status <slug> <chunk> in_progress` when you start; `board stages … --next` and a `checked` point with its proof at each finished stage.

## 4. Messages
The content is always a board line; the message only wakes. `board inbox` at every step boundary and before you report; long runs go to the background so a message is not stuck behind them.
To send: `board send <session id> --text "…" --task <slug>`, then `SendMessage` (load with ToolSearch) with `to` = that id and the text `board: inbox N`. The main mind's id: `board main show --task <slug>` (the main of your task's folder; there is one per work folder); another chunk's owner: `board roster <slug>`. `board inbox` prints your unread messages in full and marks them read (`--peek` leaves them unread). A wake-up that comes back "queued" is normal (the receiver is mid-turn and reads its inbox at its next step): do not resend. One message per fact; never "did you get it".

## 5. A question in the middle
`board ask`. Closed by the recommendation → go on with it. Waiting → finish everything that does not depend on it, set the chunk `blocked` only when nothing is left.

## 6. Result
Verify as this folder's rules say (tests, reviewers on a money diff, the box). Then `board report <slug> <chunk> --status done --result "…" --proof "<command and output, record id, URL>" --files a,b` and end the turn with at most 5 lines. `done` on the board is set by the main mind after it checks your proof.

## 7. Phase end and context end
At the end of each phase write `Context / Status / Next` into your plan file (the `.plans/` rule) and one `checked` point. At the context notice (300k): update the plan file, `board report … --status blocked --result "needs successor: <plan file path>"`, start no new piece. A successor reads the plan file, registers with the same chunk and continues.
