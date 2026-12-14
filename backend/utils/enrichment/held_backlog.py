"""Prepaid spend for first summaries of newly created held legacy conversations.

The privacy-fenced claim transaction is the only admission authority. Its last reads recheck the plan and
the source, then charge one whole attempt (``ATTEMPT_MICRO_USD``) from prepaid credit in the same commit as
the lease, the pattern ``utils/batch_pipeline/backlog_release.spend`` uses. A worker spends from one of a
few credit shards and touches the campaign document only to move a block of the ceiling into a shard, so no
document takes a write per attempt once the ceiling is large enough for more than one shard. Nothing pins a
build: a deploy keeps spending the same credit. A charge is never refunded.

Campaign ``held_summary_credits/paid_legacy_v1`` holds exactly ``enabled`` (bool),
``ceiling_micro_usd``, ``overhead_micro_usd`` and ``debited_micro_usd`` (ints). Release creates it with
``debited_micro_usd=0``. Raising the ceiling is the only change needed to spend more. A missing or malformed
campaign admits nothing. Workers only ever raise ``debited_micro_usd``.
"""

import dataclasses
import logging
import random
import time
from typing import Callable

from prometheus_client import Counter

from config.held_backlog import (
    ATTEMPT_MICRO_USD,
    MAX_CHARGED_ATTEMPTS,
    MAX_DURATION_SECONDS,
    PRICED_ROUTE,
    candidate,
    finite_number,
)
from config.plan_catalog import PAID_PLAN_IDS
from database import users as users_db
from database.read_boundary import MalformedDocError
from models.finalization_owner import python_owns_finalization
from utils.conversations.summary_delivery import EMPTY_BLOCKED_REASONS, present
from utils.llm.model_config import get_model_config
from utils.observability.fallback import record_fallback
from utils.sync import bridge_pending

logger = logging.getLogger(__name__)

COLLECTION = 'held_summary_credits'
CAMPAIGN_ID = 'paid_legacy_v1'
CAMPAIGN_FIELDS = frozenset({'enabled', 'ceiling_micro_usd', 'overhead_micro_usd', 'debited_micro_usd'})
SHARDS = tuple(f'{CAMPAIGN_ID}-prepaid-{index:02d}' for index in range(16))
BLOCK_ATTEMPTS = 8  # One refill funds this many attempts in one shard.
ATTEMPTS_PER_SHARD_MIN = 256  # A pilot below this keeps one exact shard, so no credit is stranded.
# Charges for the current conversation revision; stored on the outbox row with the claim.
CHARGES_FIELD = 'held_summary_charges'

OUTCOMES = Counter(
    'omi_held_backlog_summary_total',
    'Held-backlog first summaries by outcome: eligible, admitted, denied, duplicate, persisted, discarded, failed',
    ['outcome', 'reason'],
)
CHARGED = Counter('omi_held_backlog_summary_charged_micro_usd_total', 'Prepaid held-backlog charges committed')
OUTCOME_LABELS = frozenset({'eligible', 'admitted', 'denied', 'duplicate', 'persisted', 'discarded', 'failed'})
DENIALS = frozenset(
    {'plan', 'byok', 'source', 'too_long', 'unpriced', 'attempts', 'unconfigured', 'exhausted', 'corrupt'}
)


def _bounded_outcome(outcome: str) -> str:
    return outcome if outcome in OUTCOME_LABELS else 'other'


def _bounded_reason(reason: str) -> str:
    return '' if not reason else (reason if reason in DENIALS else 'other')


@dataclasses.dataclass(frozen=True)
class Grant:
    """One committed charge. Only a claim that commits this may run a held summary."""

    price_micro_usd: int
    revision: int | None
    attempt: int


def record(outcome: str, reason: str = '') -> None:
    OUTCOMES.labels(outcome=_bounded_outcome(outcome), reason=_bounded_reason(reason)).inc()


def record_claim(result: 'Grant | str | None') -> None:
    """Count the committed claim's decision once, after commit (a retried transaction decides again)."""
    if result is None:
        return
    record('eligible')
    if isinstance(result, Grant):
        record('admitted')
        CHARGED.inc(result.price_micro_usd)
    elif result == 'duplicate':
        record('duplicate')
    else:
        record('denied', result if result in DENIALS else 'other')


