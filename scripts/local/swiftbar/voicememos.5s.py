#!/Users/florin/.local/share/watch-transcriber/venv/bin/python3
# <xbar.title>Voice Memo Pipeline</xbar.title>
# <xbar.desc>Status, messages from Claude and controls for watch-transcriber.</xbar.desc>
# <swiftbar.hideAbout>true</swiftbar.hideAbout>
# <swiftbar.hideRunInTerminal>true</swiftbar.hideRunInTerminal>
# <swiftbar.hideDisablePlugin>true</swiftbar.hideDisablePlugin>
# <swiftbar.hideLastUpdated>true</swiftbar.hideLastUpdated>
"""SwiftBar menu bar dashboard for the voice-memo watcher (refreshes every 5 s)."""

import json
import os
import re
import subprocess
import textwrap
from datetime import datetime
from pathlib import Path

ROOT = Path("/Users/florin/.local/share/watch-transcriber")
STATE = ROOT / "state"
LOG = STATE / "transcriber.log"
CTL = ROOT / "scripts" / "local" / "wtctl.sh"
RECORDINGS = Path.home() / "Library/Group Containers/group.com.apple.VoiceMemos.shared/Recordings"
NOTES_DIR = Path.home() / "Documents" / "VoiceNotes"
LABEL = "com.watch-transcriber"
STUCK_AFTER_MIN = 15

GREEN, BLUE, ORANGE, RED, GRAY = "#30D158", "#0A84FF", "#FF9F0A", "#FF453A", "#8E8E93"


def run(*cmd: str) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)


def clean(text: str) -> str:
    """SwiftBar treats '|' as the start of parameters."""
    return " ".join(str(text).replace("|", "∣").split())


def item(text: str, **params: str) -> str:
    opts = " ".join(f"{k}={v}" for k, v in params.items())
    return f"{clean(text)} | {opts}" if opts else clean(text)


def action(text: str, cmd: str, *args: str, **params: str) -> str:
    p = {"bash": str(CTL), "param1": cmd, "terminal": "false", "refresh": "true", **params}
    for i, a in enumerate(args, start=2):
        p[f"param{i}"] = f'"{a}"'
    return item(text, **p)


def when(dt: datetime) -> str:
    today = datetime.now().date()  # noqa: DTZ005 - local time
    if dt.date() == today:
        return f"{dt:%-I:%M %p}"
    return f"{dt:%b %-d, %-I:%M %p}"


def memo_label(name: str) -> str:
    try:
        return f"{when(datetime.strptime(name[:15], '%Y%m%d %H%M%S'))} memo"  # noqa: DTZ007
    except ValueError:
        return "memo"


# ------------------------------------------------------------------ data
def service() -> dict:
    out = run("launchctl", "print", f"gui/{os.getuid()}/{LABEL}")
    if out.returncode != 0:
        return {"loaded": False, "last_exit": None}
    m = re.search(r"last exit code = (.+)", out.stdout)
    return {"loaded": True, "last_exit": m.group(1).strip() if m else None}


def worker() -> tuple[int | None, int]:
    """(pid, seconds running) of the watcher process, if it's running."""
    pids = run("pgrep", "-f", str(ROOT / "transcribe.py")).stdout.split()
    if not pids:
        return None, 0
    etime = run("ps", "-o", "etime=", "-p", pids[0]).stdout.strip()  # [[dd-]hh:]mm:ss
    days, _, rest = etime.rpartition("-")
    parts = [int(x) for x in rest.split(":") if x.isdigit()]
    secs = 0
    for p in parts:
        secs = secs * 60 + p
    return int(pids[0]), secs + (int(days) * 86400 if days.isdigit() else 0)


def agent_busy() -> bool:
    return bool(run("pgrep", "-f", "claude -p --output-format json --permission-mode dontAsk").stdout.strip())


def log_tail(size: int = 400_000) -> str:
    try:
        with LOG.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - size))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def current_stage(log: str) -> tuple[str | None, str]:
    """(recording name, stage) from the latest scan in the log."""
    run_text = log.rsplit("watch-transcriber scan at", 1)[-1]
    name, stage = None, "Checking for new memos"
    for line in run_text.splitlines():
        if line.startswith("Processing: "):
            name, stage = line[len("Processing: "):].strip(), "Starting"
        elif "Transcribing with" in line or "Starting global diarization" in line:
            stage = "Transcribing"
        elif "Waiting for diarization" in line:
            stage = "Identifying speakers"
        elif "Summarizing with" in line:
            stage = "Summarizing"
        elif line.startswith("[delivery:"):
            stage = "Saving notes"
        elif line.startswith("Done."):
            name, stage = None, "Finishing up"
    return name, stage


def processed() -> set[str]:
    try:
        return set(json.loads((STATE / "processed.json").read_text()))
    except (OSError, ValueError):
        return set()


def waiting(done: set[str]) -> list[str]:
    try:
        files = [f for f in RECORDINGS.iterdir()
                 if f.suffix.lower() in (".m4a", ".qta") and f.stat().st_size > 1024]
    except OSError:
        return []
    return sorted(f.name for f in files if f.name not in done)


