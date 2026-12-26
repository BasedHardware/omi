#!/usr/bin/env python3
"""Tell phones which stretches of recorded time to send again (``utils/batch_pipeline/resent_audio.py``).

It takes two private files (0600):

- ``--input``: {"uid", "session", "keys": [piece keys]} per line, the fixed list of what may be asked for.
- ``--answers``: what the jobs database says about it now. First {"input": SHA-256 of the list, "asked": its number of
  keys, "at": Unix time}, then {"uid", "session", "conversation_id", "pieces": [[key, start, end]]} per line. A piece
  that isn't there gets no list: its recording is gone, or its sound is stored or refused. It goes on being there after
  a save found no staged audio, so the list can be written before or after that. Answers of another list, of a part of
  it, or older than two hours are refused. Nothing here opens the database: whoever may ask it writes this file.

Without ``--apply`` it is a dry run: it writes nothing and prints the SHA-256 of the input. ``--apply SHA256`` writes
each owner's pages if the input is still that file. A wrong time could never reproduce a piece's key.

The answers don't say how many lines a piece had, so a page says "more than are left" (``LINES``). Then the server
can't take a piece for complete: it stores the sound of the lines that are left, never the whole piece.

Only an owner whose consent version is missing or 0 gets a list. Every change of cloud sync raises it, so nobody who
ever switched sync off after the version was introduced is asked for sound that the switch erased. If a version can't
be read, the whole run stops. ``database.audio_resend.consent`` also leaves accounts alone with sync off, any deletion
request or a legal hold. All of this is read right before the pages are written, and again by the server for every
list and every upload.

``--leave-out`` is a second guard: a file with one account per line that must get no list, whatever the version says.
It names people who asked for deletion outside the app, which the server doesn't know, and everybody who turned cloud
sync off since the recording. An owner of the input who is on it loses a list written earlier, so the same input with
a newer file takes lists back. If it names every owner of the input, nothing can be written, and neither ``--answers``
nor ``--never`` is needed.

``--never`` checks that file: the private CSV, with a ``uid`` column, that is kept of people who must get no list. If it
is newer than the leave-out file, or names an account that isn't in there, nothing starts.

A failed call is tried again a few times. An owner whose calls keep failing is counted and skipped, and the run stops
after several such owners in a row. Then the exit code is 1, and the same command goes on where it stopped:
``--progress FILE`` holds the numbers of the owners that are done with this input, each with its day and whether it
got a list. With a new file every page is written again, also of stretches that were finished.

``--per-day N`` and ``--total N`` stop ``--apply`` after N owners got a list on one UTC day and altogether, both counted
from the progress file. What a list costs comes later, when phones send, so the first run is one owner. Taking lists
back has no limit.

``--report`` only adds up what phones said they still have. Phones see nothing until the ``audio_resend`` rule admits
their account.

Output has counts only, never owners or sessions.

Usage (from backend/):
    python scripts/load_audio_resend_windows.py --input keys.jsonl --answers now.jsonl --leave-out accounts.txt \\
        --never people.csv
    python scripts/load_audio_resend_windows.py --input keys.jsonl --answers now.jsonl --leave-out accounts.txt \\
        --never people.csv --progress done.txt --per-day 1 --total 1 --apply SHA256
    python scripts/load_audio_resend_windows.py --input keys.jsonl --report
"""

from __future__ import annotations

import argparse
import csv
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from threading import Lock
import time
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

WINDOW_SECONDS = 300.0  # What one phone upload holds.
JOIN_GAP_SECONDS = 30.0
PAGE_WINDOWS = 200
PAGES = 100  # ``database.audio_resend.PAGES``, checked by a test: importing it here would need credentials.
PAGE_PIECES = 500  # Keeps a page far below Firestore's document limits.
FIELDS = ('key', 'start', 'end', 'session', 'conversation_id', 'segments')
WORKERS = 8  # Owners at a time.
WAITS = (1, 2, 4, 8)  # Seconds between the tries of one call.
STOP_AFTER = 10  # Owners in a row whose calls kept failing.
ANSWERS_LAST = 2 * 3600  # Seconds.
LINES = 1_000_000  # More than a piece can have: a recording's result holds 50,000 words at most.


