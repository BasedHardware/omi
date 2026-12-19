"""Go Batch Phase 2a Part 4: the Python native_record dual-route and its custody fence."""

import asyncio
from datetime import datetime, timezone
from typing import Any, cast
import hashlib
import io
import json
import logging
from types import SimpleNamespace
import wave

import pytest
from prometheus_client import REGISTRY

from config import go_batch
from config.record_audio import record_identity
from database.batch_engine_pin import EnginePin
from database.batch_pipeline_privacy import privacy_owner_key
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import go_native_record, go_session, go_session_intake
from utils.batch_pipeline.go_transport import GoAdmissionRefused, GoAdmissionUnavailable
from utils.conversations.v3.policy import NATIVE_MANUAL_STOP

OWNER = 'synthetic-owner'
CID = 'synthetic-conversation'
CONTENT, SEGMENT = record_identity(OWNER, CID)
FENCE = ('content', f'{OWNER}/{CONTENT}')
JOB = ('jobs', SEGMENT)
PIN = ('owners', privacy_owner_key(OWNER))
TARGET = ('conversations', f'{OWNER}/{CID}')
SEALED = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
NOW = 1_800_000_000.0


def pcm(frames, value=1):
    return int(value).to_bytes(2, 'little', signed=True) * frames


SOURCE_A = pcm(16000, 3)
SOURCE_B = pcm(8000, 5)


def ref(source, path, start_frame, offset_frame, frames):
    return {
        'path': path,
        'bucket': 'synthetic-bucket',
        'generation': 7,
        'pcm_sha256': hashlib.sha256(source).hexdigest(),
        'start_frame': start_frame,
        'offset_frame': offset_frame,
        'frames': frames,
    }


def reader(calls=None):
    sources = {'a': SOURCE_A, 'b': SOURCE_B}

    def read(target):
        if calls is not None:
            calls.append(target['path'])
        return sources[target['path']]

    return read


def units():
    # Unit one: 1 s of A, then a 0.25 s hole, then 0.5 s of B. Unit two: the rest of A.
    return [
        (100.0, 1.75, [ref(SOURCE_A, 'a', 0, 0, 16000), ref(SOURCE_B, 'b', 20000, 0, 8000)]),
        (101.75, 0.5, [ref(SOURCE_A, 'a', 0, 8000, 8000)]),
    ]


def conversation(**overrides):
    row = {
        'record_lane_owner': 'batch_live_v1',
        'record_upload_revision': 3,
        'record_sealed_at': SEALED,
        'finished_at': SEALED,
        'finalization_job_id': 'finalization-job',
        'finalization_revision': 2,
        NATIVE_MANUAL_STOP: {'job_id': 'finalization-job', 'revision': 2, 'finished_at': SEALED},
        'language': 'en',
        'source': 'omi',
        'client_device_id': 'device',
    }
    row.update(overrides)
    return row


def pending_row(**overrides):
    row = {
        'state': 'record_pending',
        'owner_id': OWNER,
        'conversation_id': CID,
        'record_content_id': CONTENT,
        'segment_id': SEGMENT,
        'privacy_generation': 4,
        'available_at': NOW - 1,
    }
    row.update(overrides)
    return row


@pytest.fixture
def cohort(monkeypatch):
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_ROUTE', 'on')
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_UID_ALLOWLIST', OWNER)
    monkeypatch.setattr(go_native_record, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_native_record, '_recording_allowed', lambda store, uid, *, external, byok: True)
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: EnginePin('go', 9))


def routed(outcome):
    return REGISTRY.get_sample_value('omi_batch_pipeline_go_native_record_total', {'outcome': outcome}) or 0.0


class ClientStore(MemoryStore):
    client: Any = None


def store_with(pending=None, fence=None):
    store = ClientStore()
    store.rows[JOB] = pending or pending_row()
    store.rows[PIN] = {'batch_engine': 'go', 'batch_engine_epoch': 9}
    store.rows[TARGET] = conversation(status='completed', record_audio_closed=True)
    if fence is not None:
        store.rows[FENCE] = fence
    return store


def workerd(posts, *, admit=None, status=None):
    def call(method, path, uid, body=None, *, byok=None, send_by=None):
        assert uid == OWNER
        if method == 'POST' and path == go_session.ADMISSION_PATH:
            assert body is not None
            end = body.index(b',"chunks":[')
            envelope = json.loads(body[:end] + b'}')
            posts.append(envelope)
            if admit is not None:
                return admit(envelope)
            keys = envelope['chunk_keys']
            return {
                'version': 1,
                'disposition': 'accepted',
                'upload_id': 'bp_go_' + hashlib.sha256(''.join(keys).encode()).hexdigest(),
            }
        assert method == 'GET' and path.startswith('/internal/batch/session-status/')
        handle = path.rsplit('/', 1)[1]
        reply = status(handle) if status is not None else None
        if isinstance(reply, Exception):
            raise reply
        return reply

    return call


@pytest.mark.parametrize(
    ('raw', 'enabled'),
    [(None, False), ('', False), ('off', False), ('on', True), ('ON', False), ('true', False), ('1', False)],
)
def test_route_switch_is_closed_valued_and_never_echoes(monkeypatch, caplog, raw, enabled):
    if raw is None:
        monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_ROUTE', raising=False)
    else:
        monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_ROUTE', raw)
    with caplog.at_level(logging.WARNING):
        assert go_batch.native_record_route_enabled() is enabled
    # Compare the message only. A source line number can contain the invalid value "1".
    warnings = [record.getMessage() for record in caplog.records if record.name == go_batch.__name__]
    if raw in (None, '', 'off', 'on'):
        assert warnings == []
    else:
        assert warnings == ['GO_BATCH_NATIVE_RECORD_ROUTE must be on or off; the native record route stays off']


def test_cohort_needs_the_switch_and_an_explicit_listing(monkeypatch):
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_UID_ALLOWLIST', f' {OWNER} ,other')
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_ROUTE', raising=False)
    assert go_batch.native_record_owner_listed(OWNER)
    assert not go_batch.native_record_cohort_contains(OWNER)
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_ROUTE', 'on')
    assert go_batch.native_record_cohort_contains(OWNER)
    assert not go_batch.native_record_cohort_contains('unlisted')
    assert not go_batch.native_record_cohort_contains('')
    # The external percentage cohort never reaches the record route.
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', 'unlisted')
    assert not go_batch.native_record_cohort_contains('unlisted')


def test_unit_wav_keeps_the_capture_clock_and_reads_each_source_once():
    calls = []
    wav = go_native_record.unit_wav(reader(calls), units()[0][2])
    with wave.open(io.BytesIO(wav)) as audio:
        assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (16000, 1, 2)
        frames = audio.readframes(audio.getnframes())
    assert frames == SOURCE_A + bytes(4000 * 2) + SOURCE_B
    assert calls == ['a', 'b']


@pytest.mark.parametrize(
    'refs',
    [
        [ref(SOURCE_A, 'a', 0, 0, 16000), ref(SOURCE_B, 'b', 100, 0, 10)],  # overlap
        [{**ref(SOURCE_A, 'a', 0, 0, 10), 'pcm_sha256': '0' * 64}],  # changed source
        [ref(SOURCE_A, 'a', 0, 15990, 20)],  # past the source end
        [{**ref(SOURCE_A, 'a', 0, 0, 10), 'sample_rate': 8000}],
    ],
)
def test_unit_wav_refuses_audio_it_cannot_prove(refs):
    with pytest.raises(ValueError):
        go_native_record.unit_wav(reader(), refs)


def test_ranges_end_with_the_audio_and_never_overlap_the_next_unit():
    ranges = go_native_record.record_ranges([(100.0, 1, []), (100.5, 1, [])], [16000, 8000], 3)
    assert ranges == [
        {'start': 100.0, 'end': 100.5, 'revision': 3},
        {'start': 100.5, 'end': 101.0, 'revision': 3},
    ]


def test_finish_evidence_binds_job_revision_and_seal():
    assert go_native_record.finish_evidence(conversation(), 3) == {
        'job_id': 'finalization-job',
        'revision': 2,
        'upload_revision': 3,
        'sealed_at': SEALED.timestamp(),
    }
    assert go_native_record.finish_evidence(conversation(**{NATIVE_MANUAL_STOP: None}), 3) is None
    assert go_native_record.finish_evidence(conversation(finalization_revision=5), 3) is None
    assert go_native_record.finish_evidence(conversation(record_sealed_at=None), 3) is None


@pytest.mark.parametrize(
    ('overrides', 'pending', 'reason'),
    [
        ({'record_audio_partial': True}, {}, 'partial'),
        ({}, {'partial_coordinator': True}, 'partial'),
        ({'discarded': True}, {}, 'discarded'),
        ({'deleted': True}, {}, 'discarded'),
        ({'uses_custom_stt': True}, {}, 'byok'),
        ({}, {'policy': {'provider_reason': 'byok'}}, 'byok'),
        ({'record_wal_handoff_present': True}, {}, 'wal_present'),
        ({'record_upload_revision': 0}, {}, 'revision'),
        ({'record_lane_owner': 'batch_sync_v1'}, {}, 'not_native'),
        ({'server_batch_only': True}, {}, 'server_batch_only_declared'),
        ({'server_batch_only': True, 'language': 'multi'}, {}, 'server_batch_only_auto'),
    ],
)
def test_ineligible_recordings_stay_on_python(overrides, pending, reason):
    assert go_native_record.ineligible(pending_row(**pending), conversation(**overrides), units()) == reason


