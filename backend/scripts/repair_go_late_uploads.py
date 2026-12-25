#!/usr/bin/env python3
# LIFECYCLE: one-time
"""Show late Go uploads that Home hides because their row never got the historical mark.

A recording uploaded more than 72 hours after it was made used to keep the server's stand-in
title and a summary debt nobody pays. The Go writer now stores the historical mark
(backend-go/internal/batch/rules/assign_late.go); this gives stored rows the same one. A
recording that is too short, or whose words are already on another card, stays hidden.

Dry run is the default and writes nothing to Firestore. Do not run this from an agent session.

Usage (from backend/):
    python scripts/repair_go_late_uploads.py --max-reads 20000
    python scripts/repair_go_late_uploads.py --apply --max-reads 20000 --cursor-file /private/tmp/late.json
    python scripts/repair_go_late_uploads.py --apply --max-reads 20000 --start-after /private/tmp/late.json --cursor-file /private/tmp/late.json

The first line printed is the plan: the rows to scan and the reads needed if every one of them were
a late upload. The run never makes more than ``--max-reads``, the plan's own count included: it
stops before the read that would pass it, with ``"stopped": "read_limit"``, and the cursor file resumes at that row.

The output is counts only. The cursor file holds a document path, so it is private (mode 0600);
use separate files for dry runs and real runs. A real run reads the row, checks it again and marks
it in one transaction, so a row deleted, merged or edited meanwhile is judged as it is now or not
written. A dry run counts every upload of the same speech as ``would_show``; a real run shows the
first and counts the rest as ``on_another_card``.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from google.cloud.firestore_v1 import FieldFilter

from config import historical_tier
from database import transcript_multipart
from database._client import get_firestore_client, run_in_transaction
from database.firestore_transaction_retry import FirestoreContentionExhausted
from database.transcript_pointer import (
    TranscriptPointerError,
    TranscriptPointerUnloaded,
    TranscriptSegmentsDecodeError,
    decode_stored_transcript,
    run_preloaded_operation,
)
from utils.conversations.deterministic_minimum import fallback_title, first_sentence, truncate_on_word_boundary
from utils.conversations.recovery import recovery_transcript_word_count
from utils.home_feed.projection import stamp
from utils.llm.notes_short_clip import below_short_clip_floor, speech_seconds
from utils.llm.notes_short_clip_policy import english_word_floor

LATE_SECONDS = 72 * 3600
CARD_LIMIT = 16
ECHO = 0.8  # lateEcho in assign_late.go
MAX_PAGE = 400
COUNT_BATCH = 1000  # index entries Firestore counts for one read
UNREADABLE = (TranscriptSegmentsDecodeError, TranscriptPointerError, transcript_multipart.InvalidMultipartTranscript)
CLASSIFIER_FIELDS = (
    'summary_due_at',
    'summary_first_pending_at',
    'sync_batch_session_id',
    'started_at',
    'status',
    'has_content',
    'recording',
    'v3_derived',
    'deleted',
    'discarded',
    'sync_merged_into',
    'processing_tier',
    'capture_time_trust',
    'structured.title_provenance',
    'summary_output_present',
    'summary_completed_at',
    'summary_blocked_reason',
    'finalization_status',
    'user_title',
    'user_overview',
)


class ReadLimitReached(Exception):
    """The next read would pass ``--max-reads``."""


class Reads:
    """Document reads, reserved before each request so a run cannot pass its limit."""

    def __init__(self, limit: int):
        if limit <= 0:
            raise ValueError('the read limit must be positive')
        self.limit, self.used = limit, 0

    @property
    def left(self) -> int:
        return self.limit - self.used

    def reserve(self, count: int) -> None:
        if count > self.left:
            raise ReadLimitReached
        self.used += count

    def query(self, query: Any, limit: int, transaction: Any = None) -> list[Any]:
        """Run a query of at most ``limit`` rows. An empty result still costs one read."""
        self.reserve(limit)
        rows = list(query.limit(limit).stream(transaction=transaction))
        self.used -= limit - max(1, len(rows))
        return rows


def skip_reason(cid: str, row: Mapping[str, Any]) -> str | None:
    """Why a row is not a hidden late Go upload, from its stored facts alone."""
    if row.get('deleted') or row.get('is_deleted') or row.get('discarded') or row.get('sync_merged_into'):
        return 'deleted'
    if row.get('sync_batch_session_id') != cid or row.get('recording') or row.get('v3_derived'):
        return 'not_go_upload'
    if row.get('status') != 'completed' or row.get('finalization_status') in {'queued', 'leased'}:
        return 'busy'
    if (
        not row.get('has_content')
        or row.get('processing_tier')
        or (row.get('structured') or {}).get('title_provenance') != 'server_minimum'
        or row.get('summary_output_present')
        or row.get('summary_completed_at')
        or row.get('summary_blocked_reason')
        or row.get('user_title')
        or row.get('user_overview')
    ):
        return 'settled'
    started, pending = row.get('started_at'), row.get('summary_first_pending_at')
    if (
        row.get('capture_time_trust') == historical_tier.UNTRUSTED
        or not isinstance(started, datetime)
        or not isinstance(pending, (int, float))
        or pending - started.timestamp() <= LATE_SECONDS
    ):
        return 'not_late'
    return None


def shown_card(row: Mapping[str, Any]) -> bool:
    """A conversation Home keeps showing (cardShown in session_late.go)."""
    return bool(
        row.get('status') == 'completed'
        and not row.get('deleted')
        and not row.get('discarded')
        and not row.get('recording')
        and not row.get('home_hidden')
        and row.get('home_list_visible') is not False
        and not row.get('pre_pairing_quarantined')
        and (row.get('relevance_decision') or {}).get('verdict') != 'discard'
        and row.get('summary_blocked_reason') != 'content_below_floor'
        and (
            (row.get('structured') or {}).get('title_provenance') != 'server_minimum'
            or row.get('summary_output_present')
            or row.get('summary_completed_at')
        )
    )


def _words(text: str) -> list[str]:
    return re.findall(r'\w+', text.casefold())


def carried(line: Mapping[str, Any], cards: list[dict[str, Any]]) -> bool:
    """Whether cards already carry this line's words at its time (lateCarried in assign_late.go)."""
    near = sorted(
        (card for card in cards if card['start'] < line['end'] and line['start'] < card['end']),
        key=lambda card: card['start'],
    )
    words = _words(line['text'])
    said = [word for card in near for word in _words(card['text'])]
    matched = sum(block.size for block in SequenceMatcher(None, words, said, autojunk=False).get_matching_blocks())
    return bool(near) and matched >= ECHO * len(words)


