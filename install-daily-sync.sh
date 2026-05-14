#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SYNC_SH="$ROOT_DIR/sync.sh"
LABEL="com.user.iflytek-recorder-sync"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs"
HOUR="${1:-2}"
MINUTE="${2:-0}"

if [[ ! -x "$SYNC_SH" ]]; then
  chmod +x "$SYNC_SH"
fi

mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$LABEL</string>

    <key>ProgramArguments</key>
    <array>
        <string>$SYNC_SH</string>
    </array>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>$HOUR</integer>
        <key>Minute</key>
        <integer>$MINUTE</integer>
    </dict>

    <key>StandardOutPath</key>
    <string>$LOG_DIR/iflytek-recorder-sync.log</string>
    <key>StandardErrorPath</key>
    <string>$LOG_DIR/iflytek-recorder-sync.err</string>

    <key>RunAtLoad</key>
    <false/>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    </dict>
</dict>
</plist>
EOF

launchctl unload "$PLIST" >/dev/null 2>&1 || true
launchctl load "$PLIST"

echo "Installed daily sync:"
echo "  $PLIST"
echo "Schedule:"
printf "  %02d:%02d every day\n" "$HOUR" "$MINUTE"
echo "Logs:"
echo "  $LOG_DIR/iflytek-recorder-sync.log"
echo "  $LOG_DIR/iflytek-recorder-sync.err"
