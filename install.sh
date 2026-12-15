#!/usr/bin/env bash
# One-command install of claude-adaptive-orchestration into ~/.claude (or $CLAUDE_CONFIG_DIR).
#
#   curl -fsSL https://raw.githubusercontent.com/byigorduvanov/claude-adaptive-orchestration/main/install.sh | bash
#
# or, from a clone:  ./install.sh
#
# What it does:
#   1. checks settings.json first: an unreadable one stops the install before any file is copied
#   2. backs up every file it changes into <claude dir>/backups/adaptive-orchestration-<time>/
#   3. copies agents, hooks, bin, skills and the reviewer eval runner
#   4. adds the hooks to settings.json (merge: your other settings and hooks stay, nothing is duplicated)
#   5. runs the test suite and prints one line per file
# It never touches your CLAUDE.md (rules are personal: take what fits from config/), and is safe to run again.
#
# Options: --no-settings  copy files only, leave settings.json alone
#          --no-tests     skip the test run
[ -n "${BASH_VERSION:-}" ] || { echo "install.sh needs bash: curl -fsSL <url> | bash" >&2; exit 1; }
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: install.sh [--no-settings] [--no-tests]
  Installs agents, hooks, skills and reviewer evals into ~/.claude (or $CLAUDE_CONFIG_DIR),
  merges the hooks into settings.json after a backup, and runs the tests. Safe to run again.
  --no-settings  copy files only, leave settings.json alone
  --no-tests     skip the test run
EOF
}

REPO_URL="https://github.com/byigorduvanov/claude-adaptive-orchestration"
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
CLAUDE_DIR="${CLAUDE_DIR%/}"
DO_SETTINGS=1
DO_TESTS=1
for arg in "$@"; do
  case "$arg" in
    --no-settings) DO_SETTINGS=0 ;;
    --no-tests) DO_TESTS=0 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

