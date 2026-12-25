#!/usr/bin/env python3
"""Tell phones which stretches of recorded time to send again (``utils/batch_pipeline/resent_audio.py``).

Three steps, each over a private JSON-lines file:

1. ``--record OUT`` reads {"uid", "session", "keys": [piece keys]} and writes the input of step 3 (0600): workerd's
   own times and line count of each piece, its conversation, and the owner's consent version. It changes nothing.
   Do it before any save touches these sessions. A save settles a piece whose staged audio is gone as
   ``staged_missing``, and workerd lists settled pieces no more.
2. Without an option it is a dry run of step 3: it writes nothing and prints the SHA-256 of the input.
3. ``--apply SHA256`` writes each owner's pages if the input is still that file. A piece that workerd no longer lists
   but still names as the session's own (``owns_pieces``) keeps its recorded values; a wrong time could never
   reproduce its key. That includes pieces saved since, so a stretch a phone already sent is asked for once more and
   recognised as stored.

``--leave-out`` is a file with one account per line that must get no list: people who asked for deletion outside the
app, and people who turned cloud sync off at any time since the recording, which erased the sound on purpose. The
server knows neither. Make it after step 1: together with the recorded consent version it then covers every switch.
An owner of the input who is on it loses a list written earlier, so the same input with a newer file takes lists back.

Accounts ``database.audio_resend.consent`` leaves alone (cloud sync off, any deletion request, a legal hold) are read
right before their pages are written, and again by the server for every list and every upload. An owner whose consent
version is not the recorded one switched cloud sync in between and gets no list either.

A failed call is tried again a few times. An owner whose calls keep failing is counted and skipped, and the run stops
after several such owners in a row. Then the exit code is 1, and the same command goes on where it stopped:
``--progress FILE`` holds the numbers of the owners that are done with this input, each with its day. With a new file
every page is written again, also of stretches that were finished.

``--per-day N`` and ``--total N`` stop ``--apply`` after so many owners on one UTC day and altogether, both counted from
the progress file. What a list costs comes later, when phones send, so the first run is one owner. Taking lists back has
no limit.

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
        """Every call can be repeated: the reads change nothing and a page is replaced as a whole."""
        for wait in WAITS:
            try:
                return call(*args, **options)
            except Exception as error:
                if not self.transient(error):
                    raise
                self.sleep(wait)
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


def _published(uid: str, row: dict, asked, calls: Calls, totals: Counter) -> tuple[str, dict[str, dict]] | None:
    """The session's conversation and its asked pieces as workerd lists them, or None if it must get no sound."""
    answer = calls.again(calls.published, uid, row['session'])
    if answer is None:
        totals['sessions_gone'] += 1
        return None
    conversation_id, listed = answer
    if not calls.again(calls.in_place, uid, row['session'], conversation_id):
        totals['left_out_sessions'] += 1  # Its conversation was deleted or merged into another.
        return None
    found = {
        piece['key']: {
            'key': piece['key'],
            'start': piece['capture_start'],
            'end': piece['capture_end'],
            'segments': piece['segments'],
        }
        for piece in listed
        if piece['key'] in asked
    }
    return conversation_id, found


def record(uid: str, rows: list[dict], calls: Calls, totals: Counter) -> list[dict]:
    """The owner's rows of the input for ``load``."""
    agreed = calls.again(calls.consent, uid)
    if agreed is None:
        totals['left_alone_owners'] += 1
        return []
    recorded = []
    for row in rows:
        asked = set(row['keys'])
        if (answer := _published(uid, row, asked, calls, totals)) is None:
            continue
        found = sorted(answer[1].values(), key=lambda piece: (piece['start'], piece['key']))
        totals['not_listed_pieces'] += len(asked) - len(found)
        if found:
            recorded.append({'uid': uid, 'session': row['session'], 'consent': agreed, 'pieces': found})
            totals.update(sessions=1, pieces=len(found))
    totals['owners'] += bool(recorded)
    return recorded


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
        if (answer := _published(uid, row, asked, calls, totals)) is None:
            continue
        conversation_id, found = answer
        settled = _still_owned(uid, row['session'], sorted(asked.keys() - found.keys()), calls)
        totals['recorded_pieces'] += len(settled)
        totals['left_out_pieces'] += len(asked) - len(found) - len(settled)
        for piece in (*found.values(), *(asked[key] for key in settled)):
            if not piece['segments'] or piece['end'] <= piece['start']:
                totals['left_out_pieces'] += 1
                continue
            pieces[piece['key']] = {**piece, 'session': row['session'], 'conversation_id': conversation_id}
    return list(pieces.values())


def load(uid: str, rows: list[dict], calls: Calls, totals: Counter) -> None:
    """Write one owner's pages, or take back the ones an earlier run wrote."""

    def clear(first: int = 0) -> None:
        if calls.clear is not None:
            calls.again(calls.clear, uid, first)

    agreed = calls.again(calls.consent, uid)
    if agreed is None:
        totals['left_alone_owners'] += 1  # Nothing is changed: it may be a legal hold, and no phone gets this list.
        return
    if any(row['consent'] != agreed for row in rows):
        totals['switched_owners'] += 1
        clear()
        return
    pieces = wanted(uid, rows, calls, totals)
    if not pieces:
        totals['owners_without_pieces'] += 1
        clear()
        return
    found = pages(windows(pieces))
    if len(found) > PAGES:
        raise ValueError('an owner has more pages than a phone reads')
    if calls.write is not None:
        # The last page first: a phone that asks meanwhile never sees an end that is not there yet.
        for number in reversed(range(len(found))):
            calls.again(calls.write, uid, number, found[number], last=number == len(found) - 1, consent=agreed)
    clear(len(found))
    totals.update(owners=1, pieces=len(pieces), pages=len(found), windows=sum(map(len, found)))