def worth_showing(row: Mapping[str, Any], lines: list[dict[str, Any]], cards: list[dict[str, Any]]) -> bool:
    new = [line for line in lines if line['text'].strip() and not carried(line, cards)]
    text = ' '.join(line['text'] for line in new)
    return bool(new) and not below_short_clip_floor(
        words=recovery_transcript_word_count({'transcript_segments': new}),
        speech_seconds=speech_seconds(new),
        use_word_floor=english_word_floor(row, text),
    )


def clock_lines(uid: str, row: Mapping[str, Any], origin: datetime, reads: Reads) -> list[dict[str, Any]]:
    """The row's lines on the clock of ``origin``. Raises when they cannot be read."""
    raw = row.get('transcript_segments')
    if transcript_multipart.is_multipart(raw):
        reads.reserve(len(raw.get('parts') or ()))
    lines = decode_stored_transcript(uid, raw, bool(row.get('transcript_segments_compressed')), require_decryption=True)
    shift = (row['started_at'] - origin).total_seconds()
    return [
        {
            'text': str(line.get('text') or ''),
            'start': float(line.get('start') or 0) + shift,
            'end': float(line.get('end') or 0) + shift,
        }
        for line in lines
    ]


def other_cards(
    transaction: Any, reference: Any, uid: str, row: Mapping[str, Any], reads: Reads
) -> list[dict[str, Any]]:
    """Lines of the cards Home shows during the recording. An unreadable card carries nothing."""
    started = row['started_at']
    ended = row.get('finished_at') or started
    query = reference.parent.where(filter=FieldFilter('started_at', '<=', ended)).order_by(
        'started_at', direction='DESCENDING'
    )
    lines = []
    for snapshot in reads.query(query, CARD_LIMIT, transaction):
        card = snapshot.to_dict() or {}
        finished = card.get('finished_at')
        if snapshot.id == reference.id or not shown_card(card) or not finished or finished < started:
            continue
        try:
            lines += clock_lines(uid, card, started, reads)
        except TranscriptPointerUnloaded:
            raise  # The runner loads it outside the transaction and starts again.
        except UNREADABLE:
            continue
    return lines


