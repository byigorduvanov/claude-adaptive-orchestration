# Best-practice audit, 2026-11

The setup compared with Anthropic's current Claude Code guidance. Claude Code 2.1.322. Every source was read live on **2026-11-12** (WebFetch of the pages below, none failed). The skills and sub-agents pages were read to about 100k of their 117–119k characters; the hooks page was read whole, in chunks.

Verdicts:
- **follow** — we already do what Anthropic recommends.
- **gap → fixed** — it was missing and was applied on 2026-11-12, with a backup in `~/.claude/self-improve/backups/2026-11-12/`.
- **gap → proposal** — missing, but it needs the owner's yes (global `CLAUDE.md`, deletion, a new prompt).
- **gap → weekly** — missing; left for the `setup-self-improve` weekly run.
- **deliberately different** — we chose otherwise, and the reason is given.

Sources (short names used in the table):

| Key | URL |
|---|---|
| BP | https://code.claude.com/docs/en/best-practices (the old anthropic.com/engineering/claude-code-best-practices now redirects here) |
| MEM | https://code.claude.com/docs/en/memory |
| SK | https://code.claude.com/docs/en/skills |
| SKA | https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices |
| SUB | https://code.claude.com/docs/en/sub-agents |
| HK | https://code.claude.com/docs/en/hooks |
| SET | https://code.claude.com/docs/en/settings |
| PRM | https://code.claude.com/docs/en/permissions · https://code.claude.com/docs/en/permission-modes |
| SBX | https://code.claude.com/docs/en/sandboxing |
| CST | https://code.claude.com/docs/en/costs |
| CTX | https://code.claude.com/docs/en/context-window |
| HL | https://code.claude.com/docs/en/headless |
| SCH | https://code.claude.com/docs/en/scheduled-tasks · https://code.claude.com/docs/en/desktop-scheduled-tasks |
| OS | https://code.claude.com/docs/en/output-styles |
| PL | https://code.claude.com/docs/en/plugins |
| CE | https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents |
| MA | https://www.anthropic.com/engineering/multi-agent-research-system |

Raw notes, with one quoted line per recommendation (about 105 rows), and a copy of this audit with real file names are kept outside the repo; the rows below are the ones that change something or confirm a choice.

## Memory and CLAUDE.md

