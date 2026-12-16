#!/bin/bash
# Controls for the voice-memo watcher, used by the menu bar dashboard.
#   wtctl.sh run | restart | pause | resume | log | notes | note <path> | glossary | prompt | folder
set -u
ROOT="/Users/florin/.local/share/watch-transcriber"
LABEL="com.watch-transcriber"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

loaded() { launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; }

case "${1:-}" in
  run)      loaded && launchctl kickstart "$DOMAIN/$LABEL" ;;        # scan now; no-op if already running
  restart)  rm -f "$ROOT/state/paused"
            if loaded; then launchctl kickstart -k "$DOMAIN/$LABEL"   # stop current run, scan again
            else launchctl bootstrap "$DOMAIN" "$PLIST"; fi ;;
  pause)    pkill -f "$ROOT/transcribe.py" 2>/dev/null
            launchctl bootout "$DOMAIN" "$PLIST" 2>/dev/null
            touch "$ROOT/state/paused" ;;
  resume)   rm -f "$ROOT/state/paused"
            loaded || launchctl bootstrap "$DOMAIN" "$PLIST"
            launchctl kickstart "$DOMAIN/$LABEL" ;;
  log)      open -a Console "$ROOT/state/transcriber.log" ;;
  notes)    open "$HOME/Documents/VoiceNotes" ;;
  note)     open "${2:?note path}" ;;
  glossary) open -t "$ROOT/state/vocabulary.txt" ;;
  prompt)   open -t "$ROOT/state/agent/prompt.md" ;;
  folder)   open "$ROOT" ;;
  *)        echo "usage: $0 run|restart|pause|resume|log|notes|note <path>|glossary|prompt|folder" >&2; exit 2 ;;
esac
