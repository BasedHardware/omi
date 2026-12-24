"""Fence an abandoned Listen producer while one private WAL bundle is retained.

The caller owns the opt-in gate, file validation and durable storage. The claim
is a normal, bounded producer lease, never a receipt or evidence of a drain.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import re
from typing import TypeGuard
from uuid import uuid4

from google.cloud import firestore

from config import listen_reconnect, record_partial, record_seal_rules, server_batch
from config.batch_pipeline_record_wal_handoff import handoff_enabled
from config.capture_retention import RETAINED_AT
from config.record_audio import record_identity
from config.record_wal_duplicate import MERGE_PLAN_FIELD, has_retained_custody
from database._client import run_transactional
from database.batch_engine_pin import EnginePin, read_pin
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed, privacy_owner_key
from database.batch_pipeline_record_lease_recovery import recovery_segment
from database.batch_pipeline_store import FirestoreTransaction
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.record_seal_worker import conversation_ref

DIGEST = re.compile('[a-f0-9]{64}')
BLOCKERS = (
    'deleted',
    'discarded',
    'is_locked',
    'deferred',
    'uses_custom_stt',
    'sync_merged_into',
    'finalization_job_id',
    'record_wal_handoff_present',
    'record_upload_failed',
    'record_audio_closed',
    'server_batch_audio_closed',
    'live_producer_version',
    MERGE_PLAN_FIELD,
)


@dataclass(frozen=True, repr=False)
class Candidate:
    uid: str
    cid: str
    session_id: str
    source: str
    device_id: str
    content_id: str
    started_at: datetime
    finished_at: datetime
    generation: int
    protection: str
    pin: EnginePin
    lease_expires_at: datetime
    row_digest: str
    session_digest: str
    row: dict = field(compare=False)
    late_reason: str | None = field(default=None, kw_only=True)
    late_files: tuple[str, ...] = field(default=(), kw_only=True)


def valid_digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def enabled():
    return record_partial.enabled() and record_seal_rules.token_lease_mode() == 'off' and not handoff_enabled()


def aware(stamp) -> TypeGuard[datetime]:
    return isinstance(stamp, datetime) and stamp.tzinfo is not None


def valid_id(value):
    return isinstance(value, str) and value.strip() not in {'', '.', '..', '-'} and '/' not in value


def read_authority(tx, uid, cid, session_id, source, device_id, content_id, *, expected=None, subsequent=False):
    """Read the same live authorities on acquisition, each write check and final CAS."""
    if not enabled():
        return None
    if expected and expected.late_reason:
        from database.mobile_late_admission import recheck

        return recheck(tx, expected)
    generation = assert_batch_write_allowed(
        tx.client,
        tx.transaction,
        uid,
        conversation_ids=(cid,),
        expected_generation=expected.generation if expected else None,
        allow_token_mint=False,
    )
    user = tx.get_existing('users', uid)
    if (
        not user
        or user.get('private_cloud_sync_enabled', True) is not True
        or user.get('data_protection_level', 'enhanced') != 'enhanced'
    ):
        return None
    pin = read_pin(tx.get('owners', privacy_owner_key(uid)))
    if pin.engine != 'python' or (expected and pin != expected.pin):
        return None
    row = tx.get('conversations', f'{uid}/{cid}')
    external = row.get('external_data')
    producer = listen_reconnect.producer(row)
    if (
        not isinstance(external, dict)
        or external.get('recording_session_id') != session_id
        or row.get('id', cid) != cid
        or row.get('uid', uid) != uid
        or row.get('source') != source
        or row.get('client_device_id') != device_id
        or row.get('client_platform') not in ('android', 'ios')
        or not server_batch.owned(row)
        or row.get('private_cloud_sync_enabled') is not True
        or row.get('data_protection_level') != 'enhanced'
        or RETAINED_AT in row
        or has_retained_custody(row)
        or producer.get('recording_session_id') != session_id
        or not valid_id(producer.get('token'))
        or producer.get('drained') is not False
        or any(row.get(k) for k in BLOCKERS)
        or (not subsequent and row.get('record_projection_revision'))
        or row.get('record_upload_sessions', {}) != {}
    ):
        return None
    session_ref = tx.client.collection('users').document(uid).collection('recording_sessions').document(session_id)
    session = session_ref.get(transaction=tx.transaction).to_dict() or {}
    if (
        session.get('uid') != uid
        or session.get('conversation_id') != cid
        or session.get('recording_session_id') != session_id
        or session.get('listen_producer_token') != producer['token']
        or 'live_producer_token' in session
        or session.get('lifecycle_phase') != 'in_progress'
    ):
        return None
    content, segment = record_identity(uid, cid)
    if any(
        tx.get_existing(table, key) is not None
        for table, key in (
            ('jobs', recovery_segment(uid, cid)),
            ('intakes', 'bp_' + content),
            ('content', f'{uid}/{content}'),
            ('intakes', 'bp_' + content_id),
            ('content', f'{uid}/{content_id}'),
        )
    ):
        return None
    job = tx.get_existing('jobs', segment)
    return row, session, session_ref, generation, pin, job


def _window(row, session, now):
    """An unfilled live row has a placeholder finish. Only the original producer bounds its WAL."""
    producer = listen_reconnect.producer(row)
    start, finish, created = (row.get(k) for k in ('started_at', 'finished_at', 'created_at'))
    producer_expiry = producer.get('lease_expires_at')
    session_expiry = session.get('lease_expires_at')
    boundary = producer.get('boundary_at')
    if not (
        row.get('status') == 'in_progress'
        and producer.get('phase') == 'active'
        and row.get('server_batch_audio_received') is False
        and row.get('server_batch_audio_start') is None
        and row.get('server_batch_audio_end') is None
        and not row.get('has_content')
        and not row.get('record_audio_partial')
        and not row.get('record_retry_partial')
        and aware(producer_expiry)
        and producer_expiry <= now
        and aware(session_expiry)
        and session_expiry <= now
        and aware(boundary)
        and all(aware(t) for t in (start, finish, created))
        and created <= now - timedelta(hours=2)
        and now - timedelta(days=29) < start <= finish < start + timedelta(seconds=1)
        and type(row.get('record_upload_revision', 0)) is int
        and row.get('record_upload_revision', 0) >= 0
        and row.get('clock') in (None, 'legacy', 'live_capture')
        and not any(
            row.get(k)
            for k in (
                'audio_timeline',
                'sync_recorded_end_at',
                'sync_content_revision',
                'transcript_segments',
                'last_speech_at',
            )
        )
        and row.get('capture_time_trust') != 'untrusted'
        and (row.get('recorded_start'), row.get('recorded_end')) in ((None, None), (start, start), (start, finish))
    ):
        return None
    ceiling = min(producer_expiry, session_expiry, boundary, now - timedelta(seconds=record_partial.WAIT_SECONDS))
    # A crashed attempt replaced both leases. Its earlier bound must survive a
    # retry, even if another Listen claim has since replaced the producer map.
    if 'retry_window_end' in producer or 'retry_window_start' in producer or 'record_retry_window' in session:
        prior = session.get('record_retry_window')
        if (
            not isinstance(prior, dict)
            or prior.get('start') != start
            or producer.get('retry_window_start') != start
            or not aware(prior.get('end'))
            or producer.get('retry_window_end') != prior['end']
            or prior['end'] > ceiling
        ):
            return None
        ceiling = prior['end']
    return (start, ceiling) if start < ceiling else None


def prepare(
    store,
    *,
    uid,
    cid,
    session_id,
    source,
    device_id,
    content_id,
    digest,
    capture_digest,
    audio_start: float,
    audio_end: float,
    upload_session=None,
):
    if (
        not enabled()
        or upload_session is not None
        or source not in ('phone', 'omi')
        or not all(valid_id(v) for v in (uid, cid, session_id, device_id))
        or not valid_digest(content_id)
    ):
        return None
    token = uuid4().hex

    @firestore.transactional
    def reserve(raw):
        tx = FirestoreTransaction(store.client, store.namespace, raw)
        current = read_authority(tx, uid, cid, session_id, source, device_id, content_id)
        if not current:
            return None
        row, session, session_ref, generation, pin, job = current
        now = datetime.now(timezone.utc)
        window = _window(row, session, now)
        if job is not None or window is None:
            return None
        start, end = window
        if not start.timestamp() <= audio_start < audio_end <= end.timestamp():
            return None
        expiry = now + timedelta(seconds=listen_reconnect.LEASE_SECONDS)
        producer = {
            **listen_reconnect.producer(row),
            'token': token,
            'lease_expires_at': expiry,
            'retry_window_start': start,
            'retry_window_end': end,
        }
        session_patch = {
            'listen_producer_token': token,
            'lease_expires_at': expiry,
            'updated_at': now,
            'record_retry_window': {'start': start, 'end': end},
        }
        candidate = Candidate(
            uid,
            cid,
            session_id,
            source,
            device_id,
            content_id,
            start,
            end,
            generation,
            row['data_protection_level'],
            pin,
            expiry,
            capture_digest({**row, listen_reconnect.FIELD: producer}),
            digest({**session, **session_patch}),
            {
                **{
                    k: row[k]
                    for k in (
                        'record_lane_owner',
                        'private_cloud_sync_enabled',
                        'data_protection_level',
                    )
                },
                'id': cid,
                'started_at': start,
                'finished_at': end,
            },
        )
        raw.update(
            conversation_ref(tx.client, {'owner_id': uid, 'conversation_id': cid}),
            {listen_reconnect.FIELD: producer},
        )
        raw.update(session_ref, session_patch)
        return candidate

    try:
        with bump_conversation_epoch(uid, cid, writer=EpochWriter.PRODUCER_CLAIM):
            return run_transactional(store.client, reserve, transient=True)
    except BatchPrivacyBlocked:
        return None
