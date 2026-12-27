"""Rotating discovery of existing durable choices and unfinished live sources.

No intent is manufactured here. A cursor advances even past blocked owners so
repeated bounded pages eventually cover every pre-existing obligation.
"""

from datetime import datetime
from typing import Any
import os

from google.cloud import firestore
from database._client import get_data_plane_firestore_client as get_firestore_client

PAGE = 5
# The held population spans millions of rows; fleet aggregations need a budget
# larger than a per-document RPC (a fleet count alone measured ~12 s in prod).
SNAPSHOT_RPC_TIMEOUT_SECONDS = 60.0
# Gauge population. Not the rotating sweep page: the scheduler snapshot counts these.
PENDING_STATES = ('held', 'staging', 'sealing', 'retained')
KINDS = {
    'choices': ('processing_backlog', 'processing'),
    'staging': ('stt_cap_holds', ['staging', 'sealing']),
    'cleanup': ('stt_cap_holds', True),
    # Batch hand-offs keep their audio until batch projects it (same `state` group index).
    'handoff': ('stt_cap_holds', ['batch_admitted', 'completed']),
}
# Hand-offs arrive at held-recovery volume (~6.6k/day measured 11-01); 5 per 2-minute sweep is 3.6k/day.
HANDOFF_PAGE = 50


def _snapshot_timeout(timeout: float | None) -> float:
    if timeout is not None:
        return timeout
    try:
        configured = float(os.getenv('CAP_HOLD_FLEET_SNAPSHOT_TIMEOUT_SECONDS', '') or SNAPSHOT_RPC_TIMEOUT_SECONDS)
    except ValueError:
        configured = SNAPSHOT_RPC_TIMEOUT_SECONDS
    return max(1.0, min(configured, 300.0))


def page(kind: str, *, after: str | None = None, firestore_client=None, limit: int | None = None):
    client = firestore_client or get_firestore_client()
    collection, state = KINDS[kind]
    field = 'staging_cleanup' if kind == 'cleanup' else 'state'
    query = client.collection_group(collection).where(
        filter=firestore.FieldFilter(field, 'in' if isinstance(state, list) else '==', state)
    )
    query = query.order_by('__name__')
    if after:
        query = query.start_after({'__name__': client.document(after)})
    return list(query.limit(limit or PAGE).stream(timeout=10))


def discover(kind: str, *, limit: int | None = None):
    size = limit or PAGE
    client = get_firestore_client()
    cursor = client.collection('cap_hold_redrive').document(kind)
    after = (cursor.get(timeout=10).to_dict() or {}).get('after')
    rows = page(kind, after=after, firestore_client=client, limit=size)
    # Advance BEFORE awaited work. A killed sweep may revisit this owner on the
    # next rotation; it cannot pin discovery forever on a poison first page.
    cursor.set({'after': rows[-1].reference.path if len(rows) == size else None}, timeout=10)
    return rows


def choices_cursor(firestore_client=None) -> str | None:
    """Where the paid-first choices probe resumes. Module-level so the read probe
    attributes the get to this function rather than to a comprehension."""
    client = firestore_client or get_firestore_client()
    stored = client.collection('cap_hold_redrive').document('choices').get(timeout=10).to_dict() or {}
    after = stored.get('after')
    return after if isinstance(after, str) else None


def set_choices_cursor(after: str | None, firestore_client=None) -> None:
    """Advance the rotation. Called after the probe classifies its page and
    before any awaited worker run, so a killed sweep cannot pin the probe on a
    poison page. ``None`` restarts at the first row."""
    client = firestore_client or get_firestore_client()
    client.collection('cap_hold_redrive').document('choices').set({'after': after}, timeout=10)


def _aggregation_map(results) -> dict:
    if not results:
        return {}
    row = results[0]
    if not isinstance(row, (list, tuple)):
        row = [row]
    values = {}
    for item in row:
        alias = getattr(item, 'alias', None)
        if alias:
            values[alias] = item.value
    return values


def _nonnegative(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError('invalid held-content aggregation')
    return float(value)


def fleet_snapshot(firestore_client=None, timeout: float | None = None) -> dict:
    """Authoritative aged-hold reading for one redrive cadence.

    One oldest ``limit(1)`` over dated holds, one ``limit(1)`` existence probe
    only when no dated hold exists, and one backlog sum. The fleet counts that
    used to be here scanned about 18.9k index pages per attempt; the census
    stock ``omi_batch_pipeline_census_state_units{machine="cap_hold"}`` is the
    pending count now (ruling: reuse the census COUNT).

    ``has_pending`` separates "no pending holds" from "pending holds with no
    positive listed_at", which the age gauge reports as the -1 sentinel. The
    scheduler sweep is the only caller. An empty population is a real zero, not
    a missing sample. ``timeout`` bounds each RPC; the default is
    env-configurable because a fleet aggregation outruns a per-document budget.
    """
    client = firestore_client or get_firestore_client()
    budget = _snapshot_timeout(timeout)
    pending = list(PENDING_STATES)
    dated = (
        client.collection_group('stt_cap_holds')
        .where(filter=firestore.FieldFilter('state', 'in', pending))
        .where(filter=firestore.FieldFilter('listed_at', '>', 0))
    )
    oldest_rows = list(dated.order_by('listed_at').limit(1).stream(timeout=budget))
    oldest = None
    if oldest_rows:
        listed = (oldest_rows[0].to_dict() or {}).get('listed_at')
        if not isinstance(listed, bool) and isinstance(listed, (int, float)) and listed > 0:
            oldest = float(listed)
    has_pending = bool(oldest_rows)
    if not has_pending:
        # One read asks only whether any pending hold exists at all, so an
        # undated population still reports the age sentinel instead of zero.
        probe = (
            client.collection_group('stt_cap_holds')
            .where(filter=firestore.FieldFilter('state', 'in', pending))
            .limit(1)
            .stream(timeout=budget)
        )
        has_pending = any(True for _ in probe)
    backlog = _aggregation_map(
        client.collection_group('processing_backlog')
        .where(filter=firestore.FieldFilter('state', '==', 'processing'))
        .sum('count', alias='items')
        .get(timeout=budget)
    )
    return {
        'oldest_listed_at': oldest,
        'has_pending': has_pending,
        'backlog_items': int(_nonnegative(backlog['items'])),
    }


def retained_page(
    before: datetime, *, after: dict | None = None, limit: int = 800, firestore_client: Any = None
) -> list[Any]:
    """Only dated, terminal sources. The cursor survives erasure of its last row."""
    client = firestore_client or get_firestore_client()
    query = client.collection_group('stt_cap_holds').where(filter=firestore.FieldFilter('retained_at', '<=', before))
    query = query.select(
        [
            'state',
            'retained_at',
            'retention_reason',
            'retain_audio',
            'cleanup_pending',
            'failed_reconciliation',
            'retained_conversation_ids',
            'retained_segments',
            'retained_links_complete',
            'retained_link_pending',
            'retained_link_non_unique',
            'retained_link_receipt',
            'retained_link_attempts',
            'retained_link_day',
            'batch_job_id',
            'whole_audio_job',
            'whole_audio_segments',
            'text_coverage',
            'source_slice',
            'audio_parts',
        ]
    )
    query = query.order_by('retained_at').order_by('__name__')
    if after:
        query = query.start_after({'retained_at': after['at'], '__name__': client.document(after['path'])})
    return list(query.limit(limit).stream(timeout=10))
