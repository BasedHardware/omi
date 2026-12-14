"""Budgeted first summaries for new paid legacy conversations from held speech.

The provider backlog gate releases speech the server held for days or weeks. On the legacy path each
released piece becomes a conversation with a stand-in title, and its enrichment row is parked by the
72 h age gate, so it never gets a summary and Home files it as noise. The experiment nominates a candidate. Only a budgeted claim may bypass the gate.

The marker is durable provenance on the enrichment outbox row, stamped by the projection that
created the conversation from a held result: the result took a backlog gate token
(``backlog_release``), or its transcript sat ready in merge for a day before it committed (a result
queued behind a held head). Appends into an existing conversation are never marked, so a
conversation the owner already saw summarized is not rewritten. v3 recording rows are skipped: they
are hidden and their builder writes the visible notes.
"""

import logging
import math
import os
import re
import time
from typing import Any

from prometheus_client import Counter

from config import reliability_experiments
from config.plan_catalog import PAID_PLAN_IDS
from database import users as users_db
from database.read_boundary import MalformedDocError
from models.finalization_owner import python_owns_finalization
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

FIELD = 'held_backlog_capture'
FLAG = reliability_experiments.HELD_BACKLOG_SUMMARIES_FLAG_KEY
# A ready transcript that waited this long for merge was held by the server, not late from the device.
MERGE_HELD_SECONDS = 24 * 3600

EXEMPT = Counter('omi_enrichment_age_gate_held_backlog_total', 'Held backlog rows the age gate saw', ['outcome'])


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def held(entry: dict, job: dict) -> bool:
    """A committed late result the backlog hold kept: a gate token, or a day ready behind the merge head."""
    if entry.get('late_capture') is not True:
        return False
    if entry.get('backlog_release') is True:
        return True
    ready, committed = job.get('ready_at'), entry.get('committed_at')
    return (
        job.get('fresh_capture') is not True
        and _number(ready)
        and _number(committed)
        and committed - ready >= MERGE_HELD_SECONDS
    )


def created_by(receipt: dict, conversation_id: str) -> bool:
    """The projection receipt created this output conversation (an append never counts)."""
    outputs = receipt.get('size_rollover_outputs')
    if outputs:
        return any(
            output.get('conversation_id') == conversation_id and output.get('created') is True for output in outputs
        )
    return receipt.get('conversation_id') == conversation_id and receipt.get('created') is True


def enabled(uid: str | None) -> bool:
    return bool(uid) and reliability_experiments.enabled(FLAG, uid)


def mark(payload: dict, receipt: dict, session: Any, binding: Any) -> dict:
    """The projection's enrichment payload, with the marker when it created this conversation from a held result."""
    if (
        created_by(receipt, payload['conversation_id'])
        and held(session.entry, session.job)
        and enabled(binding.owner_id)
    ):
        return {**payload, FIELD: True}
    return payload


def paid(uid: str, *, now: float, firestore_client: Any | None = None, transaction=None) -> bool:
    """The commercial subscription is a paid plan that is active or inside a paid period. Promotions never count.

    An unreadable plan keeps the gate (the row parks as before) and is counted.
    """

    try:
        if transaction is None:
            subscription, _ = users_db.get_existing_user_subscription_and_fields_cached(
                uid, (), firestore_client=firestore_client
            )
        else:
            subscription, _ = users_db.get_existing_user_subscription_and_fields(
                uid, (), firestore_client=firestore_client, transaction=transaction
            )
    except Exception as error:
        if transaction is not None and not isinstance(error, MalformedDocError):
            raise  # Preserve contention retries and abort the entire claim on read failure.
        record_fallback(
            component='other',
            from_mode='held_backlog_plan_read',
            to_mode='age_gate',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False
    if subscription is None or 'status' not in getattr(subscription, 'model_fields_set', {'status'}):
        return False
    plan = getattr(subscription.plan, 'value', subscription.plan)
    status = getattr(subscription.status, 'value', subscription.status)
    end = subscription.current_period_end
    return plan in PAID_PLAN_IDS and (status == 'active' or (_number(end) and end >= now))


def recording(row: dict, client) -> bool:
    """The row's conversation is a hidden v3 recording row (its builder owns the visible notes)."""
    if client is None:
        from utils.enrichment import outbox  # outbox imports the age gate, which imports this module

        client = outbox.get_firestore_client()
    snapshot = (
        client.collection('users')
        .document(row['uid'])
        .collection('conversations')
        .document(row['conversation_id'])
        .get(field_paths=['recording'])
    )
    return not snapshot.exists or bool((snapshot.to_dict() or {}).get('recording'))


def exempt(row: dict, client, *, now: float | None = None) -> bool:
    """True when the age gate must not park this marked row: experiment on, paid owner, not a v3 recording."""
    uid = row.get('uid')
    if row.get(FIELD) is not True or not uid or not row.get('conversation_id'):
        return False
    if not enabled(uid):
        EXEMPT.labels(outcome='experiment_off').inc()
        return False
    current = time.time() if now is None else now
    if not paid(uid, now=current, firestore_client=client):
        EXEMPT.labels(outcome='unpaid').inc()
        return False
    if recording(row, client):
        EXEMPT.labels(outcome='v3_recording').inc()
        return False
    EXEMPT.labels(outcome='candidate').inc()
    return True


PILOT_CAP_MICRO_USD = 20_000_000
PILOT_COLLECTION = 'held_summary_pilot'
PILOT_ID = 'paid_legacy_v1'


def reserve(row: dict, client, transaction, *, now: float) -> bool:
    """Last read in the privacy-fenced claim. Charge one whole attempt, including nested retries.

    Release must provision the singleton once, after bounding overhead and the most expensive
    route on this build. Never initialize, rotate, reset or refund it from a worker.
    """
    uid, cid = row.get('uid'), row.get('conversation_id')
    if (
        transaction is None
        or row.get(FIELD) is not True
        or type(row.get('version')) is not int
        or row['version'] != 1  # Coalescing and redirect transfers both advance the obligation.
        or not uid
        or not cid
        or any(row.get(key) for key in ('summary_seen', 'summary_repair', 'effects_only', 'age_gate_parked', 'dormant'))
        or not enabled(uid)
    ):
        return False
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
        or not _number(expires)
        or expires <= now
        or not all(type(value) is int for value in (overhead, reserved, charge))
        or min(overhead, charge) <= 0
        or reserved < 0
        or overhead + reserved + charge > PILOT_CAP_MICRO_USD
    ):
        return False
    if not paid(uid, now=now, firestore_client=client, transaction=transaction):
        return False

    from utils.conversations.summary_delivery import present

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
    transaction.update(ref, {'reserved_micro_usd': reserved + charge})
    return True
