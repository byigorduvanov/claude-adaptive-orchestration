---
name: goal-loop
description: Run a big goal to the end in any folder — intake with every question up front, a goal file with a measurable finish and gates, then a loop of fresh sessions (continuous, every N min/h or nightly) that each do the next step with proof, plus a global registry the assistant reads for status. Use for "зроби до кінця", "доведи до кінця", "за ніч", "100 штук", "симулятор і перевір що заробляє", any multi-day or multi-run goal; and for "де які цілі / що зроблено за ніч / статус цілей".
---

# Goal loop

The owner's design (2026-12-14): "в будь-якій папці … сказати, що треба зробити … проведе багато питань і запустить … великий довгий цикл … з сесіями … сам асистент глобально поверхнево просто знає, хто де знаходиться на якому етапі". Cadence: "не обовʼязково 1–2 години, можна і постійно і нонстоп, залежить від задачі".

The goal lives in the folder where the owner starts it, and its knowledge goes into that folder's memory and CLAUDE.md. Only a one-line status goes to the global registry.

## 0. When it switches on
- Automatically: the global rule "Big goals" and this skill's description trigger on a big goal ("зроби до кінця", "за ніч", "100 штук", "доведи що заробляє", multi-day work).
- Explicitly: the owner says "ціль: …", "запусти як ціль", or `/goal-loop`.
- On automatic detection, the first intake question is "Робити це як довгу ціль із циклом, чи один раз зараз?". An ordinary task never turns into a loop without his yes.
- A goal for a work folder that the owner gives in `~/work/Claude-AI` goes through the main mind (skill `main-mind`): it does the intake of section 1 in that chat (its own AskUserQuestion is allowed), the goal file is written in the work folder's `.plans/goals/`, the main mind creates the engine on a turn the owner typed, the runs are unattended, and the goal shows on the board.

## 1. Intake (the session where the owner states the goal)
1. Look first:
   - this folder's CLAUDE.md, memory, `.plans/`, code and docs;
   - in `~/work/Claude-AI`: the vault and case journals.
   Ask nothing the folder already answers.
2. Preflight: test every access the goal needs, such as logins, keys, tools and accounts. For web work, run `~/.claude/skills/web-research-access/scripts/preflight.sh`. Each gap gets "стоп, мені потрібно X, бо без нього Y".
3. Pick the type from the table below, then ask ALL questions in one AskUserQuestion (up to 4; more go in a second one right after):
   - the finish number;
   - the budget: Claude limit %, money, deadline;
   - the cadence;
   - what needs his yes;
   - anything the folder does not answer.
   Use the `task-kickoff` skill for the brief and the proof recipe.
4. Write the goal file from `~/.claude/skills/goal-loop/templates/goal-file.md` into the folder's plan place as a `goals/<slug>.md` subfolder. In code work that is the workspace `.plans/` named by the Orchestration rule in `~/work/CLAUDE.md` (hft: `~/work/hft/.plans/goals/`; otherwise `~/work/.plans/goals/`), never inside a git repo. In the assistant it is `~/work/Claude-AI/.plans/goals/`. The goal file IS the plan file for that work; its stage lines use the same `todo/doing/done: <proof>/blocked: <why>` words. Then register it:
   `python3 ~/.claude/skills/goal-loop/scripts/registry.py set <slug> --folder <folder> --goal-file <path> --status running --stage 1/<N> --progress <x/y> --cadence <c>`
5. Start the engine (section 3), then tell the owner in his language:
   - the finish;
   - the stages and gates;
   - the cadence;
   - where to watch: the scheduled task's name, the goal file, and the registry line.

## 2. One run (every loop session does exactly this)
1. `registry.py lock <slug>`. Exit 3 means another run is active: stop at once.
2. `mcp__ccd_session_mgmt__get_usage`: if the weekly limit is ≥ the goal's cap (default 90%), set status `paused` with note "limit N%, resets <time>", unlock and stop. This is a pause, not a stop (global rule "a limit is not a stopping point"): the next tick after the reset sees the usage below the cap, sets `running` again and goes on.
3. Read the goal file and check in this order (first match wins):
   - `done` or `stopped`: unlock and stop.
   - An open owner question: set `waiting-owner` (file and registry), unlock and stop.
   - Next stage is a GATE not marked `passed`: set `gate`, unlock and stop.
   - `paused` for the limit and usage is still ≥ the cap: unlock and stop.
   - Otherwise (`running`, `paused` with usage now below the cap, or `gate`/`waiting-owner` whose gate is passed and questions answered): set `running` and continue. The owner passes a gate by marking its line `passed <date>`; he need not touch `status:`.
   After each finished stage, run this check again before the next stage.
4. Do the next step, with the folder's own rules:
   - `~/work/CLAUDE.md` Orchestration for code;
   - the money rules;
   - `web-research-access` for the web.
   Batch work goes to parallel general-purpose agents with model and effort set by the global tiers.
5. Verify with proof: a command output, a file, a link, a count. Never call a step done without it.
6. Update the goal file: State, Log line, ticked stage, next step. Then `registry.py set <slug> --stage … --progress … --status …` and `unlock`. When the last stage is done and "Done means" is checked with proof, the status is `done`.
7. Keep going within one run while the context stays under about 200k tokens (owner, 2026-12-14: "на 200к краще"; the window is 600k and the hand-off hook fires at 250k) and the step is not blocked. Then stop: the next run continues in a fresh session.
8. No progress for 3 runs in a row (the Log shows the same next step): set `stopped`, write why, and send a one-line `PushNotification`.

