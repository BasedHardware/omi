"""Paid owners' held backlog conversations skip the enrichment age gate (experiment ``held_backlog_summaries``).

The provider backlog gate releases speech the server held for days or weeks. On the legacy path each
released piece becomes a conversation with a stand-in title, and its enrichment row is parked by the
72 h age gate, so it never gets a summary and Home files it as noise. With the experiment on for a
paid owner, such a conversation is summarized like a fresh one.

The marker is durable provenance on the enrichment outbox row, stamped by the projection that
created the conversation from a held result: the result took a backlog gate token
(``backlog_release``), or its transcript sat ready in merge for a day before it committed (a result
queued behind a held head). Appends into an existing conversation are never marked, so a
conversation the owner already saw summarized is not rewritten. v3 recording rows are skipped: they
are hidden and their builder writes the visible notes.
"""

import logging
import math
import time
from typing import Any

from prometheus_client import Counter

from config import reliability_experiments
from config.plan_catalog import PAID_PLAN_IDS
from database import users as users_db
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


def created_outputs(entry: dict) -> list[str]:
    """Conversation ids a result-log entry's projection receipts created, in receipt order."""
    parts = entry.get('projection_parts')
    receipts = list(parts.values()) if isinstance(parts, dict) and parts else [entry.get('projection') or {}]
    found: list[str] = []
    for receipt in receipts:
        outputs = receipt.get('size_rollover_outputs') or [receipt]
        for output in outputs:
            cid = output.get('conversation_id')
            if output.get('created') is True and isinstance(cid, str) and cid and cid not in found:
                found.append(cid)
    return found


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


def paid(uid: str, *, now: float, firestore_client: Any | None = None) -> bool:
    """The commercial subscription is a paid plan that is active or inside a paid period. Promotions never count.

    An unreadable plan keeps the gate (the row parks as before) and is counted.
    """

    try:
        subscription, _ = users_db.get_existing_user_subscription_and_fields_cached(
            uid, (), firestore_client=firestore_client
        )
    except Exception:
        record_fallback(
            component='other',
            from_mode='held_backlog_plan_read',
            to_mode='age_gate',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False
    if subscription is None:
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
    return bool(snapshot.exists and (snapshot.to_dict() or {}).get('recording'))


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
    EXEMPT.labels(outcome='exempt').inc()
    logger.info('event=enrichment_age_gate outcome=exempt reason=held_backlog')
    return True