def test_long_recordings_stay_whole_on_python():
    long = [(0.0, go_native_record.MAX_ROUTE_SECONDS + 1, [])]
    assert go_native_record.ineligible(pending_row(), conversation(), long) == 'too_long'


def test_off_does_no_io(monkeypatch):
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_ROUTE', raising=False)
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_UID_ALLOWLIST', raising=False)

    class NoStore:
        def run(self, body):
            raise AssertionError('no store access while off')

    assert asyncio.run(go_native_record.resume(NoStore(), pending_row(), conversation(), now=NOW)) is None
    skipped = go_native_record._SKIPPED.labels('recheck')
    before = skipped._value.get()
    assert asyncio.run(go_native_record.route(NoStore(), pending_row(), conversation(), units(), None, now=NOW)) is None
    assert skipped._value.get() == before + 1


def test_accepted_route_fences_python_before_one_record_request(cohort, monkeypatch):
    posts, fences_at_post = [], []
    store = store_with()

    def admit(envelope):
        fences_at_post.append(dict(store.rows.get(FENCE, {})))
        keys = envelope['chunk_keys']
        return {
            'version': 1,
            'disposition': 'accepted',
            'upload_id': 'bp_go_' + hashlib.sha256(''.join(keys).encode()).hexdigest(),
        }

    monkeypatch.setattr(go_session, '_call', workerd(posts, admit=admit))
    outcome = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))

    assert outcome is not None and outcome['outcome'] == 'go'
    assert len(posts) == 1
    envelope = posts[0]
    assert envelope['kind'] == 'native_record'
    assert envelope['record_ranges'] == [
        {'start': 100.0, 'end': 101.75, 'revision': 3},
        {'start': 101.75, 'end': 102.25, 'revision': 3},
    ]
    assert envelope['finish'] == {
        'job_id': 'finalization-job',
        'revision': 2,
        'upload_revision': 3,
        'sealed_at': SEALED.timestamp(),
    }
    assert 'content_id' not in envelope
    # The fence was durable before workerd saw any audio, and marked in flight.
    at_post = fences_at_post[0]
    assert at_post['engine'] == 'go' and at_post['job_id'] == outcome['job_id']
    assert at_post['submit_state'] == 'submitting'
    assert at_post['submit_lease_until'] == NOW + go_native_record.SUBMIT_LEASE_SECONDS
    fence, job = store.rows[FENCE], store.rows[JOB]
    assert (fence['kind'], fence['upload_revision'], fence['status']) == ('native_record', 3, 'go_session_receipt')
    assert (fence['submit_state'], fence['submitted_at']) == ('submitted', NOW)
    assert fence['claim_token'] == job[go_native_record.MARKER]['claim_token'] == at_post['claim_token']
    assert job['state'] == 'record_pending'
    assert job[go_native_record.MARKER]['handle'] == outcome['job_id']
    assert job['available_at'] == NOW + go_native_record.POLL_SECONDS


def test_python_admit_is_fenced_by_the_go_receipt(cohort, monkeypatch):
    from database.batch_pipeline_intake import admit
    from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem
    from config.batch_pipeline import Priority

    monkeypatch.setattr(go_session, '_call', workerd([]))
    store = store_with()
    asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    item = WorkItem(
        SEGMENT, OWNER, 100.0, 'record:pending', 1.0, Priority.FRESH, conversation_id=CID, privacy_generation=4
    )
    binding = ProjectionBinding(
        OWNER, 'bp_' + CONTENT, CONTENT, (SEGMENT,), target_conversation_id=CID, privacy_generation=4
    )
    result = admit(cast(Any, store), [item], binding, NOW, namespace='synthetic')
    assert result['outcome'] == 'busy'


def test_retention_after_discovery_blocks_both_admission_transactions(cohort, monkeypatch):
    from config.batch_pipeline import Priority
    from database.batch_pipeline_intake import admit
    from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem

    store = store_with()
    store.rows[TARGET]['retained_without_transcription_at'] = False
    posts = []
    monkeypatch.setattr(go_session, '_call', workerd(posts))
    outcome = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    assert outcome == {'outcome': 'go_held'}
    assert not posts and not store.rows.get(FENCE)

    item = WorkItem(
        SEGMENT, OWNER, 100.0, 'record:pending', 1.0, Priority.FRESH, conversation_id=CID, privacy_generation=4
    )
    binding = ProjectionBinding(
        OWNER,
        'bp_' + CONTENT,
        CONTENT,
        (SEGMENT,),
        target_conversation_id=CID,
        privacy_generation=4,
        record_origin=True,
        native_record=True,
    )
    with pytest.raises(ValueError, match='registered record target unavailable'):
        admit(cast(Any, store), [item], binding, NOW, namespace='synthetic')
    assert not store.rows.get(FENCE) and store.rows[JOB]['state'] == 'record_pending'


def test_definitive_refusal_hands_back_to_python_in_the_same_pass(cohort, monkeypatch):
    def admit(envelope):
        raise GoAdmissionRefused('403')

    monkeypatch.setattr(go_session, '_call', workerd([], admit=admit, status=lambda handle: pytest.fail('no poll')))
    store = store_with()
    from database import record_pause_custody as custody

    store.rows[TARGET][custody.EXPOSED] = True
    before = routed('fallback_refused')
    outcome = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    assert store.rows[JOB][custody.EXPOSED] and custody.OUTCOME not in store.rows[JOB]
    assert outcome is None
    assert store.rows[FENCE] == {}
    assert go_native_record.MARKER not in store.rows[JOB]
    assert store.rows[JOB]['state'] == 'record_pending'
    assert routed('fallback_refused') == before + 1


@pytest.mark.parametrize('failure', ['5xx', 'no_receipt'])
def test_ambiguous_admission_stays_go_owned_and_is_not_polled_in_the_same_pass(cohort, monkeypatch, failure):
    def admit(envelope):
        if failure == '5xx':
            raise GoAdmissionUnavailable('5xx')
        return None  # 404/410 on the POST itself: no receipt, but not a refusal.

    monkeypatch.setattr(go_session, '_call', workerd([], admit=admit, status=lambda handle: pytest.fail('no poll')))
    store = store_with()
    outcome = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    assert outcome is not None and outcome['outcome'] == 'go_pending'
    assert go_native_record.go_owned(store.rows[FENCE])
    # Never "submitted": workerd may still commit an ambiguous request.
    assert store.rows[FENCE]['submit_state'] == 'ambiguous'
    assert store.rows[JOB]['available_at'] == NOW + go_native_record.POLL_SECONDS


def test_a_python_owned_recording_never_moves(cohort, monkeypatch):
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('no workerd call'))
    store = store_with(fence={'dispatch_protocol': 'batch_v1', 'job_id': 'bp_' + CONTENT})
    assert asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW)) is None


def test_forward_handoff_admits_native_records(cohort, monkeypatch):
    store = store_with()
    store.rows[PIN]['batch_engine'] = 'to_go'
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: EnginePin('to_go', 9))
    posts = []
    monkeypatch.setattr(go_session, '_call', workerd(posts))
    result = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    assert result and result['outcome'] == 'go'
    assert len(posts) == 1 and store.rows[FENCE]['engine_epoch'] == 9


@pytest.mark.parametrize('engine', ['python', 'to_python'])
def test_reverse_pin_does_not_route(cohort, monkeypatch, engine):
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: EnginePin(engine, 9))
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('no workerd call'))
    store = store_with()
    assert asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW)) is None
    assert FENCE not in store.rows


def test_oversized_record_is_never_split(cohort, monkeypatch):
    monkeypatch.setattr(go_session, 'MAX_ADMISSION_BYTES', 70_000)
    posts = []
    monkeypatch.setattr(go_session, '_call', workerd(posts, status=lambda handle: None))
    store = store_with()
    assert asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW)) is None
    assert posts == []
    assert store.rows[FENCE] == {}


H1, H2 = 'bp_go_' + 'a' * 64, 'bp_go_' + 'b' * 64
T1, T2 = 'token-one', 'token-two'


def go_fence(handle=H1, token=T1, *, state='submitted', lease: float | None = NOW + 600, revision=3):
    return {
        'engine': 'go',
        'kind': 'native_record',
        'engine_epoch': 9,
        'job_id': handle,
        'claim_token': token,
        'submit_state': state,
        'submit_lease_until': lease,
        'status': 'go_session_receipt',
        'upload_revision': revision,
        'routed_at': NOW,
    }


def go_owned_store(*, state='submitted', lease: float | None = NOW + 600, **pending: Any):
    marker = {'handle': H1, 'claim_token': T1, 'upload_revision': 3, 'engine_epoch': 9, 'routed_at': NOW}
    fence = go_fence(state=state, lease=lease)
    return store_with(pending_row(**{go_native_record.MARKER: marker}, **pending), fence), marker


@pytest.mark.parametrize(('failed', 'outcome'), [(0, 'completed'), (1, 'completed_partial')])
def test_completed_session_closes_the_obligation(monkeypatch, failed, outcome):
    store, marker = go_owned_store()
    status = {'job_id': marker['handle'], 'status': 'completed', 'failed_segments': failed}
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: status))
    before = routed(outcome)
    result = asyncio.run(go_native_record.resume(store, store.rows[JOB], conversation(), now=NOW + 700))
    assert result == {'outcome': 'go_completed', 'job_id': marker['handle']}
    assert store.rows[JOB]['state'] == 'committed'
    assert routed(outcome) == before + 1


@pytest.mark.parametrize('status', [None, 'failed'])
def test_absent_or_failed_session_hands_back(monkeypatch, status):
    store, marker = go_owned_store()
    reply = None if status is None else {'job_id': marker['handle'], 'status': 'failed'}
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: reply))
    assert asyncio.run(go_native_record.resume(store, store.rows[JOB], conversation(), now=NOW + 700)) is None
    assert store.rows[FENCE] == {}
    assert store.rows[JOB]['state'] == 'record_pending'


