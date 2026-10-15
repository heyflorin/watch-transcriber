#!/usr/bin/env python3
"""Apple productivity apps for the voice-memo agent: Messages, Reminders, Calendar, Notes.

    apple.py lists                                   # reminder lists + writable calendars (read-only)
    apple.py message  --to "Jamie" --text "Running late"   [--dry-run]
    apple.py reminder --title "Pick up laundry" [--due "2026-10-03 09:00"] [--list "Errands"] [--notes "..."]
    apple.py event    --title "Dentist" --start "2026-10-05 14:30" [--minutes 60 | --end "..."]
                      [--all-day] [--calendar "Home"] [--location "..."] [--notes "..."]
    apple.py note     --title "Gift ideas" --body "..." [--folder "Notes"]
    apple.py mail     [--hours 24] [--limit 40] [--unread-only]   # read-only: recent inbox messages

Dates are local time, "YYYY-MM-DD HH:MM" (or "YYYY-MM-DD" for all-day / date-only).
Messages: the name must match exactly one contact, otherwise nothing is sent.
Every command prints one line saying what it did; non-zero exit = nothing done.
"""

import argparse
import html
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta


def ensure_running(app: str) -> None:
    """Start an app hidden in the background. From the launchd watcher, AppleScript
    can't launch an app on demand and fails with "Application isn't running (-600)"."""
    subprocess.run(["open", "-g", "-j", "-a", app], capture_output=True, timeout=30, check=False)
    for _ in range(20):
        if subprocess.run(["pgrep", "-xq", app], check=False).returncode == 0:
            time.sleep(1)  # let its AppleScript interface come up
            return
        time.sleep(0.5)


def osascript(script: str, *args: str, app: str | None = None, timeout: int = 90) -> str:
    if app:
        ensure_running(app)
    for attempt in (1, 2):
        result = subprocess.run(["osascript", "-e", script, *args],
                                capture_output=True, text=True, timeout=timeout, check=False)
        if result.returncode == 0:
            return result.stdout.strip()
        err = result.stderr.strip() or "osascript failed"
        if app and "(-600)" in err and attempt == 1:
            ensure_running(app)
            time.sleep(2)
            continue
        raise RuntimeError(err)
    raise RuntimeError("osascript failed")


def parse_when(value: str) -> tuple[datetime, bool]:
    """Return (datetime, has_time)."""
    for fmt, has_time in (("%Y-%m-%d %H:%M", True), ("%Y-%m-%dT%H:%M", True), ("%Y-%m-%d", False)):
        try:
            return datetime.strptime(value.strip(), fmt), has_time  # noqa: DTZ007 - local time, as AppleScript expects
        except ValueError:
            pass
    raise ValueError(f'Unrecognized date "{value}" (use YYYY-MM-DD HH:MM). Nothing done.')


# AppleScript date from numeric parts, independent of the system locale.
MAKE_DATE = '''
on mkdate(y, mo, d, h, mi)
    set dt to current date
    set day of dt to 1
    set year of dt to y as integer
    set month of dt to mo as integer
    set day of dt to d as integer
    set hours of dt to h as integer
    set minutes of dt to mi as integer
    set seconds of dt to 0
    return dt
end mkdate
'''


def date_args(dt: datetime) -> list[str]:
    return [str(dt.year), str(dt.month), str(dt.day), str(dt.hour), str(dt.minute)]


# ---------------------------------------------------------------- lists
LISTS = '''
set out to "Reminder lists (default first):" & linefeed
tell application "Reminders"
    set out to out & "  " & (name of default list) & linefeed
    repeat with l in lists
        if (name of l) is not (name of default list) then set out to out & "  " & (name of l) & linefeed
    end repeat
end tell
set out to out & "Writable calendars:" & linefeed
tell application "Calendar"
    repeat with c in calendars
        if writable of c then set out to out & "  " & (name of c) & linefeed
    end repeat
end tell
return out
'''


def cmd_lists(_args) -> str:
    ensure_running("Reminders")
    return osascript(LISTS, app="Calendar")


# ---------------------------------------------------------------- message
FIND_PEOPLE = r'''
on run argv
    set q to item 1 of argv
    set out to ""
    tell application "Contacts"
        set ppl to every person whose (name is q) or (first name is q) or (nickname is q)
        repeat with p in ppl
            set handle to ""
            repeat with ph in (phones of p)
                set lbl to (label of ph) as text
                if lbl contains "mobile" or lbl contains "iPhone" then
                    set handle to value of ph
                    exit repeat
                end if
            end repeat
            if handle is "" and (count of phones of p) > 0 then set handle to value of first phone of p
            if handle is "" and (count of emails of p) > 0 then set handle to value of first email of p
            set out to out & (name of p) & tab & handle & linefeed
        end repeat
    end tell
    return out
end run
'''

SELF_NAMES = {"me", "myself", "self", "my phone", "florin"}