@dataclass(frozen=True)
class Calls:
    """What a run asks and changes. Without ``write`` and ``clear`` it changes nothing."""

    consent: Callable[[str], int | None]
    published: Callable[[str, str], tuple[str, list[dict]] | None]
    in_place: Callable[[str, str, str], bool]
    transient: Callable[[BaseException], bool]
    write: Callable[..., None] | None = None
    clear: Callable[..., None] | None = None
    sleep: Callable[[float], None] = time.sleep

    def again(self, call: Callable, *args: Any, **options: Any) -> Any:
        return again(call, *args, transient=self.transient, sleep=self.sleep, **options)


class VersionUnread(Exception):
    """Without the owner's consent version nobody may get a list."""


class Slots:
    """How many more owners may get a list. Without a number there is no end."""

    def __init__(self, left: int | None) -> None:
        self.left = left
        self._lock = Lock()

    def take(self) -> bool:
        with self._lock:
            if self.left is None:
                return True
            self.left -= 1
            return self.left >= 0


def again(call: Callable, *args: Any, transient: Callable, sleep: Callable[[float], None], **options: Any) -> Any:
    """Every call here can be repeated: the reads change nothing and a page is replaced as a whole."""
    for wait in WAITS:
        try:
            return call(*args, **options)
        except Exception as error:
            if not transient(error):
                raise
            sleep(wait)
    return call(*args, **options)


def windows(pieces: list[dict]) -> list[tuple[str, dict]]:
    """Pieces that lie close together, grouped into stretches one upload can carry."""
    groups: list[list[dict]] = []
    end = 0.0
    for piece in sorted(pieces, key=lambda piece: (piece['start'], piece['key'])):
        near = groups and piece['start'] - end <= JOIN_GAP_SECONDS
        if near and max(end, piece['end']) - groups[-1][0]['start'] <= WINDOW_SECONDS:
            groups[-1].append(piece)
            end = max(end, piece['end'])
        else:
            groups.append([piece])
            end = piece['end']
    found = []
    for group in groups:
        name = 'w' + hashlib.sha256(''.join(sorted(piece['key'] for piece in group)).encode()).hexdigest()[:15]
        rows = [{field: piece[field] for field in FIELDS} for piece in group]
        end = max(piece['end'] for piece in group)
        found.append((name, {'start': group[0]['start'], 'end': end, 'attempts': 0, 'pieces': rows}))
    return found


def pages(found: list[tuple[str, dict]]) -> list[dict[str, dict]]:
    result: list[dict[str, dict]] = [{}]
    held = 0
    for name, window in found:
        if len(result[-1]) >= PAGE_WINDOWS or (result[-1] and held + len(window['pieces']) > PAGE_PIECES):
            result.append({})
            held = 0
        result[-1][name] = window
        held += len(window['pieces'])
    return result


def wanted(uid: str, rows: list[dict], calls: Calls, totals: Counter) -> list[dict]:
    """The owner's pieces that may be asked for now."""
    pieces = {}
    for row in rows:
        asked = set(row['keys'])
        answer = calls.published(uid, row['session'])
        if answer is None:
            totals.update(left_out_sessions=1, left_out_pieces=len(asked))
            continue
        conversation_id, listed = answer
        if not calls.again(calls.in_place, uid, row['session'], conversation_id):
            totals.update(moved_sessions=1, left_out_pieces=len(asked))  # Deleted, or merged into another.
            continue
        found = {key: (start, end) for key, start, end in listed if key in asked and end > start}
        totals['left_out_pieces'] += len(asked) - len(found)
        for key, (start, end) in found.items():
            pieces[key] = {
                **{'key': key, 'start': start, 'end': end, 'segments': LINES},
                **{'session': row['session'], 'conversation_id': conversation_id},
            }
    return list(pieces.values())


