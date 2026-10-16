"""Phone notifications for the watcher (local setup): an iMessage to yourself.

NOTIFY_IMESSAGE_TO=me in .env turns them on; they always go to your own
Contacts card (any other value is refused). Unset = no notifications.
Failures here are logged and never break processing.
"""

import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_HELPER = _ROOT / "scripts" / "local" / "apple.py"
_PYTHON = _ROOT / "venv" / "bin" / "python3"
_HISTORY = _ROOT / "state" / "notifications.jsonl"  # read by the menu bar dashboard
SELF = {"me", "myself", "self"}


def _record(text: str) -> None:
    try:
        with _HISTORY.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": datetime.now().astimezone().isoformat(timespec="seconds"),
                                "text": text}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def notify(text: str) -> None:
    _record(text)
    to = os.environ.get("NOTIFY_IMESSAGE_TO", "").strip().lower()
    if not to:
        return
    if to not in SELF:
        # Notifications are for you only; never let a setting route them to someone else.
        print(f'[notify] NOTIFY_IMESSAGE_TO must be "me" (got "{to}"); not sent')
        return
    to = "me"
    message = f"Claude: {text}"[:1500]
    try:
        result = subprocess.run(
            [str(_PYTHON), str(_HELPER), "message", "--to", to, "--text", message],
            capture_output=True, text=True, timeout=120, check=False,
        )
        if result.returncode != 0:
            print(f"[notify] iMessage failed: {(result.stdout or result.stderr).strip()[:200]}")
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"[notify] iMessage failed: {e}")


def memo_time(name_or_iso: str) -> str:
    """'20261002 150801-…' or an ISO timestamp -> '3:08 PM' (today) / 'Oct 1, 3:08 PM'."""
    try:
        if name_or_iso[:8].isdigit() and name_or_iso[8:9] == " ":
            dt = datetime.strptime(name_or_iso[:15], "%Y%m%d %H%M%S")  # noqa: DTZ007 - local
        else:
            dt = datetime.fromisoformat(name_or_iso).replace(tzinfo=None)
    except ValueError:
        return "latest"
    today = datetime.now().date()  # noqa: DTZ005 - local
    return f"{dt:%-I:%M %p}" if dt.date() == today else f"{dt:%b %-d, %-I:%M %p}"