@pytest.mark.parametrize(
    ('reply', 'outcome'),
    [({'status': 'processing'}, 'stalled'), (GoAdmissionUnavailable('down'), 'stalled')],
)
def test_unpublished_session_stays_go_owned_and_counts_as_stalled(monkeypatch, reply, outcome):
    store, marker = go_owned_store()
    status = reply if isinstance(reply, Exception) else {'job_id': marker['handle'], **reply}
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: status))
    now = NOW + go_native_record.STALL_SECONDS + 1
    before = routed(outcome)
    result = asyncio.run(go_native_record.resume(store, store.rows[JOB], conversation(), now=now))
    assert result is not None and result['outcome'] == 'go_pending'
    assert go_native_record.go_owned(store.rows[FENCE])
    assert store.rows[JOB]['available_at'] == now + go_native_record.POLL_SECONDS
    assert routed(outcome) == before + 1


def test_reseal_of_a_go_owned_recording_is_held_without_the_route(monkeypatch):
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_ROUTE', raising=False)
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('no workerd call'))
    store, _ = go_owned_store()
    result = asyncio.run(
        go_native_record.resume(store, store.rows[JOB], conversation(record_upload_revision=4), now=NOW)
    )
    assert result == {'outcome': 'go_held'}
    assert go_native_record.go_owned(store.rows[FENCE])
    assert store.rows[JOB]['available_at'] == NOW + go_native_record.POLL_SECONDS


def test_reseal_of_a_go_owned_recording_routes_the_new_revision_to_go(cohort, monkeypatch):
    posts = []
    monkeypatch.setattr(
        go_session, '_call', workerd(posts, status=lambda handle: {'job_id': handle, 'status': 'completed'})
    )
    store, _ = go_owned_store()
    store.rows[TARGET]['record_upload_revision'] = 4
    current = conversation(record_upload_revision=4)
    proven = asyncio.run(go_native_record.resume(store, store.rows[JOB], current, now=NOW))
    assert proven is not None
    assert proven == {
        'outcome': go_native_record.REROUTE,
        'verified_terminal_handle': H1,
        'verified_terminal_token': T1,
    }
    outcome = asyncio.run(
        go_native_record.route(
            store,
            store.rows[JOB],
            current,
            units(),
            reader(),
            verified_terminal_handle=proven['verified_terminal_handle'],
            verified_terminal_token=proven['verified_terminal_token'],
            now=NOW,
        )
    )
    assert outcome is not None and outcome['outcome'] == 'go'
    assert {r['revision'] for r in posts[0]['record_ranges']} == {4}
    assert store.rows[FENCE]['upload_revision'] == 4


def test_ineligible_reseal_of_a_go_owned_recording_is_held_not_split(cohort, monkeypatch):
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('no workerd call'))
    store, _ = go_owned_store()
    current = conversation(record_upload_revision=4, record_wal_handoff_present=True)
    outcome = asyncio.run(
        go_native_record.route(
            store,
            store.rows[JOB],
            current,
            units(),
            reader(),
            verified_terminal_handle=H1,
            verified_terminal_token=T1,
            now=NOW,
        )
    )
    assert outcome == {'outcome': 'go_held'}
    assert go_native_record.go_owned(store.rows[FENCE])


@pytest.mark.parametrize('status', ['completed', 'processing'])
def test_admit_recording_settles_a_go_owned_recording_before_any_listing(monkeypatch, status):
    from unittest.mock import MagicMock

    from utils.batch_pipeline import live

    store, marker = go_owned_store()
    store.client = MagicMock()
    row = conversation(status='completed', record_audio_closed=True)
    snapshot = store.client.collection.return_value.document.return_value.collection.return_value.document
    snapshot.return_value.get.return_value.to_dict.return_value = row
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setattr(live, 'require_record_audio_barrier', lambda current: {})
    monkeypatch.setattr(live, 'create_storage_client', lambda: pytest.fail('Python listing reached'))
    reply = {'job_id': marker['handle'], 'status': status}
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: reply))
    pending = {**store.rows[JOB], 'record_snapshot': row}
    result = asyncio.run(live.admit_recording(store, pending, now=NOW + 700))
    assert result is not None and result['outcome'] == ('go_completed' if status == 'completed' else 'go_pending')


def _serving_off_admission(monkeypatch, row, store=None):
    from unittest.mock import MagicMock

    from utils.batch_pipeline import live

    store = store or store_with()
    store.client = MagicMock()
    snapshot = store.client.collection.return_value.document.return_value.collection.return_value.document
    snapshot.return_value.get.return_value.to_dict.return_value = row
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setattr(live, 'require_record_audio_barrier', lambda current: {})
    monkeypatch.setattr(live, 'admit_record_units', lambda *a, **k: pytest.fail('Python admission reached'))
    monkeypatch.setattr(live, 'drain_partial', lambda *a, **k: pytest.fail('Python partial admission reached'))
    pending = {**store.rows[JOB], 'record_snapshot': row}
    return live, store, pending


@pytest.mark.parametrize('in_cohort', [False, True])
def test_serving_off_refuses_before_any_audio_io_when_go_cannot_take_it(request, monkeypatch, in_cohort):
    """SCA-7495: outside the Go cohort, or a partial capture, the row stays record_pending (backs off)."""
    from config.record_drain import PYTHON_SERVING_OFF, failure_backs_off

    if in_cohort:
        request.getfixturevalue('cohort')
    else:
        monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_ROUTE', raising=False)
    row = conversation(status='completed', record_audio_closed=True, record_audio_partial=in_cohort)
    live, store, pending = _serving_off_admission(monkeypatch, row)
    monkeypatch.setattr(live, 'create_storage_client', lambda: pytest.fail('audio I/O reached'))
    skipped = go_native_record._SKIPPED.labels('caller')
    before = skipped._value.get()
    with pytest.raises(ValueError) as error:
        asyncio.run(live.admit_recording(store, pending, now=NOW, python_admission=False))
    assert skipped._value.get() == before + int(not in_cohort)  # Partial captures never check the cohort.
    assert str(error.value) == PYTHON_SERVING_OFF and failure_backs_off(error.value)
    assert store.rows[JOB]['state'] == 'record_pending'


def _stub_record_audio(monkeypatch, live):
    from unittest.mock import AsyncMock, MagicMock

    monkeypatch.setattr(live, 'create_storage_client', MagicMock)
    monkeypatch.setattr(live, 'create_artifact_store', lambda *a: MagicMock())
    monkeypatch.setattr(live, 'list_audio_chunks', lambda *a, **k: [{'path': 'a'}])
    monkeypatch.setattr(
        live, 'authorize_record_language', AsyncMock(return_value=(SimpleNamespace(level='standard'), None))
    )
    monkeypatch.setattr(live, 'native_finish_route', lambda *a: None)
    monkeypatch.setattr(live, 'precheck_fragment_tail', lambda *a: None)
    monkeypatch.setattr(live, 'retained_record_units', lambda *a, **k: (unit for unit in units()))
    monkeypatch.setattr(live, 'validate_record_tail', lambda *a: None)


@pytest.mark.parametrize('skip', [False, True])
def test_serving_off_refuses_python_fallback_when_go_declines(cohort, monkeypatch, skip):
    from unittest.mock import AsyncMock

    from config.record_drain import PYTHON_SERVING_OFF

    row = conversation(status='completed', record_audio_closed=True)
    live, store, pending = _serving_off_admission(monkeypatch, row)
    _stub_record_audio(monkeypatch, live)
    checks = iter([True, not skip])
    monkeypatch.setattr(go_native_record, 'native_record_cohort_contains', lambda uid: next(checks))
    skipped = go_native_record._SKIPPED.labels('caller')
    before = skipped._value.get()
    route = AsyncMock(return_value=None)
    monkeypatch.setattr(go_native_record, 'route', route)
    with pytest.raises(ValueError, match=PYTHON_SERVING_OFF):
        asyncio.run(live.admit_recording(store, pending, now=NOW, python_admission=False))
    assert route.await_count == int(not skip)
    assert skipped._value.get() == before + int(skip)
    assert store.rows[JOB]['state'] == 'record_pending'


def test_partial_reseal_of_a_go_owned_recording_is_held_before_partial_drain(cohort, monkeypatch):
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('no workerd call'))
    store, _ = go_owned_store()
    current = conversation(record_upload_revision=4, record_audio_partial=True)
    assert asyncio.run(go_native_record.resume(store, store.rows[JOB], current, now=NOW)) == {'outcome': 'go_held'}


@pytest.mark.parametrize(
    'profile,language,reason',
    [
        (True, 'en', 'profile_distrust'),
        (True, 'multi', 'profile_distrust'),
        (False, 'en-US', 'server_batch_only_declared'),
        (False, 'auto', 'server_batch_only_auto'),
        (False, None, 'server_batch_only_auto'),
    ],
)
def test_language_decline_counts_only_the_first_gate(cohort, profile, language, reason):
    pending = pending_row(record_snapshot={'server_batch_only': True, 'language': language})
    store = store_with(pending)
    before = routed('ineligible')
    counts = {key: counter._value.get() for key, counter in go_native_record._DECLINES.items()}
    result = asyncio.run(go_native_record.route(store, pending, conversation(), units(), None, untrusted_pin=profile))
    assert result is None and not store.rows.get(FENCE)
    assert routed('ineligible') == before + 1
    for key, counter in go_native_record._DECLINES.items():
        assert counter._value.get() == counts[key] + int(key == reason)


