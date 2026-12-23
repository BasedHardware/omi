"""Original-upload metrics with closed labels; no customer identifiers or storage calls."""

import math

from prometheus_client import Counter, Histogram

from utils.batch_pipeline.contracts import TAIL_PRIORITY_ARMS

from config.request_clock import (
    MAX_UPLOAD_AGE_MS,
    CLASSES,
    bounded_app_platform,
    bounded_class,
    bounded_hold_state,
    recovered_label,
)

CREATED = Counter('omi_batch_pipeline_created_units_total', 'First durable unit admissions', ['entitlement'])
ORPHANED_RECEIPTS = Counter(
    'omi_batch_orphaned_receipts_total',
    'Repeat batch uploads with no durable intake, by erasure check outcome',
    ['outcome'],
)
INTAKE_SILENCE_DROPS = Counter(
    'omi_batch_pipeline_intake_silence_drops_total',
    'New batch units settled as strict silence at intake without provider or GPU admission',
)
DELIVERED = Histogram(
    'omi_batch_pipeline_upload_to_transcript_seconds',
    'Original upload to authoritative transcript publication by timing origin',
    ['entitlement', 'hold_state', 'recovered', 'app_platform', 'timing_origin'],
    buckets=(1, 5, 15, 30, 60, 120, 300, 360, 600, 900, 1800, 3600, 7200, 14400, 86400),
)
FRESH_JOURNAL_DELIVERED = Histogram(
    'omi_batch_pipeline_fresh_journal_seal_to_transcript_seconds',
    'Fresh mobile batch journal seal to durable transcript publication per original',
    buckets=(5, 15, 30, 60, 120, 300, 900, 1800, 3600, 21600, 86400),
)
INTER_UPLOAD_GAP = Histogram(
    'omi_batch_pipeline_inter_upload_gap_seconds',
    'Request-arrival gaps between accepted originals on the same coalescing owner/session/key; '
    'excludes bypasses, replays, invalid clocks and terminal right-censored pauses',
    ['entitlement', 'freshness', 'boundary'],
    buckets=(1, 5, 10, 20, 30, 45, 55, 60, 65, 70, 75, 90, 120, 180, 240, 300, 600, 1800, 7200, 86400),
)
PRIORITY_ASSIGNED = Counter(
    'omi_batch_pipeline_sync_priority_assigned_total',
    'First durable sync GPU priority assignments, including allowance-parked units',
    ['rule', 'priority'],
)
TAIL_PRIORITY_CANDIDATES = Counter(
    'omi_batch_pipeline_sync_tail_priority_candidates_total',
    'First durable sync GPU units eligible for tail promotion, by admission arm',
    ['arm'],
)
# SCA-6161 trial telemetry: a full batch unit's completion, observed where the terminal
# projection state is first applied after durable completion. Acceptances (HTTP 202) stay
# in CREATED/DELIVERED and are never mixed into this count. Labels are closed enums; the
# completing Cloud Run revision comes from the collector's scrape target, not a metric label.
FULL_COMPLETIONS = Counter(
    'omi_batch_pipeline_full_completions_total',
    'First applied terminal projection acknowledgment per durably completed batch unit',
    ['unit', 'outcome'],
)
COLLECTORS = (
    CREATED,
    ORPHANED_RECEIPTS,
    INTAKE_SILENCE_DROPS,
    DELIVERED,
    FRESH_JOURNAL_DELIVERED,
    INTER_UPLOAD_GAP,
    PRIORITY_ASSIGNED,
    TAIL_PRIORITY_CANDIDATES,
    FULL_COMPLETIONS,
)
for _unit in ('single', 'multipart'):
    for _outcome in ('text', 'silence'):
        FULL_COMPLETIONS.labels(_unit, _outcome)
for _priority in ('fresh', 'recent', 'deep'):
    PRIORITY_ASSIGNED.labels('lane_start', _priority)
PRIORITY_ASSIGNED.labels('unit_end', 'fresh')
for _arm in TAIL_PRIORITY_ARMS:
    TAIL_PRIORITY_CANDIDATES.labels(_arm)
for _class in sorted(CLASSES):
    CREATED.labels(_class)
    DELIVERED.labels(_class, 'unknown', 'false', 'unknown', '')
    for _freshness in ('fresh', 'backlog'):
        for _boundary in ('within_group', 'between_groups'):
            INTER_UPLOAD_GAP.labels(_class, _freshness, _boundary)


def observe_delivery(row, now, *, published_at=None):
    """Called only after a first authoritative non-deletion completion commits."""
    arrived = row.get('upload_arrived_at')
    if type(arrived) in (int, float) and math.isfinite(arrived) and 0 <= arrived <= now:
        platform = bounded_app_platform(row.get('upload_app_platform'))
        state = bounded_hold_state(row.get('upload_hold_state'))
        labels = (
            bounded_class(row.get('upload_entitlement')),
            state,
            recovered_label(row.get('upload_recovered')),
            platform,
        )
        DELIVERED.labels(*labels, '').observe(now - arrived)
        age = row.get('upload_wal_seal_age_ms')
        if (
            platform == 'ios'
            and state != 'unknown'
            and type(age) is int
            and 0 <= age <= MAX_UPLOAD_AGE_MS
            and published_at is not None
            and math.isfinite(published_at)
            and published_at >= arrived
        ):
            DELIVERED.labels(*labels, 'wal_seal').observe(age / 1000 + (published_at - arrived))
        fresh_age = row.get('upload_fresh_journal_seal_age_ms')
        if (
            type(fresh_age) is int
            and 0 <= fresh_age <= MAX_UPLOAD_AGE_MS
            and published_at is not None
            and math.isfinite(published_at)
            and published_at >= arrived
        ):
            FRESH_JOURNAL_DELIVERED.observe(fresh_age / 1000 + (published_at - arrived))


def inter_upload_gap(member, predecessors):
    """Already-read compatible originals only; never bridge an unknown clock."""
    clocks = [row.get('upload_arrived_at') for row in [*predecessors, member]]
    if len(clocks) < 2 or any(
        type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp < 0 for stamp in clocks
    ):
        return None
    gap = clocks[-1] - max(clocks[:-1])
    return gap if gap > 0 else None  # Concurrent/reordered arrivals cannot invent cadence.


def observe_gap(member, gap, boundary):
    if gap is not None:
        freshness = (
            'backlog'
            if member.get('lane') == 'backfill' or (member.get('item') or {}).get('priority', 0) != 0
            else 'fresh'
        )
        INTER_UPLOAD_GAP.labels(bounded_class(member.get('upload_entitlement')), freshness, boundary).observe(gap)


def observe_completion(original, members, *, merged, changed, result, now, published_at=None):
    if result is None or result.get('reason_code') == 'source_deleted':
        return
    for member in members:
        # Members are ONLY the original receipts this transaction first completed.
        observe_delivery(member, now, published_at=published_at)
    if changed and not merged:
        observe_delivery(original, now, published_at=published_at)


def observe_full_completion(binding, result) -> None:
    """One unit-level sample at its first applied terminal projection acknowledgment."""
    if result is None or result.get('reason_code') == 'source_deleted':
        return
    unit = 'multipart' if len(binding.segment_ids) > 1 else 'single'
    outcome = 'silence' if result.get('outcome') == 'expected_silence' else 'text'
    FULL_COMPLETIONS.labels(unit, outcome).inc()