Rules for unattended runs (from the 2026-12-14 audit of hooks and rules):
- **No AskUserQuestion in a run.** It would hang with no one there, and `ask-gate.py` denies late questions anyway. Write the question under "Open questions" in the goal file, set `waiting-owner`, and send a one-line `PushNotification`. The owner answers in the goal folder's chat or edits the file; the next tick sees no open question and continues.
- **Context.** Stop the run before about 200k tokens. The 300k hand-off notice in `task-contract.py` is for owner chats; in a run it means "save the goal file and end the run", never "offer a card".
- **Leave nothing for the Stop hooks to block on:**
  - close playwright-main tabs (`browser_close`);
  - mark ledger entries `stopped`, or `keep` them for a long job (`~/.claude/hooks/resource-ledger.py`);
  - file new inbox documents;
  - end with a short Ukrainian line.
- **The goal file lives in `.plans/goals/`, outside the vault.** It is edited freely, and it satisfies `plan-gate.py` for worker agents.
- **Agents** set `model` and `effort` by the global tiers. A run never starts Fable.
- **How one step is done** is the folder's own workflow. In `~/work` that is the Orchestration loop: solo vs orchestrator decided per step, small steps each checked, fresh reviewers for big diffs and hook or rule changes, two money reviewers on money diffs, the verifier on verdict tables. goal-loop only decides WHICH step and WHEN. With no owner present, the step's brief and every "decided X because Y" go into the goal file Log instead of the chat.
- A run never pays, sends, publishes, touches a live account or deletes the owner's files without the yes the gates list. That stays true even in bypass mode.

## 3. Engine (cadence)
- `continuous`: a local scheduled task with `cronExpression: "*/10 * * * *"`. The lock makes overlapping ticks exit at once, so work goes on nonstop with fresh sessions and gaps of 10 minutes at most.
- `every Nm/Nh`: a cron at that step.
- `nightly HH:MM`: one cron per night. With the Mac's lid closed, use bag mode (`~/.claude/bin/bag-mode on`).
- `manual`: no task; the owner says "далі" in the folder.
- Task: `mcp__scheduled-tasks__create_scheduled_task`, taskId `goal-<slug>`, title in the owner's words. Create it from a session in the goal's folder: the app seems to keep the creator's folder as the task's working folder (seen in `scheduled-task-grants`; 2026-12-15 a task made in `~/work/Claude-AI` started there; another folder not tested). The prompt also names the folder. The prompt must be self-contained: "[unattended-run goal=<slug>]\nWorking folder: <folder>. Read and follow its CLAUDE.md and `~/.claude/projects/<folder-key>/memory/MEMORY.md` first. Then run one goal-loop run (skill `goal-loop`, section 2) for the goal file <path>." Its first line, the marker `[unattended-run goal=<slug>]` on its own line, tells the hooks nobody is there: `ask-gate.py` denies AskUserQuestion (the question goes into the goal file, goal `waiting-owner`) and the context notice says to save state to the goal file and end the run.
- Scheduled runs need the app open and the Mac awake. Tell the owner this.
- An unattended run cannot create, change or disable scheduled tasks: the app refuses that while nobody has opened the run (seen 2026-12-14 and 2026-12-15). So the engine task is created at intake, with the owner present. Create it in this turn, typed by him in the desktop app, so its bypass mode is saved; otherwise runs may pause on permission prompts.
- A test or abandoned goal leaves the registry with `registry.py rm <slug>`.
- When the goal is `done` or `stopped`, the run only sets the registry status. Later ticks exit at step 3 at almost no cost. The next owner-attended session in that folder, or the assistant at its morning status, disables the task (`update_scheduled_task enabled:false`).

## 4. Status (the assistant and anyone asking "що з цілями")
- A goal that touches the owner's life (a deadline, money, documents) also gets a case journal in `~/work/Claude-AI/vault/cases/`, which holds the `due` and reminders. The registry has no `due`, so nothing is tracked twice.
- `~/work/Claude-AI/.claude/scripts/deadlines.py` prints the active goals after the deadlines, at session start in the assistant and in the 09:00 and 18:00 notices.
- `python3 ~/.claude/skills/goal-loop/scripts/registry.py list --active` gives one line per goal: folder, status, stage, progress, last run.
- Report like: "магазин: оплата готова (done) · HFT: етап 2/4, симулятор −3% від реальності · відео: 50/100, пауза на ліміті до 02:00". Open the goal file only when the owner asks for details.
- `waiting-owner` and `gate` goals come first, each with the exact question.

## Types (what one step is, how it is proven, where the gates are)

| type | one step | proof | gates |
|---|---|---|---|
| build-and-prove (simulator, payment flow, feature) | one change with its test | the test or command output, a matching number vs the real thing | before anything live or with real money |
| batch (100 videos, listings, emails) | one item, or a parallel chunk | a count of finished items and a sample checked | before publishing or sending (first item checked by the owner, then the rest) |
| research | one source group | findings with links and dates | none, unless it costs money |
| operations (deploy, migration) | one ordered step | the state re-read after it | before prod, teardown or money |

Example, arbitrage (parked; for shape only):
1. Record books 72 h, gaps <1%.
2. The simulator matches live fills within Y%.
3. Out-of-sample plus 7-day forward paper, net ≥ X after fees.
4. GATE: the owner's yes.
5. Small real size.
