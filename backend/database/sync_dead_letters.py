# LIFECYCLE: one-time
# DELETE-AFTER: https://github.com/BasedHardware/omi/issues/25578
# RETIRING: legacy sync is dark in production (rollout_cohorts/_ramp legacy_sync=dark);
# the batch pipeline serves every sync upload. Do not add behaviour or route work here.
# Deletion is tracked in SCA-2965; tests/unit/test_sync_legacy_import_ratchet.py freezes it.
"""Durable dead-letter ledger for terminal backfill sync failures.

One document per job in ``sync_dead_letters/{job_id}`` carrying only bounded
operational fields — uid, job_id, an optional assigned conversation_id,
``lane='backfill'``, ``status='pending'|'dead_letter'``, a closed
``failure_code`` vocabulary, ``attempt_count``, ``created_at``, and
``dead_lettered_at`` once confirmed. No raw error strings, file paths,
transcript, or audio bytes may ever land here.

Write pending before publishing the client-visible Redis failure and confirm afterwards.
Delivery confirms pending rows before ACK/cleanup, preserving diagnosis beyond Redis's 24h TTL.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Any, Optional

from google.cloud import firestore

from database._client import get_firestore_client
from utils.observability.queue_flow import record_queue_rows
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from utils.sync import stage as sync_stage

DEAD_LETTERS_COLLECTION = 'sync_dead_letters'
DEAD_LETTER_LANE = 'backfill'
STATUS_PENDING = 'pending'
STATUS_DEAD_LETTER = 'dead_letter'

FAILURE_CODES = frozenset(
    {
        'speaker_embedding_unconfigured',
        'speaker_embedding_failed',
        'typesense_projection_failed',
        'stt_failed',
        'llm_failed',
        'empty_structured_guard',
        'sync_budget_chain_exhausted',
        'unknown',
    }
)


def dead_letter_failure_code(reason: Any) -> str:
    """Map any reason/error code into the closed ledger vocabulary."""
    if isinstance(reason, str) and reason in FAILURE_CODES:
        return reason
    return 'unknown'


def _client(firestore_client: Any = None) -> Any:
    return firestore_client if firestore_client is not None else get_firestore_client()


def _doc_ref(client: Any, job_id: str) -> Any:
    collection = sync_stage.collection_name(DEAD_LETTERS_COLLECTION)
    return client.collection(collection).document(job_id)


def _emit_confirmed(doc: dict[str, Any]) -> None:
    sys.stdout.write(
        json.dumps(
            {
                'event': 'sync_backfill_dead_letter',
                'job_id': doc.get('job_id'),
                'uid': doc.get('uid'),
                'failure_code': doc.get('failure_code'),
                'outcome': 'confirmed',
            },
            default=str,
        )
        + '\n'
    )
    sys.stdout.flush()


def record_dead_letter_pending(
    *,
    job_id: str,
    uid: Any,
    conversation_id: Any = None,
    failure_code: str = 'unknown',
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Write the pending ledger record a backfill terminal publish requires.

    Idempotent on the ``job_id`` document id: repeat terminal attempts only
    increment ``attempt_count`` and keep the original ``created_at``. A doc
    already confirmed stays ``dead_letter`` — confirmation never regresses.
    Raises on Firestore failure; callers must let that fail the publish closed
    rather than terminalizing Redis without the durable record.
    """
    client = _client(firestore_client)
    doc_ref = _doc_ref(client, job_id)
    now = datetime.now(timezone.utc)

    def _txn(transaction: Any) -> dict[str, Any]:
        snapshot = doc_ref.get(transaction=transaction)
        existing = snapshot.to_dict() or {} if getattr(snapshot, 'exists', False) else {}
        record: dict[str, Any] = {
            'uid': uid,
            'job_id': job_id,
            'lane': DEAD_LETTER_LANE,
            'status': existing.get('status') if existing.get('status') == STATUS_DEAD_LETTER else STATUS_PENDING,
            'failure_code': failure_code if failure_code in FAILURE_CODES else 'unknown',
            'failure_stage': sync_stage.current_stage(),
            'attempt_count': int(existing.get('attempt_count') or 0) + 1,
            'created_at': existing.get('created_at') or now,
        }
        if conversation_id or existing.get('conversation_id'):
            record['conversation_id'] = conversation_id or existing.get('conversation_id')
        if not existing:
            stage_queue_rows(transaction, 'sync_dead_letters', 'in')
        transaction.set(doc_ref, record, merge=True)
        return record

    return track_queue_transaction(firestore.transactional)(_txn)(client.transaction())


