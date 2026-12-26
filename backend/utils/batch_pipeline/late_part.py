"""Only a complete first settlement can waive a late partial-recording page."""

from datetime import datetime, timezone
import logging
import math

from config.plan_catalog import PAID_PLAN_IDS, allocation_limit
from database import monthly_usage_totals
from database.batch_pipeline_legacy_period import LATE_SECONDS

logger = logging.getLogger(__name__)


def received_times(chunks: list[dict]) -> dict:
    """When each stored object was created, on the storage server's clock. A copy made later only looks newer."""
    received: dict = {}
    for chunk in chunks:
        created = chunk.get('raw_created_at') or chunk.get('created_at')
        if created:
            key = chunk['path'], str(chunk['generation'])
            received[key] = max(created, received.get(key, 0))
    return received


def newest_received(units: list, received: dict) -> float | None:
    """When the last sound of these units arrived. None if it is unknown for any of them."""
    newest = 0.0
    for _, _, refs in units:
        for ref in refs:
            created = received.get((ref.get('path'), str(ref.get('generation'))))
            if not created:
                return None
            newest = max(newest, created)
    return newest or None


def verdict(client, binding, intake, jobs, ledger, now, *, transaction=None):
    """Prove the whole wait from receipt to settlement within a single paid term and UTC month."""
    wait = intake.get('record_partial_wait') or {}
    received = wait.get('received_at')
    if type(received) not in (float, int) or not math.isfinite(received) or received <= 0:
        captured = max((span['end'] for span in intake.get('record_ranges') or []), default=0)
        if now - captured <= LATE_SECONDS:
            return None
        return 'unknown_arrival' if wait else 'admitted_before'
    if now - received <= LATE_SECONDS:
        return None
    if any('allowance_held_at' in job for job in jobs):
        return 'held_for_minutes'
    if (
        len(jobs) != len(binding.segment_ids)
        or not all(jobs)
        or ledger.get('status') != 'processing'
        or ledger.get('usage_committed_at') is not None
        or not intake.get('record_partial_parent')
    ):
        return 'unproven'
    try:
        ref = client.collection('users').document(binding.owner_id)
        snapshot = ref.get(field_paths=['subscription', 'paid_term_since'], transaction=transaction)
        owner = snapshot.to_dict() or {}
        sub = owner.get('subscription') or {}
        plan = sub.get('plan')
        if (
            plan not in PAID_PLAN_IDS
            or sub.get('status') != 'active'
            or sub.get('prepaid')
            or not (sub.get('stripe_subscription_id') or '').startswith('sub_')
            or sub.get('provider')
        ):
            return 'no_minutes'
        # A fast worker must never make sound older or a slow one extend a term.
        clock = snapshot.read_time if transaction is not None else datetime.fromtimestamp(now, timezone.utc)
        start = clock.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if (
            clock.timestamp() - received <= LATE_SECONDS
            or start.timestamp() > received
            or not 0 < sub['current_period_start'] <= received
            or not sub['current_period_end'] > max(now, clock.timestamp())
            or not 0 < owner['paid_term_since'].timestamp() <= received
        ):
            return 'unproven'
        limit = allocation_limit(plan, 'transcription')
        if limit is not None:
            # Every overwrite invalidates the total atomically. Until its next rebuild it only increases.
            data = monthly_usage_totals.month_ref(ref, clock).get(transaction=transaction).to_dict()
            used = monthly_usage_totals.verified_transcription_seconds(data, clock)
            if not 0 < data['rebuilt_at'].timestamp() <= received:
                return 'unproven'
            if used >= limit:
                return 'used_up'
        return 'free'
    except Exception as error:
        logger.warning('event=batch_late_part_proof outcome=unavailable exception_type=%s', type(error).__name__)
        return 'unproven'
