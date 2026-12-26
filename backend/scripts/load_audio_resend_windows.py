#!/usr/bin/env python3
"""Tell phones which stretches of recorded time to send again (``utils/batch_pipeline/resent_audio.py``).

Three steps, each over a private JSON-lines file:

1. ``--record OUT`` reads {"uid", "session", "keys": [piece keys]} and writes the input of step 3 (0600): workerd's
   own times and line count of each piece. It asks workerd for one session at a time and can call nothing that
   writes; it doesn't open Firestore at all. A stopped run goes on when the same command is run again. Do it before any
   save touches these sessions. A save settles a piece whose staged audio is gone as ``staged_missing``, and workerd
   lists settled pieces no more.
2. Without an option it is a dry run of step 3: it writes nothing and prints the SHA-256 of the input.
3. ``--apply SHA256`` writes each owner's pages if the input is still that file. A piece that workerd no longer lists
   but still names as the session's own (``owns_pieces``) keeps its recorded values; a wrong time could never
   reproduce its key. That includes pieces saved since, so a stretch a phone already sent is asked for once more and
   recognised as stored.

Only an owner whose consent version is missing or 0 gets a list. Every change of cloud sync raises it, so nobody who
ever switched sync off after the version was introduced is asked for sound that the switch erased. If a version can't
be read, the whole run stops. ``database.audio_resend.consent`` also leaves accounts alone with sync off, any deletion
request or a legal hold. All of this is read right before the pages are written, and again by the server for every
list and every upload.

``--leave-out`` is a second guard: a file with one account per line that must get no list, whatever the version says.
It names people who asked for deletion outside the app, which the server doesn't know, and everybody who turned cloud
sync off since the recording. An owner of the input who is on it loses a list written earlier, so the same input with
a newer file takes lists back.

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
    python scripts/load_audio_resend_windows.py --input keys.jsonl --record pieces.jsonl
    python scripts/load_audio_resend_windows.py --input pieces.jsonl --leave-out accounts.txt
    python scripts/load_audio_resend_windows.py --input pieces.jsonl --leave-out accounts.txt --progress done.txt \\
        --per-day 1 --total 1 --apply SHA256
    python scripts/load_audio_resend_windows.py --input pieces.jsonl --report
"""

from __future__ import annotations

import argparse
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


@dataclass(frozen=True)
class Calls:
    """What a run asks and changes. Without ``write`` and ``clear`` it changes nothing."""

    consent: Callable[[str], int | None]
    published: Callable[[str, str], tuple[str, list[dict]] | None]
    owns: Callable[[str, str, list[str]], bool | None]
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


def record(rows: list[dict], done: set, published: Callable, out: Any) -> Counter:
    """Append each session that is not ``done`` to ``out``, one after the other. ``published`` is all it can call."""
    totals: Counter = Counter()
    failures = 0
    for row in rows:
        if (row['uid'], row['session']) in done:
            totals['done_before_sessions'] += 1
            continue
        try:
            answer = published(row['uid'], row['session'])
        except Exception as error:
            totals.update({'failed_sessions': 1, f'error_{type(error).__name__}': 1})
            failures += 1
            if failures >= STOP_AFTER:
                totals['stopped'] = 1
                break
            continue
        failures = 0
        asked = set(row['keys'])
        pieces = [
            {
                'key': piece['key'],
                'start': piece['capture_start'],
                'end': piece['capture_end'],
                'segments': piece['segments'],
            }
            for piece in (answer[1] if answer else ())
            if piece['key'] in asked
        ]
        # Also a session that is gone or has nothing left gets its line: that is how the next run knows it is done.
        print(json.dumps({'uid': row['uid'], 'session': row['session'], 'pieces': pieces}), file=out, flush=True)
        totals.update(sessions=1, pieces=len(pieces), sessions_gone=answer is None)
        totals['not_listed_pieces'] += len(asked) - len(pieces) if answer else 0
    return +totals


def _still_owned(uid: str, session: str, keys: list[str], calls: Calls) -> list[str]:
    """The keys workerd names as the session's own. It answers for all of them at once, so a no is asked one by one."""

    def owned(some: list[str]) -> bool:
        answer = calls.again(calls.owns, uid, session, some)
        if answer is None:
            raise RuntimeError('workerd cannot say whose pieces these are')
        return answer

    if not keys or owned(keys):
        return keys
    return [key for key in keys if owned([key])] if len(keys) > 1 else []


