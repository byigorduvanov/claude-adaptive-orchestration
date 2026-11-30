# Done recipes: the check that proves a task is finished, per project

Public template. Name one of these in the brief's "Done when", quote its output at the end. If a project has no
recipe, write the check into the brief and add a line here after the task.

| Project / task | Proof |
|---|---|
| A Go service | `go build ./... && go vet ./... && go test ./...`; a live change: redeploy, then a testnet or dry-run end-to-end run; a real minimal run (for trading: open + close) only when the owner asked for live validation |
| A money-path diff | the above + one fresh `critical-reviewer` round, its findings fixed or answered |
| Backtests, data studies, HTML pages | full-page screenshot with every card judged; walk-forward + holdout numbers; 3 numbers re-checked against the raw source |
| A web app or bot | deploy proof from the server (one ssh call, quoted) + the user path checked live by Claude itself |
| Claude Code setup (hooks, skills, rules) | every `tests/test_*.py` ends with 0 failures; the hook replayed on a real transcript; fresh `reviewer` on the diff; `git ls-remote` after push |
| Personal tasks (assistant vault) | the thing itself (draft, filled form, comparison) with each price, rule or deadline linked and dated as read now; before anything is sent or paid, the owner's yes |
| Any other code | the repo's own build and tests, plus running the changed path once for real and quoting it |