def get_dead_letter(job_id: str, *, firestore_client: Any = None) -> Optional[dict[str, Any]]:
    """Return the ledger doc for ``job_id`` or ``None`` when it does not exist."""
    client = _client(firestore_client)
    snapshot = _doc_ref(client, job_id).get()
    if not getattr(snapshot, 'exists', False):
        return None
    return snapshot.to_dict()


def confirm_dead_letter(job_id: str, *, firestore_client: Any = None) -> Optional[dict[str, Any]]:
    """Flip a pending record to ``dead_letter``; ``None`` when the doc is missing.

    The ``sync_backfill_dead_letter`` event is emitted only when the
    transaction's winning attempt performed the ``pending -> dead_letter``
    write itself — a retried attempt that observes an already-confirmed doc
    returns ``did_transition=False``, so redeliveries and transaction retries
    cannot double-count the confirmed cohort.
    """
    client = _client(firestore_client)
    doc_ref = _doc_ref(client, job_id)
    now = datetime.now(timezone.utc)

    def _txn(transaction: Any) -> tuple[Optional[dict[str, Any]], bool]:
        snapshot = doc_ref.get(transaction=transaction)
        if not getattr(snapshot, 'exists', False):
            return None, False
        doc = snapshot.to_dict() or {}
        if doc.get('status') == STATUS_DEAD_LETTER:
            return doc, False
        transaction.set(doc_ref, {'status': STATUS_DEAD_LETTER, 'dead_lettered_at': now}, merge=True)
        return {**doc, 'status': STATUS_DEAD_LETTER, 'dead_lettered_at': now}, True

    confirmed, did_transition = firestore.transactional(_txn)(client.transaction())
    if confirmed is not None and did_transition:
        record_queue_rows(
            'sync_dead_letters', 'done', accepted_at=confirmed.get('created_at'), disposition='dead_letter'
        )
        _emit_confirmed(confirmed)
    return confirmed


def _validate_dead_letter_identity(doc: dict[str, Any], job_id: str, uid: Any) -> None:
    """Fail closed when a ledger doc does not belong to this job/uid pair."""
    if doc.get('job_id') != job_id or (isinstance(uid, str) and uid and doc.get('uid') != uid):
        raise RuntimeError(f'sync dead-letter identity mismatch for job {job_id}')


def ensure_dead_letter_confirmed(
    job_id: str,
    *,
    uid: Any = None,
    conversation_id: Any = None,
    failure_code: str = 'unknown',
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Confirm the ledger doc, writing the pending record first when absent.

    The terminal-delivery path uses this before ACK/cleanup: a worker that won
    the Redis terminal CAS but crashed before confirming leaves a pending doc
    this call closes out, and a doc that never landed (older code, wedge) is
    created and confirmed in the same pass — but only when the caller supplies
    a uid, so a fabricated replacement can never pass for the real record. Any
    identity mismatch fails closed instead of confirming someone else's doc.
    """
    existing = get_dead_letter(job_id, firestore_client=firestore_client)
    if existing is None:
        if not isinstance(uid, str) or not uid:
            raise RuntimeError(f'sync dead-letter missing and uid unavailable for job {job_id}')
        record_dead_letter_pending(
            job_id=job_id,
            uid=uid,
            conversation_id=conversation_id,
            failure_code=failure_code,
            firestore_client=firestore_client,
        )
    else:
        _validate_dead_letter_identity(existing, job_id, uid)
    confirmed = confirm_dead_letter(job_id, firestore_client=firestore_client)
    if confirmed is None:
        raise RuntimeError(f'sync dead-letter write did not land for job {job_id}')
    _validate_dead_letter_identity(confirmed, job_id, uid)
    return confirmed
