"""Convert an Omi action-item export to a todo.txt file.

See action_items_todotxt.md for the full recipe.

Usage:
    omi --json action-item list --limit 500 > action_items.json
    python action_items_to_todotxt.py action_items.json omi_todo.txt --utc-offset +09:00
"""

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DONE_WORDS = {"true", "yes", "1", "done", "completed"}
RESERVED_KEYS = {"due", "t", "rec", "h", "pri", "omi"}
ZWSP = "​"  # zero-width space: breaks todo.txt syntax without changing the text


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


def task_text(value):
    """Keep a description from being read as todo.txt syntax."""
    words = []
    for word in one_line(value).split(" "):
        if len(word) > 1 and word[0] in "+@":
            word = ZWSP + word  # would otherwise become a project or context
        elif ":" in word and word.split(":", 1)[0].lower() in RESERVED_KEYS:
            key, rest = word.split(":", 1)
            word = f"{key}{ZWSP}:{rest}"  # would otherwise override due:, omi:, ...
        words.append(word)
    text = " ".join(words) or "(no description)"
    if re.match(r"(?:x|\([A-Z]\)|\d{4}-\d{2}-\d{2})(?: |$)", text):
        text = ZWSP + text  # would otherwise become a completion mark, priority or date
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


def local_date(value, zone):
    """Parse an ISO-8601 timestamp into the local calendar date, or None if unusable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(zone).date()


def task_line(done, due, item, zone):
    parts = []
    created = local_date(item.get("created_at"), zone)
    if done:
        parts.append("x")
        completed = local_date(item.get("completed_at"), zone)
        # todo.txt reads the first date after "x" as the completion date, so the
        # creation date is written only when a completion date precedes it.
        if completed is not None:
            parts.append(completed.isoformat())
            if created is not None:
                parts.append(created.isoformat())
    elif created is not None:
        parts.append(created.isoformat())
    parts.append(task_text(item.get("description")))
    if due is not None:
        parts.append(f"due:{due.isoformat()}")
    omi_id = one_line(item.get("id"))
    if omi_id and " " not in omi_id:
        parts.append(f"omi:{omi_id}")
    return " ".join(parts)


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
        entries.append((is_done(item.get("completed")), local_date(item.get("due_at"), zone), item))
    # Open items first, soonest due date first; items without a due date follow.
    entries.sort(key=lambda e: (e[0], e[1] is None, e[1] or datetime.min.date()))
    lines = [task_line(done, due, item, zone) for done, due, item in entries]
    undated = sum(1 for _, due, _ in entries if due is None)
    # Build the whole file before touching the filesystem, so a conversion
    # failure cannot leave a truncated todo.txt behind.
    payload = strip_surrogates("".join(line + "\n" for line in lines)).encode("utf-8")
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
    return len(lines), undated


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Convert an omi action-item export to todo.txt.")
    parser.add_argument("source", help="JSON from omi --json action-item list")
    parser.add_argument("destination", help="new todo.txt file to create")
    parser.add_argument("--utc-offset", type=parse_offset, default=None,
                        help="use calendar dates at this offset (e.g. +09:00); default: this computer's time zone")
    args = parser.parse_args()
    # None lets astimezone() apply this computer's offset in force at each
    # timestamp, so a July deadline is never written with the winter offset.
    try:
        written, undated = convert(args.source, args.destination, args.utc_offset)
    except (OSError, ValueError) as exc:
        sys.exit(f"todo.txt export failed: {exc}")
    print(f"{written} task(s) written, {undated} without a due date")
