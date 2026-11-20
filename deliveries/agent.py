"""Agent delivery — hands the note to Claude Code (`claude -p`) to act on.

Configuration (.env):
  AGENT_DELIVERY_PROMPT       prompt template; {title}, {content}, {transcript}, {now} are filled in
  AGENT_DELIVERY_PROMPT_FILE  or: path to a file holding the template (multi-line friendly)
  AGENT_WAKE_WORD             optional; skip the agent unless the transcript contains it
  AGENT_ALLOWED_TOOLS         tools the agent may use without asking (comma-separated
                              Claude Code permission rules); everything else is refused
  AGENT_CLAUDE_BIN            path to the claude CLI (default: "claude" on PATH)
  AGENT_MODEL                 optional model alias, e.g. "sonnet"
  AGENT_MAX_AGE_HOURS         don't act on memos recorded longer ago than this (default 2;
                              0 = no limit); you get a text instead, so nothing runs stale

The agent runs non-interactively with --permission-mode dontAsk, so it can only
use AGENT_ALLOWED_TOOLS. Its report is printed to the log. When Claude wants to
reach you (its MESSAGE: line), or something failed, you get a text from it via
phone_notify.py, which only ever messages your own number.
"""

import json
import os
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from .phone_notify import memo_time, notify

NOTHING_TO_DO = "NO INSTRUCTIONS"


def _recorded_at(note: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(note.get("timestamp", "")).replace(tzinfo=None)
    except ValueError:
        return None


def _wake_request(transcript: str, wake: str) -> str:
    """The words after the wake phrase, up to the end of that sentence (for the stale-memo text)."""
    words = r"[\s,.!?-]+".join(re.escape(w) for w in wake.split()) if wake else ""
    m = re.search(rf"\b{words}\b[\s,.!?-]*(.+?)(?:[.!?](?:\s|$)|$)", transcript, re.IGNORECASE | re.MULTILINE)
    text = (m.group(1) if m else transcript).strip()
    return text if len(text) <= 160 else text[:157].rstrip() + "…"


def _age_text(delta: timedelta) -> str:
    hours = delta.total_seconds() / 3600
    if hours < 48:
        return f"{int(hours)} hours"
    return f"{int(hours // 24)} days"


def needs_attention(report: str, denied: list) -> bool:
    """Text Florin when Claude wrote him a MESSAGE: line. Safety nets for when it
    didn't: a SKIPPED/FAILED line, a refused tool, or a report in the wrong format."""
    if _message(report):
        return True
    lines = [ln.strip() for ln in report.splitlines() if ln.strip()]
    if denied or not lines:
        return True
    return not all(ln.startswith("DONE:") for ln in lines)


def _message(report: str) -> str:
    """The agent's conversational MESSAGE: line, if it wrote one."""
    for ln in reversed(report.splitlines()):
        if ln.strip().startswith("MESSAGE:"):
            return ln.strip()[len("MESSAGE:"):].strip()
    return ""


_WORKDIR = Path(__file__).resolve().parent.parent / "state" / "agent"


def _prompt_template() -> str | None:
    path = os.environ.get("AGENT_DELIVERY_PROMPT_FILE")
    if path:
        p = Path(path).expanduser()
        return p.read_text(encoding="utf-8") if p.exists() else None
    template = os.environ.get("AGENT_DELIVERY_PROMPT")
    return template.replace("\\n", "\n") if template else None




def deliver(note: dict) -> bool:
    template = _prompt_template()
    if not template:
        print("[delivery:agent] AGENT_DELIVERY_PROMPT / AGENT_DELIVERY_PROMPT_FILE not set")
        return False

    transcript = note.get("transcript", "")
    wake = os.environ.get("AGENT_WAKE_WORD", "").strip()
    # "Hey Claude" also matches "Hey, Claude" / "hey - claude" as transcribed.
    wake_re = r"[\s,.!?-]+".join(re.escape(w) for w in wake.split())
    if wake and not re.search(rf"\b{wake_re}\b", transcript, re.IGNORECASE):
        print(f'[delivery:agent] no "{wake}" in transcript; skipped')
        return True

    max_age = float(os.environ.get("AGENT_MAX_AGE_HOURS", "2") or 0)
    recorded = _recorded_at(note)
    if max_age and recorded and datetime.now() - recorded > timedelta(hours=max_age):  # noqa: DTZ005
        request = _wake_request(transcript, wake)
        age = _age_text(datetime.now() - recorded)  # noqa: DTZ005
        print(f"[delivery:agent] memo is {age} old (limit {max_age:g}h); not acting on: {request!r}")
        notify(f"Your {memo_time(note.get('timestamp', ''))} memo asked me to "
               f"\u201c{request}\u201d, but it's {age} old, so I didn't do it. "
               "Record it again if you still want it.")
        return True

    now = datetime.now().astimezone()
    prompt = (template.replace("{now}", now.strftime("%A, %B %-d, %Y, %-I:%M %p %Z"))
              .replace("{title}", note["title"])
              .replace("{transcript}", transcript)
              .replace("{content}", note["markdown"]))

    cmd = [os.environ.get("AGENT_CLAUDE_BIN", "claude"), "-p",
           "--output-format", "json", "--permission-mode", "dontAsk",
           "--no-session-persistence"]
    allowed = [t.strip() for t in os.environ.get("AGENT_ALLOWED_TOOLS", "").split(",") if t.strip()]
    if allowed:
        cmd += ["--allowedTools", *allowed]
    if os.environ.get("AGENT_MODEL"):
        cmd += ["--model", os.environ["AGENT_MODEL"]]

    _WORKDIR.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                                timeout=600, cwd=_WORKDIR, check=False)
    except FileNotFoundError:
        print("[delivery:agent] claude CLI not found (set AGENT_CLAUDE_BIN)")
        notify(f"I couldn't act on your {memo_time(note.get('timestamp', ''))} memo: "
               "I couldn't find the Claude Code app on your Mac.")
        return False
    except subprocess.TimeoutExpired:
        print("[delivery:agent] claude -p timed out")
        notify(f"I ran out of time on your {memo_time(note.get('timestamp', ''))} memo "
               "(10 minutes), so some of it may not be done. Check the log for details.")
        return False

    try:
        out = json.loads(result.stdout)
    except json.JSONDecodeError:
        detail = (result.stderr or result.stdout).strip()[:300]
        print(f"[delivery:agent] claude -p failed (exit {result.returncode}): {detail}")
        notify(f"I couldn't act on your {memo_time(note.get('timestamp', ''))} memo; "
               f"Claude Code failed to start: {detail[:150]}")
        return False

    report = (out.get("result") or "").strip()
    denied = [d.get("tool_name") for d in out.get("permission_denials") or []]
    print(f"[delivery:agent] report:\n{report}")
    if denied:
        print(f"[delivery:agent] refused tools (not allowed): {', '.join(denied)}")
        report += f"\n(Refused, not allowed: {', '.join(denied)})"
    if out.get("is_error"):
        print("[delivery:agent] agent reported an error")
        notify(f"Something went wrong with your {memo_time(note.get('timestamp', ''))} memo: "
               f"{_message(report) or report or 'check the log for details.'}")
        return False

    if report != NOTHING_TO_DO and needs_attention(report, denied):
        notify(_message(report) or
               f"Here's what happened with your {memo_time(note.get('timestamp', ''))} memo:\n{report}")
    return True
