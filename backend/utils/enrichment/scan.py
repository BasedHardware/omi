"""Bounded enrichment pull queries and watchdog checkpoints."""

from collections.abc import Iterator
import logging
import math
from typing import Any

from google.api_core.exceptions import AlreadyExists, FailedPrecondition, NotFound
from google.cloud import firestore
from utils.enrichment.row_cas import COLLECTION, Row
from utils.lifecycle_metrics import PhaseMetrics

logger = logging.getLogger(__name__)

METRICS = PhaseMetrics('omi_enrichment_obligation', ['lane'])
REPAIR_METRICS = PhaseMetrics('omi_enrichment_summary_repair', ['lane'])


def observe(client, now):
    from database.lifecycle_metrics_queries import enrichment, enrichment_summary_repair

    METRICS.refresh(now, lambda: enrichment(client, now))
    REPAIR_METRICS.refresh(now, lambda: enrichment_summary_repair(client))


def begin(client: Any, collection: str) -> tuple[Any, dict[str, Any] | None]:
    snapshot = client.collection('sync_reprocess_scan').document('cursor').get()
    value = snapshot.to_dict() or {}
    due, document_id = value.get('due_at'), value.get('document_id')
    cursor = None
    if (
        isinstance(due, (int, float))
        and not isinstance(due, bool)
        and math.isfinite(due)
        and isinstance(document_id, str)
        and len(document_id) == 64
        and '/' not in document_id
    ):
        cursor = {'due_at': due, '__name__': client.collection(collection).document(document_id)}
    return snapshot, cursor


def finish(previous: Any, last: Any, exhausted: bool) -> None:
    if last is None and not exhausted:
        return
    value = (
        {'due_at': None, 'document_id': None}
        if exhausted
        else {
            'due_at': last.to_dict()['due_at'],
            'document_id': last.id,
        }
    )
    try:
        if previous.exists:
            previous.reference.update(value, option=firestore.LastUpdateOption(previous.update_time))
        else:
            previous.reference.create(value)
    except (AlreadyExists, FailedPrecondition, NotFound):
        # Another replica advanced the shared pass. Per-row CAS still owns all
        # wake repairs; a lost cursor race may repeat reads, never skip custody.
        pass


def due_rows(*, now: float, limit: int, client: Any) -> Iterator[tuple[str, Row]]:
    """Stream candidates for a pull of up to ``limit`` claims, including room for retired rows."""
    if limit <= 0:
        return
    query = client.collection(COLLECTION).where('due_at', '<=', now).order_by('due_at').order_by('__name__')
    # Keep the usual first read small. As in sweep(), bound discovery to
    # ten pages. Limit transactions separately to four per claim plus one
    # extra page for candidates retired by claim_key.
    size = min(100, 4 * limit)
    seen: set[str] = set()
    for _ in range(10):
        page = list(query.limit(size).stream())
        candidates = []
        missing_tokens = 0
        for snapshot in page:
            row = snapshot.to_dict() or {}
            if snapshot.id in seen or row.get('dormant') or not row.get('lease_until', 0) <= now:
                continue
            if not row.get('task_token'):
                missing_tokens += 1
                continue
            candidates.append((snapshot.id, row))
        if missing_tokens:
            logger.warning('event=enrichment_pull reason=missing_task_token skipped=%d', missing_tokens)
        for row_id, row in candidates:
            seen.add(row_id)
            yield row_id, row
            if len(seen) >= 4 * limit + 100:
                return
        if len(page) < size:
            return
        query = query.start_after(page[-1])
        size = 100