say() { printf '\033[1;35m▸\033[0m %s\n' "$*"; }
ok() { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

command -v python3 >/dev/null || die "python3 is required (the hooks are Python)"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# Source: the folder this script sits in when it is a clone, otherwise a fresh shallow clone.
SRC=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  [ -d "$here/hooks" ] && [ -d "$here/agents" ] && SRC="$here"
fi
if [ -z "$SRC" ]; then
  command -v git >/dev/null || die "git is required"
  say "Downloading $REPO_URL"
  GIT_TERMINAL_PROMPT=0 git clone -q --depth 1 "$REPO_URL" "$TMP/src" </dev/null || die "git clone failed"
  SRC="$TMP/src"
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="$CLAUDE_DIR/backups/adaptive-orchestration-$STAMP"
SETTINGS="$CLAUDE_DIR/settings.json"
MERGED="$TMP/settings.merged.json"
backed_up=0

# 1. Merge settings into a temp file first, so a settings.json we cannot read stops us before any copy.
if [ "$DO_SETTINGS" = 1 ]; then
  cat > "$TMP/merge.py" <<'PY'
import json, os, re, sys

example_path, settings_path, claude_dir, out_path = sys.argv[1:5]
example = json.load(open(example_path))

def bad(what):
    sys.exit(f"settings.json: {what}. Fix it, or rerun with --no-settings and merge config/settings.example.json by hand")

settings = {}
if os.path.exists(settings_path):
    raw = open(settings_path).read().strip()
    if raw:
        try:
            settings = json.loads(raw)
        except json.JSONDecodeError as e:
            bad(f"not valid JSON ({e})")
if not isinstance(settings, dict):
    bad("top level is not an object")
hooks = settings.get("hooks")
if hooks is None:
    hooks = settings["hooks"] = {}
if not isinstance(hooks, dict):
    bad('"hooks" is not an object')
for event, groups in list(hooks.items()):
    if groups is None:
        hooks[event] = []
        continue
    if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
        bad(f'"hooks.{event}" is not a list of objects')
    for g in groups:
        inner = g.get("hooks", [])
        if not isinstance(inner, list) or not all(isinstance(h, dict) for h in inner):
            bad(f'a group in "hooks.{event}" has a "hooks" value that is not a list of objects')

def hook_name(cmd):
    """The hook this command runs, however it is written: $HOME, ~, absolute, quoted, behind python3."""
    m = re.search(r'/hooks/([\w.-]+\.py)\b', cmd or "")
    return m.group(1) if m else (cmd or "").strip()

default_dir = os.path.join(os.path.expanduser("~"), ".claude")
custom_dir = os.path.realpath(claude_dir) != os.path.realpath(default_dir)
has_claude_mem = os.path.isdir(os.path.expanduser("~/.claude-mem"))
added = 0
for event, groups in example["hooks"].items():
    have = hooks.setdefault(event, [])
    wired = {hook_name(h.get("command")) for g in have for h in g.get("hooks", [])}
    for g in groups:
        g = json.loads(json.dumps(g))
        name = hook_name(g["hooks"][0]["command"])
        if name == "mem-health.py" and not has_claude_mem:
            continue  # only useful with the claude-mem plugin
        if name in wired:
            continue  # already wired for this event, under any matcher or path form
        if custom_dir:
            for h in g["hooks"]:
                path = h["command"].replace("$HOME/.claude", claude_dir)
                h["command"] = f'"{path}"' if re.search(r'\s', path) else path
        have.append(g)
        wired.add(name)
        added += 1
if added:
    with open(out_path, "w") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
        f.write("\n")
print(added)
PY
  python3 "$TMP/merge.py" "$SRC/config/settings.example.json" "$SETTINGS" "$CLAUDE_DIR" "$MERGED" </dev/null > "$TMP/added" \
    || die "nothing was installed"
fi

# install_file <src> <dst> [mode]: copy, backing up a different existing file first.
install_file() {
  local src="$1" dst="$2" mode="${3:-}"
  mkdir -p "$(dirname "$dst")"
  if [ -e "$dst" ] && ! cmp -s "$src" "$dst"; then
    local rel="${dst#"$CLAUDE_DIR"/}"
    mkdir -p "$BACKUP/$(dirname "$rel")"
    cp -p "$dst" "$BACKUP/$rel"
    backed_up=$((backed_up + 1))
  fi
  cp "$src" "$dst"
  [ -n "$mode" ] && chmod "$mode" "$dst"
  return 0
}

# install_once <src> <dst>: only when the target does not exist yet (your own data wins).
install_once() {
  [ -e "$2" ] && { ok "kept your $(basename "$2")"; return 0; }
  mkdir -p "$(dirname "$2")"; cp "$1" "$2"
}

say "Installing into $CLAUDE_DIR"

n=0; for f in "$SRC"/agents/*.md; do install_file "$f" "$CLAUDE_DIR/agents/$(basename "$f")"; n=$((n+1)); done
ok "$n agents"

n=0; for f in "$SRC"/hooks/*.py; do install_file "$f" "$CLAUDE_DIR/hooks/$(basename "$f")" +x; n=$((n+1)); done
ok "$n hooks"

n=0; for f in "$SRC"/bin/*; do install_file "$f" "$CLAUDE_DIR/bin/$(basename "$f")" +x; n=$((n+1)); done
ok "$n helpers in bin/"

n=0
for s in task-kickoff reviewer-evals memory-staleness-audit setup-self-improve claude-context-budget-probe main-mind orchestrator-child goal-loop; do
  find "$SRC/skills/$s" -type f ! -name '.DS_Store' ! -path '*/__pycache__/*' > "$TMP/files"
  while IFS= read -r f; do
    rel="${f#"$SRC/skills/"}"
    mode=""; [ -x "$f" ] && mode=+x
    install_file "$f" "$CLAUDE_DIR/skills/$rel" $mode
  done < "$TMP/files"
  n=$((n+1))
done
ok "$n skills"

install_file "$SRC/evals/run.py" "$CLAUDE_DIR/evals/critical-reviewer/run.py" +x
mkdir -p "$CLAUDE_DIR/evals/critical-reviewer/cases"
install_once "$SRC/config/reviewer-memory.example.md" "$CLAUDE_DIR/agent-memory/critical-reviewer/MEMORY.md"
install_once "$SRC/config/protected-servers.example.txt" "$CLAUDE_DIR/protected-servers.txt"
ok "reviewer evals, reviewer memory, protected-server list"

# 2. Apply the merged settings (written only when hooks were added; writes through a symlink).
if [ "$DO_SETTINGS" = 1 ]; then
  added="$(cat "$TMP/added")"
  if [ -f "$MERGED" ]; then
    if [ -f "$SETTINGS" ]; then
      mkdir -p "$BACKUP"; cp -p "$SETTINGS" "$BACKUP/settings.json"; backed_up=$((backed_up + 1))
    fi
    cat "$MERGED" > "$SETTINGS" || die "cannot write $SETTINGS; the files are installed, merge config/settings.example.json by hand"
  fi
  ok "settings.json: $added hook entries added, everything else kept"
else
  ok "settings.json left alone (--no-settings): merge config/settings.example.json yourself"
fi

if [ "$backed_up" -gt 0 ]; then ok "backup of $backed_up changed file(s): $BACKUP"; fi

# 3. Tests. Platform-bound files are skipped where their tool is missing; a timing budget miss only warns.
if [ "$DO_TESTS" = 1 ]; then
  say "Running the test suite"
  fails=0
  for t in "$SRC"/tests/test_*.py; do
    name="$(basename "$t" .py)"; name="${name#test_}"
    case "$name" in
      heavy_wrap) if [ "$(uname)" != Darwin ] || ! command -v zsh >/dev/null; then warn "$name: skipped (macOS only)"; continue; fi ;;
      pw_ext_mcp) if ! command -v node >/dev/null; then warn "$name: skipped (needs node)"; continue; fi ;;
    esac
    # a failed file gets one more run before it counts
    if out="$(cd "$SRC" && python3 "$t" </dev/null 2>&1)" || out="$(cd "$SRC" && python3 "$t" </dev/null 2>&1)"; then
      ok "$name: $(printf '%s\n' "$out" | tail -1 | cut -c1-80)"
    elif printf '%s\n' "$out" | grep -q '^FAIL' && ! printf '%s\n' "$out" | grep '^FAIL' | grep -qv 'slow'; then
      warn "$name: only the speed budget missed (busy or fresh machine): $(printf '%s\n' "$out" | grep '^FAIL' | head -1)"
    else
      fails=$((fails + 1))
      printf '  \033[31m✗\033[0m %s\n' "$name"
      printf '%s\n' "$out" | tail -8 | sed 's/^/      /'
    fi
  done
  [ "$fails" -eq 0 ] || die "$fails test file(s) failed; the files are installed, see the output above"
fi

say "Done. Start a new Claude Code session to load it."
cat <<EOF

  Next, by hand (rules are personal):
    • take what fits from config/CLAUDE.md into $CLAUDE_DIR/CLAUDE.md,
      and config/work-CLAUDE.md into a CLAUDE.md above your code folders
      ($REPO_URL/tree/main/config)
    • list your own servers in $CLAUDE_DIR/protected-servers.txt
    • macOS laptop, optional: sudo $CLAUDE_DIR/bin/power-setup.sh
EOF