def load(uid: str, rows: list[dict], calls: Calls, totals: Counter, slots: Slots) -> bool | None:
    """Write one owner's pages, or take back the ones an earlier run wrote. None if no more owners may get a list."""

    def clear(first: int = 0) -> None:
        if calls.clear is not None:
            calls.again(calls.clear, uid, first)

    if slots.left is not None and slots.left <= 0:
        totals['owners_not_reached'] += 1
        return None

    def allowed() -> bool:
        try:
            version = calls.again(calls.consent, uid)
        except Exception as error:
            raise VersionUnread(type(error).__name__) from error
        if version is None:
            totals['left_alone_owners'] += 1  # Nothing is changed: it may be a legal hold, and no phone gets a list.
        elif version != 0:
            totals['switched_owners'] += 1
            clear()
        return version == 0

    if not allowed():
        return False
    pieces = wanted(uid, rows, calls, totals)
    if not pieces:
        totals['owners_without_pieces'] += 1
        clear()
        return False
    found = pages(windows(pieces))
    if len(found) > PAGES:
        raise ValueError('an owner has more pages than a phone reads')
    if not slots.take():
        totals.clear()
        totals['owners_not_reached'] += 1
        return None
    if calls.write is not None:
        # The last page first: a phone that asks meanwhile never sees an end that is not there yet.
        for number in reversed(range(len(found))):
            if not allowed():  # Read again for every page: the account may have been deleted since the last look.
                return False
            if number == len(found) - 1:
                clear(number + 1)  # Of a longer list. Not after the last write: phones have the list from then on.
            calls.again(calls.write, uid, number, found[number], last=number == len(found) - 1, consent=0)
    totals.update(owners=1, pieces=len(pieces), pages=len(found), windows=sum(map(len, found)))
    return True


def run(rows: list[dict], calls: Calls, *, leave_out=frozenset(), done=(), limit=None, finished=None) -> Counter:
    """``load`` for each owner, several at a time.

    ``done`` are the numbers of owners to skip, ``limit`` is how many others may get a list, and ``finished`` is told
    each number that is done now and whether that owner got one, also those still under way when a run stops.
    """
    owners: dict[str, list[dict]] = {}
    for row in rows:
        owners.setdefault(row['uid'], []).append(row)
    totals: Counter = Counter()
    slots, noting = Slots(limit), Lock()

    def one(number: int, uid: str) -> tuple[Exception | None, Counter]:
        counts: Counter = Counter()
        try:
            if uid in leave_out:  # Also one that is done: taking a list back is never skipped.
                if calls.clear is not None:
                    calls.again(calls.clear, uid)
                return None, Counter(left_out_owners=1)
            if number in done:
                return None, Counter(done_before_owners=1)
            listed = load(uid, owners[uid], calls, counts, slots)
        except Exception as error:
            return error, Counter({'failed_owners': 1, f'error_{type(error).__name__}': 1})
        if listed is not None and finished is not None:
            with noting:  # At once and by the one who wrote it: a run that stops still waits for the lists under way.
                finished(number, listed)
        return None, counts

    failures = 0
    pool = ThreadPoolExecutor(WORKERS if limit is None else max(1, min(WORKERS, limit)))
    futures = [pool.submit(one, *owner) for owner in enumerate(owners)]
    try:
        for future in as_completed(futures):
            error, _ = future.result()
            failures = failures + 1 if error else 0
            if failures >= STOP_AFTER or isinstance(error, VersionUnread):
                totals['stopped'] = 1
                break
    finally:
        pool.shutdown(cancel_futures=True)
    for future in futures:
        if not future.cancelled():
            totals.update(future.result()[1])
    return +totals


def report(uids, read) -> Counter:
    """What phones said they still have, over the pages a phone has reported on."""
    totals: Counter = Counter()
    for uid in sorted(set(uids)):
        said = False
        for number in range(PAGES):
            page = read(uid, number)
            if page is None:
                break
            if phone := page.get('phone'):
                said = True
                totals.update(phone)
        totals['owners'] += 1
        totals['owners_who_said'] += said
    return totals


def _whole(path: Path) -> list[str]:
    """The lines of a file that a run appends to, made if it is missing. A line that was cut off is taken away."""
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    raw = path.read_bytes()
    whole = raw.rfind(b'\n') + 1
    os.truncate(path, whole)
    return raw[:whole].decode().splitlines()


