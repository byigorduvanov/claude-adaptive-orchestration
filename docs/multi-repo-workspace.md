# A workspace folder of many repos (measured 2026-11-30)

Setup for sessions started in a folder that is not itself a git repo but holds ~50 repos of one system (here a trading system: signal sources, one live trader, stats/API, panel, monitoring, research, legacy services).

## What was wrong
- No map at the folder root: every session re-explored the repos to find what is live, where things flow and how to test them.
- Auto memory is keyed by the folder a session starts in. Notes written by sessions started inside a repo landed in that repo's memory dir and never loaded again for root sessions: 139 such notes, including owner rules, were invisible.
- The main repo (Rust, Linux-only) could not be tested on the Mac, so an agent could not close its own loop faster than CI (~6 min).
- Half the repos were idle and added search noise.

## What was done
| Change | How |
|---|---|
| Root map | `<workspace>/CLAUDE.md`, 47 lines: live path, repo table (what, branch flow, deploy, test command), legacy list, "where to look" |
| Path-scoped money rules | `<workspace>/.claude/rules/money-paths.md` with `paths:` globs on the trader's order/exit/config code; loads only when those files are read |
| One memory | `autoMemoryDirectory` → the root memory dir, in each repo's `.claude/settings.local.json` (kept out of git through `.git/info/exclude` where `.gitignore` did not cover it). Orphaned per-repo notes sorted: moved, merged or archived; each repo dir keeps a pointer `MEMORY.md` |
| Fast Linux tests on a Mac | `scripts/test-linux.sh`: CI's image, named Docker volumes for cargo registry, rustup and target |
| Format on edit | [`hooks/rustfmt-on-edit.py`](../hooks/rustfmt-on-edit.py), global so repo and worktree sessions get it too |
| Less noise | repos with no commit on any branch since a cutoff moved to `<workspace>-legacy/`, only after checking: clean tree, no unpushed commits, no stash, nothing referencing them (`go.mod replace ../`, skills, memory) |

## Measured
| Check | Before | After |
|---|---|---|
| Headless session answering 3 typical questions (where is order size decided, how does a change reach staging/prod, which repos are live) | 10 turns, $0.21, 38 s | 1 turn, $0.16, 15 s |
| Session started inside a repo: its auto-memory dir | the repo's own (orphaned) | the root memory dir (probe printed it + the root index's first line) |
| Rust tests on the Mac | not possible (`cargo check` fails on Linux-only libc) | cold 875 s, warm 40 s (743 passed), one filter 1 s |
| Startup context of a root session | 49,944 tokens | not re-measured; the root map adds ~5.8k chars (~2k tokens) |

## Gotchas found by the reviewer
- Root `.claude/rules/` and root project settings do not reach a session started inside a repo or in a worktree outside the folder: put the essential rules into the repo's own CLAUDE.md, and make hooks global.
- `rustfmt <path>` follows `mod x;` and reformats child files; format the edited file through stdin.
- Check the moved-repo list against `go.mod replace ../` and skill references before moving.