def _paid_through(uid: str, *, firestore_client, transaction) -> tuple[float | None, bool]:
    """(paid period end or None, BYOK active). A malformed plan parks; transient failures abort the claim."""
    try:
        subscription, fields = users_db.get_existing_user_subscription_and_fields(
            uid, ('byok',), firestore_client=firestore_client, transaction=transaction
        )
    except MalformedDocError:
        record_fallback(
            component='other',
            from_mode='held_backlog_plan_read',
            to_mode='age_gate',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return None, False
    byok = users_db.is_byok_active(uid, user_data={'byok': fields.get('byok') or {}})
    if subscription is None or 'status' not in getattr(subscription, 'model_fields_set', {'status'}):
        return None, byok
    plan = getattr(subscription.plan, 'value', subscription.plan)
    # Match get_user_valid_subscription: an active status cannot extend a paid period.
    end = subscription.current_period_end
    return (end if plan in PAID_PLAN_IDS and finite_number(end) else None), byok


SOURCE_FIELDS = (
    'recording',
    'v3_derived',
    'deleted',
    'is_deleted',
    'is_locked',
    'discarded',
    'deferred',
    'status',
    'processing_state',
    'client_processing',
    'data_protection_level',
    'user_title',
    'user_overview',
    'summary_completed_at',
    'summary_output_present',
    'summary_blocked_reason',
    'finalization_status',
    'idle_backlog',
    'smart_merge',
    'sync_merged_into',
    'sync_live_target',
    'sync_content_revision',
    'started_at',
    'finished_at',
    'finalization_engine',
    'finalization_owner_epoch',
    'go_finalization_custody',
    bridge_pending.FIELD,
    'structured.overview',
    'structured.sections',
)


def _seconds(value) -> float | None:
    if hasattr(value, 'timestamp'):
        return value.timestamp()
    return value if finite_number(value) else None


def _source_refusal(data: dict) -> str | None:
    """The summary_delivery refusals that apply to a stand-in held conversation, plus this lane's exclusions.

    Its stand-in title is a historical or server minimum, so the provenance and terminal-marker refusals
    do not apply. v3 recordings and derived cards, idle commitments, merge survivors, redirects and live
    owners keep their own summary owner.
    """
    if present(data.get('structured')) or data.get('summary_completed_at') or data.get('summary_output_present'):
        return 'duplicate'
    if (
        not python_owns_finalization(data)
        or data.get('go_finalization_custody')
        or data.get('finalization_status') in {'queued', 'leased', 'blocked_byok'}
        or data.get('status') in {'in_progress', 'merging'}
        or bridge_pending.live_finalization_owns(data)
        or data.get(bridge_pending.FIELD)
    ):
        return 'source'
    if any(
        data.get(key)
        for key in (
            'recording',
            'v3_derived',
            'deleted',
            'is_deleted',
            'is_locked',
            'discarded',
            'deferred',
            'client_processing',
            'idle_backlog',
            'smart_merge',
            'sync_merged_into',
        )
    ):
        return 'source'
    if (
        data.get('processing_state') == 'local_pending'
        or data.get('data_protection_level', 'enhanced') not in {'standard', 'enhanced'}
        or data.get('user_title') is not None
        or data.get('user_overview') is not None
        or data.get('summary_blocked_reason') in EMPTY_BLOCKED_REASONS | {'blocked_byok'}
    ):
        return 'source'
    started, finished = _seconds(data.get('started_at')), _seconds(data.get('finished_at'))
    if started is None or finished is None or not 0 <= finished - started <= MAX_DURATION_SECONDS:
        return 'too_long'
    return None


def _count(row: dict, revision) -> int:
    charges = row.get(CHARGES_FIELD)
    if not isinstance(charges, dict) or charges.get('revision') != revision:
        return 0
    count = charges.get('count')
    return count if type(count) is int and count > 0 else MAX_CHARGED_ATTEMPTS


def _campaign(snapshot) -> dict | None:
    data = snapshot.to_dict() if snapshot.exists else None
    if not isinstance(data, dict) or frozenset(data) != CAMPAIGN_FIELDS or data['enabled'] is not True:
        return None
    amounts = [data[key] for key in ('ceiling_micro_usd', 'overhead_micro_usd', 'debited_micro_usd')]
    if any(type(value) is not int or value < 0 for value in amounts):
        return None
    return data if data['overhead_micro_usd'] + data['debited_micro_usd'] <= data['ceiling_micro_usd'] else None


def _shards(campaign: dict, price: int) -> int:
    capacity = (campaign['ceiling_micro_usd'] - campaign['overhead_micro_usd']) // price
    return max(1, min(len(SHARDS), capacity // ATTEMPTS_PER_SHARD_MIN))


def _spend(client, transaction, price: int, pick: Callable[[int], int]) -> str | None:
    """Charge ``price`` from one shard, refilling it from the campaign ceiling. Reads first, then writes."""
    collection = client.collection(COLLECTION)
    campaign_ref = collection.document(CAMPAIGN_ID)
    campaign = _campaign(campaign_ref.get(transaction=transaction))
    if campaign is None:
        return 'unconfigured'
    shard_ref = collection.document(SHARDS[pick(_shards(campaign, price))])
    snapshot = shard_ref.get(transaction=transaction)
    shard = snapshot.to_dict() if snapshot.exists else {'remaining_micro_usd': 0}
    remaining = shard.get('remaining_micro_usd') if isinstance(shard, dict) and len(shard) == 1 else None
    if type(remaining) is not int or not 0 <= remaining <= campaign['debited_micro_usd']:
        return 'corrupt'
    if remaining < price:
        available = campaign['ceiling_micro_usd'] - campaign['overhead_micro_usd'] - campaign['debited_micro_usd']
        block = min(BLOCK_ATTEMPTS * price, available)
        if remaining + block < price:
            return 'exhausted'
        transaction.update(campaign_ref, {'debited_micro_usd': campaign['debited_micro_usd'] + block})
        remaining += block
    transaction.set(shard_ref, {'remaining_micro_usd': remaining - price})
    return None


def reserve(row: dict, client, transaction, *, now: float, pick=random.randrange) -> 'Grant | str | None':
    """The claim's last reads: plan, source and credit. A ``Grant`` means the charge is staged with the lease.

    Returns None for a row that is not a candidate, else the denial reason. Never refunds, resets or
    creates a campaign.
    """
    if transaction is None or not candidate(row):
        return None
    if get_model_config('conv_structure') != PRICED_ROUTE or get_model_config('conv_discard') != PRICED_ROUTE:
        return 'unpriced'
    uid, cid = row['uid'], row['conversation_id']
    paid_through, byok = _paid_through(uid, firestore_client=client, transaction=transaction)
    if byok:
        return 'byok'  # A BYOK owner's summaries run on keys only their own requests carry.
    if paid_through is None or paid_through < now:
        return 'plan'
    source = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .document(cid)
        .get(transaction=transaction, field_paths=list(SOURCE_FIELDS))
    )
    data = (source.to_dict() or {}) if source.exists else None
    if data is None:
        return 'source'
    refusal = _source_refusal(data)
    if refusal:
        return refusal
    revision = data.get('sync_content_revision')
    attempt = _count(row, revision) + 1
    if attempt > MAX_CHARGED_ATTEMPTS:
        return 'attempts'
    # A slow plan or source read must not admit an attempt past the paid period.
    if time.time() > paid_through:
        return 'plan'
    refused = _spend(client, transaction, ATTEMPT_MICRO_USD, pick)
    if refused:
        return refused
    return Grant(price_micro_usd=ATTEMPT_MICRO_USD, revision=revision, attempt=attempt)


def charge_record(grant: Grant, now: float) -> dict:
    """The row's charge history for this revision; the price is immutable once charged."""
    return {'revision': grant.revision, 'count': grant.attempt, 'price_micro_usd': grant.price_micro_usd, 'at': now}
