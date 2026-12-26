"""Only a complete first settlement can waive a late partial-recording page."""

from datetime import datetime, timedelta, timezone
import logging
import math

from config.plan_catalog import allocation_limit
from database import monthly_usage_totals
from database.batch_pipeline_legacy_period import LATE_SECONDS

logger = logging.getLogger(__name__)
# Firestore ends a transaction after 270 s. Leave the whole lifetime plus 30 s from its server read.
COMMIT_MARGIN_SECONDS = 300
PROOF_READ_SECONDS = 1


class ProofLost(Exception):
    """Restart the completion once without optional reads or a waiver."""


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
    if not isinstance(wait, dict):
        return 'unproven'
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
        snapshot = ref.get(
            field_paths=['subscription', 'stripe_customer_id', 'paid_term_since'],
            transaction=transaction,
            retry=None,
            timeout=PROOF_READ_SECONDS,
        )
        owner = snapshot.to_dict() or {}
        sub = owner.get('subscription') or {}
        plan = sub.get('plan')
        if (
            plan != 'plus'
            or not (sub.get('paid_term_customer') or '').startswith('cus_')
            or sub['paid_term_customer'] != owner.get('stripe_customer_id')
            or sub.get('status') != 'active'
            or sub.get('prepaid')
            or not (sub.get('stripe_subscription_id') or '').startswith('sub_')
            or sub.get('provider')
        ):
            return 'no_minutes'
        # A fast worker must never make sound older or a slow one extend a term.
        clock = snapshot.read_time if transaction is not None else datetime.fromtimestamp(now, timezone.utc)
        start = clock.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = (start + timedelta(days=32)).replace(day=1)
        deadline = max(now, clock.timestamp()) + COMMIT_MARGIN_SECONDS
        if (
            clock.timestamp() - received <= LATE_SECONDS
            or start.timestamp() > received
            or not 0 < sub['current_period_start'] <= received
            or deadline >= end.timestamp()
            or not deadline < sub['current_period_end'] <= sub['current_period_start'] + 31 * 86400
            or not 0 < owner['paid_term_since'].timestamp() <= received
        ):
            return 'unproven'
        # Corrections invalidate the total. Until its next rebuild it only increases.
        data = (
            monthly_usage_totals.month_ref(ref, clock)
            .get(transaction=transaction, retry=None, timeout=PROOF_READ_SECONDS)
            .to_dict()
        )
        used = monthly_usage_totals.verified_transcription_seconds(data, clock)
        if not 0 < data['rebuilt_at'].timestamp() <= received:
            return 'unproven'
        return 'used_up' if used >= allocation_limit(plan, 'transcription') else 'free'
    except Exception as error:
        logger.warning('event=batch_late_part_proof outcome=unavailable exception_type=%s', type(error).__name__)
        return 'unproven'


def recheck(client, binding, intake_ref, jobs, ledger, now, transaction):
    try:
        intake = intake_ref.get(transaction=transaction, retry=None, timeout=PROOF_READ_SECONDS).to_dict() or {}
        if verdict(client, binding, intake, jobs, ledger, now, transaction=transaction) == 'free':
            return
    except Exception as error:
        logger.warning('event=batch_late_part_proof outcome=unavailable exception_type=%s', type(error).__name__)
    raise ProofLost