def _done(path: Path, digest: str) -> dict[int, tuple[str, bool]]:
    """The owners earlier runs finished with this input, each with its day and whether it got a list."""
    first, *lines = _whole(path) or ['']
    if not first:
        path.write_text(f'{digest}\n')
    elif first != digest:
        raise SystemExit('the progress file belongs to another input')
    return {int(number): (day, listed == 'list') for number, day, listed in map(str.split, lines)}


def answered(path: Path, digest: str, rows: list[dict], now: float) -> dict[tuple[str, str], tuple[str, list]]:
    """What the jobs database said about this very input, not long ago."""
    first, *lines = map(json.loads, path.read_text().splitlines())
    if first['input'] != digest or first['asked'] != sum(len(row['keys']) for row in rows):
        raise SystemExit('the answers belong to another input')
    if not 0 <= now - first['at'] <= ANSWERS_LAST:
        raise SystemExit('the answers are too old')
    return {(line['uid'], line['session']): (line['conversation_id'], line['pieces']) for line in lines}


def left_out(path: Path, never: Path | None) -> frozenset[str]:
    """The accounts of the leave-out file, which must hold everybody on the list ``never``."""
    names = frozenset(path.read_text().split())
    if never is None:
        return names
    if never.stat().st_mtime > path.stat().st_mtime:
        raise SystemExit('the leave-out file is older than the list of --never: make it again')
    text = never.read_text()
    people = {row['uid'] for row in csv.DictReader(text.splitlines())} - {'unresolved'}  # Someone without an account.
    if not people or not text.endswith('\n'):
        raise SystemExit('the list of --never is empty or cut off')
    if missing := len(people - names):
        raise SystemExit(f'{missing} accounts of --never are not in the leave-out file: make it again')
    return names


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False
    )
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--answers', type=Path)
    parser.add_argument('--leave-out', type=Path)
    parser.add_argument('--never', type=Path)
    parser.add_argument('--progress', type=Path)
    parser.add_argument('--per-day', type=int, metavar='N')
    parser.add_argument('--total', type=int, metavar='N')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', metavar='SHA256')
    mode.add_argument('--report', action='store_true')
    args = parser.parse_args()
    raw = args.input.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    rows = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
    from database import audio_resend

    if args.report:
        print(json.dumps({'mode': 'report', **report((row['uid'] for row in rows), audio_resend.read)}))
        return 0
    if args.leave_out is None:
        parser.error('--leave-out is required')
    leave_out = left_out(args.leave_out, args.never)
    if None in (args.answers, args.never) and not leave_out.issuperset(row['uid'] for row in rows):
        parser.error('--answers and --never are required, except to take back the list of every account of the input')
    if args.apply and args.apply != digest:
        parser.error('the input is not the approved file')
    if args.apply and (args.progress is None or min(args.per_day or 0, args.total or 0) < 1):
        parser.error('--apply needs --progress, --per-day and --total')
    from utils.batch_pipeline.go_session_audio import in_place, transient

    answers = answered(args.answers, digest, rows, time.time()) if args.answers else {}
    calls = Calls(audio_resend.consent, lambda *session: answers.get(session), in_place, transient)
    if args.apply:
        calls = replace(calls, write=audio_resend.write, clear=audio_resend.clear)
        done, today = _done(args.progress, digest), datetime.now(timezone.utc).date().isoformat()
        days = [day for day, listed in done.values() if listed]
        left = min(args.per_day - days.count(today), args.total - len(days))
        with args.progress.open('a') as out:
            totals = run(
                rows,
                calls,
                leave_out=leave_out,
                done=done,
                limit=max(left, 0),
                finished=lambda number, listed: print(number, today, 'list' if listed else '-', file=out, flush=True),
            )
    else:
        totals = run(rows, calls, leave_out=leave_out)
    print(json.dumps({'mode': 'apply' if args.apply else 'dry_run', 'input': digest, **dict(sorted(totals.items()))}))
    return 1 if totals['failed_owners'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
