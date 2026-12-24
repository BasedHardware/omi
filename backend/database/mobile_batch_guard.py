"""Evidence for empty recording cleanup. This is never a receipt or a processing claim."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from google.cloud import firestore

from database._client import get_firestore_client, run_transactional
from database.batch_pipeline_privacy import assert_batch_write_allowed


def waiting(row: Mapping[str, Any], now: datetime) -> bool:
    until = row.get('mobile_batch_wait_until')
    return isinstance(until, datetime) and until > now


def pending(session: Mapping[str, Any]) -> bool:
    return bool((session.get('capture_end') or {}).get('pending_wals'))


def needs_review(tx, ref, row: dict) -> bool:
    """Called only for an expired empty capture, before any writes."""
    if row.get('mobile_batch_archived'):
        return True
    sid = (row.get('external_data') or {}).get('recording_session_id')
    if not sid:
        return False
    user = ref.parent.parent
    session = user.collection('recording_sessions').document(sid).get(transaction=tx).to_dict() or {}
    return bool(
        session.get('uid') == user.id
        and session.get('recording_session_id') == sid
        and session.get('conversation_id') == ref.id
        and pending(session)
    )


def mark_archived(uid: str, sid: str, cid: str | None, *, firestore_client: Any = None) -> None:
    """Keep the bound empty row while a stored phone original awaits processing.

    A mobile upload may omit its conversation ID. Never redirect a stale
    explicit target, create missing rows, or change transcript ownership.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)

    @firestore.transactional
    def mark(tx):
        session = user.collection('recording_sessions').document(sid).get(transaction=tx).to_dict() or {}
        target = session.get('conversation_id')
        if (
            not target
            or (cid and target != cid)
            or session.get('uid') != uid
            or session.get('recording_session_id') != sid
            or session.get('lifecycle_phase') not in ('in_progress', 'processing')
        ):
            return
        ref = user.collection('conversations').document(target)
        row = ref.get(transaction=tx).to_dict() or {}
        if (
            row.get('status') not in ('in_progress', 'processing')
            or row.get('source') not in ('phone', 'omi')
            or row.get('private_cloud_sync_enabled') is not True
            or any(row.get(k) for k in ('deleted', 'discarded', 'is_locked', 'has_content', 'mobile_batch_archived'))
        ):
            return
        assert_batch_write_allowed(client, tx, uid, conversation_ids=(target,))
        tx.update(ref, {'mobile_batch_archived': True})

    run_transactional(client, mark)