def wanted(uid: str, rows: list[dict], calls: Calls, totals: Counter) -> list[dict]:
    """The owner's recorded pieces that are still to be asked for."""
    pieces = {}
    for row in rows:
        asked = {piece['key']: piece for piece in row['pieces']}
        if not asked:
            continue
        answer = calls.again(calls.published, uid, row['session'])
        if answer is None:
            totals['sessions_gone'] += 1
            continue
        conversation_id, listed = answer
        if not calls.again(calls.in_place, uid, row['session'], conversation_id):
            totals['left_out_sessions'] += 1  # Its conversation was deleted or merged into another.
            continue
        found = {piece['key']: piece['segments'] for piece in listed if piece['key'] in asked}
        settled = _still_owned(uid, row['session'], sorted(asked.keys() - found.keys()), calls)
        totals['recorded_pieces'] += len(settled)
        totals['left_out_pieces'] += len(asked) - len(found) - len(settled)
        for key, segments in (*found.items(), *((key, asked[key]['segments']) for key in settled)):
            piece = asked[key]
            if not segments or piece['end'] <= piece['start']:
                totals['left_out_pieces'] += 1
                continue
            pieces[key] = {**piece, 'segments': segments, 'session': row['session'], 'conversation_id': conversation_id}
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


def _record(rows: list[dict], path: Path) -> Counter:
    """Step 1. It gets one function of workerd's, the one that reads."""
    from utils.batch_pipeline.go_session import GoAdmissionUnavailable, unsaved_audio

    def published(uid: str, session: str) -> tuple[str, list[dict]] | None:
        unavailable = lambda error: isinstance(error, GoAdmissionUnavailable)
        return again(unsaved_audio, uid, session, transient=unavailable, sleep=time.sleep)

    known = {(row['uid'], row['session']) for row in rows}
    done = {(row['uid'], row['session']) for row in map(json.loads, _whole(path))}
    if not done <= known:
        raise SystemExit('the output file belongs to another input')
    with path.open('a') as out:
        return record(rows, done, published, out)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False
    )
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--leave-out', type=Path)
    parser.add_argument('--progress', type=Path)
    parser.add_argument('--per-day', type=int, metavar='N')
    parser.add_argument('--total', type=int, metavar='N')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--record', type=Path, metavar='OUT')
    mode.add_argument('--apply', metavar='SHA256')
    mode.add_argument('--report', action='store_true')
    args = parser.parse_args()
    raw = args.input.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    rows = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
    if any(('keys' if args.record else 'pieces') not in row for row in rows):
        parser.error('--record reads keys, every other step reads what --record wrote')
    if args.record:  # Returns before anything that can write is imported.
        if any(value is not None for value in (args.leave_out, args.progress, args.per_day, args.total)):
            parser.error('--record takes no other option')
        totals = _record(rows, args.record)
        output = hashlib.sha256(args.record.read_bytes()).hexdigest()
        print(json.dumps({'mode': 'record', 'input': digest, 'output': output, **dict(sorted(totals.items()))}))
        return 1 if totals['failed_sessions'] else 0
    from database import audio_resend

    if args.report:
        print(json.dumps({'mode': 'report', **report((row['uid'] for row in rows), audio_resend.read)}))
        return 0
    if args.leave_out is None:
        parser.error('--leave-out is required')
    leave_out = frozenset(args.leave_out.read_text().split())
    if not leave_out:
        parser.error('the leave-out file is empty')
    if args.apply and args.apply != digest:
        parser.error('the input is not the approved file')
    if args.apply and (args.progress is None or min(args.per_day or 0, args.total or 0) < 1):
        parser.error('--apply needs --progress, --per-day and --total')
    from utils.batch_pipeline.go_session import owns_pieces, unsaved_audio
    from utils.batch_pipeline.go_session_audio import in_place, transient

    calls = Calls(audio_resend.consent, unsaved_audio, owns_pieces, in_place, transient)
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
