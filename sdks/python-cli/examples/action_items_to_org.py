"""Convert an Omi action-item export to an Org-mode agenda file.

See action_items_org.md for the full recipe.

Usage:
    omi --json action-item list --limit 500 > action_items.json
    python action_items_to_org.py action_items.json omi_action_items.org --utc-offset +09:00
"""

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DONE_WORDS = {"true", "yes", "1", "done", "completed"}
ZWSP = "​"  # zero-width space, Org's documented escape character


def strip_surrogates(value: str) -> str:
    """Drop unpaired surrogate code points that cannot be encoded as UTF-8.

    json.loads accepts lone surrogates (e.g. "\\ud800") from a malformed export, but
    encoding the rendered file raises UnicodeEncodeError on them. Dropping them keeps
    the remaining text and lets the export write.
    """
    return value.encode("utf-8", "ignore").decode("utf-8")


def one_line(value):
    """Render one exported field as single-line text.

    The dev API is loosely typed, so a field can arrive as a non-string; anything
    non-null is coerced rather than rejected, so one odd row cannot break the file.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
    # Strip unencodable code points before callers inspect the text for syntax:
    # a leading surrogate would hide a real completion mark, priority cookie or
    # agenda timestamp from their guards, and removing it later would expose that
    # marker unescaped.
    return " ".join(strip_surrogates(value).split())


def heading_text(value):
    """Keep a description from being parsed as Org syntax inside a heading."""
    text = one_line(value) or "(no description)"
    if text.startswith("[#"):
        text = ZWSP + text  # would otherwise become a priority cookie
    text = re.sub(r"([<\[])(?=\d{4}-\d{2}-\d{2})", "\\1" + ZWSP, text)  # no stray agenda timestamps
    if re.search(r":[\w@#%:]+:\s*$", text):
        text = text.rstrip() + ZWSP  # would otherwise become heading tags
    return text


def is_done(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return isinstance(value, str) and value.strip().lower() in DONE_WORDS


def parse_offset(text):
    match = re.fullmatch(r"([+-])(\d{2}):(\d{2})", text or "")
    if not match or int(match.group(2)) > 14 or int(match.group(3)) > 59:
        raise argparse.ArgumentTypeError("use +HH:MM or -HH:MM between -14:00 and +14:00")
    delta = timedelta(hours=int(match.group(2)), minutes=int(match.group(3)))
    if delta > timedelta(hours=14):
        raise argparse.ArgumentTypeError("use +HH:MM or -HH:MM between -14:00 and +14:00")
    return timezone(delta if match.group(1) == "+" else -delta)


def local_time(value, zone):
    """Parse an ISO-8601 timestamp into local wall-clock time, or None if unusable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(zone)


def org_stamp(dt, active):
    body = f"{dt:%Y-%m-%d} {WEEKDAYS[dt.weekday()]} {dt:%H:%M}"
    return f"<{body}>" if active else f"[{body}]"


def extract_action_items(data):
    """Unwrap action items from bare lists or wrapped envelope dictionaries."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        # Match documented wrapper precedence: action_items, items, data.
        # An empty list is falsy, so avoid `or` chains that drop empty envelopes.
        for key in ("action_items", "items", "data"):
            if isinstance(data.get(key), list):
                return data[key]
    return None


def convert(source, destination, zone):
    raw = json.loads(Path(source).read_bytes().decode("utf-8-sig"))
    items = extract_action_items(raw)
    if items is None or not isinstance(items, list):
        raise ValueError("Expected the JSON array from omi --json action-item list")
    entries = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Each action item must be an object")
        done = is_done(item.get("completed"))
        due = local_time(item.get("due_at"), zone)
        entries.append((done, due, item))
    # Open items first, soonest deadline first; items without a deadline follow.
    entries.sort(key=lambda e: (e[0], e[1] is None, e[1].timestamp() if e[1] else 0.0))
    lines = ["# -*- mode: org; coding: utf-8 -*-", "#+TITLE: Omi action items", ""]
    undated = 0
    for done, due, item in entries:
        lines.append(f"* {'DONE' if done else 'TODO'} {heading_text(item.get('description'))}")
        planning = []
        closed = local_time(item.get("completed_at"), zone) if done else None
        if closed is not None:
            planning.append("CLOSED: " + org_stamp(closed, active=False))
        if due is not None:
            planning.append("DEADLINE: " + org_stamp(due, active=True))
        else:
            undated += 1
        if planning:
            lines.append(" ".join(planning))
        lines.append(":PROPERTIES:")
        for key, value in (("OMI_ID", one_line(item.get("id"))),
                           ("CONVERSATION", one_line(item.get("conversation_id")))):
            if value:
                lines.append(f":{key}: {value}")
        created = local_time(item.get("created_at"), zone)
        if created is not None:
            lines.append(":CREATED: " + org_stamp(created, active=False))
        lines.append(":END:")
    # Build the whole file before touching the filesystem, so a conversion
    # failure cannot leave a truncated .org file behind.
    payload = strip_surrogates("\n".join(lines) + "\n").encode("utf-8")
    output_path = Path(destination)
    # Exclusive creation protects an existing file; a failed write leaves no partial file.
    try:
        output = output_path.open("xb")
    except FileExistsError:
        raise FileExistsError(f"Refusing to overwrite existing {output_path}") from None
    try:
        with output:
            output.write(payload)
    except OSError:
        output_path.unlink(missing_ok=True)
        raise
    return len(entries), undated


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Convert an omi action-item export to an Org file.")
    parser.add_argument("source", help="JSON from omi --json action-item list")
    parser.add_argument("destination", help="new .org file to create")
    parser.add_argument("--utc-offset", type=parse_offset, default=None,
                        help="write times at this offset (e.g. +09:00); default: this computer's time zone")
    args = parser.parse_args()
    # None lets astimezone() apply this computer's offset in force at each
    # timestamp, so a July deadline is never written with the winter offset.
    try:
        written, undated = convert(args.source, args.destination, args.utc_offset)
    except (OSError, ValueError) as exc:
        sys.exit(f"Org export failed: {exc}")
    print(f"{written} heading(s) written, {undated} without a deadline")