def run(
    rows: list[dict], calls: Calls, *, step=load, leave_out=frozenset(), done=(), limit=None, finished=None
) -> tuple[Counter, dict[int, Any]]:
    """Do ``step`` for each owner, several at a time: the totals, and what each step returned by the owner's number.

    ``done`` are the numbers of owners to skip, ``limit`` is how many others may be done, and ``finished`` is told each
    number that is done now.
    """
    owners: dict[str, list[dict]] = {}
    for row in rows:
        owners.setdefault(row['uid'], []).append(row)
    open_owners = [number for number, uid in enumerate(owners) if uid not in leave_out and number not in done]
    reached = frozenset(open_owners[:limit])
    totals: Counter = Counter()
    results: dict[int, Any] = {}

    def one(number: int, uid: str) -> tuple[int, str, Counter, Any]:
        counts: Counter = Counter()
        try:
            if uid in leave_out:  # Also one that is done: taking a list back is never skipped.
                if calls.clear is not None:
                    calls.again(calls.clear, uid)
                return number, 'left out', Counter(left_out_owners=1), None
            if number in done:
                return number, 'skipped', Counter(done_before_owners=1), None
            if number not in reached:
                return number, 'skipped', Counter(owners_not_reached=1), None
            return number, 'done', counts, step(uid, owners[uid], calls, counts)
        except Exception as error:
            return number, 'failed', Counter({'failed_owners': 1, f'error_{type(error).__name__}': 1}), None

    failures = 0
    pool = ThreadPoolExecutor(WORKERS)
    try:
        for future in as_completed([pool.submit(one, *owner) for owner in enumerate(owners)]):
            number, state, counts, result = future.result()
            totals.update(counts)
            if state == 'done':
                results[number] = result
                if finished is not None:
                    finished(number)
            failures = failures + 1 if state == 'failed' else 0
            if failures >= STOP_AFTER:
                totals['stopped'] = 1
                break
    finally:
        pool.shutdown(cancel_futures=True)
    return Counter({name: count for name, count in totals.items() if count}), results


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


def _private(path: Path, mode: str) -> Any:
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if mode == 'a' else os.O_EXCL)
    return os.fdopen(os.open(path, flags, 0o600), mode)


def _done(path: Path, digest: str) -> dict[int, str]:
    """The owners earlier runs finished with this input, each with its day."""
    if not path.exists():
        with _private(path, 'a') as out:
            out.write(f'{digest}\n')
    raw = path.read_bytes()
    whole = raw.rfind(b'\n') + 1
    os.truncate(path, whole)  # A line that was cut off would swallow the next number; its owner is done again.
    first, *lines = raw[:whole].decode().splitlines() or ['']
    if first != digest:
        raise SystemExit('the progress file belongs to another input')
    return {int(number): day for number, day in map(str.split, lines)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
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
    from database import audio_resend

    if args.report:
        print(json.dumps({'mode': 'report', **report((row['uid'] for row in rows), audio_resend.read)}))
        return 0
    if args.leave_out is None and not args.record:
        parser.error('--leave-out is required')
    leave_out = frozenset(args.leave_out.read_text().split() if args.leave_out else ())
    if not leave_out and not args.record:
        parser.error('the leave-out file is empty')
    if any(('keys' if args.record else 'pieces') not in row for row in rows):
        parser.error('--record reads keys, every other step reads what --record wrote')
    if args.apply and args.apply != digest:
        parser.error('the input is not the approved file')
    if args.apply and (args.progress is None or min(args.per_day or 0, args.total or 0) < 1):
        parser.error('--apply needs --progress, --per-day and --total')
    from utils.batch_pipeline.go_session import owns_pieces, unsaved_audio
    from utils.batch_pipeline.go_session_audio import in_place, transient

    calls = Calls(audio_resend.consent, unsaved_audio, owns_pieces, in_place, transient)
    if args.record:
        with _private(args.record, 'w') as out:
            totals, recorded = run(rows, calls, step=record, leave_out=leave_out)
            for _number, sessions in sorted(recorded.items()):
                out.writelines(json.dumps(session) + '\n' for session in sessions)
        found = {'output': hashlib.sha256(args.record.read_bytes()).hexdigest()}
    elif args.apply:
        calls = replace(calls, write=audio_resend.write, clear=audio_resend.clear)
        done, today = _done(args.progress, digest), datetime.now(timezone.utc).date().isoformat()
        left = min(args.per_day - list(done.values()).count(today), args.total - len(done))
        with _private(args.progress, 'a') as out:
            totals, _ = run(
                rows,
                calls,
                leave_out=leave_out,
                done=done,
                limit=max(left, 0),
                finished=lambda number: print(number, today, file=out, flush=True),
            )
        found = {}
    else:
        totals, _ = run(rows, calls, leave_out=leave_out)
        found = {}
    name = 'record' if args.record else 'apply' if args.apply else 'dry_run'
    print(json.dumps({'mode': name, 'input': digest, **found, **dict(sorted(totals.items()))}))
    return 1 if totals['failed_owners'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