FIND_ME = r'''
tell application "Contacts"
    set p to my card
    set handle to ""
    repeat with ph in (phones of p)
        set lbl to (label of ph) as text
        if lbl contains "mobile" or lbl contains "iPhone" then
            set handle to value of ph
            exit repeat
        end if
    end repeat
    if handle is "" and (count of phones of p) > 0 then set handle to value of first phone of p
    if handle is "" and (count of emails of p) > 0 then set handle to value of first email of p
    return (name of p) & tab & handle
end tell
'''

SEND = r'''
on run argv
    tell application "Messages"
        set svc to 1st account whose service type = iMessage
        send (item 2 of argv) to participant (item 1 of argv) of svc
    end tell
end run
'''


def find_contact(name: str) -> tuple[str, str]:
    if name.lower() in SELF_NAMES:
        rows = [r.split("\t") for r in osascript(FIND_ME, app="Contacts").splitlines() if r.strip()]
        if not rows or not rows[0][-1]:
            raise LookupError("Your own card (Contacts > Card > Make This My Card) has no number or email. Nothing sent.")
        return rows[0][0], rows[0][1]
    rows = [r.split("\t") for r in osascript(FIND_PEOPLE, name, app="Contacts").splitlines() if r.strip()]
    rows = [r for r in rows if len(r) == 2]
    if not rows:
        raise LookupError(f'No contact named "{name}". Nothing sent.')
    if len(rows) > 1:
        raise LookupError(f'{len(rows)} contacts match "{name}" '
                          f'({", ".join(r[0] for r in rows)}). Nothing sent.')
    full_name, handle = rows[0]
    if not handle:
        raise LookupError(f'"{full_name}" has no phone number or email. Nothing sent.')
    return full_name, handle


def cmd_message(args) -> str:
    full_name, handle = find_contact(args.to.strip())
    text = (args.text or "").strip()
    if args.dry_run:
        return f"Would send to {full_name}" + (f': "{text}"' if text else "") + " (dry run)."
    if not text:
        raise ValueError("No message text given. Nothing sent.")
    osascript(SEND, handle, text, app="Messages")
    return f'Sent iMessage to {full_name}: "{text}"'


# ---------------------------------------------------------------- reminder
REMINDER = MAKE_DATE + '''
on run argv
    set t to item 1 of argv
    set listName to item 2 of argv
    set notesText to item 3 of argv
    set dueMode to item 4 of argv
    tell application "Reminders"
        if listName is "" then
            set targetList to default list
        else
            set targetList to list listName
        end if
        set r to make new reminder at end of targetList with properties {name:t}
        if notesText is not "" then set body of r to notesText
    end tell
    if dueMode is not "none" then
        set dd to my mkdate(item 5 of argv, item 6 of argv, item 7 of argv, item 8 of argv, item 9 of argv)
        tell application "Reminders"
            if dueMode is "allday" then
                set allday due date of r to dd
            else
                set due date of r to dd
            end if
        end tell
    end if
    tell application "Reminders" to return name of targetList
end run
'''


def cmd_reminder(args) -> str:
    due_mode, parts, due_txt = "none", ["0"] * 5, ""
    if args.due:
        dt, has_time = parse_when(args.due)
        due_mode = "timed" if has_time else "allday"
        parts = date_args(dt)
        due_txt = f", due {dt:%a %b %-d}" + (f" {dt:%-I:%M %p}" if has_time else "")
    if args.dry_run:
        return f'Would add reminder "{args.title}"{due_txt} (dry run).'
    list_name = osascript(REMINDER, args.title, args.list or "", args.notes or "", due_mode, *parts,
                          app="Reminders")
    return f'Added reminder "{args.title}" to {list_name}{due_txt}.'


# ---------------------------------------------------------------- event
EVENT = MAKE_DATE + '''
on run argv
    set t to item 1 of argv
    set calName to item 2 of argv
    set loc to item 3 of argv
    set notesText to item 4 of argv
    set isAllDay to (item 5 of argv) is "1"
    set sd to my mkdate(item 6 of argv, item 7 of argv, item 8 of argv, item 9 of argv, item 10 of argv)
    set ed to my mkdate(item 11 of argv, item 12 of argv, item 13 of argv, item 14 of argv, item 15 of argv)
    tell application "Calendar"
        if calName is "" then
            set cal to first calendar whose writable is true
        else
            set cal to calendar calName
        end if
        set ev to make new event at end of events of cal with properties {summary:t, start date:sd, end date:ed, allday event:isAllDay}
        if loc is not "" then set location of ev to loc
        if notesText is not "" then set description of ev to notesText
        return name of cal
    end tell
end run
'''


