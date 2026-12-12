"""Bounded, read-only provider eligibility-to-start sample; emits aggregates only.

Run from ``backend`` with an explicitly selected Firestore project and stage.
The start-time query is capped by ``--page-size`` and ``--max-pages``; a final
one-row lookahead reports truncation without printing document IDs or tokens.
"""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.operator_firestore import operator_firestore_database

DEFAULT_PAGE_SIZE = 500
DEFAULT_MAX_PAGES = 100


def _utc_epoch(value: str) -> float:
    parsed = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('timestamps must include a UTC offset')
    return parsed.astimezone(timezone.utc).timestamp()


def _epoch(value: Any) -> float | None:
    if isinstance(value, datetime):
        return (
            value.astimezone(timezone.utc).timestamp()
            if value.tzinfo
            else value.replace(tzinfo=timezone.utc).timestamp()
        )
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _fmt_utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def sample(
    client: Any,
    *,
    stage: str,
    since: float,
    until: float,
    page_size: int = DEFAULT_PAGE_SIZE,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> dict:
    collection = client.collection(f'batch_pipeline_{stage}_provider_attempt_evidence')
    query = (
        collection.where(filter=FieldFilter('stage', '==', stage))
        .where(filter=FieldFilter('started_at', '>=', since))
        .where(filter=FieldFilter('started_at', '<', until))
        .select(['started_at', 'eligible_at', 'eligibility_source'])
        .order_by('started_at')
        .limit(page_size)
    )
    cursor = None
    scanned = 0
    attempts_by_key: dict[str, dict] = {}
    for _ in range(max_pages):
        page_query = query.start_after(cursor) if cursor is not None else query
        page = list(page_query.stream())
        if not page:
            break
        scanned += len(page)
        for snapshot in page:
            data = snapshot.to_dict() or {}
            started_at = _epoch(data.get('started_at'))
            if started_at is not None and since <= started_at < until:
                # The document key is a stable private hash of job+attempt; use it only for dedupe.
                attempts_by_key.setdefault(snapshot.id, data)
        cursor = page[-1]
        if len(page) < page_size:
            break

    truncated = False
    lookahead_rows = 0
    # If the final allowed page was full, one bounded lookahead distinguishes a complete
    # pass from a truncated one. It reads no document body and emits no identifier.
    if scanned and scanned == page_size * max_pages:
        lookahead = query.start_after(cursor).limit(1).get()
        lookahead_rows = int(bool(lookahead))
        truncated = lookahead_rows == 1

    waits: list[float] = []
    missing = 0
    provenance: dict[str, int] = {}
    for attempt in attempts_by_key.values():
        started_at = _epoch(attempt.get('started_at'))
        eligible_at = _epoch(attempt.get('eligible_at'))
        source = attempt.get('eligibility_source')
        source = source if isinstance(source, str) and source else 'missing'
        if source == 'eligibility_observed':
            # Legacy releases stamped the provider start as eligibility, creating a false zero.
            # Keep these attempts out of the production p95 and trusted-pair coverage.
            missing += 1
            provenance['untrusted_eligibility_observed'] = provenance.get('untrusted_eligibility_observed', 0) + 1
            continue
        if started_at is None or eligible_at is None or eligible_at > started_at:
            missing += 1
            provenance['missing'] = provenance.get('missing', 0) + 1
            continue
        waits.append(started_at - eligible_at)
        provenance[source] = provenance.get(source, 0) + 1

    waits.sort()
    p95 = waits[math.ceil(0.95 * len(waits)) - 1] if waits else None
    return {
        'window_utc': {'since': _fmt_utc(since), 'until': _fmt_utc(until)},
        'stage': stage,
        'attempt_evidence_rows_scanned': scanned,
        'result_cap_documents': page_size * max_pages,
        'document_read_cap_including_lookahead': page_size * max_pages + 1,
        'lookahead_rows_returned': lookahead_rows,
        'deduplicated_attempt_count': len(attempts_by_key),
        'paired_count': len(waits),
        'missing_count': missing,
        'coverage': round(len(waits) / len(attempts_by_key), 6) if attempts_by_key else None,
        'p95_wait_seconds': round(p95, 3) if p95 is not None else None,
        'oldest_wait_seconds': round(max(waits), 3) if waits else None,
        'truncated_passes': int(truncated),
        'timestamp_provenance': dict(sorted(provenance.items())),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--stage', choices=('prod', 'dev'), required=True)
    parser.add_argument('--since', required=True, help='inclusive ISO-8601 timestamp with UTC offset')
    parser.add_argument('--until', required=True, help='exclusive ISO-8601 timestamp with UTC offset')
    parser.add_argument('--page-size', type=int, default=DEFAULT_PAGE_SIZE)
    parser.add_argument('--max-pages', type=int, default=DEFAULT_MAX_PAGES)
    args = parser.parse_args()
    if not 1 <= args.page_size <= 500 or not 1 <= args.max_pages <= 100:
        parser.error('--page-size must be 1..500 and --max-pages must be 1..100')
    try:
        since, until = _utc_epoch(args.since), _utc_epoch(args.until)
        if until <= since:
            raise ValueError('--until must be later than --since')
        client = firestore.Client(project=args.project, database=operator_firestore_database(args.project))
        result = sample(
            client,
            stage=args.stage,
            since=since,
            until=until,
            page_size=args.page_size,
            max_pages=args.max_pages,
        )
    except Exception as error:
        # Do not echo SDK errors: they can contain document paths or identifiers.
        print(f'sample failed: {type(error).__name__}', file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