def failures(log: str, pending: list[str]) -> dict[str, str]:
    """Latest error per recording that's still waiting to be retried."""
    errs: dict[str, str] = {}
    for m in re.finditer(r"^Error processing (.+?): (.*)$", log, re.MULTILINE):
        errs[m.group(1)] = m.group(2).strip()
    return {name: errs[name] for name in pending if name in errs}


def last_note() -> tuple[str, Path, datetime] | None:
    try:
        notes = sorted(NOTES_DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    if not notes:
        return None
    p = notes[0]
    title = re.sub(r"^\d{4}-\d{2}-\d{2} \d{2}-\d{2} ", "", p.stem)
    return title, p, datetime.fromtimestamp(p.stat().st_mtime)  # noqa: DTZ006 - local time


def claude_messages(n: int = 3) -> list[tuple[datetime, str]]:
    try:
        lines = (STATE / "notifications.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in reversed(lines[-50:]):
        try:
            d = json.loads(line)
            out.append((datetime.fromisoformat(d["ts"]).replace(tzinfo=None), d["text"]))
        except (ValueError, KeyError):
            continue
        if len(out) == n:
            break
    return out


# ------------------------------------------------------------------ menu
def main() -> None:
    svc = service()
    paused = (STATE / "paused").exists() or not svc["loaded"]
    pid, secs = worker()
    log = log_tail()
    done = processed()
    pending = waiting(done)
    failed = failures(log, pending)
    name, stage = current_stage(log) if pid else (None, "")
    if pid and agent_busy():
        stage = "Claude is working on your request"
    stuck = bool(pid) and secs > STUCK_AFTER_MIN * 60
    mins, s = divmod(secs, 60)

    # Menu bar icon
    if paused:
        print(item("", sfimage="pause.circle"))
    elif stuck or failed:
        print(item("", sfimage="exclamationmark.triangle.fill", sfcolor=ORANGE))
    elif pid:
        print(item("", sfimage="waveform.circle.fill"))
    else:
        print(item("", sfimage="waveform"))
    print("---")

    # Status
    if paused:
        print(item("Paused", sfimage="pause.circle.fill", sfcolor=GRAY))
        if pending:
            print(item(f"{len(pending)} memo{'s' if len(pending) > 1 else ''} waiting",
                       sfimage="tray.full", sfcolor=GRAY, size="12"))
    elif stuck:
        print(item(f"Stuck? {stage} for {mins} min", sfimage="exclamationmark.circle.fill", sfcolor=RED))
        print(action("Restart to try again", "restart", sfimage="arrow.clockwise", size="12"))
    elif pid:
        what = f"{stage} · {memo_label(name)}" if name else stage
        print(item(f"{what} · {mins}:{s:02d}", sfimage="circle.fill", sfcolor=BLUE))
    else:
        print(item("Watching for new memos", sfimage="circle.fill", sfcolor=GREEN))

    for fname, err in list(failed.items())[:3]:
        print(item(f"Couldn't process your {memo_label(fname)}",
                   sfimage="exclamationmark.triangle.fill", sfcolor=ORANGE))
        for chunk in textwrap.wrap(err, 70)[:6]:
            print("--" + item(chunk, size="12"))
        print("-----")
        print("--" + action("Retry Now", "run", sfimage="arrow.clockwise"))
    others = len(pending) - len(failed) - (1 if name in pending else 0)
    if not paused and others > 0:
        print(item(f"{others} more memo{'s' if others > 1 else ''} waiting", sfimage="tray.full",
                   sfcolor=GRAY, size="12"))

    note = last_note()
    if note:
        title, path, at = note
        print(action(f"Last memo: {title} · {when(at)}", "note", str(path), sfimage="doc.text"))
    print("---")

    # Messages from Claude
    print(item("From Claude", size="11", color=GRAY))
    msgs = claude_messages()
    if not msgs:
        print(item("No messages yet", size="12", color=GRAY))
    for at, text in msgs:
        short = textwrap.shorten(text, 46, placeholder="…")
        print(item(f"{short}  {when(at)}", sfimage="bubble.left", size="13"))
        for chunk in textwrap.wrap(text, 70)[:12]:
            print("--" + item(chunk, size="12"))
    print("---")

    # Controls
    if paused:
        print(action("Resume Watcher", "resume", sfimage="play.fill"))
    else:
        print(action("Check for New Memos", "run", sfimage="arrow.down.circle"))
        print(action("Pause Watcher", "pause", sfimage="pause.fill"))
    print(action("Restart Service", "restart", sfimage="arrow.clockwise"))
    print("---")

    # Troubleshooting
    print(item("Troubleshoot", sfimage="wrench.and.screwdriver"))
    print("--" + action("Open Log", "log", sfimage="doc.plaintext"))
    print("--" + action("Open Notes Folder", "notes", sfimage="folder"))
    print("--" + action("Edit Glossary", "glossary", sfimage="character.book.closed"))
    print("--" + action("Edit Agent Instructions", "prompt", sfimage="slider.horizontal.3"))
    print("--" + action("Open Project Folder", "folder", sfimage="hammer"))
    print("-----")
    status = "not loaded" if not svc["loaded"] else f"loaded · last exit {svc['last_exit'] or '–'}"
    print("--" + item(f"Service: {status}", size="11", color=GRAY))
    print("--" + item(f"Processed: {len(done)} · Waiting: {len(pending)}", size="11", color=GRAY))


if __name__ == "__main__":
    main()
