"""Settle a paid owner's upload that has a parked piece, so its finished pieces are listed (SCA-6641).

A parked piece stays parked for good, so it is never scanned again and again. Three events settle it:
the piece is parked (one walk in parking order, whose durable cursor also drains the backlog), a sibling
finishes afterwards, or the owner becomes paid. A free owner, a trial or a failed plan lookup leaves the
upload and its charge untouched.
"""

import logging

from google.api_core.exceptions import GoogleAPICallError, RetryError

from database.batch_pipeline_projection_protocol import normalized_binding
from database.batch_pipeline_quarantine_recovery import (
    checkpoint_recovery_walk,
    parked_language_candidates,
    parked_since,
    recovery_walk_cursor,
)
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline import upload_entitlement
from utils.sync.stage import current_stage

logger = logging.getLogger(__name__)

CURSOR = 'projection_parked_settle'
PAGE = 128
# Parks are stamped with their recovery pass's start, so the walk stays this far behind the newest.
LAG_SECONDS = 3600
OWNER_PAGE = 64
OWNER_PAGES = 8


def _attempt_reads(binding) -> int:
    return max(16, 5 * len(binding.segment_ids) + 7)


def settle_upload(projector, binding, plans: dict | None = None) -> int:
    """One partial attempt for a paid owner; returns the reads to account. ``plans`` shares lookups."""
    plans = {} if plans is None else plans
    reads = 0
    if binding.owner_id not in plans:
        plans[binding.owner_id] = upload_entitlement.classify(binding.owner_id)
        reads += 1
    if plans[binding.owner_id] != 'paid':
        return reads
    projector.complete_held(binding)
    return reads + _attempt_reads(binding)


def settle_newly_parked(projector) -> dict[str, int]:
    """One page of pieces parked since the last call. An idle call is one cursor read and an empty query."""
    store = projector.store.store
    cursor = recovery_walk_cursor(store, CURSOR)
    after = cursor.get('after')
    rows = parked_since(store.client, store.namespace, PAGE, after=after, before=projector.clock() - LAG_SECONDS)
    counts = {'units': len(rows), 'error': 0, 'reads': 1 + len(rows)}
    plans: dict[str, str] = {}
    seen = set()
    for segment_id, job in rows:
        try:
            if job.get('state') == 'quarantine_parked':
                binding = normalized_binding(job['projection_binding'])
                if (binding.owner_id, binding.content_id) not in seen:
                    seen.add((binding.owner_id, binding.content_id))
                    counts['reads'] += settle_upload(projector, binding, plans)
        except (GoogleAPICallError, RetryError) as error:
            # The store is failing, not this row: stop before it and take it again next time.
            counts['error'] += 1
            logger.warning('event=batch_parked_settle outcome=retry exception_type=%s', type(error).__name__)
            break
        except Exception as error:
            counts['error'] += 1
            logger.warning('event=batch_parked_settle outcome=skipped exception_type=%s', type(error).__name__)
        after = {'at': job['quarantine_parked_at'], 'id': segment_id}
    if after != cursor.get('after'):
        checkpoint_recovery_walk(store, cursor, after, CURSOR)
    if rows:
        logger.info(
            'event=batch_parked_settle outcome=page units=%d error=%d reads=%d',
            counts['units'],
            counts['error'],
            counts['reads'],
        )
    return counts


def settle_owner(uid: str) -> None:
    """A newly paid owner's parked uploads. Background and best effort: billing never depends on it."""
    from utils.batch_pipeline.projection import Projector

    try:
        if upload_entitlement.classify(uid) != 'paid':
            return
        projector = Projector(FirestoreStore(f'batch_pipeline_{current_stage()}'), None)
        store = projector.store.store
        plans = {uid: 'paid'}
        seen = set()
        after = None
        for _ in range(OWNER_PAGES):
            page = parked_language_candidates(store.client, store.namespace, uid, OWNER_PAGE, after_id=after)
            for segment_id, _owner in page:
                job = projector.store.ref('jobs', segment_id).get().to_dict() or {}
                if not job.get('projection_binding'):
                    continue
                binding = normalized_binding(job['projection_binding'])
                if binding.content_id not in seen:
                    seen.add(binding.content_id)
                    settle_upload(projector, binding, plans)
            if not page:
                return
            after = page[-1][0]
    except Exception as error:
        logger.warning('event=batch_parked_settle outcome=owner_failed exception_type=%s', type(error).__name__)