def historical_update(uid: str, row: Mapping[str, Any], lines: list[dict[str, Any]]) -> dict[str, Any]:
    """The mark historical_batch.stamp_batch stores, plus the Home title it shows."""
    text = ' '.join(line['text'] for line in lines)
    title = truncate_on_word_boundary(first_sentence(text)) or fallback_title(row['started_at'])
    structured = {**(row.get('structured') or {}), 'title': title, 'title_provenance': historical_tier.TITLE_PROVENANCE}
    return {
        'processing_tier': historical_tier.TIER,
        'terminal_no_derived_effects': True,
        'summary_due_at': None,
        'deferred': False,
        'summary_blocked_reason': 'historical_on_open',
        'summary_title_provenance': None,
        'summary_first_pending_at': None,
        'structured.title': title,
        'structured.title_provenance': historical_tier.TITLE_PROVENANCE,
        **stamp(uid, {**row, 'structured': structured}, 'conversation'),
    }


def repair_in(transaction: Any, reference: Any, reads: Reads) -> str:
    """Decide one row from what it holds now and, in a transaction, mark it with the same reads."""
    reads.reserve(1)
    snapshot = reference.get(transaction=transaction)
    if not snapshot.exists:
        return 'deleted'
    row = snapshot.to_dict() or {}
    if reason := skip_reason(reference.id, row):
        return reason
    uid = reference.parent.parent.id
    lines = clock_lines(uid, row, row['started_at'], reads)
    if not worth_showing(row, lines, []):
        return 'too_short'
    if not worth_showing(row, lines, other_cards(transaction, reference, uid, row, reads)):
        return 'on_another_card'
    if transaction is None:
        return 'would_show'
    transaction.update(reference, historical_update(uid, row, lines))
    return 'shown'


def repair_row(client: Any, reference: Any, *, apply: bool, reads: Reads) -> str:
    """One candidate's outcome. Every retry reads and checks the row again."""
    try:
        if not apply:
            return run_preloaded_operation(repair_in, None, reference, reads)
        return run_preloaded_operation(run_in_transaction, client, repair_in, reference, reads)
    except UNREADABLE:
        return 'unreadable'
    except FirestoreContentionExhausted:
        return 'conflict'


