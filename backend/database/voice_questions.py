"""One spoken question, one answer: the record that recognises a repeated upload.

The phone names each question before its first send and keeps that id for every resend.
``users/{uid}/voice_questions/{sha256 of id and recording}`` says how far the question got:

- ``working``: one request is on it until ``lease_expires_at``; only the holder of ``lease`` may store.
- ``failed``: nobody is on it, so the next upload may finish it.
- ``answered``: the stored messages are the answer to every later upload.

``question_stored`` tells a question that was never saved from one the user has deleted since. The
record holds no text. The key belongs to one account and one recording: an old id sent from another
account or with other audio is another question, asked and counted like any new one.

A record is of no use once no phone still holds the recording. ``expires_at`` marks it for the
database's own expiry, which is switched on once per project:
``gcloud firestore fields ttls update expires_at --collection-group=voice_questions
--database=<database> --project=<project> --enable-ttl``.
"""

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from google.cloud.firestore_v1 import transactional

import database.chat as chat_db
from database._client import get_firestore_client, run_transactional
from database.helpers import prepare_for_write, set_data_protection_level
from models.voice_question import VoiceQuestion, VoiceQuestionDeleted, VoiceQuestionLost, VoiceQuestionState

COLLECTION = 'voice_questions'
# Longer than an answer takes, so a second request never starts beside a live one. A request that ends
# gives its lease back; only a killed server leaves it to run out.
LEASE = timedelta(minutes=10)
# Resuming is free of quota, so a client that keeps hanging up may not have the model answer forever.
# Only that counts: a failure on this side must never use up a question whose recording is still kept.
MAX_ATTEMPTS = 5
RETENTION = timedelta(days=30)


def _user(client: Any, uid: str) -> Any:
    return client.collection('users').document(uid)


def _record(client: Any, uid: str, key: str) -> Any:
    return _user(client, uid).collection(COLLECTION).document(key)


@transactional
def _claim(transaction: Any, ref: Any, lease: str, now: datetime) -> tuple[VoiceQuestionState, bool]:
    row: Dict[str, Any] = ref.get(transaction=transaction).to_dict() or {}
    stored = bool(row.get('question_stored'))
    if row.get('status') == 'answered':
        return VoiceQuestionState.ANSWERED, stored
    if row.get('status') == 'working' and row['lease'] != lease and row['lease_expires_at'] > now:
        return VoiceQuestionState.WORKING, stored
    attempts = int(row.get('attempts') or 0)
    if stored and attempts >= MAX_ATTEMPTS:
        return VoiceQuestionState.EXHAUSTED, stored
    transaction.set(
        ref,
        {
            'status': 'working',
            'lease': lease,
            'lease_expires_at': now + LEASE,
            'question_stored': stored,
            'attempts': attempts,
            'created_at': row.get('created_at') or now,
            'updated_at': now,
            'expires_at': now + RETENTION,
        },
    )
    return VoiceQuestionState.CLAIMED, stored


def claim(
    uid: str, question_id: str, recording: str, *, now: Optional[datetime] = None, firestore_client: Any | None = None
) -> VoiceQuestion:
    """Take the question for this request, or learn that it is being answered or already is."""
    client = firestore_client or get_firestore_client()
    key = hashlib.sha256(f'{question_id}:{recording}'.encode()).hexdigest()
    lease = uuid.uuid4().hex
    state, stored = run_transactional(
        client,
        _claim,
        _record(client, uid, key),
        lease,
        now or datetime.now(timezone.utc),
        attempts=5,
        transient=True,
    )
    return VoiceQuestion(uid, key, state, lease, stored)


@transactional
def _release(transaction: Any, ref: Any, lease: str, hung_up: bool) -> None:
    row = ref.get(transaction=transaction).to_dict() or {}
    if row.get('status') != 'working' or row.get('lease') != lease:
        return
    update: Dict[str, Any] = {'status': 'failed', 'updated_at': datetime.now(timezone.utc)}
    if hung_up and row.get('question_stored'):
        update['attempts'] = int(row.get('attempts') or 0) + 1
    transaction.update(ref, update)


def release(question: VoiceQuestion, *, hung_up: bool = False, firestore_client: Any | None = None) -> None:
    """Let the next upload finish what this request did not. No effect once it is answered.

    ``hung_up``: the client left before the stream ended, which uses up one attempt.
    """
    client = firestore_client or get_firestore_client()
    run_transactional(client, _release, _record(client, question.uid, question.key), question.lease, hung_up)


@transactional
def _store(
    transaction: Any, ref: Any, question_ref: Any, target_ref: Any, lease: str, message: Dict[str, Any], status: str
) -> None:
    row = ref.get(transaction=transaction).to_dict() or {}
    if row.get('status') != 'working' or row.get('lease') != lease:
        raise VoiceQuestionLost()
    is_question = target_ref is question_ref
    # Read in the same transaction as the write, so a chat cleared meanwhile cannot get the answer back.
    if not is_question and not question_ref.get(transaction=transaction).exists:
        raise VoiceQuestionDeleted()
    transaction.set(target_ref, message)
    update: Dict[str, Any] = {'status': status, 'updated_at': datetime.now(timezone.utc)}
    if is_question:
        update['question_stored'] = True
    transaction.update(ref, update)


@set_data_protection_level(data_arg_name='message_data')
@prepare_for_write(data_arg_name='message_data', prepare_func=chat_db._prepare_data_for_write)
def _store_message(uid: str, message_data: Dict[str, Any], question: VoiceQuestion, status: str, client: Any) -> None:
    messages = _user(client, uid).collection('messages')
    question_ref = messages.document(question.message_id)
    is_question = message_data['id'] == question.message_id
    run_transactional(
        client,
        _store,
        _record(client, uid, question.key),
        question_ref,
        question_ref if is_question else messages.document(question.answer_id),
        question.lease,
        message_data,
        status,
    )


def store_question(
    question: VoiceQuestion, message_data: Dict[str, Any], *, routed: bool = False, firestore_client: Any | None = None
) -> None:
    """Save the question. ``routed``: it waits for the user's Lead Agent, so Omi owes no answer."""
    message_data.pop('memories', None)
    message_data['server_input_source'] = 'voice_upload'
    _store_message(
        question.uid,
        message_data,
        question,
        'answered' if routed else 'working',
        firestore_client or get_firestore_client(),
    )


def store_answer(
    question: VoiceQuestion, message_data: Dict[str, Any], *, failed: bool = False, firestore_client: Any | None = None
) -> None:
    """Save the answer. ``failed``: it only says that answering failed, so a resend may replace it."""
    message_data.pop('memories', None)
    _store_message(
        question.uid,
        message_data,
        question,
        'failed' if failed else 'answered',
        firestore_client or get_firestore_client(),
    )