| # | Anthropic recommends | We do | Verdict | Fix |
|---|---|---|---|---|
| 1 | "Target under 200 lines per CLAUDE.md file" (MEM, CST) | Global `~/.claude/CLAUDE.md`: 67 lines | follow | — |
| 2 | Same limit for project files | Two trading-service repos: 228 and 226 lines; their worktree copies up to 504 | gap → weekly | Trimming these risks dropping operational preconditions, so it waits for a careful per-repo pass: move procedures into skills and keep the warnings verbatim |
| 3 | Only what Claude cannot derive from code: verify commands, misleading spots, decisions, "anything you've had to correct twice" (BP) | Global rules are about behaviour and proof, not architecture | follow | The new in-session rule (#30) turns "corrected twice" into a lesson written that same turn |
| 4 | No IMPORTANT / ALL CAPS emphasis, which makes rules over-apply (BP) | `CLAUDE.md:53` "ONE message", `:62` "NOT proof"; bold on the one ask-first exception (`:46`) | deliberately different | The two capitals guard the two failures that cost the most (serial tool calls, a false "done"); the bold marks the single safety exception. Re-check on the next model, as `CLAUDE.md` Orchestration says |
| 5 | A rule that must hold every time belongs in a hook or deny rule; CLAUDE.md is for guidelines (BP, MEM) | Force-push and deletion "ask first" live only in `CLAUDE.md:46` | declined by the owner 2026-11-12 | Asked: add `ask` rules for `git push --force*` / `-f*` (ask rules still prompt in bypass mode, PRM). An earlier `PreToolUse` force-push guard was removed on purpose (README "Removed"), so this is the owner's call, not applied alone |
| 6 | `.claude/rules/*.md` with `paths:` for rules that apply to one part of the tree (MEM) | No rules directories; the trading-workspace operations block sits in the global file (`CLAUDE.md:42-47`) | deliberately different | That block also governs skills written anywhere (no gates, keep preconditions), and moving it needs a global edit. Revisit if the global file passes 120 lines |
| 7 | MEMORY.md loads only the first 200 lines / 25 KB (MEM) | `memory_lint.py` checks `index-size` weekly; the main project's `MEMORY.md` is 33 lines | follow | — |
| 8 | Contradictory instructions are picked arbitrarily; audit with `/doctor prompt-audit` (MEM) | Not run | gap → weekly | Added to the `setup-self-improve` checklist: look for rules that conflict or never fired |

## Skills

| # | Anthropic recommends | We do | Verdict | Fix |
|---|---|---|---|---|
| 9 | SKILL.md under 500 lines; the body is a recurring token cost (SK, SKA) | A listing-backtest skill was 543 lines; all others ≤ 485 | gap → fixed | The order-book section moved word for word to `references/orderbook-pump-forecast.md`, with a pointer; SKILL.md is now 477 lines |
| 10 | Reference files more than 100 lines long get a table of contents (SKA) | 13 reference files over 100 lines had none | gap → fixed | Contents lines added to 8 global reference files that have ≥3 sections. The vendored `skill-creator` and project repos were left alone; the other 5 have fewer than 3 sections |
| 11 | description + `when_to_use` are cut at 1,536 characters in the listing; key use case first (SK). The API limit is 1,024 (SKA) | Global skills ≤ 892 characters; 4 skills in one project run 1,131–1,386 | follow (Claude Code) | Under the 1,536 Claude Code cut. Above the API limit only matters if they are uploaded to the API |
| 12 | Third person, what + when, specific trigger terms (SKA) | Descriptions say what + "Use for …" with the owner's real phrases in Ukrainian and English | follow | — |
| 13 | Gerund names (`processing-pdfs`) (SKA) | Domain-noun names (`<workspace>-trade-postmortem`) | deliberately different | The names group by domain in the listing; renaming breaks the owner's `/name` habits and memory links |
| 14 | `disable-model-invocation: true` for skills with side effects (SK) | Not set on the skills that flatten an exchange account or open a live test position | deliberately different | The owner asks in plain words ("продай всі монети на біржі") and wants the skill to load on that; user-only invocation would hide the skill and its warnings exactly when needed. The safety lives in the skill's preconditions |
| 15 | `skillOverrides` (`on` / `name-only` / `user-invocable-only` / `off`) to cut listing cost (SK) | 4 skills `off`, 5 `name-only` (`settings.json`) | follow | The weekly run proposes more from usage data (#24) |
| 16 | At least 3 evals before writing a skill at length; test on Haiku, Sonnet, Opus (SKA) | `money-reviewer` has evals; most skills do not | deliberately different | Most skills are written from a procedure that just succeeded on real work, which is the eval. The money reviewer, where a miss costs money, has an eval set |
| 17 | Scripts are executed, not loaded; give bundled script paths with `${CLAUDE_SKILL_DIR}` (SK) | Skills run scripts from `~/.claude/skills/<name>/scripts/…` with absolute paths | follow | Absolute paths also work when a scheduled task runs the script |

## Subagents

| # | Anthropic recommends | We do | Verdict | Fix |
|---|---|---|---|---|
| 18 | Subagents cost tokens; use them for parallel work, noisy output, an independent reviewer or restricted tools. "Protect your context" and "a better answer" are called outdated (BP, MA: about 15× tokens) | `CLAUDE.md:18-27`: one session by default, an agent only when evidence supports it | follow | — |
| 19 | Set `model` per agent (`haiku` for simple jobs); per-call model overrides frontmatter (SUB) | `CLAUDE.md:9-16` tiers; agents' frontmatter: scout haiku, reviewer sonnet, money-reviewer and verifier opus | follow | — |
| 20 | A read-only reviewer gets an enforced tool limit (BP) | `reviewer.md` / `money-reviewer.md` `disallowedTools: Edit, Write, NotebookEdit`; scout `tools: Read, Grep, Glob, Bash` | follow | — |
| 21 | Subagents do not see the conversation or output style: restate the rules in the delegation prompt (SUB) | `CLAUDE.md:25` "Give paths, ask for up to ~25 lines"; a reviewer gets the diff, not the reasoning | follow | — |

## Hooks, settings, permissions

| # | Anthropic recommends | We do | Verdict | Fix |
|---|---|---|---|---|
| 22 | Hooks that must not block: exit 0, keep them fast; an `async` hook or a short command (HK) | `task-contract.py` (~25 ms); new `self-improve-log.py` measured 24–27 ms including Python start, exits 0 on any error | follow | — |
| 23 | SessionEnd hooks get 1.5 s by default; raise it with a per-hook `timeout` (HK) | `settings.json` SessionEnd hook has `"timeout": 5` | follow | — |
| 24 | PreToolUse on `Skill` sees Skill tool calls; typed `/skill` goes through `UserPromptExpansion` (HK). The `Skill` `tool_input` schema is not in the docs | Hook on `PreToolUse`/`Skill`; its first live line (2026-11-12 17:59, `skill-creator`) proves `tool_input.skill` | follow | Typed `/name` commands are caught from transcripts (`<command-name>`) by `collect.py`, so no second hook on an undocumented input |
| 25 | `Stop` hook exit 2 to enforce "done means verified" (BP) | The contract hook reminds; nothing blocks | deliberately different | Tried and measured: replayed on 842 past turns, a "code edited, nothing run" Stop hook would have fired on 4 of 47 turns with edits, none on trading code (README "Tried and dropped"). Rework comes from weak proof, so the contract asks for proof in the final message instead |
| 26 | `bypassPermissions` "only in isolated environments … offers no protection against prompt injection" (PRM) | `settings.json:25` `defaultMode: bypassPermissions` on the owner's Mac | deliberately different | Owner decision (commit `6bf3676`): prompts cost more than they save. Deny rules still apply in bypass; see #5 for the one hard stop worth adding |
| 27 | Allow rules have no effect in bypassPermissions; `Grep(*)` / `Glob(*)` "adds nothing" (PRM, CLI warning) | `Read(*)`, `Grep(*)`, `Glob(*)` printed a warning on every `claude -p` | gap → fixed | Now `Read`, `Grep`, `Glob` |
| 28 | Sandbox reads `~/.ssh`, `~/.aws/credentials` by default; add credential deny rules (SBX) | No sandbox, no credential deny rules | deliberately different | The owner's work is SSH and AWS against their own boxes; a deny would block it. Re-check if an untrusted repo or MCP server is added |
| 29 | Transcripts are deleted after `cleanupPeriodDays` | Not set, so only the default retention | gap → fixed | `cleanupPeriodDays: 120`, so the weekly run has 30+ days of history to call a skill unused |

## Learning loop, context, headless, scheduled

| # | Anthropic recommends | We do | Verdict | Fix |
|---|---|---|---|---|
| 30 | Turn "anything you've had to correct twice" into a written instruction (BP); structured notes outside the context window (CE) | Lessons were saved only when the owner asked, or by the Skill Creator rule | gap → fixed (hooks, weekly skill; global CLAUDE.md line applied after the owner's yes) | `self-improve-log.py` hooks, `setup-self-improve` skill + weekly task, and the in-session rule below |
| 31 | `/clear` between unrelated tasks; stale context costs on every message (CST) | `task-contract.py` tells the model to hand off past 150k tokens | follow | — |
| 32 | Invoked skills survive compaction capped at 5,000 tokens each, 25,000 total; key instructions at the top of SKILL.md (CTX) | Hazards and preconditions sit at the top of the long skills (the backtest skill's "Hazards" start at line 23) | follow | — |
| 33 | `claude --bare -p` for scripted calls (HL) | `benchmark/run_arm.sh` runs plain `claude -p` | deliberately different | The benchmark measures the whole setup (hooks, skills, CLAUDE.md); `--bare` would remove the thing under test |
| 34 | Desktop scheduled tasks skip a run while the Mac sleeps and do one catch-up run on wake; write guardrails into the prompt (SCH) | `memory-staleness-audit` (Mon 09:30) and `setup-self-improve` (Mon 10:00) prompts carry their own rules | follow | — |
| 35 | An enabled plugin costs context on every turn; check `/plugin` context cost (PL) | One plugin, `claude-mem` | follow | Its cost goes in the weekly review if usage shows it unused |
| 36 | Output styles are instructions, not enforcement; custom ones need `keep-coding-instructions: true` (OS) | Default style; language and format rules in `CLAUDE.md:3-4` | follow | — |

## Weekly re-check, 2026-11-12 (changelog)

Changelog read live on 2026-11-12: verbatim for 2.1.319–2.1.322 (latest 2.1.322, 2026-11-10, the installed version); 2.1.315–2.1.318 only as a summary, so not relied on.

| # | Change | Effect on this setup | Verdict |
|---|---|---|---|
| 37 | 2.1.319: "Fixed a case where Bash deny and ask rules missed commands written with quoted words" | Makes the proposed force-push `ask` rule (#5) reliable for quoted arguments | follow (no change; #5 stays a proposal) |
| 38 | 2.1.319: "Added `permissions.denyInsteadOfPrompting`" | Turns prompts into denials in terminal sessions and subagents; with `bypassPermissions` there are almost no prompts to turn | deliberately different (not set) |
| 39 | 2.1.321: nested `.claude/skills` inside `~/.claude/plugins` no longer load; 2.1.319: with the Bash sandbox on, nested skills load only from the start folder | No sandbox, and project skills sit at each repo's root, so nothing stops loading | follow |
| 40 | 2.1.321: PreToolUse `ask` no longer lost when another hook defers | Our hooks never return `ask` or `defer` | follow |

## Global `CLAUDE.md` change (shown to the owner, applied after their yes)

One addition under `## Skill Creator` (`CLAUDE.md:39-40`) that extends that section rather than repeating it:

```diff
 ## Skill Creator
 After a repeatable, non-trivial procedure (judged by what you actually did), create or update a skill with `skill-creator` as part of finishing the task. First check project (`<repo>/.claude/skills/`) and personal (`~/.claude/skills/`) skills and update an overlapping one in place. Project scope for repo-specific knowledge, personal scope for cross-project habits. Skip one-offs and plain facts.
+When I corrected your approach during a task, write the lesson down in that same turn, before the final message: update the skill that led you wrong, or save a feedback memory (what I said, why, how to apply). A correction I had to make twice becomes a skill or rule line. Never weaken a safety rule this way (money paths, deletion, force-push, retired hosts): propose that instead. The weekly `setup-self-improve` run catches what a session missed.
```

Status: shown to the owner as this diff on 2026-11-12; the owner chose "apply"; applied the same day (backup `~/.claude/self-improve/backups/2026-11-12/CLAUDE.md`). The force-push `ask` rule (#5) was declined: it stays text in `CLAUDE.md`.

## Weekly re-check, 2026-11-16 (changelog)

Changelog read live on 2026-11-16: verbatim for 2.1.325 (2026-11-13) and 2.1.323 (2026-11-12) up to its bug-fix list; 2.1.324 is not on the page. Installed: 2.1.323.

| # | Change | Effect here | Verdict |
|---|---|---|---|
| 41 | 2.1.325: "Changed scheduled tasks and `/loop` to ask before running a skill that declares `allowed-tools` or hooks; add `Skill(name)` to `permissions.allow` to run it unattended" | Could stall the four scheduled tasks. No skill here declares `allowed-tools` or `hooks` (grep of every global and project `SKILL.md`, 2026-11-16), so nothing changes; a skill that adds them later needs `Skill(name)` in `permissions.allow` | follow (no change) |
| 42 | 2.1.325: subagents with their own model no longer moved to the plan-mode model, and file reads sized with the subagent's own model | Our explicit `model` per agent is now honoured in more cases | follow |
| 43 | 2.1.323: `subagentStatusLine` setting removed | Not set here | follow |
| 44 | CLI reference, `--desktop`: "Add `--continue`, or `--resume` with a session ID, to open that session in Desktop instead" (v2.1.285+) | The answer to "how do I continue that terminal session in the app" (asked 2026-11-11, four tries) is `claude --desktop --resume <session-id>` from the session's folder; Desktop → CLI is not documented in the part read | record |

## Weekly re-check, 2026-11-23 (changelog 2.1.326–2.1.330)

Changelog read live on 2026-11-23: verbatim for 2.1.330 (Nov 20) and 2.1.329 (Nov 19); partly verbatim for 2.1.328 (Nov 19); summary only for 2.1.327 (Nov 17) and 2.1.326 (Nov 16). Installed: 2.1.330.

| # | Change | Effect here | Verdict |
|---|---|---|---|
| 45 | 2.1.330: recurring tasks and `/loop` now run up to 30 days instead of 7 | Scheduled weekly tasks no longer need renewal every 7 days | follow (no change) |
| 46 | 2.1.330: more `rm` commands on root, home or top-level folders require approval | Aligns with our deletion safety rules | follow |
| 47 | 2.1.330: prompt hooks accept model aliases | No hook here uses model names; noted for future | record |
| 48 | 2.1.330: fix for ExitWorktree deleting a worktree another session was using | Known risk in shared hft checkouts; fix is upstream now | follow |
| 49 | 2.1.330: fix for freeze after compacting long conversations | Fixes a pain point in long Robinhood sessions (3 sessions hit 150k+ tokens this week) | follow |
| 50 | 2.1.329: `/code-review` with no target reviews the whole branch | Already use explicit targets; no change | follow |
| 51 | 2.1.328: `"onFailure": "block"` for `mcp_tool` hooks | Could be useful for mandatory memory checks; not adding now | record |
| 52 | 2.1.327: `/status` lists broken agent, skill and command files and keybinding errors | Useful for diagnostics after skill archiving | follow |

## Weekly re-check, 2026-12-07 (changelog 2.1.333–2.1.337)

Changelog read live on 2026-12-07: verbatim for 2.1.337 (Dec 4), 2.1.336 and 2.1.335 (Dec 3), 2.1.334 (Dec 1) and the Added/Changed part of 2.1.333 (Nov 30); of the 2.1.333 bug-fix list (163 items) only the first ~30 were read. Installed: 2.1.337. The hooks page lists 34 events in its table; `Interrupt` (2.1.335) was not in the part read. The 2026-11-30 run read 2.1.332 and recorded it only in its report: MCP-provided skills (beta), the `PreSkillShellCommand` hook event, `computer-use` as a reserved skill name; none needed a change here.

| # | Change | Effect here | Verdict |
|---|---|---|---|
| 53 | 2.1.334: "Changed auto-compact's per-model auto setting to near 400K on most current 1M models, `-p` and SDK runs too"; an Auto-compact window row in `/config` | `autoCompactWindow` is set to 600000 in settings.json and the hand-off reminder fires at 400k, so the explicit value keeps the owner's choice; headless benchmark runs without that setting now compact near 400K | follow (no change) |
| 54 | 2.1.336: status line `used_percentage` / `remaining_percentage` now "count against the auto-compact window, like `/context`" | The status line script shows `context_window.remaining_percentage`: it now means "left until compaction at 600k", not "left of 1M" | follow (no change) |
| 55 | 2.1.335: "Added an `Interrupt` hook event that fires when a turn is interrupted and says whether a person, another session or the system stopped it" | Could tell an app restart (14 `restarts` this week) from the owner's own stop; not used yet | record |
| 56 | 2.1.333: an `asyncRewake` hook that keeps exiting 2 now stops waking Claude after 8 in a row (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`) | No `asyncRewake` hook here; the Stop-hook loop of 2026-11-30 (17 extra turns) was a plain Stop block and was fixed in the hook | record |
| 57 | 2.1.333: after compaction, uploaded files, downloads and saved tool results are no longer re-attached | Long sessions that pass 400k must re-read a document they still need; the hand-off brief already names files by path | follow |
| 58 | 2.1.337: "Run in background" for a running skill in Desktop; `background: false` in frontmatter keeps it in the conversation | No skill here sets it; a skill that must ask the owner something should stay in the conversation | record |
| 59 | 2.1.337: fixed `/loop` and session-only scheduled tasks running twice after forking an open session | Forked sessions were common this week (one question counted in up to three transcripts); the weekly collector now counts a repeated question once | follow |
| 60 | 2.1.337: `built_in` added to the MCP server details hooks receive | No hook here branches on the MCP server | record |
| 61 | 2.1.336: fixed "Stop not ending a turn while Claude was still loading some built-in skills"; 2.1.334: fixed plugin SessionStart hooks skipped when the plugin loaded late | Fewer stuck turns and missed claude-mem session starts; nothing to change | follow |
| 62 | Read 2026-12-14 (GitHub CHANGELOG, paraphrased by the fetch; 2.1.339–2.1.346 seen, 2.1.338 and 2.1.342–344 not listed): 2.1.345 adds `model` and `context_window.context_window_size` to tool, permission and Stop hook input | The context-limit notice in task-contract.py counts tokens from the transcript; it could read the window size instead | record |
| 63 | 2.1.339: Stop hooks sometimes got an earlier turn's reply in `last_assistant_message` when a turn had no text; fixed | reply-language.py prefers that field; the old bug could judge a stale reply. Separately, this run found the hook skipped every continuation after ANY other Stop hook's block (`stop_hook_active`); now it skips only after its own block | fixed here |
| 64 | Hooks page: `additionalContext` capped at 10,000 characters per field, longer output goes to a file | task-contract.py full text plus the first context notice is about 5k characters | none |
| 65 | 2.1.346: a Stop hook listed in both user and project settings ran twice; fixed | No hook is listed in both here | none |
| 66 | 2.1.340/2.1.345: Desktop stops accepting four settings such as `chatTabEnabled` on 2026-12-17 | Not set in settings.json | none |
| 67 | Read 2026-12-28 (raw GitHub CHANGELOG.md, verbatim; 2.1.347–2.1.358, installed 2.1.355). 2.1.348: "Changed auto memory so that `MEMORY.md` is no longer presented to Claude as instructions it must follow exactly; put strict rules in `CLAUDE.md`" | Feedback notes are advice now: a correction that must always hold goes into CLAUDE.md or a hook, as the "correction made twice becomes a rule line" rule already says | follow |
| 68 | 2.1.354: a start-up warning and a `/status` line when `MEMORY.md` is over 200 lines or 25KB | The largest index here is 91 lines / 19 KB (the trading workspace): under the limit, watch it | none |
| 69 | 2.1.354: effort starts at medium on Opus 5.6 and Sonnet 5.6; a level saved for 5.5 does not carry over | Agent calls here set model and effort explicitly, so nothing is inherited by accident | none |
| 70 | 2.1.349: default limit on subagents running at once 20 -> 64 (`CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS`) | This run started 20 readers in one turn without queuing; the "say the count above about 20" rule stays as a cost check | record |
| 71 | 2.1.348: `attachments` added to `UserPromptSubmit` hook input (images and documents with a file path) | The attachment-filing hook finds files by scanning prompt text and the transcript; it could read this field instead | record |
| 72 | 2.1.347 (breaking): with `CLAUDE_CONFIG_DIR` set, `~/.claude` instructions stop loading | The memory observer runs under its own profile dir and needs no rules; headless benchmark arms that set the variable must import the rules explicitly | record |
| 73 | 2.1.352 / 2.1.349: `PostToolUse` hooks see an empty success (or little output) for a command moved to the background | resource-ledger.py records what a command started from the command text, not its output; not affected | none |
| 74 | 2.1.354: fixed a background subagent with its own worktree editing the main checkout after a usage-limit resume; fixed worktrees of finished agents left behind | Writers in worktrees are how the orchestrator works; fixed upstream, nothing to change | follow |
| 75 | 2.1.353: `disableAllHooks` in user settings now wins over a project's `.claude/settings.json`; 2.1.354: SubagentStop blocking of structured output reverted | Not set here; state-keeper's SubagentStop check reads plain text | none |
| 76 | 2.1.347: `$N` in skills is one digit (`$ARGUMENTS[10]` for later ones); prices such as `$20` are no longer overwritten | No skill here takes 10+ arguments | none |
