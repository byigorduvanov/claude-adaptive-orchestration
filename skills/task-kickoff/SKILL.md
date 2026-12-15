---
name: task-kickoff
description: "Start of a NEW or UNCLEAR task, before any work: a new feature, service, repo, page, study, backtest, bot, a vague ask, anything that will take hours. Look first, write a short brief, ask every open question in one block up front, save the answers, then work to a proven end with no questions on the way. Use for \"побудуй/створи нову…\", \"зроби новий сервіс/репу/сторінку\", \"досліди\", \"бектест\", a vague multi-hour ask. Not for a follow-up in a running task, a plain question, a fix with a clear log, a small edit or commit, or when a plan file with decisions or an approved plan already exists (read it and start)."
---

# Task kickoff: questions before the work, then work to the end

Why this exists: in 166 of the owner's real sessions (2026-09..11) 43% needed rework, and the top cause was a
misread goal (29 sessions: wrong data source, wrong venue, a parameter the owner had fixed got retuned, a
copy-trader built when a trading service was meant). Next came needless questions (10) and the owner repeating
facts he had already given (11). Each of these is cheap to catch in the first message and expensive at hour three.
The owner often leaves while you work, so a question mid-task costs hours of nothing.

## 1. Look first (about 8 calls, not an audit)
The brief and questions go out before any edit and within the first ~15 tool calls (the owner's `ask-gate` hook
denies a "(Recommended)" question later than that). Start long, answer-independent jobs (downloads, builds) in the
background before you ask: AskUserQuestion waits for the owner. Read what already answers the task: the repo (README, its `.claude/skills`, recent git log), project memory and
`.plans/`, the vault for personal tasks (the assistant vault and case journal), and past work on the same
topic (claude-mem search). Copy every value the owner already fixed (a threshold, a venue, "TP 12 is the max",
the look of an existing page) into the brief as a constraint: never re-decide it.
Anything that builds, designs or chooses an approach: the look includes a research pass on how it has already been
done (GitHub repos, forums, docs, ready-made tools; skill `web-research-access`, parallel sonnet readers), and step 3
becomes a report plus proposal: what was found with sources, the options, your pick, each one's weak spots, every
part naming the solution it is taken from and your own ideas marked as yours. Then stop; build after the owner
chooses (global rule "Research before work", owner 2026-12-15; 14.12 a single-entry design was edited in before he
chose, 15.12 a design was proposed partly from Claude's own ideas instead of from how others did it).

## 2. Sweep the forks
Go through `references/forks.md`: the decisions that came up mid-task in real sessions. For each fork that applies:
- answered by the request, memory or code → it is a constraint in the brief;
- otherwise pick the default you would defend;
- if a wrong default is **expensive** (hours of rework, money, anything irreversible, or it changes what the owner
  gets) and you cannot check it yourself → it becomes a question.
Can you check it yourself (run a probe, read the code, open the page)? Then check it, do not ask.

## 3. One message: the brief, then the questions
In the owner's language (the labels below are this owner's Ukrainian), plain words, at most 8 lines:
```
Як я зрозумів: <goal in one line: what the owner will do with the result>
Зроблю: <what will exist at the end>
Не робитиму: <out of scope>
Готово, коли: <the exact check from references/done-recipes.md>
Припускаю: <defaults, each tagged inline with its source (з твоїх слів / знайшов / вгадав), so a one-word correction is enough>
```
`знайшов` = code, logs, memory or a plan file. A `вгадав` that changes what the owner gets, is expensive to redo and that you cannot
check yourself is a question (step 2), not a default; check and ask inside the first ~15 calls, and if the check cannot finish by then, ask.
For an incident or a port the goal line names the target that applies: account, box, repo, time window. Before sending,
silently re-read the owner's exact words against the brief. CLAUDE.md's line limits for the brief win over the 8 above.
Then every question in ONE AskUserQuestion (up to 4; each option says what will happen; your pick first,
"(Recommended)"). Questions about facts are wasted: ask about choices only the owner can make. Reversible delivery choices (branch, PR, file names) are defaults, not questions.
No questions left → send the brief and start at once; it is there so the owner can correct you in one word.

## 4. Save the answers
The owner never answers the same thing twice. Big task → the answers and defaults go into the plan file's
"decided" list. Otherwise → project memory (`feedback`/`project`), or the vault and case journal for personal tasks.

## 5. Work to the end; a mid-task question must pass this test
Not covered by the brief, the answers or memory, AND you cannot check it yourself, AND it is on the owner's
mid-task list (CLAUDE.md Speed): deleting his files, tearing down live infra, more money at risk than
the task allowed, or a choice only he can make with no recommended answer. In the assistant folder, sending or
paying in his name always waits for his yes (its own CLAUDE.md). Deploys, restarts and probes are no-ask.
Otherwise decide, write "вирішив X, бо Y", keep going.
A question that passes: finish everything that does not depend on it first, ask once in plain words with what is
blocked and what you will do meanwhile, and send a one-line `PushNotification`.

## 6. Close
Prove done with the recipe named in the brief and quote it. List every "вирішив X, бо Y". A guess still unconfirmed at the end is named in the report's last line. If you had to ask
mid-task, add that fork to `references/forks.md` (one line, the session id), so the next kickoff asks it up front.
This private list is never copied to a public repo as is: the public template is generalised by hand.
