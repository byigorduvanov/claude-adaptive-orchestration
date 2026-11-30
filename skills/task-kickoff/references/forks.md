# Forks: decisions that came up mid-task (ask or default them at kickoff)

Public template, distilled from one owner's 166 real sessions (2026-09..11). Keep your own list: each line is the
fork, what went wrong without it, and the session id. Add a line whenever a mid-task question was needed.

## Goal and use
- What will the owner do with the result: decide something, run it live, post it, send it? A study for a decision needs a yes/no answer up front, not a page of numbers.
- What kind of system: a copy-trader, a trading service, a monitor, a one-off script? (A copy-trader was built before the owner said a trading service.)
- Logic the owner already decided (exit rules, which variants are compared): copy it, do not invent.

## Data
- Source and universe: which venues, chains, DEX vs CEX, all exchanges or one, which period.
- The source the owner named or the repo already uses is fixed: if it fails, a different source is a question, never a silent fallback in the assumptions.
- The owner's own code or data for this already exists? Use it.

## Parameters
- Values the owner fixed (caps, thresholds, sizes) are constraints, never tuned ("TP 12 is the max").

## Output
- Look and form: like an existing page, a short status in the owner's language, a file vs a message.

## Live, money, delivery
- Live or test, real money or testnet, deploy or not. Commit and push of finished work is the default, never a question.
- Something sent, paid or submitted in the owner's name: check what happens after the click (where and by when it is paid, closures) before asking.

## Budget
- More than a day of work → plan file from the start (one 10-day session without one used 82M tokens and 4 compactions).
- Many parallel agents risk the plan's usage limit (two sessions with 11 and 23 agents were stopped by the owner).