def test_untrusted_language_pin_stays_on_python():
    assert go_native_record.ineligible(pending_row(), conversation(), units(), untrusted_pin=True) == 'profile_distrust'


def test_attribution_failure_does_not_block_python_fallback(cohort, monkeypatch):
    def broken():
        raise RuntimeError('counter unavailable')

    monkeypatch.setattr(go_native_record._DECLINES['profile_distrust'], 'inc', broken)
    store = store_with()
    result = asyncio.run(
        go_native_record.route(store, pending_row(), conversation(), units(), None, untrusted_pin=True)
    )
    assert result is None and not store.rows.get(FENCE)


def test_native_decline_never_labels_unrecognized_values():
    before = go_native_record._DECLINES['other']._value.get()
    go_native_record._observe('ineligible', CONTENT, 'unknown-synthetic-reason')
    assert go_native_record._DECLINES['other']._value.get() == before + 1
    assert all(
        sample.labels['reason'] in go_native_record._DECLINES
        for metric in go_native_record._INELIGIBLE.collect()
        for sample in metric.samples
    )


@pytest.mark.parametrize('prior', [{'status': 'processing'}, GoAdmissionUnavailable('down')])
def test_reseal_is_held_while_the_prior_go_session_can_still_publish(cohort, monkeypatch, prior):
    posts = []
    reply = prior if isinstance(prior, Exception) else {'job_id': 'bp_go_' + 'a' * 64, **prior}
    monkeypatch.setattr(go_session, '_call', workerd(posts, status=lambda handle: reply))
    store, marker = go_owned_store()
    store.rows[TARGET]['record_upload_revision'] = 4
    current = conversation(record_upload_revision=4)
    assert asyncio.run(go_native_record.resume(store, store.rows[JOB], current, now=NOW)) == {'outcome': 'go_held'}
    assert posts == []
    assert store.rows[FENCE]['job_id'] == marker['handle']


def test_claim_replaces_only_the_exact_fence_proven_terminal(cohort):
    claim = getattr(go_native_record, '_claim')
    store, marker = go_owned_store()
    store.rows[TARGET]['record_upload_revision'] = 4
    new = {**marker, 'handle': H2, 'claim_token': T2, 'upload_revision': 4}
    lease = NOW + go_native_record.SUBMIT_LEASE_SECONDS
    # No proof, a different handle, or the right handle with another claim's token: never.
    assert claim(store, OWNER, CONTENT, SEGMENT, new, NOW, None, None, lease_until=lease) == 'live'
    assert claim(store, OWNER, CONTENT, SEGMENT, new, NOW, 'bp_go_' + 'c' * 64, T1, lease_until=lease) == 'live'
    assert claim(store, OWNER, CONTENT, SEGMENT, new, NOW, H1, 'another-claim', lease_until=lease) == 'live'
    assert store.rows[FENCE]['job_id'] == H1
    assert claim(store, OWNER, CONTENT, SEGMENT, new, NOW, H1, T1, lease_until=lease) == 'claimed'
    assert (store.rows[FENCE]['job_id'], store.rows[FENCE]['claim_token']) == (H2, T2)
    assert store.rows[FENCE]['submit_lease_until'] == lease


def test_submit_lease_outlasts_the_whole_admission_request():
    # After the last byte, connect plus one reply read fit inside the handoff margin.
    assert go_native_record.SUBMIT_HANDOFF_MARGIN_SECONDS > go_session.HTTP_TIMEOUT_SECONDS + 3
    assert 0 < go_native_record.SUBMIT_HANDOFF_MARGIN_SECONDS < go_native_record.SUBMIT_LEASE_SECONDS
    assert go_native_record.send_deadline(NOW) == NOW - go_native_record.SUBMIT_HANDOFF_MARGIN_SECONDS


def test_route_hands_the_send_deadline_to_the_admission(cohort, monkeypatch):
    """The cutoff comes from the lease the claim stored, even when the drain's clock is stale."""
    seen, fences = [], []
    store = store_with()

    def call(method, path, uid, body=None, *, byok=None, send_by=None):
        seen.append(send_by)
        fences.append(dict(store.rows[FENCE]))
        assert body is not None
        keys = json.loads(body[: body.index(b',"chunks":[')] + b'}')['chunk_keys']
        return {
            'version': 1,
            'disposition': 'accepted',
            'upload_id': 'bp_go_' + hashlib.sha256(''.join(keys).encode()).hexdigest(),
        }

    monkeypatch.setattr(go_session, '_call', call)
    monkeypatch.setattr(go_native_record, 'time', SimpleNamespace(time=lambda: 5_000.0))
    asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    lease = fences[0]['submit_lease_until']
    assert lease == NOW + go_native_record.SUBMIT_LEASE_SECONDS
    assert seen == [lease - go_native_record.SUBMIT_HANDOFF_MARGIN_SECONDS]


def test_bounded_send_stops_before_the_last_byte_once_the_deadline_passes(monkeypatch):
    bounded = getattr(go_session, '_bounded')
    monkeypatch.setattr(go_session, 'SEND_SLICE_BYTES', 2)
    clock = iter([0.0, 0.0, 10.0])
    monkeypatch.setattr(go_session, 'time', SimpleNamespace(time=lambda: next(clock)))
    sent = []
    with pytest.raises(TimeoutError):
        for piece in bounded(b'abcdef', 5.0):
            sent.append(piece)
    assert b''.join(sent) == b'abcd'


@pytest.mark.parametrize(
    ('code', 'refused'), [(401, True), (403, True), (422, True), (500, False), (503, False), (429, False)]
)
def test_only_401_403_and_422_are_definitive_refusals(monkeypatch, code, refused):
    import httpx
    from unittest.mock import MagicMock

    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://synthetic.invalid/')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic-workerd')
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda request, audience: 'synthetic-oidc')
    handler = MagicMock(side_effect=lambda request: httpx.Response(code, content=b'{}'))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        with pytest.raises(GoAdmissionUnavailable) as raised:
            getattr(go_session, '_submit')(OWNER, b'{}', H1, send_by=10**10)
    assert isinstance(raised.value, GoAdmissionRefused) is refused


# Interleaving A: drain 1's resume() sees an empty ledger; drain 2 then claims and is submitting.


def test_interleaving_a_route_never_replaces_a_fence_claimed_after_resume(cohort, monkeypatch):
    posts = []
    monkeypatch.setattr(go_session, '_call', workerd(posts, status=lambda handle: pytest.fail('no poll')))
    store = store_with()
    pending = dict(store.rows[JOB])
    assert asyncio.run(go_native_record.resume(store, pending, conversation(), now=NOW)) is None
    # Drain 2 claims and is still submitting.
    drain2 = go_fence(H1, T2, state='submitting', lease=NOW + go_native_record.SUBMIT_LEASE_SECONDS)
    store.rows[FENCE] = drain2
    store.rows[JOB] = {**store.rows[JOB], go_native_record.MARKER: {'handle': H1, 'claim_token': T2}}
    before = routed('held_live_fence')
    outcome = asyncio.run(go_native_record.route(store, pending, conversation(), units(), reader(), now=NOW + 1))
    assert outcome == {'outcome': 'go_held'}
    assert posts == []
    assert store.rows[FENCE] == drain2
    assert routed('held_live_fence') == before + 1


def test_interleaving_a_claim_racing_inside_route_fails_closed(cohort, monkeypatch):
    """Drain 2 claims between drain 1's fence read in route() and drain 1's own claim."""
    posts = []
    monkeypatch.setattr(go_session, '_call', workerd(posts, status=lambda handle: pytest.fail('no poll')))
    store = store_with()
    pending = dict(store.rows[JOB])
    drain2 = go_fence(H2, T2, state='submitting', lease=NOW + go_native_record.SUBMIT_LEASE_SECONDS)
    real_claim = getattr(go_native_record, '_claim')

    def raced(*args, **kwargs):
        store.rows[FENCE] = drain2
        return real_claim(*args, **kwargs)

    monkeypatch.setattr(go_native_record, '_claim', raced)
    outcome = asyncio.run(go_native_record.route(store, pending, conversation(), units(), reader(), now=NOW))
    assert outcome == {'outcome': 'go_held'}
    assert posts == []
    assert store.rows[FENCE] == drain2
    assert go_native_record.MARKER not in store.rows[JOB]


# Interleaving B: drain 1 claimed and is submitting; workerd has not created the session yet.


def test_interleaving_b_absent_within_the_submit_lease_holds(monkeypatch):
    lease = NOW + go_native_record.SUBMIT_LEASE_SECONDS
    store, _ = go_owned_store(state='submitting', lease=lease)
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: None))
    before = routed('held_in_flight')
    result = asyncio.run(go_native_record.resume(store, store.rows[JOB], conversation(), now=NOW + 5))
    assert result == {'outcome': 'go_held'}
    assert store.rows[FENCE] == go_fence(state='submitting', lease=lease)
    assert go_native_record.MARKER in store.rows[JOB]
    assert routed('held_in_flight') == before + 1
    # Even a direct handback attempt by a non-owner is refused inside the transaction.
    handback = getattr(go_native_record, '_handback')
    assert handback(store, OWNER, CONTENT, SEGMENT, H1, T1, NOW + 5) == 'held'
    assert go_native_record.go_owned(store.rows[FENCE])


