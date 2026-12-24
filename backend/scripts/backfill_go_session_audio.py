#!/usr/bin/env python3
"""Count or save the playable audio of Go Batch conversations published before it was saved automatically.

OPEN BEFORE THIS RUNS: old rows whose own ``private_cloud_sync_enabled`` is False. Many are a default that a summary
write added, but some are real, and the flag also permits voice learning. A save stores nothing there and records
``row_sync_off``. Correcting a False is its own change, and only when all of these hold; otherwise leave it and count it:

- Go created the row, proven by more than its ``sync_batch_session_id``.
- It has no merged sources and no speech from a Python writer.
- The owner's setting is read again in the same transaction.
- A v3 card is corrected only if every recording it draws on passes, not just the first.

The input query below must then also take ``c.audio_state = 'row_sync_off'``. It reads only NULL today.

Dry run is the default and writes nothing: it checks every unsaved piece against the bucket, never
``audio_files``, and that the staged source still exists. ``--apply`` saves what is missing, as the serving task
does, and records a state for each piece in workerd's session log.

Input is a JSON-lines file of {"uid": ..., "session": ...}, kept private. Workerd's session log is the source:

    SELECT s.uid, s.session_id AS session FROM sessions s JOIN session_chunks c USING (uid, session_id)
    WHERE s.kind='external_upload' AND s.deleted_at IS NULL AND s.conversation_id IS NOT NULL AND s.flushed > 0
      AND s.audio_retry_at IS NULL AND c.state='complete' AND c.object_uri IS NOT NULL AND c.audio_state IS NULL
    GROUP BY 1, 2 ORDER BY min(c.received_at)

Oldest audio first: a staged piece expires 14 days after it arrived.

``--count`` reads nothing but workerd's chunk lists: it prints the sessions, the chunks per session and an
estimate of the Firestore reads a dry run or ``--apply`` of the same file would make.

``--apply`` refuses to start until a dry run's output (``--dry-run-report``) shows no piece that would keep no
saved copy and that the operator has not explained (``--explained N``): ``no_retained_text``, because none of its
text is in the conversation, or ``conflict``, because its name holds other audio.

``--apply`` starts at most 25 sessions a minute and stops once 100 of them ended still owed or in error, which it
reports as ``stopped``: find the reason before running it again. Run one copy at a time.

Output has counts only, never owners or sessions. A rerun is safe.

Usage (from backend/):
    python scripts/backfill_go_session_audio.py --input /private/tmp/sessions.jsonl --count
    python scripts/backfill_go_session_audio.py --input /private/tmp/sessions.jsonl > /private/tmp/dry.json
    python scripts/backfill_go_session_audio.py --input /private/tmp/sessions.jsonl --apply \
        --dry-run-report /private/tmp/dry.json --explained 0 --limit 20
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


# Firestore reads per session, and per chunk that is written, in ``go_session_audio.save`` (an upper estimate).
READS_PER_SESSION = 15
READS_PER_CHUNK = 5
APPLY_PER_MINUTE = 25
STOP_AFTER_UNSAVED = 100


def count(rows, published) -> dict:
    """Sessions, chunks per session and the estimated Firestore reads, from workerd's chunk lists alone."""
    per_session = []
    gone = 0
    for row in rows:
        found = published(row['uid'], row['session'])
        if found is None:
            gone += 1
        else:
            per_session.append(len(found[1]))
    chunks = sum(per_session)
    ordered = sorted(per_session)
    return {
        'mode': 'count',
        'sessions': len(per_session) + gone,
        'sessions_gone': gone,
        'chunks': chunks,
        'chunks_per_session_max': ordered[-1] if ordered else 0,
        'chunks_per_session_mean': round(chunks / len(ordered), 2) if ordered else 0,
        'chunks_per_session_p90': ordered[int(0.9 * (len(ordered) - 1))] if ordered else 0,
        'estimated_firestore_reads': len(per_session) * READS_PER_SESSION + chunks * READS_PER_CHUNK,
    }


def unexplained(report: dict | None, explained: int) -> int:
    """Pieces of a dry run that would keep no saved copy and nobody has explained; a missing report is refused."""
    if not report or report.get('mode') != 'dry_run':
        raise SystemExit('--apply needs --dry-run-report: the JSON a dry run of this file printed')
    return max(sum(int(report.get(name, 0)) for name in ('no_retained_text', 'conflict')) - explained, 0)


def run(rows, save, *, apply: bool, owed=(), sleep=time.sleep, clock=time.monotonic) -> Counter:
    totals: Counter = Counter()
    unsaved = 0
    next_start = clock()
    for row in rows:
        if apply:
            if unsaved >= STOP_AFTER_UNSAVED:
                totals['stopped'] = 1
                break
            sleep(max(next_start - clock(), 0))
            next_start = clock() + 60 / APPLY_PER_MINUTE
        totals['sessions'] += 1
        try:
            result = save(row['uid'], row['session'], dry_run=not apply)
            totals.update(result)
            unsaved += any(outcome in result for outcome in owed)
        except Exception as error:
            totals[f'error_{type(error).__name__}'] += 1
            unsaved += 1
    return totals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--limit', type=int, default=None)
    parser.add_argument('--apply', action='store_true', help='write; needs an approved dry-run count first')
    parser.add_argument('--count', action='store_true', help='read-only: sessions, chunks and estimated reads')
    parser.add_argument('--dry-run-report', type=Path, help='the JSON line a dry run printed (for --apply)')
    parser.add_argument('--explained', type=int, default=0)
    args = parser.parse_args()
    lines = [line for line in args.input.read_text().splitlines() if line.strip()]
    if args.count:
        from utils.batch_pipeline.go_session import unsaved_audio

        print(json.dumps(count(map(json.loads, lines[: args.limit]), unsaved_audio)))
        return 0
    if args.apply:
        report = json.loads(args.dry_run_report.read_text()) if args.dry_run_report else None
        left = unexplained(report, args.explained)
        if left:
            print(json.dumps({'mode': 'refused', 'unexplained': left}))
            return 2
    from utils.batch_pipeline.go_session_audio import OWED, save

    totals = run(map(json.loads, lines[: args.limit]), save, apply=args.apply, owed=OWED)
    print(json.dumps({'mode': 'apply' if args.apply else 'dry_run', **dict(sorted(totals.items()))}))
    return 1 if totals['stopped'] or any(name.startswith('error_') for name in totals) else 0


if __name__ == '__main__':
    raise SystemExit(main())
