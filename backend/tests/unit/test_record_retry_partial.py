"""Synthetic owner/session rows through the real fenced transaction and registration."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

from typing import Any

import pytest

from config.record_audio import record_identity, require_record_audio_barrier
from database import listen_batch_reconnect, server_batch_audio
from database.batch_pipeline_privacy import PRIVACY_COLLECTION, privacy_owner_key
from database.batch_pipeline_record_lease_recovery import recovery_segment
from database.batch_pipeline_store import FirestoreStore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import record_retry_partial as retry
from utils.conversations.v3.policy import transcription_pending

UID, CID, SID = 'synthetic', 'capture', 'session'
USER = ('users', UID)
ROW = (*USER, 'conversations', CID)
SESSION = (*USER, 'recording_sessions', SID)
OWNER = ('batch_pipeline_dev_owners', privacy_owner_key(UID))
CONTENT, SEGMENT = record_identity(UID, CID)
JOB = ('batch_pipeline_dev_jobs', SEGMENT)
WAL = 'b' * 64
NOW = datetime.now(timezone.utc)
START = NOW - timedelta(hours=4)
END = START + timedelta(minutes=3)
REQ = dict(
    uid=UID,
    cid=CID,
    session_id=SID,
    source='omi',
    device_id='phone',
    content_id=WAL,
    audio_start=START.timestamp() + 1,
    audio_end=START.timestamp() + 8,
)
PROOF: dict[str, Any] = dict(
    audio_start=START.timestamp() + 1,
    audio_end=START.timestamp() + 8,
    proof_sha256='f' * 64,
    audio_spans=[dict(capture=START.timestamp() + 1, samples=7 * 16000)],
)


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'off')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('RECORD_AUDIO_PARTIAL_ENABLED', 'true')
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    client = StrictFirestore(
        {
            USER: {'private_cloud_sync_enabled': True, 'data_protection_level': 'enhanced'},
            ROW: {
                'id': CID,
                'created_at': START,
                'started_at': START,
                'finished_at': START + timedelta(microseconds=3),
                'recorded_start': START,
                'recorded_end': START,
                'clock': 'live_capture',
                'status': 'in_progress',
                'record_lane_owner': 'batch_live_v1',
                'source': 'omi',
                'client_device_id': 'phone',
                'client_platform': 'ios',
                'language': 'en',
                'server_batch_audio_received': False,
                'private_cloud_sync_enabled': True,
                'data_protection_level': 'enhanced',
                'external_data': {'recording_session_id': SID, 'server_batch_only': True},
                'listen_batch_producer': {
                    'version': 1,
                    'token': 'old',
                    'recording_session_id': SID,
                    'phase': 'active',
                    'drained': False,
                    'boundary_at': END + timedelta(hours=2),
                    'lease_expires_at': END,
                },
            },
            SESSION: {
                'uid': UID,
                'conversation_id': CID,
                'recording_session_id': SID,
                'lifecycle_phase': 'in_progress',
                'listen_producer_token': 'old',
                'lease_expires_at': END,
            },
        }
    )
    return FirestoreStore('batch_pipeline_dev', firestore_client=client)


def test_claim_blocks_old_producer_and_only_publishes_a_partial_once(store):
    rows = store.client.rows
    candidate = retry.prepare(store, **REQ)
    assert candidate and candidate.row['id'] == CID and candidate.row['data_protection_level'] == 'enhanced'
    assert retry.check_authority(store, candidate)
    assert JOB not in rows and rows[ROW]['status'] == 'in_progress'
    assert rows[SESSION]['listen_producer_token'] == rows[ROW]['listen_batch_producer']['token'] != 'old'
    assert retry.prepare(store, **REQ) is None
    assert not listen_batch_reconnect.renew(UID, CID, SID, 'old', now=NOW, firestore_client=store.client)
    assert not server_batch_audio.close_server_batch_audio(
        UID, CID, producer_token='old', firestore_client=store.client
    )
    assert retry.commit(store, candidate, **PROOF)
    row = rows[ROW]
    assert row['status'] == 'completed'
    assert candidate.started_at == candidate.row['started_at'] == START
    assert candidate.finished_at == candidate.row['finished_at'] == END
    assert row['record_retry_partial']['window_start'] == START
    assert row['record_retry_partial']['window_end'] == END
    assert row['started_at'] == row['recorded_start'] == START + timedelta(seconds=1)
    assert row['finished_at'] == row['recorded_end'] == START + timedelta(seconds=8)
    assert row['record_audio_partial']['finished_at'] == row['finished_at']
    assert row['server_batch_audio_end'] == row['finished_at'].timestamp()
    assert row['server_batch_audio_start'] == row['started_at'].timestamp()
    assert not row.get('server_batch_audio_closed') and row['record_audio_closed'] is False
    assert row['listen_batch_producer']['phase'] == 'ended'
    assert row['listen_batch_producer']['drained'] is False
    assert row['record_audio_partial']['retry_proof_sha256'] == PROOF['proof_sha256']
    assert row['record_retry_partial']['content_id'] == WAL
    assert row['record_audio_partial']['reason'] == 'tail_lost_or_unproven'
    assert transcription_pending(row)
    assert row['home_transcription_deadline_at'] > row['home_transcription_pending_at']
    require_record_audio_barrier(row)
    job = rows[JOB]
    assert job['record_snapshot']['started_at'] == row['started_at']
    assert job['record_snapshot']['finished_at'] == row['finished_at']
    assert job['state'] == 'record_pending' and job['partial_coordinator'] is True
    assert job['record_snapshot']['server_batch_only'] is True and job['record_content_id'] == CONTENT
    assert job['conversation_id'] == CID and job['privacy_generation'] == candidate.generation
    before = deepcopy(rows)
    assert not retry.check_authority(store, candidate)
    assert retry.commit(store, candidate, **PROOF)
    assert not retry.commit(
        store,
        candidate,
        audio_start=PROOF['audio_start'],
        audio_end=PROOF['audio_end'],
        audio_spans=PROOF['audio_spans'],
        proof_sha256='a' * 64,
    )
    assert not retry.prepare(store, **REQ)
    assert before == rows


@pytest.mark.parametrize(
    'target,patch',
    [
        (USER, {'private_cloud_sync_enabled': False}),
        (USER, {'data_protection_level': 'e2ee'}),
        (ROW, {'deleted': True}),
        (ROW, {'deferred': True}),
        (ROW, {'uses_custom_stt': True}),
        (ROW, {'discarded': True}),
        (ROW, {'is_locked': True}),
        (ROW, {'private_cloud_sync_enabled': False}),
        (ROW, {'data_protection_level': 'e2ee'}),
        (ROW, {'retained_without_transcription_at': None}),
        (ROW, {'finalization_job_id': 'job'}),
        (ROW, {'sync_merged_into': 'donor'}),
        (ROW, {'record_upload_sessions': {'custody:job': {}}}),
        (ROW, {'record_wal_handoff_present': True}),
        (ROW, {'client_device_id': 'other'}),
        (ROW, {'source': 'phone'}),
        (ROW, {'client_platform': 'web'}),
        (ROW, {'external_data': {'server_batch_only': True, 'recording_session_id': 'other'}}),
        (ROW, {'record_lane_owner': 'batch_sync_v1'}),
        (ROW, {'record_audio_closed': True}),
        (ROW, {'server_batch_audio_closed': True}),
        (ROW, {'server_batch_audio_received': True}),
        (ROW, {'server_batch_audio_received': None}),
        (ROW, {'server_batch_audio_start': START.timestamp()}),
        (ROW, {'server_batch_audio_end': END.timestamp()}),
        (ROW, {'has_content': True}),
        (ROW, {'record_upload_failed': True}),
        (SESSION, {'uid': 'other'}),
        (SESSION, {'conversation_id': 'other'}),
        (SESSION, {'recording_session_id': 'other'}),
        (SESSION, {'listen_producer_token': 'other'}),
        (SESSION, {'lifecycle_phase': 'completed'}),
        (SESSION, {'lease_expires_at': NOW + timedelta(minutes=30)}),
        (OWNER, {'batch_engine': 'go', 'batch_engine_epoch': 1}),
        (JOB, {}),
        ((*USER, 'sync_content_ledger_dev', CONTENT), {}),
        ((*USER, 'sync_content_ledger_dev', WAL), {'engine': 'go'}),
        (ROW, {'record_projection_revision': 1}),
        (('batch_pipeline_dev_jobs', recovery_segment(UID, CID)), {}),
        (('batch_pipeline_dev_intakes', 'bp_' + CONTENT), {}),
        (('batch_pipeline_dev_intakes', 'bp_' + WAL), {}),
    ],
)
@pytest.mark.parametrize('race', [False, True])
def test_fences_before_and_during_storage(store, target, patch, race):
    rows = store.client.rows
    candidate = retry.prepare(store, **REQ) if race else None
    rows.setdefault(target, {}).update(patch)
    before = deepcopy(rows)
    if race:
        assert candidate and not retry.check_authority(store, candidate)
        assert not retry.commit(store, candidate, **PROOF)
    else:
        assert retry.prepare(store, **REQ) is None
    assert rows == before


@pytest.mark.parametrize(
    'patch',
    [
        {'lease_expires_at': NOW + timedelta(hours=1)},
        {'lease_expires_at': None},
        {'drained': True},
        {'recording_session_id': 'other'},
        {'phase': 'ended'},
        {'token': ''},
    ],
)
def test_producer_cannot_be_malformed_or_active(store, patch):
    store.client.rows[ROW]['listen_batch_producer'].update(patch)
    assert retry.prepare(store, **REQ) is None


@pytest.mark.parametrize(
    'key,value',
    [
        ('RECORD_TOKEN_LEASE_MODE', 'serve'),
        ('RECORD_WAL_HANDOFF_ENABLED', 'true'),
        ('RECORD_AUDIO_PARTIAL_ENABLED', 'false'),
    ],
)
def test_mode_drift(store, monkeypatch, key, value):
    candidate = retry.prepare(store, **REQ)
    monkeypatch.setenv(key, value)
    assert not retry.check_authority(store, candidate)
    assert not retry.commit(store, candidate, **PROOF)
    assert JOB not in store.client.rows


@pytest.mark.parametrize(
    'patch',
    [
        {'proof_sha256': ''},
        {'audio_start': float('nan')},
        {'audio_end': float('inf')},
        {'audio_start': START.timestamp() - 2},
        {'audio_end': END.timestamp() + 2},
        {'audio_start': PROOF['audio_end']},
    ],
)
def test_invalid_proof(store, patch):
    candidate = retry.prepare(store, **REQ)
    assert not retry.commit(store, candidate, **{**PROOF, **patch})
    assert JOB not in store.client.rows


@pytest.mark.parametrize(
    'target,patch',
    [
        (ROW, {'finished_at': END + timedelta(seconds=2)}),
        (SESSION, {'updated_at': NOW + timedelta(seconds=2)}),
        (OWNER, {'batch_engine': 'python', 'batch_engine_epoch': 2}),
        ((PRIVACY_COLLECTION, privacy_owner_key(UID)), {'generation': 1}),
    ],
)
def test_cas_includes_both_snapshots_generation_and_python_epoch(store, target, patch):
    candidate = retry.prepare(store, **REQ)
    rows = store.client.rows
    rows.setdefault(target, {}).update(patch)
    assert not retry.check_authority(store, candidate)
    assert not retry.commit(store, candidate, **PROOF)
    assert JOB not in rows


def test_crash_during_retention_expires_and_old_attempt_cannot_publish(store, monkeypatch):
    first = retry.prepare(store, **REQ)
    assert first

    class AfterLease(datetime):
        @classmethod
        def now(cls, tz=None):
            return first.lease_expires_at + timedelta(seconds=1)

    monkeypatch.setattr(retry, 'datetime', AfterLease)
    assert not retry.check_authority(store, first)
    assert not retry.commit(store, first, **PROOF)
    assert JOB not in store.client.rows
    monkeypatch.setattr(retry, 'datetime', datetime)
    for doc in [store.client.rows[ROW]['listen_batch_producer'], store.client.rows[SESSION]]:
        doc['lease_expires_at'] = NOW - timedelta(seconds=5)
    second = retry.prepare(store, **REQ)
    assert second and not retry.check_authority(store, first)
    assert first.finished_at == second.finished_at == END
    extension: dict[str, Any] = {**PROOF, 'audio_end': END.timestamp() + 0.01}
    assert not retry.commit(store, second, **extension)
    assert not retry.commit(store, first, **PROOF)
    assert retry.commit(store, second, **PROOF)


@pytest.mark.parametrize(
    'change', [{'upload_session': 'custody:id'}, {'device_id': ''}, {'session_id': None}, {'content_id': 'x'}]
)
def test_unbound_request(store, change):
    before = deepcopy(store.client.rows)
    assert not retry.prepare(store, **{**REQ, **change})
    assert before == store.client.rows


@pytest.mark.parametrize('field', ['boundary_at', 'producer_lease', 'session_lease'])
def test_window_uses_the_earliest_original_expiry(store, field):
    producer = store.client.rows[ROW]['listen_batch_producer']
    earlier = START + timedelta(seconds=20)
    if field == 'boundary_at':
        producer['boundary_at'] = earlier
    elif field == 'producer_lease':
        producer['lease_expires_at'] = earlier
    else:
        store.client.rows[SESSION]['lease_expires_at'] = earlier
    candidate = retry.prepare(store, **REQ)
    assert candidate and candidate.finished_at == earlier
    late_proof: dict[str, Any] = {**PROOF, 'audio_end': earlier.timestamp() + 1 / 16000}
    assert not retry.commit(store, candidate, **late_proof)
    assert retry.commit(store, candidate, **PROOF)


@pytest.mark.parametrize(
    'patch',
    [
        {'started_at': END},
        {'finished_at': START - timedelta(microseconds=1)},
        {'finished_at': START + timedelta(seconds=1)},
        {'clock': 'frame'},
        {'clock': 'device'},
        {'audio_timeline': [{}]},
        {'recorded_end': END},
        {'recorded_start': None},
        {'capture_time_trust': 'untrusted'},
        {'transcript_segments': [{}]},
        {'last_speech_at': END},
    ],
)
def test_existing_timing_evidence_or_inconsistent_clocks_block_claim(store, patch):
    store.client.rows[ROW].update(patch)
    assert not retry.prepare(store, **REQ)


def test_crash_reclaim_cannot_ignore_missing_window_proof(store):
    first = retry.prepare(store, **REQ)
    assert first
    producer = store.client.rows[ROW]['listen_batch_producer']
    producer.pop('retry_window_end')
    producer['lease_expires_at'] = store.client.rows[SESSION]['lease_expires_at'] = END
    assert not retry.prepare(store, **REQ)
    assert not retry.commit(store, first, **PROOF)


def test_no_recent_wal_admitted_even_with_long_expired_producer_window(store):
    rows = store.client.rows
    producer = rows[ROW]['listen_batch_producer']
    before = datetime.now(timezone.utc)
    producer['lease_expires_at'] = rows[SESSION]['lease_expires_at'] = before - timedelta(minutes=1)
    producer['boundary_at'] = before
    candidate = retry.prepare(store, **REQ)
    after = datetime.now(timezone.utc)
    assert candidate and before - timedelta(minutes=30) <= candidate.finished_at <= after - timedelta(minutes=30)


def test_home_commit_stamp_is_not_a_custody_change_but_other_new_fields_are(store):
    row = store.client.rows[ROW]
    row['home_source_version'] = '1' * 32
    candidate = retry.prepare(store, **REQ)
    assert candidate
    store.client.rows[ROW]['home_source_version'] = '2' * 32
    assert retry.check_authority(store, candidate)
    store.client.rows[ROW]['other_producer_marker'] = True
    assert not retry.check_authority(store, candidate)
    assert not retry.commit(store, candidate, **PROOF)
