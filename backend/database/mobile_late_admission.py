"""Claim a fresh, bounded phone retry. A discarded session alone never authorizes a write."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from google.cloud import firestore

from config import listen_reconnect, mobile_late_upload
from config.record_audio import record_identity
from database import mobile_late_identity, mobile_late_marker as marker, record_retry_partial as fence
from database._client import run_transactional
from database.batch_engine_pin import read_pin
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed, privacy_owner_key
from database.batch_pipeline_record_lease_recovery import recovery_segment
from database.batch_pipeline_store import FirestoreTransaction


def _snapshot(tx, uid, cid, sid, source, device, content_id, *, expected=None):
    if not mobile_late_upload.enabled() or not fence.enabled():
        return None
    ref = tx.client.collection('users').document(uid).collection('recording_sessions').document(sid)
    session = ref.get(transaction=tx.transaction).to_dict() or {}
    m = session.get(marker.FIELD)
    if not isinstance(m, dict) or type(m.get('version')) is not int or m.get('version') != 1:
        return None
    now = datetime.now(timezone.utc)
    start, end, marked = (m.get(k) for k in ('started_at', 'finished_at', 'marked_at'))
    reason = m.get('reason')
    if not (
        reason in ('empty_closed', 'pending_wals')
        and all(type(session.get(k)) is int and session[k] == 1 for k in ('schema_version', 'lifecycle_version'))
        and type(session.get('lifecycle_sequence')) is int
        and type(m.get('sequence')) is int
        and 0 <= m['sequence'] < 2**63 - 1
        and type(m.get('batch_engine_epoch')) is int
        and marker.pending_matches(session, pending=reason == 'pending_wals')
        and type(m.get('file_count')) is int
        and m['file_count'] == (session['capture_end']['pending_wals'] if reason == 'pending_wals' else 1)
        and session.get('lifecycle_phase') == ('discarded' if reason == 'empty_closed' else 'in_progress')
        and session.get('uid') == uid
        and session.get('recording_session_id') == sid
        and session.get('conversation_id') == cid == m.get('conversation_id')
        and session.get('listen_producer_token') == m.get('producer_token')
        and fence.valid_id(m.get('producer_token'))
        and session.get('lifecycle_sequence') == m.get('sequence')
        and session.get('lease_expires_at') == end
        and not session.get('mapping_conflict')
        and 'live_producer_token' not in session
        and m.get('source') == source
        and m.get('client_device_id') == device
        and m.get('client_platform') in ('ios', 'android')
        and fence.aware(start)
        and fence.aware(end)
        and fence.aware(marked)
        and now - timedelta(days=29) < start < end <= marked <= now
        and type(m.get('privacy_generation')) is int
    ):
        return None
    snapshots = {}
    generation = assert_batch_write_allowed(
        tx.client,
        tx.transaction,
        uid,
        conversation_ids=(cid,),
        expected_generation=m['privacy_generation'],
        live=True,
        snapshots=snapshots,
        allow_token_mint=False,
    )
    user = snapshots['user']
    owner = tx.get('owners', privacy_owner_key(uid))
    if marker.python_epoch(owner) != m['batch_engine_epoch']:
        return None
    pin = read_pin(owner)
    if (
        not user
        or user.get('private_cloud_sync_enabled', True) is not True
        or user.get('data_protection_level', 'enhanced') != 'enhanced'
        or pin.engine != 'python'
        or (expected and pin != expected.pin)
    ):
        return None
    content, segment = record_identity(uid, cid)
    if any(
        tx.get_existing(table, key) is not None
        for table, key in (
            ('jobs', segment),
            ('jobs', recovery_segment(uid, cid)),
            ('intakes', 'bp_' + content),
            ('content', f'{uid}/{content}'),
            ('intakes', 'bp_' + content_id),
            ('content', f'{uid}/{content_id}'),
        )
    ):
        return None
    current = tx.get_existing('conversations', f'{uid}/{cid}')
    if reason == 'empty_closed':
        if current is not None:
            return None
        current = dict(
            id=cid,
            uid=uid,
            status='in_progress',
            source=source,
            created_at=start,
            started_at=start,
            finished_at=start,
            language=m['language'],
            client_platform=m['client_platform'],
            client_device_id=device,
            record_lane_owner='batch_live_v1',
            private_cloud_sync_enabled=True,
            data_protection_level='enhanced',
            server_batch_audio_received=False,
            has_content=False,
            deleted=False,
            discarded=False,
            external_data={'recording_session_id': sid, 'server_batch_only': True},
        )
    else:
        from database.conversations import raw_conversation_has_content

        producer = listen_reconnect.producer(current or {})
        if not (
            current
            and type(producer.get('version')) is int
            and marker.empty_preview(current, now)
            and current.get('id') == cid
            and current.get('uid', uid) == uid
            and current.get('record_lane_owner') == 'batch_live_v1'
            and current.get('source') == source
            and current.get('client_device_id') == device
            and current.get('started_at') == start
            and producer.get('deadline_at') == end
            and producer.get('phase') == 'ended'
            and producer.get('drained') is True
            and producer.get('token') == m['producer_token']
            and producer.get('recording_session_id') == sid
            and (current.get('external_data') or {}).get('recording_session_id') == sid
            and not current.get('record_upload_sessions')
            and not current.get('record_upload_failed')
            and not raw_conversation_has_content(uid, current)
            and not current.get('record_retry_partial')
            and (session.get('capture_end') or {}).get('pending_wals')
        ):
            return None
    return current, session, ref, generation, pin, None


def _claimed(row, session):
    """Private input to normal registration. No placeholder is ever published."""
    claim = session['mobile_late_claim']
    m = session[marker.FIELD]
    # The archive hook may set this evidence between the claim and the
    # write. It never grants processing rights or proves coverage.
    row = {k: v for k, v in row.items() if k != 'mobile_batch_archived'}
    return {
        **row,
        'server_batch_audio_closed': False,
        'record_audio_closed': False,
        listen_reconnect.FIELD: {
            'version': 1,
            'recording_session_id': session['recording_session_id'],
            'phase': 'active',
            'token': claim['token'],
            'lease_expires_at': claim['expires_at'],
            'drained': False,
            'boundary_at': m['finished_at'],
            'retry_window_start': m['started_at'],
            'retry_window_end': m['finished_at'],
        },
    }


def recheck(tx, c):
    result = _snapshot(tx, c.uid, c.cid, c.session_id, c.source, c.device_id, c.content_id, expected=c)
    if not result:
        return None
    row, session, ref, generation, pin, _ = result
    if (
        not isinstance(session.get('mobile_late_claim'), dict)
        or session['mobile_late_claim'].get('content_id') != c.content_id
        or session['mobile_late_claim'].get('expires_at') != c.lease_expires_at
        or not mobile_late_identity.available(tx, c.uid, c.content_id, c.late_files, cid=c.cid, sid=c.session_id)
        or session[marker.FIELD]['reason'] != c.late_reason
        or c.lease_expires_at <= datetime.now(timezone.utc)
    ):
        return None
    return _claimed(row, session), session, ref, generation, pin, None


def prepare(store, *, uid, cid, session_id, source, device_id, content_id, audio_start, audio_end, file_ids=None):
    from utils.batch_pipeline.record_retry_partial import capture_digest, row_state

    files = (content_id,) if file_ids is None else tuple(file_ids)
    if (
        source not in ('phone', 'omi')
        or not all(fence.valid_id(v) for v in (uid, cid, session_id, device_id))
        or not fence.valid_digest(content_id)
    ):
        return None

    @firestore.transactional
    def reserve(raw):
        tx = FirestoreTransaction(store.client, store.namespace, raw)
        result = _snapshot(tx, uid, cid, session_id, source, device_id, content_id)
        if not result:
            return None
        row, session, ref, generation, pin, _ = result
        m = session[marker.FIELD]
        start, end = m['started_at'], m['finished_at']
        if len(files) != m['file_count'] or not start.timestamp() <= audio_start < audio_end <= end.timestamp():
            return None
        now = datetime.now(timezone.utc)
        previous = session.get('mobile_late_claim')
        if 'mobile_late_claim' in session:
            if not (
                isinstance(previous, dict)
                and previous.get('content_id') == content_id
                and fence.aware(previous.get('expires_at'))
                and previous['expires_at'] <= now
                and session.get('record_retry_window') == {'start': start, 'end': end}
            ):
                return None
        elif 'record_retry_window' in session:
            return None
        if not mobile_late_identity.reserve(tx, uid, cid, session_id, content_id, files):
            return None
        expiry = now + timedelta(seconds=listen_reconnect.LEASE_SECONDS)
        patch = {
            'mobile_late_claim': {'token': uuid4().hex, 'expires_at': expiry, 'content_id': content_id},
            'record_retry_window': {'start': start, 'end': end},
        }
        session = {**session, **patch}
        row = _claimed(row, session)
        tx.flush()
        raw.update(ref, patch)
        return fence.Candidate(
            uid,
            cid,
            session_id,
            source,
            device_id,
            content_id,
            start,
            end,
            generation,
            'enhanced',
            pin,
            expiry,
            capture_digest(row),
            row_state(session),
            {**row, 'finished_at': end},
            late_reason=m['reason'],
            late_files=files,
        )

    try:
        return run_transactional(store.client, reserve, transient=True)
    except BatchPrivacyBlocked:
        return None