def test_interleaving_b_absent_hands_back_once_submitted(monkeypatch):
    lease = NOW + go_native_record.SUBMIT_LEASE_SECONDS
    store, _ = go_owned_store(state='submitting', lease=lease)
    submitted = getattr(go_native_record, '_submitted')
    assert submitted(store, OWNER, CONTENT, H1, T1, NOW + 10)
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: None))
    assert asyncio.run(go_native_record.resume(store, store.rows[JOB], conversation(), now=NOW + 20)) is None
    assert store.rows[FENCE] == {}
    assert go_native_record.MARKER not in store.rows[JOB]


def test_interleaving_b_owner_still_completes_after_a_held_resume(cohort, monkeypatch):
    """Drain 2 polls while drain 1's POST is in flight; drain 1 then finishes and keeps custody."""
    store = store_with()
    holds = []

    def admit(envelope):
        holds.append(asyncio.run(go_native_record.resume(store, dict(store.rows[JOB]), conversation(), now=NOW + 1)))
        keys = envelope['chunk_keys']
        return {
            'version': 1,
            'disposition': 'accepted',
            'upload_id': 'bp_go_' + hashlib.sha256(''.join(keys).encode()).hexdigest(),
        }

    monkeypatch.setattr(go_session, '_call', workerd([], admit=admit, status=lambda handle: None))
    outcome = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    assert holds == [{'outcome': 'go_held'}]
    assert outcome is not None and outcome['outcome'] == 'go'
    assert store.rows[FENCE]['submit_state'] == 'submitted'


def test_reseal_never_reads_an_in_flight_prior_as_terminal(cohort, monkeypatch):
    lease = NOW + go_native_record.SUBMIT_LEASE_SECONDS
    store, _ = go_owned_store(state='submitting', lease=lease)
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('no workerd call'))
    store.rows[TARGET]['record_upload_revision'] = 4
    current = conversation(record_upload_revision=4)
    assert asyncio.run(go_native_record.resume(store, store.rows[JOB], current, now=NOW + 5)) == {'outcome': 'go_held'}
    assert store.rows[FENCE]['job_id'] == H1


def test_malformed_submit_lease_fails_closed(monkeypatch):
    store, _ = go_owned_store(state='submitting', lease=None)
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: None))
    result = asyncio.run(go_native_record.resume(store, store.rows[JOB], conversation(), now=NOW + 10**6))
    assert result == {'outcome': 'go_held'}
    assert go_native_record.go_owned(store.rows[FENCE])


# Terminal proof threaded from resume() into route().


@pytest.mark.parametrize('replaced', [False, True])
def test_verified_terminal_replacement_needs_the_ledger_to_still_hold_it(cohort, monkeypatch, replaced):
    posts = []
    monkeypatch.setattr(
        go_session, '_call', workerd(posts, status=lambda handle: {'job_id': handle, 'status': 'completed'})
    )
    store, _ = go_owned_store()
    store.rows[TARGET]['record_upload_revision'] = 4
    current = conversation(record_upload_revision=4)
    proven = asyncio.run(go_native_record.resume(store, dict(store.rows[JOB]), current, now=NOW))
    assert proven is not None and proven['verified_terminal_handle'] == H1
    drain2 = go_fence(H2, T2, state='submitting', lease=NOW + 600, revision=4)
    if replaced:
        # Another drain proved H1 terminal too and already replaced it with H2.
        store.rows[FENCE] = drain2
    outcome = asyncio.run(
        go_native_record.route(
            store,
            dict(store.rows[JOB]),
            current,
            units(),
            reader(),
            verified_terminal_handle=proven['verified_terminal_handle'],
            verified_terminal_token=proven['verified_terminal_token'],
            now=NOW + 1,
        )
    )
    if replaced:
        assert outcome == {'outcome': 'go_held'}
        assert posts == []
        assert store.rows[FENCE] == drain2
    else:
        assert outcome is not None and outcome['outcome'] == 'go'
        assert len(posts) == 1
        assert store.rows[FENCE]['upload_revision'] == 4
        assert store.rows[FENCE]['claim_token'] != T1


def test_verified_terminal_replacement_fails_closed_when_replaced_inside_route(cohort, monkeypatch):
    posts = []
    monkeypatch.setattr(go_session, '_call', workerd(posts, status=lambda handle: pytest.fail('no poll')))
    store, _ = go_owned_store()
    drain2 = go_fence(H2, T2, state='submitting', lease=NOW + 600, revision=4)
    real_claim = getattr(go_native_record, '_claim')

    def raced(*args, **kwargs):
        store.rows[FENCE] = drain2
        return real_claim(*args, **kwargs)

    monkeypatch.setattr(go_native_record, '_claim', raced)
    outcome = asyncio.run(
        go_native_record.route(
            store,
            dict(store.rows[JOB]),
            conversation(record_upload_revision=4),
            units(),
            reader(),
            verified_terminal_handle=H1,
            verified_terminal_token=T1,
            now=NOW,
        )
    )
    assert outcome == {'outcome': 'go_held'}
    assert posts == []
    assert store.rows[FENCE] == drain2


def test_bounded_send_before_the_first_byte_is_a_refusal_not_a_timeout(monkeypatch):
    bounded = getattr(go_session, '_bounded')
    monkeypatch.setattr(go_session, 'time', SimpleNamespace(time=lambda: 10.0))
    with pytest.raises(getattr(go_session, '_NotSent')):
        next(bounded(b'abcdef', 5.0))


class Clock:
    def __init__(self, start):
        self.now = start

    def time(self):
        return self.now


def accept(envelope):
    keys = envelope['chunk_keys']
    return {
        'version': 1,
        'disposition': 'accepted',
        'upload_id': 'bp_go_' + hashlib.sha256(''.join(keys).encode()).hexdigest(),
    }


# Race B, delayed send: slow preparation or a pause between the claim and the submit.


def test_race_b_slow_preparation_mints_the_lease_after_it_and_binds_the_cutoff_to_it(cohort, monkeypatch):
    clock = Clock(NOW)
    monkeypatch.setattr(go_native_record, 'time', clock)
    monkeypatch.setattr(go_session, 'time', clock)
    read = reader()

    def slow_read(target):
        clock.now += 1_000  # Each source read takes longer than the whole lease.
        return read(target)

    seen, fences = [], []
    store = store_with()

    def call(method, path, uid, body=None, *, byok=None, send_by=None):
        seen.append(send_by)
        fences.append(dict(store.rows[FENCE]))
        assert body is not None and send_by is not None and clock.now < send_by
        end = body.index(b',"chunks":[')
        return accept(json.loads(body[:end] + b'}'))

    monkeypatch.setattr(go_session, '_call', call)
    # The drain's ``now`` was read before preparation; the claim still mints a fresh lease.
    outcome = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), slow_read, now=NOW))
    assert outcome is not None and outcome['outcome'] == 'go'
    lease = fences[0]['submit_lease_until']
    assert lease == NOW + 3_000 + go_native_record.SUBMIT_LEASE_SECONDS  # Three source reads.
    assert seen == [lease - go_native_record.SUBMIT_HANDOFF_MARGIN_SECONDS]


@pytest.mark.parametrize('pause', [go_native_record.SUBMIT_HANDOFF_MARGIN_SECONDS, 10**4])
def test_race_b_a_pause_past_the_cutoff_aborts_before_any_byte_and_hands_back(cohort, monkeypatch, pause):
    clock = Clock(NOW)
    monkeypatch.setattr(go_native_record, 'time', clock)
    monkeypatch.setattr(go_session, 'time', clock)
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('no byte after the cutoff'))
    store = store_with()
    real_claim = getattr(go_native_record, '_claim')
    stored = []

    def claim_then_pause(*args, **kwargs):
        result = real_claim(*args, **kwargs)
        stored.append(store.rows[FENCE]['submit_lease_until'])
        # Paused until exactly the cutoff, or far past the lease.
        clock.now = stored[0] - go_native_record.SUBMIT_LEASE_SECONDS + pause
        return result

    monkeypatch.setattr(go_native_record, '_claim', claim_then_pause)
    before = routed('fallback_refused')
    outcome = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    assert outcome is None
    assert stored == [NOW + go_native_record.SUBMIT_LEASE_SECONDS]
    assert store.rows[FENCE] == {}
    assert go_native_record.MARKER not in store.rows[JOB]
    assert routed('fallback_refused') == before + 1


def test_race_b_the_cutoff_also_holds_after_the_identity_token_fetch(monkeypatch):
    """The pause lands inside _call, after the token fetch: the request never opens."""
    import httpx
    from unittest.mock import MagicMock

    clock = Clock(100.0)
    monkeypatch.setattr(go_session, 'time', clock)
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://synthetic.invalid/')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic-workerd')
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)

    def slow_token(request, audience):
        clock.now = 200.0
        return 'synthetic-oidc'

    monkeypatch.setattr(go_session, 'fetch_id_token', slow_token)
    handler = MagicMock(side_effect=lambda request: httpx.Response(200, content=b'{}'))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        with pytest.raises(GoAdmissionRefused):
            getattr(go_session, '_submit')(OWNER, b'{}', H1, send_by=150.0)
    handler.assert_not_called()


def test_race_b_a_send_cut_mid_body_stays_go_owned_past_the_lease(cohort, monkeypatch):
    """Part of the body left before the cutoff: ambiguous, and absent never hands it back."""
    store = store_with()

    def admit(envelope):
        raise GoAdmissionUnavailable('admission send deadline passed')

    monkeypatch.setattr(go_session, '_call', workerd([], admit=admit, status=lambda handle: None))
    outcome = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    assert outcome is not None and outcome['outcome'] == 'go_pending'
    after_lease = store.rows[FENCE]['submit_lease_until'] + 1
    result = asyncio.run(go_native_record.resume(store, dict(store.rows[JOB]), conversation(), now=after_lease))
    assert result == {'outcome': 'go_held'}
    assert store.rows[FENCE]['submit_state'] == 'ambiguous'


