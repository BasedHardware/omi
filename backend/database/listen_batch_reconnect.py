"""One fenced producer at a time; socket drain never closes the logical archive.

The parent conversation is the transaction conflict boundary shared with normal
finalization and deletion. No job, generation, transcript or billing is changed.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from google.cloud import firestore

from config import listen_producer_wait as wait_config
from config import listen_reconnect as config
from config.occasion_conversations import OCCASION_MAX_SPAN_SECONDS
from config.server_batch import owned, has_audio
from database._client import get_firestore_client, run_transactional
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.batch_pipeline_privacy import assert_batch_write_allowed
from models.conversation_continuity import calendar_continuity_window, continuation_timeout, resumable_continuation
from utils.conversations.lifecycle_clocks import speech_clock


def _refs(client, uid, cid, sid):
    user = client.collection('users').document(uid)
    return user.collection('conversations').document(cid), user.collection('recording_sessions').document(sid)


def _open(row):
    return bool(
        owned(row)
        and row.get('status') == 'in_progress'
        and not row.get('server_batch_audio_closed')
        and not any(row.get(k) for k in ('deleted', 'discarded', 'is_locked', 'deferred', 'finalization_job_id'))
    )


def _boundary(row, now, zone_name):
    start = config.utc(row.get('started_at'))
    try:
        zone = ZoneInfo(zone_name or 'UTC')
    except (ValueError, ZoneInfoNotFoundError):
        zone = ZoneInfo('UTC')
    if start is None:
        return now
    midnight = datetime.combine(start.astimezone(zone).date() + timedelta(days=1), datetime.min.time(), zone)
    end = min(start + timedelta(seconds=OCCASION_MAX_SPAN_SECONDS), midnight)
    context = (row.get('external_data') or {}).get('calendar_meeting_context') or {}
    window = calendar_continuity_window(context)
    if window:
        end = min(end, window[1])
    return end


@dataclass
class Waiter:
    """A connection that may wait for a recording another one still holds."""

    connected_at: datetime
    # It holds packets the phone already sent, so a recording it takes must not have them too.
    holding: bool = False
    # Token and session of the holder it found. Only that holder's own release can vouch for the packets.
    holder: tuple | None = None


def _age(now, value):
    at = config.utc(value)
    return None if at is None else (now - at).total_seconds()


def open_request(state: Mapping, now: datetime) -> Mapping | None:
    """The unanswered hand-over request made to this row's current holder, while it is fresh."""
    request = state.get('handover')
    if (
        state.get('phase') != 'active'
        or not isinstance(request, Mapping)
        or request.get('token') != state.get('token')
        or request.get('answer')
    ):
        return None
    age = _age(now, request.get('asked_at'))
    return request if age is not None and age <= wait_config.REQUEST_SECONDS else None


def _holder_answer(state, now) -> str | None:
    """What a waiter hears: the holder's fresh answer, ``busy`` while a request is open, None if nobody asked."""
    if open_request(state, now) is not None:
        return 'busy'
    last = state.get('handover')
    if isinstance(last, Mapping) and last.get('token') == state.get('token') and last.get('answer'):
        age = _age(now, last.get('answered_at'))
        limit = wait_config.REQUEST_SECONDS if last['answer'] == 'closing' else wait_config.ANSWER_SECONDS
        if age is not None and age <= limit:
            return last['answer']
    return None


def _held(state, token, now) -> bool:
    if state.get('phase') != 'active' or state.get('token') == token:
        return False
    # Expiry is permission to try a new producer, never evidence of drain.
    lease = config.utc(state.get('lease_expires_at'))
    return lease is None or lease > now


def _holder(state) -> tuple:
    return state.get('token'), state.get('recording_session_id')


def _may_repeat(row, state, token, now, waiter) -> bool:
    """Whether the recording may keep packets the waiter also holds. What is not known counts as yes."""
    if not waiter.holding or state.get('token') == token:
        return False
    if waiter.holder is None:
        # Not refused here yet. Nobody else has written to a new recording; a held one is asked about first.
        if not state and not has_audio(row) or _held(state, token, now):
            return False
    elif _holder(state) != waiter.holder:
        return True
    elif _held(state, token, now):
        return False
    # The stored end counts samples and can trail the clock, so the holder leaves its last packet's arrival.
    last, end = config.utc(state.get('last_packet_at')), row.get('server_batch_audio_end')
    return (
        state.get('drained') is not True
        or last is None
        or last >= waiter.connected_at
        or not has_audio(row)
        or end >= waiter.connected_at.timestamp()
    )