def checkpoint(path: Path, due: float, name: str) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w') as output:
            json.dump({'due': due, '__name__': name}, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def open_debts(client: Any, start_after: Mapping[str, Any] | None) -> Any:
    """Every open summary debt, which each affected row still carries, in one resumable order."""
    query = (
        client.collection_group('conversations')
        .where(filter=FieldFilter('summary_due_at', '>', 0))
        .order_by('summary_due_at')
        .order_by('__name__')
    )
    if not start_after:
        return query
    return query.start_after(
        {'summary_due_at': start_after['due'], '__name__': client.document(start_after['__name__'])}
    )


def plan_reads(
    client: Any, reads: Reads, *, limit: int | None = None, start_after: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The reads a run will make, counted without reading a row."""
    bound = min(reads.left, limit or reads.left)
    reads.reserve(max(1, -(-bound // COUNT_BATCH)))
    rows = int(open_debts(client, start_after).limit(bound).count().get()[0][0].value)
    per_late_upload = 1 + CARD_LIMIT
    return {
        'rows_to_scan': rows,
        'reads_per_late_upload': per_late_upload,  # plus the parts of a long transcript
        'estimated_reads': min(reads.limit, reads.used + max(1, rows) + rows * per_late_upload),
        'read_limit': reads.limit,
    }


def run_repair(
    client: Any,
    reads: Reads,
    *,
    apply: bool = False,
    page_size: int = MAX_PAGE,
    limit: int | None = None,
    start_after: Mapping[str, Any] | None = None,
    cursor_file: Path | None = None,
) -> dict[str, Any]:
    if limit is not None and limit <= 0:
        raise ValueError('limit must be positive')
    page_size = min(max(page_size, 1), MAX_PAGE)
    outcomes: Counter[str] = Counter()
    scanned = 0
    cursor = start_after
    stopped = None
    while stopped is None and (limit is None or scanned < limit):
        # Half of what is left, so the rows of this page can still be checked.
        take = min(page_size, max(1, reads.left // 2), page_size if limit is None else limit - scanned)
        start = scanned
        page: list[Any] = []
        try:
            page = reads.query(open_debts(client, cursor).select(CLASSIFIER_FIELDS), take)
            for snapshot in page:
                facts = snapshot.to_dict() or {}
                outcome = skip_reason(snapshot.id, facts) or repair_row(
                    client, snapshot.reference, apply=apply, reads=reads
                )
                outcomes[outcome] += 1
                scanned += 1
                cursor = {'due': facts['summary_due_at'], '__name__': snapshot.reference.path}
        except ReadLimitReached:
            stopped = 'read_limit'
        finally:
            if cursor is not None and cursor_file is not None and scanned > start:
                checkpoint(cursor_file, cursor['due'], cursor['__name__'])
        if stopped is None and len(page) < take:
            break
    return {
        'apply': apply,
        'scanned': scanned,
        'reads': reads.used,
        'stopped': stopped,
        'outcomes': dict(sorted(outcomes.items())),
    }


def guard_apply_project(client: Any, apply: bool, confirmation: str | None) -> None:
    if apply and (not client.project or (client.project == 'based-hardware' and confirmation != client.project)):
        raise ValueError('apply project confirmation required')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='Write the mark. The default is a dry run.')
    parser.add_argument('--confirm-production-project', help='Required with --apply on the production project.')
    parser.add_argument('--max-reads', type=int, required=True, help='Most document reads this run may make.')
    parser.add_argument('--page-size', type=int, default=MAX_PAGE, help=f'Rows per page (at most {MAX_PAGE}).')
    parser.add_argument('--limit', type=int, help='Most rows to scan, including rows left alone.')
    parser.add_argument('--start-after', type=Path, help='Resume after this cursor file.')
    parser.add_argument('--cursor-file', type=Path, help='Save the position here after each page.')
    args = parser.parse_args()
    try:
        client = get_firestore_client()
        guard_apply_project(client, args.apply, args.confirm_production_project)
        reads = Reads(args.max_reads)
        start_after = json.loads(args.start_after.read_text()) if args.start_after else None
        plan = plan_reads(client, reads, limit=args.limit, start_after=start_after)
        print(json.dumps({'plan': plan}), flush=True)
        result = run_repair(
            client,
            reads,
            apply=args.apply,
            page_size=args.page_size,
            limit=args.limit,
            start_after=start_after,
            cursor_file=args.cursor_file,
        )
    except Exception:
        # An SDK message can hold a document path. Resume from the last saved cursor.
        print(json.dumps({'failed': 1}), file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(result))


if __name__ == '__main__':
    main()