# Race B, ambiguous response: timeout, 5xx or 404 on the POST, while a concurrent drain polls.


@pytest.mark.parametrize('failure', ['timeout', '5xx', 'not_found'])
@pytest.mark.parametrize('poll_at', [5, go_native_record.SUBMIT_LEASE_SECONDS + 1, go_native_record.STALL_SECONDS + 1])
def test_race_b_absent_after_an_ambiguous_reply_never_hands_back(cohort, monkeypatch, failure, poll_at):
    def admit(envelope):
        if failure == 'not_found':
            return None
        raise GoAdmissionUnavailable(failure)

    monkeypatch.setattr(go_session, '_call', workerd([], admit=admit, status=lambda handle: None))
    store = store_with()
    outcome = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    assert outcome is not None and outcome['outcome'] == 'go_pending'
    fence = dict(store.rows[FENCE])
    assert fence['submit_state'] == 'ambiguous'
    expected = 'stalled' if poll_at > go_native_record.STALL_SECONDS else 'held_ambiguous'
    before = routed(expected)
    result = asyncio.run(go_native_record.resume(store, dict(store.rows[JOB]), conversation(), now=NOW + poll_at))
    assert result == {'outcome': 'go_held'}
    assert store.rows[FENCE] == fence
    assert go_native_record.MARKER in store.rows[JOB]
    assert store.rows[JOB]['available_at'] == NOW + poll_at + go_native_record.POLL_SECONDS
    assert routed(expected) == before + 1
    # Not even a direct non-owner or owner handback attempt moves it on "absent".
    handback = getattr(go_native_record, '_handback')
    marker = store.rows[JOB][go_native_record.MARKER]
    args = (store, OWNER, CONTENT, SEGMENT, marker['handle'], marker['claim_token'], NOW + 10**6)
    assert handback(*args) == 'held'
    assert handback(*args, owner=True) == 'held'
    assert store.rows[FENCE] == fence


@pytest.mark.parametrize(('status', 'settled'), [('completed', 'committed'), ('failed', 'handed_back')])
def test_race_b_an_ambiguous_fence_settles_only_on_workerds_own_terminal_status(monkeypatch, status, settled):
    store, marker = go_owned_store(state='ambiguous')
    reply = {'job_id': marker['handle'], 'status': status}
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: reply))
    result = asyncio.run(go_native_record.resume(store, store.rows[JOB], conversation(), now=NOW + 5))
    if settled == 'committed':
        assert result == {'outcome': 'go_completed', 'job_id': H1}
        assert store.rows[JOB]['state'] == 'committed'
    else:
        assert result is None
        assert store.rows[FENCE] == {}
        assert go_native_record.MARKER not in store.rows[JOB]


def test_race_b_owner_records_ambiguous_between_a_polls_read_and_its_handback(monkeypatch):
    """Drain 2 reads an expired submitting fence and sees absent; drain 1 then records its 5xx."""
    lease = NOW + go_native_record.SUBMIT_LEASE_SECONDS
    store, _ = go_owned_store(state='submitting', lease=lease)
    submitted = getattr(go_native_record, '_submitted')

    def status(handle):
        assert submitted(store, OWNER, CONTENT, H1, T1, lease + 1, 'ambiguous')
        return None

    monkeypatch.setattr(go_session, '_call', workerd([], status=status))
    result = asyncio.run(go_native_record.resume(store, dict(store.rows[JOB]), conversation(), now=lease + 1))
    assert result == {'outcome': 'go_held'}
    assert store.rows[FENCE]['submit_state'] == 'ambiguous'
    assert go_native_record.MARKER in store.rows[JOB]


@pytest.mark.parametrize(('prior', 'terminal'), [(None, False), ('failed', True), ('completed', True)])
def test_race_b_reseal_never_reads_an_ambiguous_prior_absent_as_terminal(cohort, monkeypatch, prior, terminal):
    reply = None if prior is None else {'job_id': H1, 'status': prior}
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: reply))
    store, _ = go_owned_store(state='ambiguous')
    store.rows[TARGET]['record_upload_revision'] = 4
    current = conversation(record_upload_revision=4)
    result = asyncio.run(go_native_record.resume(store, store.rows[JOB], current, now=NOW + 10**6))
    if terminal:
        assert result is not None and result['outcome'] == go_native_record.REROUTE
    else:
        assert result == {'outcome': 'go_held'}
    assert store.rows[FENCE]['job_id'] == H1


# Race B, crash window: the owning drain dies after sending, before it records any reply.


class Crash(BaseException):
    """The owning drain's process dies mid-request: nothing after this runs."""


LEASE = NOW + go_native_record.SUBMIT_LEASE_SECONDS
CRASH_POLLS = [
    (NOW + 5, 'held_in_flight'),
    (LEASE, 'held_unconfirmed'),
    (LEASE + 1, 'held_unconfirmed'),
    (NOW + go_native_record.STALL_SECONDS + 1, 'stalled'),
]


def crash_after_send(monkeypatch, posts, status):
    store = store_with()

    def admit(envelope):
        raise Crash

    monkeypatch.setattr(go_session, '_call', workerd(posts, admit=admit, status=status))
    with pytest.raises(Crash):
        asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    fence = dict(store.rows[FENCE])
    assert fence['submit_state'] == 'submitting' and fence['submit_lease_until'] == LEASE
    assert len(posts) == 1
    return store, fence


@pytest.mark.parametrize(('poll_at', 'outcome'), CRASH_POLLS)
def test_race_b_crash_after_send_absent_never_hands_back(cohort, monkeypatch, poll_at, outcome):
    posts = []
    store, fence = crash_after_send(monkeypatch, posts, lambda handle: None)
    before = routed(outcome)
    result = asyncio.run(go_native_record.resume(store, dict(store.rows[JOB]), conversation(), now=poll_at))
    assert result == {'outcome': 'go_held'}
    assert store.rows[FENCE] == fence
    assert store.rows[JOB][go_native_record.MARKER]['claim_token'] == fence['claim_token']
    assert store.rows[JOB]['available_at'] == poll_at + go_native_record.POLL_SECONDS
    assert routed(outcome) == before + 1
    # Another drain's route() on the same revision never resubmits over the exact fence.
    again = asyncio.run(
        go_native_record.route(store, dict(store.rows[JOB]), conversation(), units(), reader(), now=poll_at)
    )
    assert again == {'outcome': 'go_held'}
    assert len(posts) == 1
    assert store.rows[FENCE] == fence


@pytest.mark.parametrize(('poll_at', 'outcome'), CRASH_POLLS)
def test_race_b_crash_after_send_absent_never_reseals(cohort, monkeypatch, poll_at, outcome):
    posts = []
    store, fence = crash_after_send(monkeypatch, posts, lambda handle: None)
    store.rows[TARGET]['record_upload_revision'] = 4
    current = conversation(record_upload_revision=4)
    result = asyncio.run(go_native_record.resume(store, dict(store.rows[JOB]), current, now=poll_at))
    assert result == {'outcome': 'go_held'}
    assert store.rows[FENCE] == fence
    assert len(posts) == 1


@pytest.mark.parametrize('poll_at', [LEASE, LEASE + 1, NOW + go_native_record.STALL_SECONDS + 1])
@pytest.mark.parametrize('status', ['completed', 'failed'])
def test_race_b_crash_after_send_settles_on_workerds_own_terminal_status(cohort, monkeypatch, poll_at, status):
    posts = []
    store, fence = crash_after_send(
        monkeypatch, posts, lambda handle: {'job_id': handle, 'status': status, 'failed_segments': 0}
    )
    result = asyncio.run(go_native_record.resume(store, dict(store.rows[JOB]), conversation(), now=poll_at))
    if status == 'completed':
        assert result == {'outcome': 'go_completed', 'job_id': fence['job_id']}
        assert store.rows[JOB]['state'] == 'committed'
    else:
        assert result is None
        assert store.rows[FENCE] == {}
        assert go_native_record.MARKER not in store.rows[JOB]
    # A reseal reads the same evidence as terminal and may replace exactly this fence.
    if status == 'completed':
        return
    store2, fence2 = crash_after_send(
        monkeypatch, [], lambda handle: {'job_id': handle, 'status': status, 'failed_segments': 0}
    )
    proven = asyncio.run(
        go_native_record.resume(store2, dict(store2.rows[JOB]), conversation(record_upload_revision=4), now=poll_at)
    )
    assert proven is not None and proven['outcome'] == go_native_record.REROUTE
    assert proven['verified_terminal_token'] == fence2['claim_token']


def test_race_b_only_the_owners_submit_path_may_hand_back_a_submitting_fence(monkeypatch):
    handback = getattr(go_native_record, '_handback')
    store, _ = go_owned_store(state='submitting', lease=LEASE)
    # A non-owner: absent never, failed only once nothing is in flight.
    assert handback(store, OWNER, CONTENT, SEGMENT, H1, T1, LEASE + 10**6) == 'held'
    assert handback(store, OWNER, CONTENT, SEGMENT, H1, T1, NOW + 5, observed='failed') == 'held'
    assert go_native_record.go_owned(store.rows[FENCE])
    # resume() never takes the owner branch, at any lease age.
    seen = []
    real = getattr(go_native_record, '_handback')

    def spy(*args, **kwargs):
        seen.append(kwargs.get('owner', False))
        return real(*args, **kwargs)

    monkeypatch.setattr(go_native_record, '_handback', spy)
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: None))
    for poll_at in (NOW + 5, LEASE, LEASE + 1):
        assert asyncio.run(go_native_record.resume(store, dict(store.rows[JOB]), conversation(), now=poll_at)) == {
            'outcome': 'go_held'
        }
    assert True not in seen
    assert go_native_record.go_owned(store.rows[FENCE])
    # The owner, on its own refusal or no-byte evidence, still hands back by exact CAS.
    assert real(store, OWNER, CONTENT, SEGMENT, H1, T2, NOW + 1, owner=True) == 'lost'
    assert real(store, OWNER, CONTENT, SEGMENT, H1, T1, NOW + 1, owner=True) == 'handed_back'
    assert store.rows[FENCE] == {}


