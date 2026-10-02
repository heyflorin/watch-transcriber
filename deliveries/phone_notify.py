"""Phone notifications for the watcher (local setup): an iMessage to yourself.

NOTIFY_IMESSAGE_TO in .env names the recipient as scripts/local/apple.py
understands it ("me" = your own Contacts card). Unset = no notifications.
Failures here are logged and never break processing.
"""

import os
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_HELPER = _ROOT / "scripts" / "local" / "apple.py"
_PYTHON = _ROOT / "venv" / "bin" / "python3"


def notify(text: str) -> None:
    to = os.environ.get("NOTIFY_IMESSAGE_TO", "").strip()
    if not to:
        return
    message = f"🎙️ Voice memo: {text}"[:1500]
    try:
        result = subprocess.run(
            [str(_PYTHON), str(_HELPER), "message", "--to", to, "--text", message],
            capture_output=True, text=True, timeout=120, check=False,
        )
        if result.returncode != 0:
            print(f"[notify] iMessage failed: {(result.stdout or result.stderr).strip()[:200]}")
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"[notify] iMessage failed: {e}")
