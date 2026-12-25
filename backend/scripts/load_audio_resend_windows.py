#!/usr/bin/env python3
"""Tell phones which stretches of recorded time to send again (``utils/batch_pipeline/resent_audio.py``).

Input is a JSON-lines file, kept private: {"uid", "session", "keys": [piece keys]}. Everything else about a piece
(times, lines, conversation) is workerd's own answer for the session. Leave out owners who turned cloud sync off at any
time since the recording: that erased the sound on purpose.

Run it before a save touches these sessions. A save settles a piece whose staged audio is gone as ``staged_missing``,
and workerd lists settled pieces no more; they are counted as ``not_listed_pieces``.

Dry run is the default and writes nothing. ``--apply`` writes each owner's pages and skips owners whose account is
being deleted or whose cloud sync is off now. A rerun replaces an owner's pages, so give it all of an owner's sessions;
a stretch that is stored by then is recognised as such. Phones see nothing until the ``audio_resend`` rule admits their
account.

Output has counts only, never owners or sessions.

Usage (from backend/):
    python scripts/load_audio_resend_windows.py --input /private/tmp/pieces.jsonl
    python scripts/load_audio_resend_windows.py --input /private/tmp/pieces.jsonl --apply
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


def wanted(uid: str, rows: list[dict], published, totals: Counter) -> list[dict]:
    """The owner's asked pieces as workerd lists them."""
    pieces = {}
    for row in rows:
        asked = set(row['keys'])
        answer = published(uid, row['session'])
        conversation_id, listed = answer if answer is not None else (None, [])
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


def run(rows, published, *, write=None, allowed=lambda _uid: True) -> Counter:
    totals: Counter = Counter()
    owners: dict[str, list[dict]] = {}
    for row in rows:
        owners.setdefault(row['uid'], []).append(row)
    for uid, sessions in owners.items():
        if not allowed(uid):
            totals['left_out_owners'] += 1
            continue
        pieces = wanted(uid, sessions, published, totals)
        if not pieces:
            totals['owners_without_pieces'] += 1
            continue
        found = pages(windows(pieces))
        if write is not None:
            # The last page first: a phone that asks meanwhile never sees an end that is not there yet.
            for number in reversed(range(len(found))):
                write(uid, number, found[number], last=number == len(found) - 1)
        totals.update(owners=1, pieces=len(pieces), pages=len(found), windows=sum(map(len, found)))
    return Counter({name: count for name, count in totals.items() if count})


def _allowed(uid: str) -> bool:
    from database._client import get_firestore_client
    from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
    from utils.batch_pipeline.owner_cloud_sync import owner_allows

    client = get_firestore_client()
    try:
        assert_batch_write_allowed(client, None, uid)
    except BatchPrivacyBlocked:
        return False
    return owner_allows(client, uid)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.input.read_text().splitlines() if line.strip()]
    from database.audio_resend import write
    from utils.batch_pipeline.go_session import unsaved_audio

    totals = run(rows, unsaved_audio, write=write if args.apply else None, allowed=_allowed)
    print(json.dumps({'mode': 'apply' if args.apply else 'dry_run', **dict(sorted(totals.items()))}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
