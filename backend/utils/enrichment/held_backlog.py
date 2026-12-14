"""Transactional reservation for the paid held-backlog summary pilot."""

import logging
import os
import re
import time

from config.held_backlog import candidate, finite_number
from config.plan_catalog import PAID_PLAN_IDS
from database import users as users_db
from database.read_boundary import MalformedDocError
from models.finalization_owner import python_owns_finalization
from utils.conversations.summary_delivery import present
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)


def _paid_through(uid: str, *, firestore_client, transaction) -> float | None:
    """A malformed plan parks the row. Transient failures abort the claim transaction."""
    try:
        subscription, _ = users_db.get_existing_user_subscription_and_fields(
            uid, (), firestore_client=firestore_client, transaction=transaction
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
        return None
    if subscription is None or 'status' not in getattr(subscription, 'model_fields_set', {'status'}):
        return None
    plan = getattr(subscription.plan, 'value', subscription.plan)
    # Match get_user_valid_subscription: an active status cannot extend a paid period.
    end = subscription.current_period_end
    return end if plan in PAID_PLAN_IDS and finite_number(end) else None


PILOT_CAP_MICRO_USD = 20_000_000
PILOT_COLLECTION = 'held_summary_pilot'
PILOT_ID = 'paid_legacy_v1'


def reserve(row: dict, client, transaction, *, now: float) -> bool:
    """Last read in the privacy-fenced claim. Charge one whole attempt, including nested retries.

    Release must provision the singleton once, after bounding overhead and the most expensive
    route on this build. Never initialize, rotate, reset or refund it from a worker.
    """
    if transaction is None or not candidate(row):
        return False
    uid, cid = row['uid'], row['conversation_id']
    sha = os.getenv('OMI_BACKEND_RELEASE_SHA', '')
    if not re.fullmatch('[a-f0-9]{40}', sha):
        return False
    ref = client.collection(PILOT_COLLECTION).document(PILOT_ID)
    budget = ref.get(transaction=transaction).to_dict() or {}
    overhead, reserved, charge = (
        budget.get(key) for key in ('overhead_micro_usd', 'reserved_micro_usd', 'dispatch_micro_usd')
    )
    expires = budget.get('expires_at')
    proof = budget.get('proof_sha256')
    if (
        budget.get('enabled') is not True
        or budget.get('release_sha') != sha
        or budget.get('route') != 'legacy_enrichment_v1'
        or not isinstance(proof, str)
        or not re.fullmatch('[a-f0-9]{64}', proof)
        or not finite_number(expires)
        or expires <= now
        or type(overhead) is not int
        or type(reserved) is not int
        or type(charge) is not int
        or min(overhead, charge) <= 0
        or reserved < 0
        or overhead + reserved + charge > PILOT_CAP_MICRO_USD
    ):
        return False
    paid_through = _paid_through(uid, firestore_client=client, transaction=transaction)
    if paid_through is None or paid_through < now:
        return False

    source = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .document(cid)
        .get(
            transaction=transaction,
            field_paths=[
                'recording',
                'deleted',
                'is_deleted',
                'is_locked',
                'discarded',
                'sync_merged_into',
                'finalization_engine',
                'finalization_owner_epoch',
                'go_finalization_custody',
                'structured.overview',
                'structured.sections',
            ],
        )
    )
    data = source.to_dict() or {}
    if (
        not source.exists
        or not python_owns_finalization(data)
        or any(
            data.get(key)
            for key in (
                'recording',
                'deleted',
                'is_deleted',
                'is_locked',
                'discarded',
                'sync_merged_into',
                'go_finalization_custody',
            )
        )
        or present(data.get('structured'))
    ):
        return False
    # A slow plan or source read must not admit an expired attempt.
    checked_at = time.time()
    if checked_at >= expires or checked_at > paid_through:
        return False
    transaction.update(ref, {'reserved_micro_usd': reserved + charge})
    return True
