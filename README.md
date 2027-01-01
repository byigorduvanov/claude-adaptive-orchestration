<div align="center">

# <img src="assets/icons/compass.svg" width="40" height="40" alt="" align="top"> Adaptive Orchestration for Claude Code

### Type the task in plain words. Get a proven result.

**A Claude Code setup from real trading-system work:** rules, 16 hooks, 4 lean agents, a reviewer graded on real incidents,
one chat that runs several orchestrators with a live board, a setup that improves itself every week,
and a blind A/B kit with every number published, the failures included.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Claude Code](https://img.shields.io/badge/Claude%20Code-rules%20·%20hooks%20·%20agents-d97757)
![Hooks](https://img.shields.io/badge/hooks-16-8a63d2)
![Tests](https://img.shields.io/badge/tests-948%20cases%20·%200%20failures-brightgreen)
![Model calls in hooks](https://img.shields.io/badge/model%20calls%20in%20hooks-0-informational)

[Why](#-why) · [Results](#-results) · [What you stop saying](#-the-things-you-stop-saying) · [How it works](#-how-it-works) · [Main mind](#-one-chat-many-orchestrators) · [Guards](#-guards-that-never-nag-you) · [Install](#-install) · [Self-improvement](#-a-setup-that-improves-itself) · [Українською](#-українською)

</div>

<br>

<table align="center">
<tr>
<td align="center" width="25%"><h2>2×</h2>fewer confirmed defects<br>on money code<br><sub>5 vs 10, blind-graded</sub></td>
<td align="center" width="25%"><h2>½ the time</h2>on a large feature<br>with 27% fewer tokens<br><sub>57 vs 107 min</sub></td>
<td align="center" width="25%"><h2>−45%</h2>context before<br>the first message<br><sub>88k → 48k tokens</sub></td>
<td align="center" width="25%"><h2>948</h2>hook test cases,<br>0 failures<br><sub>plain Python, no model calls</sub></td>
</tr>
</table>

<p align="center"><sub>Blind A/B against vanilla Claude Code, same model (Opus 5.5), same skills, memory and base commit. One run per task and arm: a direction, not a precise measurement. Every table: <a href="docs/RESULTS.md">docs/RESULTS.md</a>.</sub></p>

<p align="center">
  <a href="#-one-chat-many-orchestrators"><img src="assets/screens/board-main.png" width="920" alt="The live board: what waits for you on top, then every orchestrator with its stage and latest key point, and a timeline"></a>
  <br><sub>The live board. One final brief and one question wait for the owner; five orchestrators show their stage and latest key point. Demo data.</sub>
</p>

---

## <img src="assets/icons/why.svg" width="30" height="30" alt="" align="top"> Why

Most multi-agent setups for Claude Code are a fixed pipeline, *plan → code → review → verify*, on every task. That is slow on small tasks and still misses the point on big ones.

So before writing a single rule, **every one of 185 real sessions** (2026-09-15..11-30) was read in full to find where the time actually goes:

| What the transcripts showed | What it means |
|---|---|
| **43%** of tasks needed rework, and the #1 cause was a **misread goal** (29 sessions), not missing proof (13) | Understanding the task beats more reviewing |
| Sessions past **200k tokens** hold **89%** of all tokens; the ten largest hold half | Context is the cost |
| Only **~7%** of sessions split into independent parts | One coupled thread is the normal case, so agents are the exception |
| Rework clusters in incidents (42%), ports (41%) and fixes (35%) | Those task types get extra rules, not everything |

**So there is no pipeline.** One session does the work, proves the result, and adds a helper only where the evidence says it pays. You write the task in plain words; the model picks the shape itself, and hooks bring the rules to every task.

## <img src="assets/icons/results.svg" width="30" height="30" alt="" align="top"> Results

Blind A/B on real work: **this setup vs. vanilla Claude Code** (no `CLAUDE.md`, no hooks, no custom agents). Both arms ran at the same time; graders never knew which arm was which and confirmed every defect with their own probe tests.

### Half the defects where mistakes cost money

| Money-path tasks (a fix + 2 real features) | This setup | Vanilla |
|---|:---:|:---:|
| MEDIUM defects shipped | **2** | 4 |
| LOW defects shipped | **3** | 6 |
| Tasks where it shipped fewer defects | **3 of 3** | 0 of 3 |

### Task by task

| Task | Score | Time | Tokens | Defects shipped |
|---|:---:|:---:|:---:|---|
| Large feature on a money path (replay of a real feature) | **7.3** vs 5.3 | **57.1** vs 106.9 min | **5.26M** vs 7.21M | **1 MEDIUM + 1 LOW** vs 2 MEDIUM + 3 LOW |
| Smaller feature feeding a money path (replay) | **9.5** vs 9.0 | 15.2 vs 15.6 min | 1.54M vs **1.14M** | **none** vs 1 LOW |
| Fix of two bugs on a money path | **9** vs 8 | 22.5 vs **17.4** min | 3.01M vs **1.92M** | **1 MEDIUM + 2 LOW** vs 2 MEDIUM + 2 LOW |
| Triage of a trading validator's findings | 9 vs 9.5 | 18.2 vs **13.0** min | **3.48M** vs 4.56M | 0 vs 1 false claim |

<sub>This setup first, vanilla second; bold marks the better arm.</sub>

### Where the edge comes from

- <img src="assets/icons/guard.svg" width="20" height="20" alt="" align="absmiddle"> **An independent money reviewer before "done".** Vanilla shipped defects this setup did not: a proxy contract that slips past a blacklist check, and a failed stop published as STOP LOSS and re-entered on a flat venue.
- <img src="assets/icons/zap.svg" width="20" height="20" alt="" align="absmiddle"> **Big features finish faster.** Half the time and 27% fewer tokens on the large feature; vanilla spent the extra hour on extras nobody asked for and a 31-minute self-review.
- <img src="assets/icons/scissors.svg" width="20" height="20" alt="" align="absmiddle"> **Shorter conversations.** Median prompts per real session went from **4 to 2** (177 sessions, before vs. after).
- <img src="assets/icons/scale.svg" width="20" height="20" alt="" align="absmiddle"> **Data triage: a tie.** Both covered every finding with exact ids; vanilla was a few minutes faster.

### What did *not* work (published on purpose)

Most setups only show their wins. These are the measurements that said no, and the setup changed because of them:

- **The rework rate did not drop.** A blind recheck put it at 39% before and 44% after (95% CI −11..+20): no measurable change. An earlier "26% → 51%" was a measurement artifact, and the lesson is in [RESULTS.md](docs/RESULTS.md).
- **A role team** (orchestrator, workers, critic, decider) cost **×2.1–2.4 tokens** for scores within noise. Rejected. Its one useful habit became one rule line: an incident with 3+ verdicts gets one fresh `verifier` pass.
- **A slimmer rule set** lost by up to 0.8 points on a pre-registered threshold. Rejected.
- **A "you edited code but ran nothing" Stop hook**, replayed on 842 past turns, would have fired on 4 of 47 turns with edits. Dropped.
- The same rules scored **9.0, 8.5 and 7.5** on one task across three days: day-to-day noise is bigger than most rule effects. Anything under ~1 point is treated as noise.

## <img src="assets/icons/quote.svg" width="30" height="30" alt="" align="top"> The things you stop saying

Every line on the left is something the owner used to type again and again. Now a rule or a hook does it.

| You used to say | Now it happens on its own |
|---|---|
| *"Look at the logs and the code first"* | The [task contract](hooks/task-contract.py) puts "search code, logs, memory and git before asking" next to every task |
| *"What exactly are you going to do?"* | Every new task opens with a ≤5-line brief, each assumption tagged with its source: *your words*, *found* or *guessed* |
| *"Stop asking me mid-task"* | [`ask-gate`](hooks/ask-gate.py) refuses a mid-task question that already has a "(Recommended)" answer: that answer is taken and listed in the summary |
| *"Prove it actually works"* | "Done" means a quoted command and its output, a record id or a log line, or the words "not verified" |
| *"Did you get someone else to review the money code?"* | A diff that can move money gets two blind reviews on two different models, and the union of their findings is fixed |
| *"You left the Docker VM running again"* | The [resource ledger](hooks/resource-ledger.py) blocks the end of the turn while things this session started still run |
| *"Don't force-push over my teammates"* | [`force-push-gate`](hooks/force-push-gate.py) refuses any force without `--force-with-lease=<branch>:<sha>` |
| *"Never touch the prod box"* | [`delete-gate`](hooks/delete-gate.py) refuses terminating any server on your protected list |
| *"Answer in my language"* | [`reply-language`](hooks/reply-language.py) catches an English reply to a Ukrainian message |
| *"Remember this next time"* | A correction becomes a skill fix or memory note in the same turn, and a weekly run turns the week's lessons into skills |

## <img src="assets/icons/workflow.svg" width="30" height="30" alt="" align="top"> How it works

Every task message goes through one loop, assembled from Anthropic's own guidance ([docs/anthropic-workflow.md](docs/anthropic-workflow.md)):

1. **Look first.** Read the request, then code, logs, memory and git. Name the check that will prove "done".
2. **Ask up front, never mid-task.** Only what the repo cannot answer, all in the first reply.
3. **Brief in ≤5 lines:** the goal as understood, what will exist at the end, what proves done, solo or agents, assumptions with sources, so you can correct it in one word.
4. **Small steps,** each followed by its check.
5. **Verify:** quote the command and its output; a fresh reviewer for a diff that can move money.
6. **Finish:** every "decided X because Y", lessons written down, processes stopped.

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/task-flow-dark.svg">
  <img src="assets/diagrams/task-flow-light.svg" width="920" alt="How a task flows: task, task contract, look first, brief, shape, small steps, blind review on money code, done with proof">
</picture>
</p>

**Agents are the exception, not the pipeline.** One is added only for truly independent parts, noisy output returned as a short summary, or a fresh review. Each agent call names its model and effort: `haiku` for mechanical collection, `sonnet` for reading and ordinary review, `opus` where a subtle mistake is expensive. Writers stay in one thread.

**A plan file only for big tasks.** The model decides when a task is big (agents, many hours, more than one session). It writes `.plans/<date>-<slug>.md` with the goal, the proof of done, the owner's answers, every decision with its reason, and steps marked `todo` / `doing` / `done: <proof>` / `blocked: <why>`. A new or compacted session reads it before anything else.

## <img src="assets/icons/workflow.svg" width="30" height="30" alt="" align="top"> One chat, many orchestrators

Work that splits into truly independent parts used to mean watching three or four sessions and remembering which one asked what. Now the owner talks to **one chat**, the main mind. It writes no code: it starts orchestrator sessions in the code folder, and everything they produce goes to a board on disk.

1. **You give the task** in plain words and name the folder.
2. **Orchestrators research and write briefs.** Their stages and key points appear on the board as they work.
3. **You get one final brief,** not three. The main mind merges them and removes the duplicates.
4. **You decide** what they disagree on, then approve, ask for changes, or split a merge back.
5. **They build and report.** A report is a claim until the main mind has checked its proof.

<p align="center">
  <img src="assets/screens/final-brief.png" width="920" alt="A final brief merged from three orchestrators: a contradiction with both claims and a recommended option, the goal, and every point with the brief it came from">
  <br><sub>One final brief from three orchestrators. They disagreed, so approval stays locked until the owner decides.</sub>
</p>

**What can go wrong, and what stops it**

| Risk | What the board does |
|---|---|
| A merge loses something | `board final submit` refuses a brief in which a source point disappeared, or a number, date, name or negation went missing without an explanation. The originals stay one click away |
| A disagreement is settled silently | Different numbers for the same thing need a contradiction, with both claims and one recommendation, or a visible explanation |
| You approve something you did not read | Every change is a new version, and an approval counts only for the version on your screen |
| An orchestrator goes quiet | [`board-points`](hooks/board-points.py) reminds it and stops a turn once that ends without a key point; a [watchdog](skills/main-mind/scripts/board_watch.py) notifies you after 30 silent minutes |
| A chat is closed or full | Nothing lives only in a chat: a new main chat takes the folder over and reads the board |

<p align="center">
  <img src="assets/screens/board-work.png" width="560" alt="The course of work: stages of each orchestrator on the left, what it found, decided, changed, checked or got stuck on at the right">
  <img src="assets/screens/menu-panel.png" width="215" alt="The Jarvis menu bar panel: a switch, counters and a button that opens the board">
  <br><sub>Left: the course of work, key points only, no tool calls. Right: the optional macOS menu bar switch.</sub>
</p>

- **The page** (`board open`) is a small Python server on `127.0.0.1` with a login token: no dependencies, no model calls, no outside requests.
- **Jarvis** ([`apps/jarvis`](apps/jarvis), macOS, optional) keeps the board at `http://localhost:4747` and puts a switch and counters in the menu bar.
- **The side pane** ([`mods/board-pane`](mods/board-pane), optional) adds `/board` and a one-line summary above the prompt in Claude Code.

> [!NOTE]
> This part is new (December 2026). It has 195 tests, a fresh review and one real run with two orchestrators, but **no A/B numbers yet**. More sessions cost more tokens, so it is for work that really splits; one session is still the default. The merge checks cannot see a changed meaning that keeps every number, name and "not", so a fresh agent compares the merged points as well. The interface is in Ukrainian, the owner's language, and the main mind's skill expects the Claude desktop app, which starts the sessions.

## <img src="assets/icons/guard.svg" width="30" height="30" alt="" align="top"> Guards that never nag you

Safety without permission prompts. Each guard answers **the session** with a reason and the correct way to do it, so the owner is never interrupted:

| Guard | Stops | Lets through | Tests |
|---|---|---|:---:|
| [`force-push-gate`](hooks/force-push-gate.py) | `-f`, `--force`, `--mirror`, `-uf` bundles, `+refspec`, even via `ssh`, `sudo`, `timeout` | `--force-with-lease=<branch>:<sha>`; `tail -f` and commit messages that merely mention `--force` | 275 |
| [`delete-gate`](hooks/delete-gate.py) | `aws ec2 terminate-instances` of a protected server, or ids it cannot read (`$(…)`, `xargs`, `file://`) | any other server | 172 |
| [`ask-gate`](hooks/ask-gate.py) | a mid-task question that already has a "(Recommended)" option | questions about deletion, force-push, teardown, money | 32 |
| [`plan-gate`](hooks/plan-gate.py) | a second worker agent before a plan file exists | one agent, and read-only agents (search, review, verify, or a prompt that only reads) | 69 |

All 16 hooks are plain Python, make **no model call**, exit 0 on any error and have their own tests: **948 cases, 0 failures** (`for t in tests/test_*.py; do python3 "$t"; done`), plus 195 tests of the board and its hooks (`python3 -m unittest discover -s skills/main-mind/tests -p 'test_*.py'`).

## <img src="assets/icons/package.svg" width="30" height="30" alt="" align="top"> What's inside

| Piece | What it gives you |
|---|---|
| <img src="assets/icons/rules.svg" width="24" height="24" alt="" align="absmiddle"> [`config/CLAUDE.md`](config/CLAUDE.md), [`config/work-CLAUDE.md`](config/work-CLAUDE.md) | The real rules: language, model per agent, proof before "done", ask up front, money review, git sync. Code rules load only under the code folder, so a personal-assistant session skips ~11 KB of them |
| <img src="assets/icons/hook.svg" width="24" height="24" alt="" align="absmiddle"> [`hooks/`](hooks) | 16 hooks: task contract, 4 guards, the main-mind board hooks, resource ledger, memory health, reply language, browser-tab cleanup, Low Power Mode for heavy builds, rustfmt on edit, usage log |
| <img src="assets/icons/bot.svg" width="24" height="24" alt="" align="absmiddle"> [`agents/`](agents) | `scout` (haiku), `reviewer` (sonnet), `critical-reviewer` (opus) and `verifier` (opus), each read-only and narrow |
| <img src="assets/icons/flask.svg" width="24" height="24" alt="" align="absmiddle"> [`evals/`](evals/run.py), [`skills/reviewer-evals`](skills/reviewer-evals/SKILL.md) | Each confirmed incident becomes a failure class and a test of the reviewer |
| <img src="assets/icons/target.svg" width="24" height="24" alt="" align="absmiddle"> [`skills/task-kickoff`](skills/task-kickoff/SKILL.md) | Start of a new or vague task: look first, brief, every question in one block, then work to a proven end |
| <img src="assets/icons/workflow.svg" width="24" height="24" alt="" align="absmiddle"> [`skills/main-mind`](skills/main-mind/SKILL.md), [`skills/orchestrator-child`](skills/orchestrator-child/SKILL.md), [`skills/goal-loop`](skills/goal-loop/SKILL.md) | One chat for the owner: the main mind writes no code, starts orchestrator sessions in the code folders and keeps every brief, question, decision and result on a file board (`board`); long goals run as a loop of fresh sessions |
| <img src="assets/icons/zap.svg" width="24" height="24" alt="" align="absmiddle"> [`apps/jarvis`](apps/jarvis), [`mods/board-pane`](mods/board-pane) | Optional views of the board: a macOS menu bar switch with counters, and `/board` inside Claude Code |
| <img src="assets/icons/loop.svg" width="24" height="24" alt="" align="absmiddle"> [`skills/setup-self-improve`](skills/setup-self-improve/SKILL.md), [`skills/memory-staleness-audit`](skills/memory-staleness-audit/SKILL.md) | The weekly loop that keeps skills and memory fresh |
| <img src="assets/icons/ruler.svg" width="24" height="24" alt="" align="absmiddle"> [`skills/claude-context-budget-probe`](skills/claude-context-budget-probe/SKILL.md) | Measures what a fresh session loads before your first word, and proves a trim worked ([findings](docs/context-budget.md)) |
| <img src="assets/icons/vault.svg" width="24" height="24" alt="" align="absmiddle"> [`assistant-vault/`](assistant-vault/CLAUDE.md), [`skills/life-interview`](skills/life-interview/SKILL.md) | A personal assistant kept apart from code memory: an Obsidian-ready vault and a week-long interview that fills it |
| <img src="assets/icons/scale.svg" width="24" height="24" alt="" align="absmiddle"> [`benchmark/`](benchmark) | Blind A/B of two configs on **your own** tasks |

<details>
<summary><b>Full repository map</b></summary>

```text
.
├── config/
│   ├── CLAUDE.md                     # global rules, minus private operations
│   ├── work-CLAUDE.md                # code rules for ~/work/CLAUDE.md
│   ├── settings.example.json         # hooks block for settings.json
│   ├── protected-servers.example.txt # servers delete-gate never lets die
│   └── reviewer-memory.example.md    # failure classes for the reviewer
├── hooks/
│   ├── task-contract.py              # UserPromptSubmit: the task contract + brief reminder + context notice
│   ├── plan-gate.py                  # PreToolUse(Agent): no second worker agent without a plan file
│   ├── ask-gate.py                   # PreToolUse(AskUserQuestion): no mid-task question with a Recommended option
│   ├── force-push-gate.py            # PreToolUse(Bash): refuse a force-push without a lease
│   ├── delete-gate.py                # PreToolUse(Bash): refuse terminating a protected server
│   ├── heavy-wrap.py                 # PreToolUse(Bash): heavy local command runs with Low Power Mode off
│   ├── reply-language.py             # Stop: closing text in the owner's language
│   ├── browser-tabs.py               # Stop: close the tabs this session opened in the owner's Chrome
│   ├── resource-ledger.py            # PostToolUse(Bash) + Stop + SessionStart: what Claude left running
│   ├── mem-health.py                 # SessionStart: one line when the memory observer lost its login
│   ├── rustfmt-on-edit.py            # PostToolUse(Edit/Write): rustfmt only the edited .rs file
│   ├── self-improve-log.py           # PreToolUse(Skill) + SessionEnd/Stop: usage and session logs
│   ├── board-child.py                # UserPromptSubmit + PreToolUse(start_session): a session the main mind started works through the board
│   ├── board-points.py               # PostToolUse + Stop: an orchestrator that forgets its key points for the owner is reminded, once per turn
│   ├── main-mind-nocode.py           # PreToolUse(Edit/Write/Bash): the main mind edits no code in the work folders
│   ├── context-handoff.py            # PreCompact + SessionStart(compact): state goes to the task file before compaction
│   └── board_lib.py                  # shared helpers of the board hooks (a module, not a hook)
├── bin/
│   ├── board                         # the board command: `board digest`, `board ask`, `board report` …
│   ├── jarvis                        # macOS: the always-on board at localhost:4747, on | off | status | open
│   ├── heavy                         # holds Low Power Mode off for a job, restores the owner's setting
│   ├── pw-ext-mcp.mjs                # Playwright --extension wrapper: closing ends this session's tabs
│   └── power-setup.sh                # one-time sudo: exact pmset rule, no idle sleep on battery
├── agents/
│   ├── scout.md                      # haiku/medium: mechanical collection, no judgement
│   ├── reviewer.md                   # sonnet/high: read-only review, ordinary code
│   ├── critical-reviewer.md          # opus/medium: read-only review where mistakes are expensive
│   └── verifier.md                   # opus/medium: tries to refute a batch of claims
├── skills/
│   ├── task-kickoff/                 # brief + questions up front + proof recipe
│   ├── reviewer-evals/               # incident → failure class → eval case
│   ├── memory-staleness-audit/       # lint script + skill: stale memory notes
│   ├── setup-self-improve/           # weekly: learn from sessions, update skills, archive dead ones
│   ├── claude-context-budget-probe/  # measure the context a fresh session starts with
│   ├── life-interview/               # one interview day: ask, write dated facts, tick the checklist
│   ├── main-mind/                    # one main mind per work folder: board.py, the web board (`board open`), the skill, 195 tests
│   ├── orchestrator-child/           # how a session started by the main mind works: board only, never asks the owner
│   └── goal-loop/                    # a long goal: intake, goal file with gates, a loop of fresh sessions, a global registry
├── evals/                            # reviewer runner + case format
├── assistant-vault/                  # template: CLAUDE.md + empty vault (index, profile, people, areas, log, sources)
├── apps/jarvis/                      # macOS menu bar switch for the always-on board (Swift, one file)
├── mods/board-pane/                  # Claude Code mod: /board and a line above the prompt
├── benchmark/                        # blind A/B kit for two configs
├── install.sh                        # one-command install: backup, copy, merge hooks, run tests
├── tests/                            # 15 files, 948 cases (force-push 275, delete 172, resource ledger 169, …)
└── docs/
    ├── RESULTS.md                    # every run, with caveats and the failures
    ├── anthropic-workflow.md         # Anthropic's guidance as one per-task loop, with quotes
    ├── SOURCES.md                    # what the rules are based on
    ├── SPEC-self-evolving-setup.md   # the owner's decisions for the self-maintaining setup
    ├── best-practice-audit-2026-11.md
    ├── context-budget.md             # what loads before the first message, and the trim
    ├── memory-options-2026-11.md     # memory plugins compared, and why two layers
    └── multi-repo-workspace.md       # a folder of ~50 repos: root map, one memory, fast tests
```

</details>

## <img src="assets/icons/install.svg" width="30" height="30" alt="" align="top"> Install

One command:

```bash
curl -fsSL https://raw.githubusercontent.com/byigorduvanov/claude-adaptive-orchestration/main/install.sh | bash
```

It installs the agents, hooks, skills and reviewer evals into `~/.claude` (or `$CLAUDE_CONFIG_DIR`), wires the hooks into `settings.json`, and runs the 948-case test suite. It is safe to run again:

- <img src="assets/icons/archive.svg" width="20" height="20" alt="" align="absmiddle"> **Backs up first.** Every file it would change goes to `~/.claude/backups/adaptive-orchestration-<time>/`.
- <img src="assets/icons/merge.svg" width="20" height="20" alt="" align="absmiddle"> **Merges, never overwrites.** Your settings, permissions and own hooks stay. A hook you already wired is not added twice, however its path is written, and a symlinked `settings.json` stays a symlink.
- <img src="assets/icons/lock.svg" width="20" height="20" alt="" align="absmiddle"> **Keeps your data.** An existing `protected-servers.txt` or reviewer memory is left as is. `CLAUDE.md` is never touched.
- <img src="assets/icons/puzzle.svg" width="20" height="20" alt="" align="absmiddle"> **Adapts.** `mem-health` is wired only when the [claude-mem](https://github.com/thedotmack/claude-mem) plugin is installed. Use `--no-settings` to copy files only, and `--no-tests` to skip the test run.

Already cloned? Run `./install.sh` from the clone.

Then, by hand, because rules are personal:

1. **Rules:** take what fits from [`config/CLAUDE.md`](config/CLAUDE.md) into `~/.claude/CLAUDE.md`, and from [`config/work-CLAUDE.md`](config/work-CLAUDE.md) into a `CLAUDE.md` above your code folders. They are written for trading code: swap the money wording for your own expensive mistakes.
2. **Your servers:** list them in `~/.claude/protected-servers.txt`, and replace the reviewer's failure classes with your own incidents.
3. *Optional, the board's extras,* from a clone of this repo, after the install:
   - menu bar switch (macOS, needs the Xcode command line tools): `apps/jarvis/build.sh`
   - `/board` in Claude Code: `cp -R mods/board-pane ~/.claude/mods/`, then set `CLAUDE_CODE_PLUGIN_DIRS` to that folder's full path under `env` in `settings.json`
4. *Optional, macOS laptops:* `sudo ~/.claude/bin/power-setup.sh` lets `heavy-wrap` lift Low Power Mode for builds.

New sessions pick everything up automatically.

<details>
<summary><b>Personal assistant vault (optional)</b></summary>

A separate folder for everyday tasks, so personal facts never mix with code memory:

```bash
git clone --depth 1 https://github.com/byigorduvanov/claude-adaptive-orchestration /tmp/cao && cd /tmp/cao
mkdir -p ~/assistant/.claude/skills
cp -R assistant-vault/. ~/assistant/
cp -R skills/life-interview ~/assistant/.claude/skills/
python3 ~/.claude/skills/memory-staleness-audit/scripts/memory_lint.py ~/assistant/vault   # errors=0
```

The folder carries its own `.claude/task-contract.md`: the hook prints it there instead of the code contract. Open `~/assistant/vault` in Obsidian, start Claude Code in `~/assistant` and say "interview me". Each day covers one area; answers go straight into the files as `- fact (YYYY-MM-DD, source)`.

</details>

## <img src="assets/icons/loop.svg" width="30" height="30" alt="" align="top"> A setup that improves itself

The owner does not tune the setup by hand. It learns from the work:

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/improve-loop-dark.svg">
  <img src="assets/diagrams/improve-loop-light.svg" width="920" alt="Weekly loop: you correct it, skill or memory updated, usage logged, Monday run, repo synced">
</picture>
</p>

| Piece | When | What |
|---|---|---|
| In-session rule | the owner corrects the approach | the lesson is written in that turn: the skill that misled is fixed, or a feedback memory is added; a correction made twice becomes a rule |
| [`self-improve-log.py`](hooks/self-improve-log.py) | every skill call, every session end | appends usage and transcript paths to `~/.claude/self-improve/` (~25 ms) |
| [`memory-staleness-audit`](skills/memory-staleness-audit/SKILL.md) | Monday | old hosts stated as current, relative dates, overdue rechecks, passed `expires:` dates: fixed or archived |
| [`setup-self-improve`](skills/setup-self-improve/SKILL.md) | Monday, after the audit | reads the week's transcripts, updates or creates up to 5 skills, archives skills unused for 30+ days, counts mid-task questions, re-checks Anthropic's docs, syncs this repo |

**Skills and memory belong to Claude.** The owner does not read, curate or approve them. "Removing" always means moving to `~/.claude/archive/<date>/`, never deleting. What still needs a yes: deleting or disabling a rule, agent or hook; a new permission prompt; and **anything that would weaken a safety rule** (money paths, deletion, force-push, retired hosts). Those stay proposals, never self-edits.

## <img src="assets/icons/hook.svg" width="30" height="30" alt="" align="top"> Hooks in detail

<details>
<summary><b>Task contract</b>: the rules, next to every task</summary>

A `UserPromptSubmit` hook. It adds these rules to the first owner prompt of a session (and after a compaction; one line on later prompts), and nothing to agent reports or app events. Every owner prompt also gets a one-line brief reminder. It was added on 2026-12-14, after 63 big tasks in one week got no question and almost no brief, so wrong guesses showed up only in the result.

```text
1. Choose the workflow yourself (solo, agents, plan file) per the loop in CLAUDE.md.
   Done when: derive the proof yourself, state it in the brief,
   quote it at the end, or say "not verified".
2. Bug or incident: prove the cause with a log line or record first, then a failing test, then the fix.
3. Port: read the sibling first, copy without new logic, list the differences;
   first record what the old code answers on recorded real inputs, offline,
   done = the new code gives the same answers, every difference listed with its reason.
4. Missing facts: search first. Ask once, before the work, only what the owner alone knows.
   Mid-task, never wait: the "(Recommended)" option is the answer; list it in the summary.
5. Money bug: keep the failing test in the repo, with real numbers from the incident.
6. Big or vague task: interview the owner, write the plan file, build in a fresh session that reads it.
7. After two failed fixes in a row, stop and report what is known and what a different approach would start from.
```

Shortened here; [the script](hooks/task-contract.py) has the full text. A folder can carry its own `.claude/task-contract.md` (the trading workspace adds trade ids and exchange ports; the assistant folder has one for documents and payments). **Why a hook:** `CLAUDE.md` is read once and fades in a long session, while the hook puts the rules next to each task, at no model cost.

**Context notice.** The hook also reads the transcript. Once a request carries 250k tokens of context (`TASK_CONTRACT_CONTEXT_LIMIT`), it tells the model to save the plan and state to a file and offer a fresh session, and to start no new chunk until the owner answers; it repeats every 50k. Reason: in 14 days of logs, 77% of main-session cost came from sessions that grew to 200–500k tokens, since every request re-reads the whole conversation.

> [!NOTE]
> It is an instruction, not a lock: the model can still break it.

</details>

<details>
<summary><b>Resource ledger</b>: nothing left running on your laptop</summary>

The laptop sleeps for days instead of shutting down, and Claude starts things: a Docker VM, compose projects, a background `cargo test`, a dev server, an ssh tunnel. On 2026-11-30 a Colima VM held 5 GB of an 8 GB Mac for four days.

- **`PostToolUse(Bash)`:** a long-lived launch goes into an append-only ledger with its session, folder, stop and restore commands. Processes are recorded by pid and start time, so the stop command is `kill <pid>`, never a pattern that could hit someone else's process. The parser understands quotes and heredocs: a commit message or a command sent over `ssh` is not a launch.
- **`Stop`:** if this session's entries still run and nothing keeps them, the turn end is blocked once per entry: stop it, or `keep <id> --why … --for 4h`.
- **Shared Docker VM:** a session that uses a VM another session started is recorded as its user; the VM is called STALE only when the starter and every user are quiet.
- **`SessionStart`** and after a 3-hour gap (the laptop woke up): a scan that reports stale entries, an idle VM and things outside the ledger. A failed probe counts as unknown, never as "gone".
- **CLI:** `scan`, `list --all`, `keep`, `stopped`, `forget`, `add --why`.

</details>

<details>
<summary><b>Plan gate</b>: no agent swarm without a plan</summary>

A `PreToolUse` hook on `Agent`. "Big task → plan file" was easy to forget once agents were running, so the second worker agent of a session is denied until a `.plans/…` file has been written, with a reason telling the model what to write. It reads the transcript, so it keeps no state of its own.

- One agent is free: a quick search does not need a file. Agents started in one message count together.
- Read-only and judging agents (Explore, scout, reviewers, verifier) never count.
- Only a real write counts as a plan: `Write`/`Edit`, or a shell redirect or `tee` into `.plans/`.

</details>

<details>
<summary><b>Force-push gate</b> and <b>delete gate</b>: refusals, not prompts</summary>

**Force-push gate.** It replaced wildcard `ask` rules in `settings.json`, which matched the whole command string, so `tail -f`, `rm -f` or `date +%s` anywhere in a multi-line command stopped even a bypass session. The hook reads shell quoting, splits simple commands only at real operators, follows `$(…)` and backticks, and looks through `ssh`, `sudo` and `timeout`. A force without a lease is refused with the exact lease command to use instead; the owner is never prompted.

**Delete gate.** It refuses `aws ec2 terminate-instances` of any server on `~/.claude/protected-servers.txt` ([example](config/protected-servers.example.txt)). Ids it cannot read (`$`, `$(…)`, `xargs`, `file://`) and a missing list are refused too. Any other server is terminated without asking. Files, git and Docker are not its business.

</details>

<details>
<summary><b>Smaller hooks</b>: memory health, reply language, Low Power Mode, browser tabs, rustfmt</summary>

- **Main mind hooks** ([the idea](#-one-chat-many-orchestrators)): [`board-child.py`](hooks/board-child.py) tells a started session that it works through the board and never asks the owner; [`board-points.py`](hooks/board-points.py) reminds it of its key points; [`main-mind-nocode.py`](hooks/main-mind-nocode.py) denies the main mind's edits under `~/work/` outside the assistant folder and `.plans/`; [`context-handoff.py`](hooks/context-handoff.py) saves state to the task file before compaction. Without a board they stay silent. The paths `~/work/` and `~/work/Claude-AI` (the assistant folder) are the owner's: change them in `main-mind-nocode.py` for your layout.
- **[`mem-health.py`](hooks/mem-health.py)** (`SessionStart`): one line when the [claude-mem](https://github.com/thedotmack/claude-mem) observer has lost its login and silently stopped saving; silent when healthy, and a known harmless warning stays silent.
- **[`reply-language.py`](hooks/reply-language.py)** (`Stop`): when the owner wrote in Ukrainian and the closing text is English prose, asks once for it in Ukrainian; still checks after another Stop hook's block.
- **[`heavy-wrap.py`](hooks/heavy-wrap.py)** + [`bin/heavy`](bin/heavy): on a laptop in Low Power Mode, a heavy local command (cargo/go builds, Docker tests, `make`, `pnpm build`, pytest, backtests) runs with it off, and the owner's setting comes back when the last heavy job ends, even after `exit` or a kill. Quoted text, heredocs and `ssh` commands are left alone.
- **[`browser-tabs.py`](hooks/browser-tabs.py)** + [`bin/pw-ext-mcp.mjs`](bin/pw-ext-mcp.mjs): for a Playwright MCP in `--extension` mode (your real Chrome). Each session closes its own tabs on `browser_close` and at session end, so parallel sessions stop piling up duplicates. Wire it as `"command": "node", "args": ["/Users/<you>/.claude/bin/pw-ext-mcp.mjs", "@playwright/mcp@latest", "--extension", "--background"]`.
- **[`rustfmt-on-edit.py`](hooks/rustfmt-on-edit.py)** (`PostToolUse`): after an edit to a `.rs` file, formats that file only, with the crate's edition, so CI's `cargo fmt --check` does not fail. Never blocks.

</details>

## <img src="assets/icons/flask.svg" width="30" height="30" alt="" align="top"> Reviewer evals

Each confirmed incident becomes a failure class in the reviewer's memory and, when it can be reproduced from code, a test case. `python3 ~/.claude/evals/critical-reviewer/run.py` reviews each case **without** the memory file (it holds the answers), and a small judge grades the report. Real cases hold private code, so only the format is here.

First run: **2 of 3 passed.** The reviewer caught logic bugs in a new diff and missed a numeric trap that depends on price scale, which is why money bugs now need a test with real numbers from the incident.

## <img src="assets/icons/scale.svg" width="30" height="30" alt="" align="top"> Benchmark kit

Compare two configs on **your own** tasks, blind:

```bash
# run from the directory the task works in; KIT is your clone of this repo
AB=~/ab OLD_CONFIG=~/old-config NEW_CONFIG=~/.claude TASKS="fix triage" \
  zsh $KIT/benchmark/setup_arms.sh          # random a/b ↔ old/new mapping in KEY.txt

# write ~/ab/<task>/PROMPT.md, using {X} for the arm name, then:
AB=~/ab zsh $KIT/benchmark/run_arm.sh fix a
AB=~/ab zsh $KIT/benchmark/run_arm.sh fix b
AB=~/ab python3 $KIT/benchmark/score.py fix a b
```

- Both arms share one copy of skills and memory, so the rules are the only difference. Memory plugins are switched off: their search can hold the answer key.
- Grade every arm with the **same** [`grader_brief_template.md`](benchmark/grader_brief_template.md); [`classify_brief.md`](benchmark/classify_brief.md) classifies your past sessions to find where your rework is.
- Requires macOS and zsh (`cp -c` needs APFS). One Opus run took 12–36 minutes.

<details>
<summary><b>Measurement mistakes worth avoiding</b></summary>

- **Cut wall time at the report.** Reading the end of the transcript once turned a 26-minute run into "81 minutes".
- **Same grader brief for every arm.** The same solution went from 7.5 to 6.25 once graders ran their own probes.
- **Build the grader's fact list from data,** never from one arm's report.
- **Run both arms together,** with hidden labels.
- **Compare periods only inside one classification run.** Two separate runs once produced a fake "26% → 51%".
- **Treat a gap under ~1 point as noise.** The same rules scored 9.0, 8.5 and 7.5 on one task across three days.

</details>

## <img src="assets/icons/book.svg" width="30" height="30" alt="" align="top"> Sources

The rules lean on Anthropic's [When to use multi-agent systems](https://claude.com/blog/building-multi-agent-systems-when-and-how-to-use-them), [Claude Code best practices](https://code.claude.com/docs/en/best-practices) and [How we built our multi-agent research system](https://www.anthropic.com/engineering/multi-agent-research-system), plus Cognition's [Multi-Agents: What's Actually Working](https://cognition.com/blog/multi-agents-working). The two lines that shaped them most:

> "The primary benefit of parallelization is thoroughness, not speed." — Anthropic
>
> "Multi-agent systems work best today when writes stay single-threaded." — Cognition

More: [docs/SOURCES.md](docs/SOURCES.md) · the setup against Anthropic's docs, row by row: [docs/best-practice-audit-2026-11.md](docs/best-practice-audit-2026-11.md) · memory plugins compared: [docs/memory-options-2026-11.md](docs/memory-options-2026-11.md) · a workspace of ~50 repos: [docs/multi-repo-workspace.md](docs/multi-repo-workspace.md) · the owner's decisions for the self-improving loop: [docs/SPEC-self-evolving-setup.md](docs/SPEC-self-evolving-setup.md).

## <img src="assets/icons/languages.svg" width="30" height="30" alt="" align="top"> Українською

**Що це.** Так налаштований Claude Code для реальної роботи над торговою системою. Пишеш задачу звичайними словами й отримуєш доведений результат. Правила до кожної задачі додає hook. Модель сама шукає факти в коді, логах, пам'яті та git і питає лише те, що знає тільки власник, причому все одразу, на початку.

**Чому без конвеєра.** Перед тим як писати правила, прочитали всі 185 реальних сесій. 43 % задач потребували переробки, і найчастіше через неправильно зрозумілу ціль, а не через брак перевірок. Лише ~7 % задач діляться на незалежні частини. Тому за замовчуванням працює одна сесія, а агенти з'являються тільки там, де це доведено вигідно.

**Результати (сліпий A/B проти «ванільного» Claude Code).** На трьох задачах із грошовим кодом підтверджених дефектів удвічі менше: 2 MEDIUM + 3 LOW проти 4 MEDIUM + 6 LOW, і менше в кожній задачі. Велику фічу зроблено за 57 хв проти 107, на 27 % меншим обсягом токенів, з оцінкою 7.3 проти 5.3. Медіана розмови — 2 повідомлення замість 4. Контекст нової сесії скоротили з 88k до 48k токенів. Невдачі опубліковано теж: частка переробок помітно не впала, «команда ролей» коштувала вдвічі більше без виграшу, а кілька hook-ів відкинуто після перевірки на сотнях минулих ходів. Усе в [docs/RESULTS.md](docs/RESULTS.md).

**Що всередині.** Правила `CLAUDE.md`. 16 hook-ів (без жодного виклику моделі, 948 тест-кейсів): контракт задачі; запобіжники проти force-push без lease, видалення захищених серверів, питань посеред задачі й рою агентів без план-файлу; реєстр того, що Claude лишив запущеним на ноутбуці; перевірка, що пам'ять записується; мова відповіді. Чотири вузькі агенти, тести рецензента на реальних інцидентах, вимірювач контексту і кит для сліпого A/B на власних задачах. Ставиться однією командою (розділ [Install](#-install)): спершу резервна копія, потім злиття з твоїми налаштуваннями без дублів, в кінці прогін тестів.

**Один чат замість чотирьох.** Задачу даєш в один чат, головному розуму. Він сам коду не пише: запускає оркестраторів у потрібній папці, зводить їхні брифи в один фінальний, прибирає дублі й показує суперечності, які вирішуєш ти. На живій дошці видно етапи кожного оркестратора і ключові пункти: що знайшов, вирішив, змінив, перевірив, де застряг. Злиття, у якому без пояснення зник пункт, число, назва або «не», дошка не приймає. Ця частина нова: є тести, рев'ю і один справжній запуск, але A/B-замірів ще немає.

**Самовдосконалення.** Скіли й пам'ять веде сам Claude. Виправлення власника стає уроком у тому ж ході. Щопонеділка один прогін чистить застарілу пам'ять, а інший читає тиждень сесій, оновлює скіли, архівує мертві й звіряє сетап із документацією Anthropic. Послабити правило безпеки (гроші, видалення, force-push) сетап сам не може: це лише пропозиція власнику.

## License

[MIT](LICENSE)
