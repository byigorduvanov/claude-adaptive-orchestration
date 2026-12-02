#!/bin/sh
# One-time root setup (run with sudo, 2026-12-03, owner asked):
# 1. never sleep on battery by idle timer (lid close still sleeps);
# 2. let the invoking user flip Low Power Mode without a password, exact args only,
#    so ~/.claude/bin/heavy can turn it off for a heavy job and back on after.
set -eu
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
pmset -b sleep 0
tmp=$(mktemp)
u="${SUDO_USER:?run with sudo from your own account}"
cat > "$tmp" <<EOF
# Claude Code: ~/.claude/bin/heavy toggles Low Power Mode around heavy jobs (2026-12-03)
$u ALL=(root) NOPASSWD: /usr/bin/pmset -a lowpowermode 0, /usr/bin/pmset -b lowpowermode 0, /usr/bin/pmset -b lowpowermode 1, /usr/bin/pmset -c lowpowermode 0, /usr/bin/pmset -c lowpowermode 1
EOF
visudo -cf "$tmp"
install -m 0440 -o root -g wheel "$tmp" /etc/sudoers.d/claude-pmset
rm -f "$tmp"
echo "battery sleep: $(pmset -g custom | awk '/Battery Power/{b=1} b&&$1=="sleep"{print $2; exit}')"
echo "SETUP OK"
