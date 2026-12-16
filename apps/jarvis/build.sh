#!/bin/bash
# Builds ~/Applications/Jarvis.app from Jarvis.swift and (re)starts it via its LaunchAgent.
set -euo pipefail
[ "$(uname)" = Darwin ] || { echo "macOS only" >&2; exit 1; }
[ -x "$HOME/.claude/bin/jarvis" ] || { echo "run install.sh first: ~/.claude/bin/jarvis is missing" >&2; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"; APP="$HOME/Applications/Jarvis.app"
mkdir -p "$APP/Contents/MacOS" "$HOME/Library/LaunchAgents"
swiftc -O "$SRC/Jarvis.swift" -o "$APP/Contents/MacOS/Jarvis" -framework Cocoa
cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>local.claude.jarvis</string>
<key>CFBundleName</key><string>Jarvis</string>
<key>CFBundleExecutable</key><string>Jarvis</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>CFBundleIconFile</key><string>Jarvis</string>
<key>LSUIElement</key><true/>
</dict></plist>
PL
ICON=$(mktemp -d); mkdir -p "$ICON/Jarvis.iconset" "$APP/Contents/Resources"
"$APP/Contents/MacOS/Jarvis" --icon "$ICON/1024.png"
for n in 16 32 128 256 512; do
  sips -z $n $n "$ICON/1024.png" --out "$ICON/Jarvis.iconset/icon_${n}x${n}.png" >/dev/null
  sips -z $((n*2)) $((n*2)) "$ICON/1024.png" --out "$ICON/Jarvis.iconset/icon_${n}x${n}@2x.png" >/dev/null
done
iconutil -c icns "$ICON/Jarvis.iconset" -o "$APP/Contents/Resources/Jarvis.icns"; rm -rf "$ICON"
codesign --force -s - "$APP"
PLIST="$HOME/Library/LaunchAgents/local.claude.jarvis.plist"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>local.claude.jarvis</string>
<key>ProgramArguments</key><array><string>$APP/Contents/MacOS/Jarvis</string></array>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
<key>ProcessType</key><string>Interactive</string>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/local.claude.jarvis" 2>/dev/null || true
for _ in $(seq 1 25); do pgrep -x Jarvis >/dev/null || break; sleep 0.2; done  # the app exits if another copy runs
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "BUILD+START OK"
