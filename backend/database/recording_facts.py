"""Immutable recording checkpoints. The producer owns the Firestore transaction."""

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import uuid4

from config.record_seal_owner import go_unsealed
from config.refactor_modes import default_on


def enabled() -> bool:
    # Release installs migration 028 and TTL before enabling producers.
    return default_on('GO_RECORDING_SHADOW')


def emit(transaction, conversation_ref, state: str, *, origin_id: str = '', engine: str = 'python') -> None:
    """Never copy conversation data, keys, audio, transcript text or remote errors."""
    if not enabled():
        return
    emit_for_owner(
        transaction, conversation_ref.parent.parent, conversation_ref.id, state, origin_id=origin_id, engine=engine
    )


def emit_for_owner(transaction, user, cid: str, state: str, *, origin_id: str = '', engine: str = 'python') -> None:
    if not enabled():
        return
    ref = user.collection('recording_facts').document(uuid4().hex)
    transaction.create(
        ref,
        {
            'conversation_id': cid,
            'origin_id': origin_id,
            'state': state,
            'engine': engine,
            'expires_at': datetime.now(timezone.utc) + timedelta(days=7),
        },
    )


def reopened(transaction, conversation_ref, row: Mapping[str, Any], patch: Mapping[str, Any]) -> None:
    """Queue the seal Go owes for new audio. Workerd claims only Go facts, whichever producer holds it.

    Published words outrank any 'open' (recording/rules.Next), so a row that may have them
    reports them again under Go. Same rule as pushdrecord.observeOpen.
    """
    if patch.get('record_audio_closed') is False and go_unsealed({**row, **patch}):
        worded = any(row.get(k) for k in ('record_audio_closed', 'transcript_segments', 'transcript_parts_present'))
        emit(transaction, conversation_ref, 'words_saved' if worded else 'open', engine='go')


def summary(transaction, user, cid, stages, row: Optional[Mapping[str, Any]] = None) -> None:
    # Python's words or silence would retire the seal Go still owes.
    if go_unsealed(row):
        return
    if 'done' in stages:
        emit_for_owner(transaction, user, cid, 'visible')
    elif 'noise' in stages:
        emit_for_owner(transaction, user, cid, 'silent')


def landed(transaction, conversation_ref, notes_outputs, native_silent_finish, row: Mapping[str, Any]) -> None:
    # Late audio may have reopened the row while its words were on their way.
    if go_unsealed(row):
        return
    if notes_outputs or native_silent_finish:
        emit(transaction, conversation_ref, 'words_saved' if notes_outputs else 'silent')


def _projected_key(row: Optional[Mapping[str, Any]]) -> Optional[tuple[str, bool]]:
    if not row or row.get('deleted') or row.get('discarded'):
        return None
    if row.get('transcript_segments') or row.get('transcript_parts_present'):
        completed = row.get('status') == 'completed'
        ready = completed and bool((row.get('structured') or {}).get('overview'))
        return ('visible' if ready else 'words_saved', completed)
    return None


def project(
    transaction,
    conversation_ref,
    row,
    lane: str,
    batch_size: int,
    primary_limit: int,
    *,
    previous: Optional[Mapping[str, Any]] = None,
) -> None:
    # Never repartition live commits or replay historical backfills for the shadow.
    # A large builder batch can contain many closed windows but at most one open
    # capture. Its fact fits in the space left by the 450-write primary limit.
    if lane != 'builder' or primary_limit >= 500:
        return
    if batch_size > 500 - primary_limit and row.get('status') != 'in_progress':
        return
    if not enabled():
        return
    key = _projected_key(row)
    if key is None or go_unsealed(row):
        return
    # Words held back before the seal are still unreported after it.
    if previous is not None and not go_unsealed(previous) and _projected_key(previous) == key:
        return
    emit(transaction, conversation_ref, key[0])


def delete_for_conversation(
    uid: str,
    conversation_id: str,
    *,
    firestore_client=None,
    enforce_legal_hold: bool = True,
) -> None:
    """Also run after rollback. A failed page leaves a retryable deletion."""
    from google.cloud import firestore
    from google.cloud.firestore_v1.base_query import FieldFilter

    from database._client import get_firestore_client, run_transactional
    from database.legal_holds import assert_legal_hold_inactive_transaction

    client = firestore_client if firestore_client is not None else get_firestore_client()
    owner = client.collection('users').document(uid)
    ledger = owner.collection('pipeline_ledger').document(conversation_id)
    facts = owner.collection('recording_facts')
    query = facts.where(filter=FieldFilter('conversation_id', '==', conversation_id)).select([]).limit(100)

    @firestore.transactional
    def remove_page(transaction):
        # A replay can arrive after an account hold, outside the original delete gate.
        # Merge-source retirement preserves the conversation in the merged target, so callers pass
        # enforce_legal_hold=False there while user deletions keep it enabled.
        if enforce_legal_hold:
            assert_legal_hold_inactive_transaction(transaction, client, uid=uid)
        page = list(query.stream(transaction=transaction))
        for snapshot in page:
            transaction.delete(snapshot.reference)
        if len(page) < 100:
            transaction.delete(ledger)
            return True
        return False

    while not run_transactional(client, remove_page):
        continue