@pytest.mark.parametrize('engine', ['to_go', 'go', 'to_python'])
def test_external_pin_never_claims_native_audio_even_if_listed(cohort, monkeypatch, engine):
    store = store_with()
    store.rows[PIN].update(batch_engine=engine, go_batch_external=True)
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('external native submit'))
    assert asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW)) is None
    assert FENCE not in store.rows and go_native_record.MARKER not in store.rows[JOB]


@pytest.mark.parametrize('engine,epoch', [('to_python', 9), ('python', 10), ('go', 11)])
def test_pin_changes_during_preparation_prevent_stale_claim(cohort, monkeypatch, engine, epoch):
    store = store_with()
    store.rows[PIN] = {'batch_engine': engine, 'batch_engine_epoch': epoch}
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('stale Go submit'))
    assert asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW)) is None
    assert FENCE not in store.rows and go_native_record.MARKER not in store.rows[JOB]


@pytest.mark.parametrize(
    'engine,marker',
    [
        ('to_python', {'go_batch_external': None}),
        ('to_python', {'go_batch_external': 1}),
        ('to_go', {'go_batch_external': False}),
        ('go', {'go_batch_external': 1}),
    ],
)
def test_native_reservation_does_not_open_malformed_fence(monkeypatch, engine, marker):
    from config.batch_pipeline import Priority
    from config.policy import BatchUnitPolicy
    from database.batch_engine_pin import GoAdmissionRequired
    from database.batch_pipeline_intake import admit
    from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem

    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    store = store_with()
    store.rows[PIN]['batch_engine'] = engine
    store.rows[PIN].update(marker)
    item = WorkItem(
        SEGMENT, OWNER, 100, 'gs://fixture/audio#1', 1, Priority.FRESH, conversation_id=CID, privacy_generation=4
    )
    binding = ProjectionBinding(
        OWNER,
        'bp_' + CONTENT,
        CONTENT,
        (SEGMENT,),
        target_conversation_id=CID,
        privacy_generation=4,
        record_origin=True,
        native_record=True,
    )
    with pytest.raises(GoAdmissionRequired):
        admit(cast(Any, store), [item], binding, NOW, namespace='synthetic', policy=BatchUnitPolicy(batch_enabled=True))
    assert FENCE not in store.rows and store.rows[JOB]['state'] == 'record_pending'


@pytest.fixture
def external_record(cohort, monkeypatch):
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_ROUTE')
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_UID_ALLOWLIST')
    monkeypatch.delenv('GO_BATCH_SESSION_UID_ALLOWLIST', raising=False)
    monkeypatch.setenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE', 'on')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda *a, **kw: 100)
    store = store_with(pending_row(record_snapshot={'language': 'en'}))
    store.rows[PIN]['go_batch_external'] = True
    store.rows[TARGET]['private_cloud_sync_enabled'] = True
    store.rows['users', OWNER] = {'byok': {'active': False}}
    return store


@pytest.fixture
def record_ramp(external_record, monkeypatch):
    from database import rollout_cohorts
    from utils.rollout import runtime_percent as rp

    reads = []
    control = {'percent': 100}

    def read():
        reads.append(1)
        if control['percent'] is None:
            raise RuntimeError('unavailable')
        entry = {
            'percents': {go_batch.GO_BATCH_BUCKET_PERCENT: control['percent']},
            'legacy_sync': 'dark',
            'locked_by': None,
        }
        return rollout_cohorts.normalize_ramp_document({'schema_version': 1, 'revision': 1, 'envs': {'prod': entry}})

    monkeypatch.delenv('OMI_DEPLOYMENT', raising=False)
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_WARM_RAMP_ENABLED', raising=False)
    monkeypatch.setattr(go_batch, 'runtime_percent', rp.runtime_percent)
    monkeypatch.setattr(rp, '_cache', rp._RampCache(read))
    monkeypatch.setattr(rp, '_background_submitter', lambda fn: asyncio.get_running_loop().call_soon(fn))
    return rp, reads, control


@pytest.mark.parametrize('python_admission', [True, False])
def test_external_record_caller_awaits_fresh_grant_after_audio(
    external_record, record_ramp, monkeypatch, python_admission
):
    rp, reads, _ = record_ramp
    live, store, pending = _serving_off_admission(monkeypatch, external_record.rows[TARGET], external_record)
    _stub_record_audio(monkeypatch, live)
    monkeypatch.setattr(live, 'read_reference', lambda client, ref, *a, **kw: reader()(ref))
    # Serving off needs a cold grant before I/O. Either way, preparation can outlive the grant.
    monkeypatch.setattr(live, 'validate_record_tail', lambda *args: rp._cache.invalidate())
    posts = []
    monkeypatch.setattr(go_session, '_call', workerd(posts))
    outcome = asyncio.run(
        live.admit_recording(store, pending, now=SEALED.timestamp() + 1, python_admission=python_admission)
    )
    assert outcome['outcome'] == 'go' and len(posts) == 1
    assert len(reads) == (1 if python_admission else 2)
    assert store.rows[FENCE]['submit_state'] == 'submitted'


@pytest.mark.parametrize('case', ['off', 'step0', 'route_off', 'timeout', 'error', 'rollback'])
def test_external_record_caller_remains_closed_without_grant(external_record, record_ramp, monkeypatch, case):
    from config.record_drain import PYTHON_SERVING_OFF

    rp, reads, control = record_ramp
    live, store, pending = _serving_off_admission(monkeypatch, external_record.rows[TARGET], external_record)
    monkeypatch.setattr(live, 'create_storage_client', lambda: pytest.fail('audio I/O reached'))
    if case == 'off':
        monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_WARM_RAMP_ENABLED', 'false')
    elif case == 'step0':
        monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', OWNER)
    elif case == 'route_off':
        monkeypatch.setenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE', 'off')
    elif case == 'timeout':
        monkeypatch.setattr(rp, '_background_submitter', lambda fn: None)
        monkeypatch.setattr(rp, 'COLD_READ_WAIT_SECONDS', 0.001)
    else:
        asyncio.run(rp.warm_ramp())
        rp._cache.invalidate()
        control['percent'] = None if case == 'error' else 0
    with pytest.raises(ValueError, match=PYTHON_SERVING_OFF):
        asyncio.run(live.admit_recording(store, pending, now=NOW, python_admission=False))
    assert FENCE not in store.rows and store.rows[JOB]['state'] == 'record_pending'
    if case in ('route_off', 'step0'):
        assert not reads
    if case == 'timeout':
        assert rp._cache.inflight is not None and not rp._cache.inflight.cancelled()


def external_submit(store):
    return asyncio.run(
        go_native_record.route(store, store.rows[JOB], conversation(), units(), reader(), now=SEALED.timestamp() + 1)
    )


@pytest.mark.parametrize('engine', ['go', 'to_go'])
def test_external_record_replays_after_rollback_without_another_post(external_record, monkeypatch, engine):
    store = external_record
    store.rows[PIN]['batch_engine'] = engine
    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction
    from unittest.mock import patch

    posts = []
    monkeypatch.setattr(go_session, '_call', workerd(posts, status=lambda h: {'job_id': h, 'status': 'completed'}))
    # Two units share one claim. Account and pin are two additional point reads
    # outside the transaction adapter (stubbed by cohort).
    with patch.object(
        MemoryTransaction, 'get', autospec=True, side_effect=MemoryTransaction.get
    ) as reads, patch.object(MemoryTransaction, 'put', autospec=True, side_effect=MemoryTransaction.put) as writes:
        result = external_submit(store)
        assert (reads.call_count, writes.call_count) == (7, 3)
    assert result and result['outcome'] == 'go'
    assert posts[0]['kind'] == 'native_record' and 'content_id' not in posts[0]
    assert store.rows[PIN]['batch_engine'] == engine
    monkeypatch.delenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE')
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda *a, **kw: 0)
    store.rows[PIN]['batch_engine'] = 'to_python'
    assert asyncio.run(go_native_record.resume(store, store.rows[JOB], conversation(), now=NOW)) == {
        'outcome': 'go_completed',
        'job_id': result['job_id'],
    }
    assert len(posts) == 1 and store.rows[JOB]['state'] == 'committed'


@pytest.mark.parametrize('raw', [None, 'off', 'ON', 'true', '1', ''])
def test_external_record_requires_explicit_on(external_record, monkeypatch, raw):
    if raw is None:
        monkeypatch.delenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE')
    else:
        monkeypatch.setenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE', raw)
    monkeypatch.setattr(external_record, 'run', lambda *a: pytest.fail('off must do no reads'))
    assert external_submit(external_record) is None


