#!/usr/bin/env python3
"""Tell phones which stretches of recorded time to send again (``utils/batch_pipeline/resent_audio.py``).

Input is a JSON-lines file, kept private: {"uid", "session", "keys": [piece keys]}. Everything else about a piece
(times, lines, conversation) is workerd's own answer for the session.

``--leave-out`` is a file with one account per line that must get no list: people who asked for deletion outside the
app, and people who turned cloud sync off at any time since the recording, which erased the sound on purpose. The
server knows neither. An owner of the input who is on it loses a list written earlier, so the same input with a newer
file takes lists back.

Run it before a save touches these sessions. A save settles a piece whose staged audio is gone as ``staged_missing``,
and workerd lists settled pieces no more; they are counted as ``not_listed_pieces``.

Dry run is the default and writes nothing; it prints the SHA-256 of the input. ``--apply SHA256`` writes each owner's
pages if the input is still that file. Accounts ``database.audio_resend.consent`` leaves alone (cloud sync off, any
deletion request, a legal hold) are read right before their pages are written, and again by the server for every list
and every upload. ``--report`` only adds up what phones said they still have. A rerun replaces an owner's pages, so give it all of an owner's sessions;
a stretch that is stored by then is recognised as such. Phones see nothing until the ``audio_resend`` rule admits their
account.

Output has counts only, never owners or sessions.

Usage (from backend/):
    python scripts/load_audio_resend_windows.py --input pieces.jsonl --leave-out accounts.txt
    python scripts/load_audio_resend_windows.py --input pieces.jsonl --leave-out accounts.txt --apply SHA256
    python scripts/load_audio_resend_windows.py --input pieces.jsonl --report
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

WINDOW_SECONDS = 300.0  # What one phone upload holds.
JOIN_GAP_SECONDS = 30.0
PAGE_WINDOWS = 200
PAGES = 100  # ``database.audio_resend.PAGES``, checked by a test: importing it here would need credentials.
PAGE_PIECES = 500  # Keeps a page far below Firestore's document limits.
FIELDS = ('key', 'start', 'end', 'session', 'conversation_id', 'segments')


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


def wanted(uid: str, rows: list[dict], published, in_place, totals: Counter) -> list[dict]:
    """The owner's asked pieces as workerd lists them."""
    pieces = {}
    for row in rows:
        asked = set(row['keys'])
        answer = published(uid, row['session'])
        conversation_id, listed = answer if answer is not None else (None, [])
        if answer is not None and not in_place(uid, row['session'], conversation_id):
            totals['left_out_sessions'] += 1  # Its conversation was deleted or merged into another.
            continue
        found = {piece['key']: piece for piece in listed if piece['key'] in asked}
        totals['not_listed_pieces'] += len(asked) - len(found)
        for key, piece in found.items():
            start, end = piece['capture_start'], piece['capture_end']
            if not piece['segments'] or end <= start:
                totals['left_out_pieces'] += 1
                continue
            pieces[key] = {'key': key, 'start': start, 'end': end, 'segments': piece['segments']}
            pieces[key].update(session=row['session'], conversation_id=conversation_id)
    return list(pieces.values())


def run(rows, published, in_place, consent, *, leave_out=frozenset(), write=None, clear=None) -> Counter:
    totals: Counter = Counter()
    owners: dict[str, list[dict]] = {}
    for row in rows:
        owners.setdefault(row['uid'], []).append(row)
    for uid, sessions in owners.items():
        if uid in leave_out:
            totals['left_out_owners'] += 1
            if clear is not None:
                clear(uid)
            continue
        agreed = consent(uid)
        if agreed is None:
            totals['left_alone_owners'] += 1
            continue
        pieces = wanted(uid, sessions, published, in_place, totals)
        if not pieces:
            totals['owners_without_pieces'] += 1
            continue
        found = pages(windows(pieces))
        if len(found) > PAGES:
            raise ValueError('an owner has more pages than a phone reads')
        if write is not None:
            # The last page first: a phone that asks meanwhile never sees an end that is not there yet.
            for number in reversed(range(len(found))):
                write(uid, number, found[number], last=number == len(found) - 1, consent=agreed)
        totals.update(owners=1, pieces=len(pieces), pages=len(found), windows=sum(map(len, found)))
    return Counter({name: count for name, count in totals.items() if count})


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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--leave-out', type=Path)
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
    if args.apply and args.apply != digest:
        parser.error('the input is not the approved file')
    leave_out = frozenset(args.leave_out.read_text().split())
    if not leave_out:
        parser.error('the leave-out file is empty')
    from utils.batch_pipeline.go_session import unsaved_audio
    from utils.batch_pipeline.resent_audio import in_place

    writes = {'write': audio_resend.write, 'clear': audio_resend.clear} if args.apply else {}
    totals = run(rows, unsaved_audio, in_place, audio_resend.consent, leave_out=leave_out, **writes)
    print(json.dumps({'mode': 'apply' if args.apply else 'dry_run', 'input': digest, **dict(sorted(totals.items()))}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
