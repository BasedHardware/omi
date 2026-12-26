"""Proof that a page of a partial recording waited for us, not for its owner.

Two facts must hold for more than 72 h up to the moment of the charge: this very sound was stored here, and the owner
had minutes left. Nothing else records the second one, so the coordinator keeps a mark of when it was first seen.
``generation`` names the plan, the support credit and the usage month. Usage only grows within a month, so the same
generation with minutes left now supports continuity between successful polls. A plan that lapsed and came
back looks the same, so the coordinator's own mark must have lasted too, and no unit may have been held for minutes. A plan
change, a new month or a missing fact starts the proof again, and an unproven page is charged as ever. ``verdict`` says why,
so that what the missing proof costs people can be counted.
"""

from collections.abc import Callable
from datetime import datetime, timezone
import logging

from config.record_partial import INVENTORY_POLL_SECONDS, minutes_unbroken
from config.subscription_promo import PROMO_FIELD, effective_promo_subscription_payload
from config.support_credit import FIELD as SUPPORT_CREDIT_FIELD
from database.batch_pipeline_legacy_period import LATE_SECONDS
from utils.batch_pipeline.allowance_hold import generation
from utils.stt_cap_dispatch import funded_allowance
from utils.subscription import TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS

logger = logging.getLogger(__name__)

# Only these answers mean minutes of the plan. A pairing window, a grace or a switched-off check can begin at any time
# without a new generation, so they prove nothing about the time before.
WITHIN_PLAN = frozenset({'plan_within_allowance', 'plan_unlimited'})


def owner_generation(client, uid: str, now: float) -> str:
    fields = ['subscription', PROMO_FIELD, SUPPORT_CREDIT_FIELD]
    snapshot = client.collection('users').document(uid).get(field_paths=fields)
    if not snapshot.exists:
        raise RuntimeError('allowance owner unavailable')
    owner = snapshot.to_dict() or {}
    plan = effective_promo_subscription_payload(
        owner.get('subscription') or {}, owner.get(PROMO_FIELD), now=datetime.fromtimestamp(now, timezone.utc)
    )
    owner['subscription'] = {k: plan[k] for k in ('plan', 'status', 'current_period_end') if k in plan}
    return generation(owner, now)


def minutes_left(client, uid: str, now: float) -> str | None:
    """The owner's current generation while minutes of the plan are left, else None."""
    # Allowance first: a plan bought between the two reads then counts from its own generation, never for the old one.
    reason = funded_allowance(uid, lane='batch').reason
    if reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
        raise RuntimeError('allowance unavailable')
    if reason not in WITHIN_PLAN:
        return None
    return owner_generation(client, uid, now)


def mark_due(mark: dict | None, now: float) -> bool:
    return now - (mark or {}).get('checked_at', 0) >= INVENTORY_POLL_SECONDS


def renew_mark(client, uid: str, mark: dict | None, now: float) -> dict:
    """Keep the mark while the generation lasts. Otherwise begin a new one, if there are minutes left."""
    mark = mark or {}
    try:
        if minutes_unbroken(mark, now) and owner_generation(client, uid, now) == mark['generation']:
            return {**mark, 'checked_at': now, 'proven_at': now}
        current = minutes_left(client, uid, now)
    except Exception as error:
        logger.warning('event=batch_late_part_mark outcome=unavailable exception_type=%s', type(error).__name__)
        return {'checked_at': now}
    result = {'generation': current, 'checked_at': now}
    return {**result, 'since': now, 'proven_at': now} if current else result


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


def page_wait(mark: dict | None, received_at: float | None) -> dict:
    """Both facts for the intake of a page. An unknown one is None."""
    mark = mark or {}
    # An explicit null generation means no minutes. Only an unanswered check can be proved later.
    if 'generation' not in mark and 'checked_at' in mark:
        return {'received_at': received_at, 'unavailable_at': mark['checked_at']}
    return {'received_at': received_at, 'minutes_since': mark.get('since'), 'generation': mark.get('generation')}


def verdict(client, uid: str, intake: dict, jobs: list[dict], parent: Callable[[], dict], now: float) -> str | None:
    """``free``, why late sound is charged all the same, or None for sound that is not late.

    ``jobs`` are the units of the page, ``parent`` reads the coordinator of its recording.
    """
    wait = intake.get('record_partial_wait') or {}
    if not wait.get('received_at'):
        # Sound arrives after it was captured, so what was captured in the last 72 h is new without any record of it.
        captured = max((span['end'] for span in intake.get('record_ranges') or []), default=0)
        if now - captured <= LATE_SECONDS:
            return None
        return 'unknown_arrival' if wait else 'admitted_before'
    if now - wait['received_at'] <= LATE_SECONDS:
        return None
    if any(job.get('allowance_held_at') for job in jobs):
        return 'held_for_minutes'
    if not wait.get('generation') and 'unavailable_at' not in wait:
        return 'no_minutes'
    if wait.get('generation') and now - wait['minutes_since'] <= LATE_SECONDS:
        return 'unproven'
    current = minutes_left(client, uid, now)
    if current is None:
        return 'used_up'
    # A plan can lapse and come back as the very same generation. The coordinator saw that and began a new mark.
    mark = (parent().get('partial_run') or {}).get('minutes') or {}
    if not minutes_unbroken(mark, now) or now - mark['since'] <= LATE_SECONDS or mark['generation'] != current:
        return 'unproven'
    if 'unavailable_at' in wait:
        return 'free' if mark['since'] > wait['unavailable_at'] else 'unproven'
    return 'free' if wait['generation'] == current else 'unproven'