def cmd_event(args) -> str:
    start, has_time = parse_when(args.start)
    all_day = args.all_day or not has_time
    if all_day:
        start = start.replace(hour=0, minute=0)
        end = start + timedelta(days=1)
    elif args.end:
        end, _ = parse_when(args.end)
    else:
        end = start + timedelta(minutes=args.minutes)
    if end <= start:
        raise ValueError("Event ends before it starts. Nothing done.")
    when = f"{start:%a %b %-d}" + ("" if all_day else f" {start:%-I:%M %p}–{end:%-I:%M %p}")
    if args.dry_run:
        return f'Would add event "{args.title}" on {when} (dry run).'
    cal = osascript(EVENT, args.title, args.calendar or "", args.location or "", args.notes or "",
                    "1" if all_day else "0", *date_args(start), *date_args(end), app="Calendar")
    return f'Added event "{args.title}" to {cal} calendar on {when}.'


# ---------------------------------------------------------------- note
NOTE = '''
on run argv
    set folderName to item 2 of argv
    tell application "Notes"
        if folderName is "" then
            set f to default folder of default account
        else
            set f to folder folderName of default account
        end if
        make new note at f with properties {body:(item 1 of argv)}
        return name of f
    end tell
end run
'''


def cmd_note(args) -> str:
    paras = "".join(f"<div>{html.escape(line) or '<br>'}</div>" for line in args.body.splitlines())
    body = f"<h1>{html.escape(args.title)}</h1>{paras}"
    if args.dry_run:
        return f'Would create note "{args.title}" (dry run).'
    folder = osascript(NOTE, body, args.folder or "", app="Notes")
    return f'Created note "{args.title}" in {folder}.'


# ---------------------------------------------------------------- mail (read-only)
MAIL = '''
on run argv
    set hrs to (item 1 of argv) as integer
    set maxN to (item 2 of argv) as integer
    set unreadOnly to (item 3 of argv) is "1"
    set previewLen to (item 4 of argv) as integer
    set cutoff to (current date) - (hrs * hours)
    tell application "Mail"
        if unreadOnly then
            set msgs to (messages of inbox whose date received > cutoff and read status is false)
        else
            set msgs to (messages of inbox whose date received > cutoff)
        end if
        set total to count of msgs
        set out to "Inbox messages in the last " & hrs & " hours: " & total & linefeed
        set n to 0
        set skipped to 0
        repeat with m in msgs
            if n >= maxN then exit repeat
            try
                set fromTxt to sender of m
                set subj to subject of m
                set rcvd to (date received of m) as string
                if read status of m then
                    set rs to "read"
                else
                    set rs to "UNREAD"
                end if
                set c to ""
                try
                    set c to content of m
                end try
                if (length of c) > previewLen then set c to (text 1 thru previewLen of c) & "..."
                set n to n + 1
                set out to out & "--- " & n & linefeed & "From: " & fromTxt & linefeed & ¬
                    "Received: " & rcvd & " (" & rs & ")" & linefeed & ¬
                    "Subject: " & subj & linefeed & c & linefeed
            on error
                set skipped to skipped + 1
            end try
        end repeat
        if skipped > 0 then set out to out & "(" & skipped & " message(s) couldn't be read and were skipped)" & linefeed
        if total > (n + skipped) then set out to out & "(" & (total - n - skipped) & " more not shown; raise --limit to see them)" & linefeed
    end tell
    return out
end run
'''


def cmd_mail(args) -> str:
    if not 1 <= args.hours <= 24 * 14:
        raise ValueError("--hours must be between 1 and 336.")
    return osascript(MAIL, str(args.hours), str(args.limit), "1" if args.unread_only else "0",
                     str(args.preview), app="Mail", timeout=300)


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("lists").set_defaults(fn=cmd_lists)

    p = sub.add_parser("message")
    p.add_argument("--to", required=True)
    p.add_argument("--text")
    p.set_defaults(fn=cmd_message)

    p = sub.add_parser("reminder")
    p.add_argument("--title", required=True)
    p.add_argument("--due")
    p.add_argument("--list")
    p.add_argument("--notes")
    p.set_defaults(fn=cmd_reminder)

    p = sub.add_parser("event")
    p.add_argument("--title", required=True)
    p.add_argument("--start", required=True)
    p.add_argument("--end")
    p.add_argument("--minutes", type=int, default=60)
    p.add_argument("--all-day", action="store_true")
    p.add_argument("--calendar", default=os.environ.get("APPLE_DEFAULT_CALENDAR"))
    p.add_argument("--location")
    p.add_argument("--notes")
    p.set_defaults(fn=cmd_event)

    p = sub.add_parser("note")
    p.add_argument("--title", required=True)
    p.add_argument("--body", required=True)
    p.add_argument("--folder")
    p.set_defaults(fn=cmd_note)

    p = sub.add_parser("mail")
    p.add_argument("--hours", type=int, default=24)
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--unread-only", action="store_true")
    p.add_argument("--preview", type=int, default=500, help="characters of each message body")
    p.set_defaults(fn=cmd_mail)

    for name, sp in sub.choices.items():
        if name not in ("lists", "mail"):
            sp.add_argument("--dry-run", action="store_true", help="validate only, change nothing")

    args = ap.parse_args()
    try:
        print(args.fn(args))
        return 0
    except (LookupError, RuntimeError, ValueError) as e:
        print(str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