def answer_handover(uid, conversation_id, token, answer, *, now, firestore_client=None) -> bool:
    """The holder's one answer to the open request; ``in_use`` may still take back its own ``closing``."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    row_ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    @firestore.transactional
    def commit(tx):
        state = config.producer(row_ref.get(transaction=tx).to_dict() or {})
        request = state.get('handover')
        if state.get('phase') != 'active' or state.get('token') != token or not isinstance(request, Mapping):
            return False
        taking_back = answer == 'in_use' and request.get('answer') == 'closing' and request.get('token') == token
        if open_request(state, now) is None and not taking_back:
            return False
        tx.update(row_ref, {f'{config.FIELD}.handover': {**request, 'answer': answer, 'answered_at': now}})
        return True

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.PRODUCER_CLAIM):
        return run_transactional(client, commit)


def claim(
    uid: str,
    conversation_id: str,
    recording_session_id: str,
    *,
    token: str,
    origin_id: str,
    source: str,
    device_id: str,
    now: datetime,
    timeout: int,
    waiter: Waiter | None = None,
    firestore_client: Any = None,
) -> str:
    """Take the recording, or say why not.

    A refused ``waiter`` asks the holder to let go; the answer can then be ``in_use`` or ``closing``. It never
    shortens the holder's lease. While the waiter holds packets, ``overlap`` refuses it unless the holder it
    waited for released the recording and says every packet it took came before the waiter connected.
    """
    if not config.enabled():
        return 'disabled'
    client = firestore_client if firestore_client is not None else get_firestore_client()
    row_ref, session_ref = _refs(client, uid, conversation_id, recording_session_id)

    @firestore.transactional
    def commit(tx):
        snapshots = {}
        assert_batch_write_allowed(client, tx, uid, conversation_ids=(conversation_id,), snapshots=snapshots)
        row = snapshots.get('conversations', {}).get(conversation_id) or {}
        session = session_ref.get(transaction=tx).to_dict() or {}
        state = config.producer(row)
        if waiter is not None and _may_repeat(row, state, token, now, waiter):
            # Also when this recording is over: the packets must not reach the next one either.
            return 'overlap'
        if not _open(row) or not row.get('private_cloud_sync_enabled') or row.get('uses_custom_stt'):
            return 'refused'
        if (
            session.get('uid') != uid
            or session.get('conversation_id') != conversation_id
            or session.get('lifecycle_phase') != 'in_progress'
        ):
            return 'refused'
        external = row.get('external_data') or {}
        origin = state.get('origin_id') or external.get('recording_origin_id') or row.get('id')
        if not origin_id or not device_id or origin != origin_id:
            return 'refused'
        if not resumable_continuation(row, source=source, device_id=device_id, arrival_at=now, timeout=timeout):
            return 'expired'
        boundary = _boundary(row, now, (snapshots.get('user') or {}).get('time_zone'))
        if boundary <= now or state.get('phase') == 'ended':
            return 'expired'
        if state.get('phase') == 'disconnected':
            end = config.utc(state.get('deadline_at'))
            if end is None or now >= end:
                return 'expired'
        if _held(state, token, now):
            if waiter is None:
                return 'busy'
            waiter.holder = _holder(state)
            answer = _holder_answer(state, now)
            if answer is None:
                request = {'token': state.get('token'), 'by': token, 'asked_at': now}
                tx.update(row_ref, {f'{config.FIELD}.handover': request})
            return answer or 'busy'
        lease = now + timedelta(seconds=config.LEASE_SECONDS)
        tx.update(
            row_ref,
            {
                'external_data.recording_session_id': recording_session_id,
                config.FIELD: {
                    'version': 1,
                    'token': token,
                    'origin_id': origin_id,
                    'recording_session_id': recording_session_id,
                    'phase': 'active',
                    'lease_expires_at': lease,
                    'boundary_at': boundary,
                    'drained': False,
                },
            },
        )
        tx.update(session_ref, {'lease_expires_at': lease, 'listen_producer_token': token, 'updated_at': now})
        return 'claimed'

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.PRODUCER_CLAIM):
        return run_transactional(client, commit)


def renew(uid, conversation_id, recording_session_id, token, *, now, firestore_client=None) -> bool:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    row_ref, session_ref = _refs(client, uid, conversation_id, recording_session_id)

    @firestore.transactional
    def commit(tx):
        row = row_ref.get(transaction=tx).to_dict() or {}
        session = session_ref.get(transaction=tx).to_dict() or {}
        if not _open(row) or not config.write_owned(row, token) or session.get('listen_producer_token') != token:
            return False
        lease = now + timedelta(seconds=config.LEASE_SECONDS)
        lease_utc = config.utc(lease)
        producer = row.get(config.FIELD)
        row_lease = producer.get('lease_expires_at') if isinstance(producer, Mapping) else None
        if config.utc(row_lease) != lease_utc:
            tx.update(row_ref, {f'{config.FIELD}.lease_expires_at': lease})
        if config.utc(session.get('lease_expires_at')) != lease_utc or config.utc(
            session.get('updated_at')
        ) != config.utc(now):
            tx.update(session_ref, {'lease_expires_at': lease, 'updated_at': now})
        return True

    return run_transactional(client, commit)


def disconnect(
    uid,
    conversation_id,
    recording_session_id,
    token,
    *,
    disconnected_at,
    now,
    timeout,
    terminal=False,
    last_packet_at: datetime | None = None,
    firestore_client=None,
) -> str:
    """Caller has sealed/drained its archive. Replays cannot extend the deadline.

    ``last_packet_at`` is kept only for a connection that asked for the recording.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    row_ref, session_ref = _refs(client, uid, conversation_id, recording_session_id)

    @firestore.transactional
    def commit(tx):
        snapshots = {}
        assert_batch_write_allowed(client, tx, uid, conversation_ids=(conversation_id,), snapshots=snapshots)
        row = snapshots.get('conversations', {}).get(conversation_id) or {}
        session = session_ref.get(transaction=tx).to_dict() or {}
        state = config.producer(row)
        if not _open(row) or state.get('token') != token or session.get('listen_producer_token') != token:
            return 'fenced'
        if state.get('phase') != 'active':
            if terminal and state.get('phase') == 'disconnected':
                tx.update(row_ref, {config.FIELD: {**state, 'phase': 'ended', 'deadline_at': now}})
                return 'ended'
            return 'held' if state.get('phase') == 'disconnected' else 'ended'
        finish = speech_clock(uid, row)
        if finish is None:
            return 'fenced'
        quiet = finish + timedelta(seconds=continuation_timeout(row, timeout))
        end = min(disconnected_at + timedelta(seconds=config.grace_seconds()), quiet, state['boundary_at'])
        if terminal or not has_audio(row):
            end = now
        phase = 'ended' if terminal or end <= now else 'disconnected'
        left = {'last_packet_at': last_packet_at} if last_packet_at and state.get('handover') else {}
        tx.update(row_ref, {config.FIELD: {**state, 'phase': phase, 'deadline_at': end, 'drained': True, **left}})
        tx.update(session_ref, {'lease_expires_at': now, 'updated_at': now})
        return 'held' if phase == 'disconnected' else 'ended'

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.PRODUCER_DISCONNECT):
        return run_transactional(client, commit)


def end_disabled_hold(uid, conversation_id, *, now, firestore_client=None) -> bool:
    """Retire an already drained hold without taking over its producer or terminal data.

    The caller rearms the existing quiet outbox due now. A crash before rearming
    still has the previously indexed wake (at most 120 seconds after drain).
    """
    if config.enabled():
        return False
    client = firestore_client if firestore_client is not None else get_firestore_client()
    row_ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    @firestore.transactional
    def commit(tx):
        snapshots = {}
        assert_batch_write_allowed(client, tx, uid, conversation_ids=(conversation_id,), snapshots=snapshots)
        row = snapshots.get('conversations', {}).get(conversation_id) or {}
        state = config.producer(row)
        if not _open(row) or state.get('phase') != 'disconnected' or state.get('drained') is not True:
            return False
        tx.update(row_ref, {config.FIELD: {**state, 'phase': 'ended', 'deadline_at': now}})
        return True

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.PRODUCER_END_HOLD):
        return run_transactional(client, commit)