@pytest.mark.parametrize(
    'case',
    [
        'protected',
        'malformed',
        'reverse',
        'epoch',
        'byok',
        'deleted',
        'language',
        'generation',
        'old',
        'bucket',
        'prior',
    ],
)
def test_external_record_claim_rechecks_authority(external_record, monkeypatch, case):
    store = external_record
    if case == 'protected':
        del store.rows[PIN]['go_batch_external']
    elif case == 'malformed':
        store.rows[PIN]['go_batch_external'] = 1
    elif case == 'reverse':
        store.rows[PIN]['batch_engine'] = 'to_python'
    elif case == 'epoch':
        store.rows[PIN]['batch_engine_epoch'] += 1
    elif case == 'byok':
        store.rows[JOB]['policy'] = {'provider_reason': 'byok'}
    elif case == 'deleted':
        store.rows[TARGET]['deleted'] = True
    elif case == 'language':
        store.rows[TARGET]['language'] = 'fr'
    elif case == 'generation':
        store.rows[JOB]['privacy_generation'] += 1
    elif case == 'old':
        store.rows[TARGET]['finished_at'] = datetime.fromtimestamp(1, timezone.utc)
    elif case == 'bucket':
        monkeypatch.setattr(go_batch, 'runtime_percent', lambda *a, **kw: 0)
    elif case == 'prior':
        store.rows[FENCE] = {'job_id': 'prior'}
    monkeypatch.setattr(go_session, '_call', lambda *a, **kw: pytest.fail('no submission'))
    pending = pending_row(record_snapshot={'language': 'en'})
    assert (
        asyncio.run(
            go_native_record.route(store, pending, conversation(), units(), reader(), now=SEALED.timestamp() + 1)
        )
        is None
    )
    assert store.rows.get(FENCE) == ({'job_id': 'prior'} if case == 'prior' else None)


@pytest.mark.parametrize('marker', [None, False, 'malformed', SEALED])
def test_retained_completed_recording_stops_before_resume_or_listing(monkeypatch, marker):
    row = conversation(status='completed', record_audio_closed=True, retained_without_transcription_at=marker)
    live, store, pending = _serving_off_admission(monkeypatch, row)
    monkeypatch.setattr(go_native_record, 'resume', lambda *a, **kw: pytest.fail('resume reached'))
    assert asyncio.run(live.admit_recording(store, pending, now=NOW)) == {'outcome': 'go_held'}


@pytest.mark.parametrize('reason', ['epoch_sealed', 'store', 'retained'])
def test_external_record_only_hands_back_on_proven_epoch_refusal(external_record, monkeypatch, reason):
    import httpx

    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://synthetic.invalid/')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic-workerd')
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda request, audience: 'synthetic-oidc')

    def reject(request):
        if reason == 'retained':
            external_record.rows[TARGET]['retained_without_transcription_at'] = None
            return httpx.Response(403, headers={'X-Omi-Session-Rejection': reason})
        return httpx.Response(503, headers={'X-Omi-Session-Rejection': reason})

    with httpx.Client(transport=httpx.MockTransport(reject)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        result = external_submit(external_record)
    if reason == 'retained':
        assert result == {'outcome': 'go_held'}
        assert external_record.rows[FENCE] and go_native_record.MARKER in external_record.rows[JOB]
    elif reason == 'epoch_sealed':
        assert result is None and not external_record.rows[FENCE]
        assert go_native_record.MARKER not in external_record.rows[JOB]
    else:
        assert result and result['outcome'] == 'go_pending'
        assert external_record.rows[FENCE]['submit_state'] == 'ambiguous'


@pytest.mark.parametrize('updated', [{}, {'byok': {'active': True}}, {'byok': None}])
def test_external_record_funding_changes_while_building_audio(external_record, monkeypatch, updated):
    store = external_record
    read = reader()

    def activate_during_read(ref):
        store.rows['users', OWNER] = updated
        return read(ref)

    monkeypatch.setattr(go_session, '_call', lambda *a, **kw: pytest.fail('platform-funded submit'))
    result = asyncio.run(
        go_native_record.route(
            store, store.rows[JOB], conversation(), units(), activate_during_read, now=SEALED.timestamp() + 1
        )
    )
    assert result is None
    assert FENCE not in store.rows and go_native_record.MARKER not in store.rows[JOB]


@pytest.fixture
def live_only(external_record, monkeypatch):
    from database import batch_engine_pin

    store = external_record
    store.rows[PIN] = {'revision': 42}
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store: batch_engine_pin.read_pin(store.rows[PIN]))
    monkeypatch.setattr(batch_engine_pin, 'session_log_configured', lambda: True)
    monkeypatch.setattr(batch_engine_pin, 'legacy_sync_mode', lambda uid: 'dark')
    monkeypatch.setattr(batch_engine_pin, 'account_authority_writer_enabled', lambda: True)
    return store


def test_first_live_only_capture_enrolls_with_one_record_claim(live_only, monkeypatch):
    store = live_only
    requests = []

    def call(method, path, uid, body=None, **kwargs):
        requests.append(path)
        assert uid == OWNER
        if method == 'GET':
            assert path == '/internal/batch/session-native-ready'
            assert store.rows[PIN] == {'revision': 42}
            return {'version': 1, 'native_record': True}
        assert store.rows[PIN]['revision'] == 42
        assert store.rows[PIN]['batch_engine'] == 'to_go'
        assert store.rows[PIN]['go_batch_external'] is True
        assert store.rows['go_custody', PIN[1]] == {'go_batch_custody': True}
        assert store.rows[FENCE]['engine_epoch'] == store.rows[PIN]['batch_engine_epoch'] == 1
        assert all(c['meta']['engine_epoch'] == 1 for c in json.loads(body)['chunks'])
        return workerd([])(method, path, uid, body)

    monkeypatch.setattr(go_session, '_call', call)
    result = external_submit(store)
    assert result and result['outcome'] == 'go'
    assert requests == ['/internal/batch/session-native-ready', go_session.ADMISSION_PATH]


@pytest.mark.parametrize(
    'reply',
    [
        None,
        {'version': 1, 'ready': True},
        {'version': 1, 'native_record': False},
        {'version': 1, 'native_record': 1},
        GoAdmissionUnavailable(),
    ],
)
def test_unready_record_handler_never_enrolls(live_only, monkeypatch, reply):
    def call(method, *a, **kw):
        assert method == 'GET'
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(go_session, '_call', call)
    assert external_submit(live_only) is None
    assert live_only.rows[PIN] == {'revision': 42} and FENCE not in live_only.rows


@pytest.mark.parametrize(
    'race', ['rollback', 'epoch', 'ledger', 'legacy', 'writer', 'byok', 'deletion', 'byok_receipt']
)
def test_live_enrollment_claim_races_do_not_transfer_custody(live_only, monkeypatch, race):
    from database import batch_engine_pin

    store = live_only

    def probe(method, *args, **kwargs):
        assert method == 'GET'
        if race == 'rollback':
            monkeypatch.setattr(go_batch, 'runtime_percent', lambda *a, **kw: 0)
        elif race == 'epoch':
            store.rows[PIN].update(batch_engine='python', batch_engine_epoch=2)
        elif race == 'ledger':
            store.rows[FENCE] = {'job_id': 'python'}
        elif race == 'legacy':
            monkeypatch.setattr(batch_engine_pin, 'legacy_sync_mode', lambda uid: 'on')
        elif race == 'writer':
            monkeypatch.setattr(batch_engine_pin, 'account_authority_writer_enabled', lambda: False)
        elif race == 'byok':
            store.rows['users', OWNER] = {'byok': {'active': True}}
        elif race == 'deletion':
            store.rows[TARGET]['deleted'] = True
        elif race == 'byok_receipt':
            store.rows[JOB]['record_validated_byok'] = True
        return {'version': 1, 'native_record': True}

    monkeypatch.setattr(go_session, '_call', probe)
    assert external_submit(store) is None
    assert store.rows[PIN].get('batch_engine', 'python') == 'python'
    assert ('go_custody', PIN[1]) not in store.rows
    assert store.rows.get(FENCE) == ({'job_id': 'python'} if race == 'ledger' else None)


def test_record_custody_marker_merges_without_replacing_revocation_state():
    from database.batch_pipeline_store import FirestoreTransaction
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    key = ('batch_pipeline_privacy', PIN[1])
    client = StrictFirestore({key: {'generation': 7, 'account_epoch': 3}})
    view = FirestoreTransaction(client, 'batch_pipeline_test_live', client.transaction())
    view.put('go_custody', PIN[1], {'go_batch_custody': True})
    view.flush()
    assert client.rows[key] == {'generation': 7, 'account_epoch': 3, 'go_batch_custody': True}


@pytest.mark.parametrize('source', ['claim', 'conversation', 'off', 'broken_metric'])
def test_paused_resume_commits_once_after_ambiguous_submit(monkeypatch, source):
    from database import record_pause_custody as custody

    store, marker = go_owned_store(state='ambiguous')
    current = conversation(record_audio_closed=True)
    if source == 'claim':
        store.rows[JOB][custody.EXPOSED] = True
    else:
        current[custody.EXPOSED] = True
    if source == 'off':
        monkeypatch.setenv('LISTEN_BACKGROUND_STT_CUSTODY_METRICS_ENABLED', 'off')
    counter = custody.FINALIZED.labels(outcome='go_claimed')
    before = counter._value.get()
    if source == 'broken_metric':
        monkeypatch.setattr(counter, 'inc', lambda: 1 / 0)
    status = {'job_id': marker['handle'], 'status': 'completed', 'failed_segments': 0}
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: status))
    pending = dict(store.rows[JOB])
    for _ in range(2):
        result = asyncio.run(go_native_record.resume(store, pending, current, now=NOW + 700))
        assert result['outcome'] == 'go_completed'
    assert store.rows[JOB]['state'] == 'committed'
    assert store.rows[JOB].get(custody.OUTCOME) == (None if source == 'off' else 'go_claimed')
    assert counter._value.get() == before + int(source in ('claim', 'conversation'))
