"""Go Batch Phase 2a Part 4: the Python native_record dual-route and its custody fence."""

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, cast
import hashlib
import io
import json
import logging
import math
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
        ({'server_batch_only': True, 'language': 'ja'}, {}, 'server_batch_only_declared'),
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
    current = conversation(transcript_segments=[])
    outcome = asyncio.run(go_native_record.route(store, pending_row(), current, units(), reader(), now=NOW))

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


@pytest.mark.parametrize('declared_share', [True, False])
def test_stalled_poll_counts_in_the_declared_series_only_for_share_recordings(monkeypatch, declared_share):
    # A share recording that never leaves workerd's pending state has no exit: it stays Go-owned and
    # polls forever, so the trial's own stalled count must be readable apart from the old native Record noise.
    store, marker = go_owned_store()
    if declared_share:
        store.rows[FENCE] = {**store.rows[FENCE], 'declared_share': True}
    monkeypatch.setattr(
        go_session, '_call', workerd([], status=lambda handle: {'job_id': marker['handle'], 'status': 'processing'})
    )
    before = _declared_stage('stalled')
    early = NOW + go_native_record.STALL_SECONDS - 1
    asyncio.run(go_native_record.resume(store, store.rows[JOB], conversation(), now=early))
    assert _declared_stage('stalled') == before
    late = NOW + go_native_record.STALL_SECONDS + 1
    result = asyncio.run(go_native_record.resume(store, store.rows[JOB], conversation(), now=late))
    assert result['outcome'] == 'go_pending' and go_native_record.go_owned(store.rows[FENCE])
    assert _declared_stage('stalled') == before + int(declared_share)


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
        (False, 'ja', 'server_batch_only_declared'),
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
            'percents': {
                go_batch.GO_BATCH_BUCKET_PERCENT: control['percent'],
                go_batch.GO_BATCH_DECLARED_RECORD_PERCENT: control.get('declared', 100),
            },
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


@pytest.mark.parametrize('reason', ['epoch_sealed', 'store'])
def test_external_record_only_hands_back_on_proven_epoch_refusal(external_record, monkeypatch, reason):
    import httpx

    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://synthetic.invalid/')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic-workerd')
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda request, audience: 'synthetic-oidc')

    def reject(request):
        return httpx.Response(503, headers={'X-Omi-Session-Rejection': reason})

    with httpx.Client(transport=httpx.MockTransport(reject)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        result = external_submit(external_record)
    if reason == 'epoch_sealed':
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


def test_declared_server_batch_routes_to_go_and_settles_usage_once(external_record, monkeypatch, caplog):
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    go_native_record.reset_serving_effect()
    store = external_record
    store.rows[JOB]['record_snapshot'] = {'language': 'en', 'server_batch_only': True}
    store.rows[TARGET]['server_batch_only'] = True
    store.rows[TARGET]['external_data'] = {'server_batch_only': True}
    posts = []

    def fake_workerd(method, path, uid, body=None, **kwargs):
        if method == 'GET' and path == '/internal/batch/session-native-ready':
            return {'version': 1, 'native_record': True, 'declared_server_batch': True}
        if method == 'GET' and path.startswith('/internal/batch/session-status/'):
            handle = path.removeprefix('/internal/batch/session-status/')
            return {'job_id': handle, 'status': 'completed', 'speech_seconds': 42.5}
        return workerd(posts)(method, path, uid, body)

    monkeypatch.setattr(go_session, '_call', fake_workerd)
    conv = conversation(server_batch_only=True, external_data={'server_batch_only': True})
    result = asyncio.run(
        go_native_record.route(store, store.rows[JOB], conv, units(), reader(), now=SEALED.timestamp() + 1)
    )
    assert result and result['outcome'] == 'go'
    assert len(posts) == 1 and store.rows[FENCE]['server_batch_only'] is True
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED')

    before = go_native_record.COMPLETIONS.labels('server_batch_declared', 'completed')._value.get()
    with caplog.at_level('INFO'):
        settled = asyncio.run(go_native_record.resume(store, store.rows[JOB], conv, now=NOW))
    assert settled == {'outcome': 'go_completed', 'job_id': result['job_id']}
    assert store.rows[JOB]['state'] == 'committed'
    assert store.rows[FENCE]['usage_committed_seconds'] == 42.5
    assert store.rows[FENCE]['usage_committed_at'] is not None
    assert go_native_record.COMPLETIONS.labels('server_batch_declared', 'completed')._value.get() == before + 1
    assert any(
        'event=go_native_record_completion mode=server_batch_declared outcome=completed speech_seconds=42.500' in m
        for m in caplog.messages
    )


@pytest.mark.parametrize('raw', [None, '', 'false', 'TRUE', ' true ', '1', 'yes', 'on', 'typo'])
def test_declared_record_requires_exact_opt_in(monkeypatch, raw):
    key = 'GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED'
    if raw is None:
        monkeypatch.delenv(key, raising=False)
    else:
        monkeypatch.setenv(key, raw)
    assert not go_batch.declared_server_batch_native_record_enabled()
    pending = pending_row(record_snapshot={'language': 'en', 'server_batch_only': True})
    assert go_native_record.ineligible(pending, conversation(), units()) == 'server_batch_only_declared'


def test_declared_server_batch_kill_switch_and_readiness_fence(external_record, monkeypatch):
    store = external_record
    store.rows[JOB]['record_snapshot'] = {'language': 'en', 'server_batch_only': True}
    store.rows[TARGET]['server_batch_only'] = True
    conv = conversation(server_batch_only=True)

    # Ops kill switch disables new claims immediately.
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'false')
    monkeypatch.setattr(go_session, '_call', lambda *a, **kw: pytest.fail('kill switch off must not call workerd'))
    assert (
        asyncio.run(go_native_record.route(store, store.rows[JOB], conv, units(), reader(), now=SEALED.timestamp() + 1))
        is None
    )
    assert FENCE not in store.rows

    # Re-enable switch, but old workerd lacks declared_server_batch readiness: refuses before claim.
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    monkeypatch.setattr(go_session, '_call', lambda method, path, *a, **kw: {'version': 1, 'native_record': True})
    assert (
        asyncio.run(go_native_record.route(store, store.rows[JOB], conv, units(), reader(), now=SEALED.timestamp() + 1))
        is None
    )
    assert FENCE not in store.rows


def test_declared_server_batch_holds_if_speech_seconds_missing(external_record, monkeypatch):
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    store = external_record
    store.rows[JOB]['record_snapshot'] = {'language': 'en', 'server_batch_only': True}
    store.rows[TARGET]['server_batch_only'] = True
    conv = conversation(server_batch_only=True)

    def fake_workerd(method, path, uid, body=None, **kwargs):
        if method == 'GET' and path == '/internal/batch/session-native-ready':
            return {'version': 1, 'native_record': True, 'declared_server_batch': True}
        if method == 'GET' and path.startswith('/internal/batch/session-status/'):
            return {'job_id': path.removeprefix('/internal/batch/session-status/'), 'status': 'completed'}
        return workerd([])(method, path, uid, body)

    monkeypatch.setattr(go_session, '_call', fake_workerd)
    result = asyncio.run(
        go_native_record.route(store, store.rows[JOB], conv, units(), reader(), now=SEALED.timestamp() + 1)
    )
    assert result and result['outcome'] == 'go'
    resumed = asyncio.run(go_native_record.resume(store, store.rows[JOB], conv, now=NOW))
    assert resumed == {'outcome': 'go_held'}
    assert store.rows[JOB]['state'] == 'record_pending'


def test_zero_completions_watchdog_emits_alarm_after_30m(caplog):
    go_native_record.reset_serving_effect()
    before = go_native_record.ZERO_COMPLETION_ALARMS._value.get()
    with caplog.at_level('WARNING'):
        assert go_native_record.observe_serving_effect(1000.0) is False
        assert go_native_record.observe_serving_effect(2799.0) is False
        assert go_native_record.observe_serving_effect(2800.0) is True
        # Rate-limited inside 10m window.
        assert go_native_record.observe_serving_effect(2900.0) is False
        # Cleared once any completion arrives.
        assert go_native_record.observe_serving_effect(3500.0, completed=True) is False
        assert go_native_record.observe_serving_effect(4000.0) is False
    assert go_native_record.ZERO_COMPLETION_ALARMS._value.get() == before + 1
    assert any('event=go_native_record_zero_completions_alarm' in m for m in caplog.messages)


def _track_usage(monkeypatch, client):
    import database.batch_pipeline_backfill_usage as backfill_usage
    import database.llm_usage as llm_usage
    import database.monthly_usage_totals as monthly_usage
    import utils.batch_pipeline.speech_steps as speech_steps_mod

    monthly_calls = []
    fair_use_calls = []
    hourly_writes = []
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda uid, firestore_client=None: 'pro')
    orig_tx = client.transaction

    def run_tx(c, u, write):
        tx = orig_tx()
        orig_set = tx.set

        def set_with_hourly(ref, data, merge=False):
            if merge and len(ref.path) == 4 and ref.path[2] == 'hourly_usage':
                hourly_writes.append((ref.path, data))
                c.rows[ref.path] = dict(data)
                return
            return orig_set(ref, data, merge=merge)

        tx.set = set_with_hourly
        return write(tx)

    monkeypatch.setattr(backfill_usage, 'publish', run_tx)
    monkeypatch.setattr(
        monthly_usage, 'queue_increment', lambda tx, owner, hour, updates: monthly_calls.append((hour, updates))
    )
    monkeypatch.setattr(
        speech_steps_mod,
        'record_speech_steps',
        lambda binding, source, steps, times, now: fair_use_calls.append((source, list(steps))),
    )

    return hourly_writes, monthly_calls, fair_use_calls


def test_declared_usage_commits_firestore_hourly_monthly_and_fair_use_on_firestore_store(monkeypatch):
    from database.batch_pipeline_store import FirestoreStore
    from database.sync_content_documents import collection_name
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    handle = 'bp_go_' + 'e' * 64
    token = 'tok-declared-1'
    ledger_key = ('users', OWNER, collection_name('sync_content_ledger'), CONTENT)
    client = StrictFirestore(
        {
            ('users', OWNER): {'uid': OWNER},
            ledger_key: {
                'engine': 'go',
                'kind': go_native_record.KIND,
                'job_id': handle,
                'claim_token': token,
                'server_batch_only': True,
            },
        }
    )
    store = FirestoreStore('batch_pipeline_dev')
    store._client = client
    assert not hasattr(store, 'ref')

    hourly_writes, monthly_calls, fair_use_calls = _track_usage(monkeypatch, client)

    assert go_native_record._settle_declared_usage(store, OWNER, CONTENT, handle, token, 37.5, NOW) is True
    # Hourly usage, monthly increment, ledger usage_committed_at, and fair-use all committed.
    stamp = datetime.fromtimestamp(NOW, timezone.utc)
    hour_key = ('users', OWNER, 'hourly_usage', stamp.strftime('%Y-%m-%d-%H'))
    assert hour_key in client.rows and len(hourly_writes) == 1
    assert len(monthly_calls) == 1
    assert client.rows[ledger_key]['usage_committed_seconds'] == 37.5
    assert client.rows[ledger_key]['usage_committed_at'] is not None
    assert client.rows[ledger_key]['allowance_billed_seconds'] == 37
    assert fair_use_calls == [('record_batch', [0.0, 37.5])]

    # Replay is idempotent: zero second hourly/monthly debit, replays existing charge chain only.
    assert go_native_record._settle_declared_usage(store, OWNER, CONTENT, handle, token, 37.5, NOW) is True
    assert len(hourly_writes) == 1
    assert len(monthly_calls) == 1
    assert len(fair_use_calls) == 2

    # Reseal with new handle/token carrying preserved usage fields: unchanged speech bills zero.
    handle2 = 'bp_go_' + 'f' * 64
    token2 = 'tok-declared-2'
    client.rows[ledger_key] = {
        **{
            k: client.rows[ledger_key][k]
            for k in go_native_record._PRESERVED_USAGE_FIELDS
            if k in client.rows[ledger_key]
        },
        'engine': 'go',
        'kind': go_native_record.KIND,
        'job_id': handle2,
        'claim_token': token2,
        'server_batch_only': True,
    }
    assert go_native_record._settle_declared_usage(store, OWNER, CONTENT, handle2, token2, 37.5, NOW + 60) is True
    assert len(hourly_writes) == 1
    assert len(monthly_calls) == 1

    # Reseal with additional speech bills ONLY the incremental whole-second delta (50 - 37 = 13s).
    assert go_native_record._settle_declared_usage(store, OWNER, CONTENT, handle2, token2, 50.2, NOW + 120) is True
    assert len(hourly_writes) == 2
    assert len(monthly_calls) == 2
    assert client.rows[ledger_key]['usage_committed_seconds'] == 50.2
    assert client.rows[ledger_key]['allowance_billed_seconds'] == 50
    assert fair_use_calls[-1] == ('record_batch', [0.0, 37.5, 50.2])


def test_claim_preserves_prior_committed_usage_across_reseal(external_record, monkeypatch):
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    store = external_record
    store.rows[JOB]['record_snapshot'] = {'server_batch_only': True, 'language': 'en'}
    store.rows[TARGET]['server_batch_only'] = True
    store.rows[TARGET]['record_upload_revision'] = 2
    store.rows[PIN]['batch_engine'] = 'go'
    store.rows[PIN]['batch_engine_epoch'] = 7
    store.rows[PIN]['go_batch_external_pin'] = True
    prior_handle = 'bp_go_' + '1' * 64
    prior_token = 'tok-prior'
    committed_at = datetime.fromtimestamp(NOW - 30, timezone.utc)
    store.rows[FENCE] = {
        'engine': 'go',
        'kind': go_native_record.KIND,
        'server_batch_only': True,
        'engine_epoch': 7,
        'job_id': prior_handle,
        'claim_token': prior_token,
        'submit_state': 'submitted',
        'submit_lease_until': NOW - 20,
        'status': 'go_session_receipt',
        'upload_revision': 1,
        'routed_at': NOW - 60,
        'usage_committed_at': committed_at,
        'usage_committed_seconds': 30.0,
        'usage_steps': [0.0, 30.0],
        'usage_step_times': [NOW - 30],
        'allowance_billed_seconds': 30,
        'allowance_billing_started_at': committed_at,
    }
    marker = {
        'handle': 'bp_go_' + '2' * 64,
        'claim_token': 'tok-reseal',
        'engine_epoch': 7,
        'upload_revision': 2,
        'routed_at': SEALED.timestamp() + 1,
        'byok': False,
    }
    claimed = go_native_record._claim(
        store,
        OWNER,
        CONTENT,
        SEGMENT,
        marker,
        SEALED.timestamp() + 1,
        prior_handle,
        prior_token,
        lease_until=SEALED.timestamp() + 181,
        external_evidence=(4, 'en', False),
        declared_server_batch=True,
    )
    assert claimed == 'claimed'
    new_fence = store.rows[FENCE]
    assert new_fence['job_id'] == marker['handle']
    assert new_fence['usage_committed_at'] == committed_at
    assert new_fence['usage_committed_seconds'] == 30.0
    assert new_fence['usage_steps'] == [0.0, 30.0]
    assert new_fence['allowance_billed_seconds'] == 30


def test_partial_failure_settles_declared_capture_and_is_terminal(external_record, monkeypatch):
    store = external_record
    handle = 'bp_go_' + 'd' * 64
    token = 'tok-partial-fail'
    store.rows[JOB]['record_snapshot'] = {'server_batch_only': True, 'language': 'en'}
    store.rows[JOB][go_native_record.MARKER] = {
        'handle': handle,
        'claim_token': token,
        'upload_revision': 3,
        'routed_at': NOW - 20,
    }
    store.rows[TARGET]['server_batch_only'] = True
    store.rows[FENCE] = {
        'engine': 'go',
        'kind': go_native_record.KIND,
        'server_batch_only': True,
        'byok': False,
        'engine_epoch': 1,
        'job_id': handle,
        'claim_token': token,
        'submit_state': 'submitted',
        'submit_lease_until': NOW - 5,
        'status': 'go_session_receipt',
        'upload_revision': 3,
        'routed_at': NOW - 20,
    }
    monkeypatch.setattr(
        go_session,
        'status',
        lambda uid, h: {
            'job_id': h,
            'status': 'partial_failure',
            'failed_segments': 1,
            'successful_segments': 2,
            'speech_seconds': 24.5,
        },
    )
    conv = conversation(server_batch_only=True, external_data={'server_batch_only': True})
    before = go_native_record.COMPLETIONS.labels('server_batch_declared', 'completed_partial')._value.get()
    assert asyncio.run(go_native_record._terminal(OWNER, store.rows[FENCE], NOW))[0] is True
    # Lose the worker after the debit but before closing the job.
    with monkeypatch.context() as crash:

        def fail_close(*args):
            raise RuntimeError('crash before close')

        crash.setattr(go_native_record, '_close', fail_close)
        with pytest.raises(RuntimeError, match='crash before close'):
            asyncio.run(go_native_record.resume(store, store.rows[JOB], conv, now=NOW - 1))
    assert store.rows[JOB]['state'] == 'record_pending'
    assert store.rows[FENCE]['usage_committed_seconds'] == 24.5
    committed_at = store.rows[FENCE]['usage_committed_at']
    outcome = asyncio.run(go_native_record.resume(store, store.rows[JOB], conv, now=NOW))
    assert outcome == {'outcome': 'go_completed', 'job_id': handle}
    assert store.rows[JOB]['state'] == 'committed'
    assert store.rows[JOB][go_native_record.MARKER]['failed_segments'] == 1
    assert store.rows[FENCE]['usage_committed_seconds'] == 24.5
    assert go_native_record.COMPLETIONS.labels('server_batch_declared', 'completed_partial')._value.get() == before + 1

    assert store.rows[JOB]['native_record_handback_pending'] is True
    expected = {handle: {'upload_revision': 3, 'created_at': NOW}}
    assert store.rows[JOB]['native_record_handbacks'] == expected
    assert asyncio.run(go_native_record.resume(store, store.rows[JOB], conv, now=NOW + 1)) == outcome
    assert store.rows[JOB]['native_record_handbacks'] == expected
    assert store.rows[FENCE]['usage_committed_at'] == committed_at
    assert go_native_record.COMPLETIONS.labels('server_batch_declared', 'completed_partial')._value.get() == before + 1


def test_partial_before_reseal_debits_once_and_keeps_handback(cohort, monkeypatch):
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    store, _ = go_owned_store()
    store.rows[FENCE]['server_batch_only'] = True
    store.rows[TARGET]['record_upload_revision'] = 4
    current = conversation(record_upload_revision=4)
    reply = {'job_id': H1, 'status': 'partial_failure', 'failed_segments': 1, 'speech_seconds': 7.5}
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: reply))
    for at in (NOW, NOW + 10):
        proof = asyncio.run(go_native_record.resume(store, store.rows[JOB], current, now=at))
        assert proof and proof['outcome'] == go_native_record.REROUTE
        assert store.rows[JOB]['state'] == 'record_pending'
        assert store.rows[FENCE]['usage_committed_seconds'] == 7.5
        assert store.rows[JOB]['native_record_handbacks'] == {H1: {'upload_revision': 3, 'created_at': NOW}}
    result = asyncio.run(
        go_native_record.route(
            store,
            store.rows[JOB],
            current,
            units(),
            reader(),
            verified_terminal_handle=H1,
            verified_terminal_token=T1,
            now=NOW + 10,
        )
    )
    assert result and result['outcome'] == 'go'
    assert H1 in store.rows[JOB]['native_record_handbacks']
    assert store.rows[FENCE]['usage_committed_seconds'] == 7.5


@pytest.fixture
def declared_run(external_record, monkeypatch):
    """One declared recording before its first drain. ``run.on_post`` and ``run.python`` observe each engine."""
    from unittest.mock import AsyncMock, MagicMock
    from database.sync_content_documents import collection_name
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from utils.batch_pipeline import live
    import database.batch_pipeline_backfill_usage as usage

    store = external_record
    # Python admission names the store's namespace before its intake transaction.
    store.namespace = 'batch_pipeline_test_live'
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    store.rows[TARGET]['server_batch_only'] = True
    store.rows[JOB]['record_snapshot'] = dict(store.rows[TARGET])
    store.rows[JOB]['available_at'] = SEALED.timestamp()
    client = StrictFirestore({('users', OWNER): {'uid': OWNER}})
    store.client = client
    hourly, monthly, fair_use = _track_usage(monkeypatch, client)
    ledger = ('users', OWNER, collection_name('sync_content_ledger'), CONTENT)
    publish = usage.publish

    def publish_ledger(c, uid, write):
        # The memory store and the Firestore debit address the same document.
        client.rows[ledger] = store.rows[FENCE]
        result = publish(c, uid, write)
        store.rows[FENCE] = client.rows[ledger]
        return result

    monkeypatch.setattr(usage, 'publish', publish_ledger)
    monkeypatch.setattr(live, 'create_storage_client', MagicMock)
    monkeypatch.setattr(live, 'create_artifact_store', lambda *a: MagicMock())
    monkeypatch.setattr(live, 'list_audio_chunks', lambda *a, **k: [{'path': 'a'}])
    monkeypatch.setattr(
        live, 'authorize_record_language', AsyncMock(return_value=(SimpleNamespace(level='standard'), None))
    )
    monkeypatch.setattr(live, 'native_finish_route', lambda *a: None)
    monkeypatch.setattr(live, 'precheck_fragment_tail', lambda *a: None)
    monkeypatch.setattr(live, 'validate_record_tail', lambda *a: None)
    monkeypatch.setattr(live, 'read_reference', lambda client, ref, *a, **k: reader()(ref))

    def python_admission(*args, **kwargs):
        if not run.python_allowed:
            pytest.fail('Python admission reached')
        # Python's own intake fence answers busy for any Go ledger row; record what it would see.
        run.python.append(dict(store.rows.get(FENCE) or {}))
        return {'outcome': 'busy', 'job_id': None}

    monkeypatch.setattr(live, 'admit_record_units', python_admission)

    def retained(*args, **kwargs):
        yield from units()
        if store.rows[TARGET]['record_upload_revision'] == 4:
            yield (102.25, 0.5, [ref(SOURCE_B, 'b', 0, 0, 8000)])

    monkeypatch.setattr(live, 'retained_record_units', retained)
    run = SimpleNamespace(
        store=store,
        hourly=hourly,
        monthly=monthly,
        fair_use=fair_use,
        posts=[],
        polls=0,
        now=SEALED.timestamp(),
        on_post=None,
        python=[],
        python_allowed=False,
    )

    def drain(status='completed'):
        run.now = max(run.now + 1, store.rows[JOB]['available_at'] + 1)
        monkeypatch.setattr(live, 'time', SimpleNamespace(time=lambda: run.now, monotonic=live.time.monotonic))
        client.rows['users', OWNER, 'conversations', CID] = store.rows[TARGET]

        def call(method, path, uid, body=None, **kwargs):
            if path == '/internal/batch/session-native-ready':
                return {'version': 1, 'native_record': True, 'declared_server_batch': True}
            if method == 'GET':
                run.polls += 1
                if status == 'absent':
                    return None
                return {
                    'job_id': path.rsplit('/', 1)[1],
                    'status': 'completed' if status == 'refused' else status,
                    'speech_seconds': 1.1,
                }
            if status == 'refused':
                raise GoAdmissionRefused('403')
            reply = workerd(run.posts)(method, path, uid, body)
            if run.on_post is not None:
                run.on_post()
            return reply

        monkeypatch.setattr(go_session, '_call', call)
        asyncio.run(live.drain_recordings(store))

    run.drain = drain
    return run


@pytest.fixture
def declared_drains(declared_run):
    declared_run.drain()
    assert len(declared_run.posts) == 1
    return declared_run


@pytest.mark.parametrize('failure', ['failed', 'absent', 'refused'])
def test_billed_reseal_keeps_go_recovery_through_drain_and_replay(declared_drains, failure):
    run = declared_drains
    store = run.store
    run.drain()
    assert store.rows[JOB]['state'] == 'committed'
    receipt = store.rows[FENCE]['usage_committed_at']
    store.rows[TARGET]['record_upload_revision'] = 4
    store.rows[JOB]['state'] = 'record_pending'
    run.drain('refused' if failure == 'refused' else 'completed')
    handle = store.rows[FENCE]['job_id']
    token = store.rows[FENCE]['claim_token']
    assert store.rows[FENCE]['upload_revision'] == 4
    if failure != 'refused':
        run.drain(failure)
    assert store.rows[JOB]['state'] == 'record_pending'
    assert store.rows[JOB][go_native_record.MARKER]['claim_token'] == token
    assert store.rows[FENCE]['engine'] == 'go'
    if failure == 'failed':
        assert store.rows[JOB]['native_record_handback_pending']
        handback = store.rows[JOB]['native_record_handbacks'][handle].copy()
        run.drain('failed')
        assert store.rows[JOB]['native_record_handbacks'][handle] == handback
        assert len(run.posts) == 2
    else:
        assert store.rows[FENCE]['submit_state'] == 'retry'
        polls = run.polls
        run.drain()
        assert run.polls == polls
        assert store.rows[FENCE]['claim_token'] != token
        assert store.rows[FENCE]['submit_state'] == 'submitted'
        assert len(run.posts) == (2 if failure == 'refused' else 3)
    # The retried upload (or the operator-recovered failed session) now completes.
    run.drain()
    assert store.rows[JOB]['state'] == 'committed'
    asyncio.run(go_native_record.resume(store, store.rows[JOB], store.rows[TARGET], now=run.now + 1))
    assert store.rows[FENCE]['usage_committed_at'] == receipt
    assert store.rows[FENCE]['allowance_billed_seconds'] == 1
    assert len(run.hourly) == len(run.monthly) == 1
    assert run.fair_use and all(steps == [0.0, 1.1] for _, steps in run.fair_use)


@pytest.mark.parametrize('reseal_first', [True, False])
def test_rolled_back_declared_reseal_finishes_on_go_and_debits_once(declared_drains, monkeypatch, reseal_first):
    # Rollback (new declared intake off) must not strand a reseal Go already billed for.
    run = declared_drains
    store = run.store
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'false')
    if not reseal_first:
        run.drain()
        assert store.rows[JOB]['state'] == 'committed'
        store.rows[JOB]['state'] = 'record_pending'
    store.rows[TARGET]['record_upload_revision'] = 4
    run.drain()
    assert store.rows[JOB]['state'] == 'record_pending'
    assert store.rows[FENCE]['upload_revision'] == 4
    assert store.rows[FENCE]['submit_state'] == 'submitted'
    assert len(run.posts) == 2
    run.drain()
    assert store.rows[JOB]['state'] == 'committed'
    run.drain()
    assert store.rows[FENCE]['usage_committed_seconds'] == 1.1
    assert len(run.hourly) == len(run.monthly) == 1
    assert len(run.posts) == 2 and not run.python


DECLARED_SWITCH = 'GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED'


def _handbacks():
    return routed('handback_failed') + routed('handback_absent')


def test_exit_rollback_before_claim_returns_to_python(declared_run, monkeypatch):
    # The rollback lands after the lookup lease, while audio is prepared: the claim refuses it.
    run = declared_run
    run.python_allowed = True
    prepare = go_native_record.unit_wav

    def rolled_back(*args):
        monkeypatch.setenv(DECLARED_SWITCH, 'false')
        return prepare(*args)

    monkeypatch.setattr(go_native_record, 'unit_wav', rolled_back)
    run.drain()
    assert not run.posts and not run.hourly
    assert not run.store.rows.get(FENCE)
    assert run.python == [{}]


def test_exit_rollback_after_claim_finishes_on_go(declared_run, monkeypatch):
    run = declared_run
    claim = go_native_record._claim

    def claimed_then_rolled_back(*args, **kwargs):
        result = claim(*args, **kwargs)
        monkeypatch.setenv(DECLARED_SWITCH, 'false')
        return result

    monkeypatch.setattr(go_native_record, '_claim', claimed_then_rolled_back)
    run.drain()
    assert run.store.rows[FENCE]['submit_state'] == 'submitted'
    run.drain()
    run.drain()
    assert run.store.rows[JOB]['state'] == 'committed'
    assert len(run.posts) == len(run.hourly) == 1 and not run.python


def test_exit_rollback_after_submit_finishes_on_go(declared_drains, monkeypatch):
    run = declared_drains
    monkeypatch.setenv(DECLARED_SWITCH, 'false')
    run.drain()
    run.drain()
    assert run.store.rows[JOB]['state'] == 'committed'
    assert len(run.posts) == len(run.hourly) == len(run.monthly) == 1 and not run.python


@pytest.mark.parametrize('later', ['completed', 'failed', 'absent'])
def test_exit_rollback_after_lost_reply(declared_run, monkeypatch, later):
    run = declared_run
    run.python_allowed = True

    def lost():
        run.on_post = None
        raise GoAdmissionUnavailable('reply lost')

    run.on_post = lost
    run.drain()
    assert run.store.rows[FENCE]['submit_state'] == 'ambiguous'
    monkeypatch.setenv(DECLARED_SWITCH, 'false')
    before = _handbacks()
    run.drain(later)
    run.drain(later)
    assert len(run.posts) == 1
    if later == 'completed':
        assert run.store.rows[JOB]['state'] == 'committed'
        assert len(run.hourly) == 1 and not run.python
    elif later == 'failed':
        # Nothing published or billed: Python takes the recording, released exactly once.
        assert not run.store.rows[FENCE] and not run.hourly
        assert run.python and all(seen == {} for seen in run.python)
        assert _handbacks() == before + 1
    else:
        # Workerd may still commit an unconfirmed submission: never released on absence.
        assert run.store.rows[FENCE]['submit_state'] == 'ambiguous'
        assert run.store.rows[JOB]['state'] == 'record_pending'
        assert not run.python and not run.hourly and _handbacks() == before


@pytest.mark.parametrize('change', ['deleted', 'privacy'])
@pytest.mark.parametrize('later', ['completed', 'failed'])
def test_exit_rollback_with_deletion_or_privacy_change_in_flight(declared_drains, monkeypatch, change, later):
    run = declared_drains
    run.python_allowed = True
    monkeypatch.setenv(DECLARED_SWITCH, 'false')
    if change == 'deleted':
        run.store.rows[TARGET]['deleted'] = True
    else:
        run.store.rows[JOB]['privacy_generation'] = 5
    run.drain(later)
    run.drain(later)
    assert len(run.posts) == 1
    if later == 'completed':
        # Workerd already ran its own deletion and privacy checks; Python bills its speech once.
        assert run.store.rows[JOB]['state'] == 'committed'
        assert len(run.hourly) == 1 and not run.python
    else:
        # An accepted, unbilled receipt transfers atomically inside Python's own intake
        # transaction, which rechecks deletion and privacy; Go never clears it first.
        assert not run.hourly and run.python
        assert all(seen.get('submit_state') == 'submitted' for seen in run.python)
    if change == 'deleted':
        # A later seal of a deleted recording is never resubmitted to Go or billed again.
        run.store.rows[TARGET]['record_upload_revision'] = 4
        run.store.rows[JOB]['state'] = 'record_pending'
        run.drain(later)
        assert len(run.posts) == 1 and len(run.hourly) == (1 if later == 'completed' else 0)


def test_rolled_back_billed_retry_finishes_on_go(declared_drains, monkeypatch):
    run = declared_drains
    store = run.store
    run.drain()
    store.rows[TARGET]['record_upload_revision'] = 4
    store.rows[JOB]['state'] = 'record_pending'
    run.drain('refused')
    assert store.rows[FENCE]['submit_state'] == 'retry'
    monkeypatch.setenv(DECLARED_SWITCH, 'false')
    run.drain()
    assert store.rows[FENCE]['upload_revision'] == 4 and len(run.posts) == 2
    run.drain()
    assert store.rows[JOB]['state'] == 'committed'
    assert len(run.hourly) == len(run.monthly) == 1 and not run.python


@pytest.mark.parametrize('change', ['deleted', 'pin', 'audio'])
def test_billed_retry_rechecks_current_authority_and_same_upload(declared_drains, monkeypatch, change):
    run = declared_drains
    store = run.store
    run.drain()
    store.rows[TARGET]['record_upload_revision'] = 4
    store.rows[JOB]['state'] = 'record_pending'
    run.drain('refused')
    assert store.rows[FENCE]['submit_state'] == 'retry'
    original = store.rows[FENCE].copy()
    if change == 'deleted':
        store.rows[TARGET]['deleted'] = True
    elif change == 'pin':
        store.rows[PIN]['batch_engine'] = 'to_python'
    else:
        from utils.batch_pipeline import live

        monkeypatch.setattr(live, 'retained_record_units', lambda *a, **k: (unit for unit in units()))
    run.drain()
    assert store.rows[FENCE] == original
    assert store.rows[JOB]['state'] == 'record_pending'
    assert len(run.hourly) == len(run.monthly) == len(run.posts) == 1


def test_cold_declared_grant_selects_lookup_on_first_lease(record_ramp, declared_drains):
    _, reads, _ = record_ramp
    assert reads == [1]
    assert declared_drains.store.rows[JOB][go_native_record.MARKER] == {'lookup': True}
    assert len(declared_drains.posts) == 1


def test_lookup_lease_recovers_accepted_receipt_with_flags_off(declared_drains, monkeypatch):
    run = declared_drains
    job = run.store.rows[JOB]
    fence = run.store.rows[FENCE]
    assert job[go_native_record.MARKER] == {'lookup': True}
    assert fence['submit_state'] == 'submitted'
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED')
    monkeypatch.delenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE')
    run.drain()
    closed = run.store.rows[JOB]
    assert closed['state'] == 'committed'
    assert closed[go_native_record.MARKER]['claim_token'] == fence['claim_token']
    assert closed[go_native_record.MARKER]['handle'] == fence['job_id']
    assert len(run.hourly) == len(run.posts) == 1


@pytest.mark.parametrize('state', ['submitting', 'ambiguous'])
def test_lookup_absence_cannot_release_unconfirmed_submission(declared_drains, monkeypatch, state):
    run = declared_drains
    run.store.rows[FENCE]['submit_state'] = state
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED')
    run.drain('absent')
    assert run.store.rows[JOB]['state'] == 'record_pending'
    assert run.store.rows[FENCE]['submit_state'] == state
    assert len(run.posts) == 1
    assert not run.hourly


def test_lookup_refusal_preserves_privacy_and_releases_before_staging(external_record, monkeypatch):
    store = external_record
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    store.rows[TARGET]['server_batch_only'] = True
    store.rows[JOB]['record_snapshot'] = dict(store.rows[TARGET])
    store.rows[JOB][go_native_record.MARKER] = {'lookup': True}
    checks = []

    def check(tx, uid, ids, generation):
        checks.append((uid, ids, generation))
        return generation

    def call(method, path, uid, body=None, **kwargs):
        if method == 'GET':
            return {'version': 1, 'native_record': True, 'declared_server_batch': True}
        assert store.rows[FENCE]['submit_state'] == 'submitting'
        raise GoAdmissionRefused('403')

    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', check)
    monkeypatch.setattr(go_session, '_call', call)
    assert (
        asyncio.run(
            go_native_record.route(
                store, store.rows[JOB], store.rows[TARGET], units(), reader(), now=SEALED.timestamp() + 1
            )
        )
        is None
    )
    assert checks == [(OWNER, (CID,), 4)] * 2
    assert not store.rows[FENCE]
    job = store.rows[JOB].copy()
    store.run(lambda tx: go_native_record.prepare_drain_marker(tx, job, False))
    assert go_native_record.MARKER not in job


def test_lookup_claim_privacy_revoked_before_send(external_record, monkeypatch):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction

    store = external_record
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    store.rows[TARGET]['server_batch_only'] = True
    store.rows[JOB]['record_snapshot'] = dict(store.rows[TARGET])
    store.rows[JOB][go_native_record.MARKER] = {'lookup': True}

    def denied(*args):
        raise BatchPrivacyBlocked('account_deleted')

    def call(method, path, uid, **kwargs):
        assert method == 'GET'
        return {'version': 1, 'native_record': True, 'declared_server_batch': True}

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', denied)
    monkeypatch.setattr(go_session, '_call', call)
    with pytest.raises(BatchPrivacyBlocked):
        asyncio.run(
            go_native_record.route(
                store, store.rows[JOB], store.rows[TARGET], units(), reader(), now=SEALED.timestamp() + 1
            )
        )
    assert FENCE not in store.rows


@pytest.mark.parametrize('age', [1800, 1801, 3601])
def test_unsubmitted_billed_revision_recovers_after_pin_rollback(declared_drains, monkeypatch, age):
    # A shared pin handback (to_python) cannot take a billed Go reseal: it holds, indexed, until Go admits again.
    run = declared_drains
    store = run.store
    store.rows[TARGET]['record_upload_revision'] = 4
    store.rows[PIN]['batch_engine'] = 'to_python'
    run.drain()
    original = store.rows[FENCE].copy()
    assert original['upload_revision'] == 3
    assert original['usage_committed_seconds'] == 1.1
    pointer = store.rows[JOB]['native_record_reseal'].copy()
    assert pointer['upload_revision'] == 4
    assert pointer['claim_token'] == original['claim_token']
    assert 'native_record_handbacks' not in store.rows[JOB]
    assert len(run.posts) == len(run.hourly) == 1
    # A repeated hold must not reset the pointer or duplicate the first debit.
    store.rows[JOB]['available_at'] = run.now
    run.drain()
    assert store.rows[JOB]['native_record_reseal'] == pointer
    assert store.rows[FENCE] == original
    store.rows[PIN]['batch_engine'] = 'go'
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    run.now = SEALED.timestamp() + age - 1
    store.rows[JOB]['available_at'] = run.now
    run.drain()
    assert run.now == SEALED.timestamp() + age
    assert len(run.posts) == 2
    assert store.rows[FENCE]['upload_revision'] == 4
    assert store.rows[FENCE]['usage_committed_at'] == original['usage_committed_at']
    assert 'native_record_reseal' not in store.rows[JOB]
    run.drain()
    assert store.rows[JOB]['state'] == 'committed'
    run.drain()
    assert len(run.posts) == 2
    assert len(run.hourly) == len(run.monthly) == 1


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


def test_paused_lookup_keeps_claim_exposure_through_rollback(external_record, monkeypatch, request):
    from database import record_pause_custody as custody

    external_record.rows[TARGET][custody.EXPOSED] = True
    run = request.getfixturevalue('declared_drains')
    assert run.store.rows[JOB][go_native_record.MARKER] == {'lookup': True}
    assert run.store.rows[FENCE][custody.EXPOSED] is True
    run.store.rows[TARGET].pop(custody.EXPOSED)
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED')
    counter = custody.FINALIZED.labels(outcome='go_claimed')
    before = counter._value.get()
    run.drain()
    run.drain()
    assert run.store.rows[JOB][custody.OUTCOME] == 'go_claimed'
    assert counter._value.get() == before + 1
    assert len(run.posts) == len(run.hourly) == 1


@pytest.mark.parametrize('reuse', [True, False])
@pytest.mark.parametrize('marker_value', ['absent', None, False, {'bad': True}])
def test_lookup_retention_reads_and_timing(external_record, monkeypatch, reuse, marker_value):
    from unittest.mock import patch

    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction

    store = external_record
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    row = store.rows[TARGET]
    row['server_batch_only'] = True
    store.rows[JOB]['record_snapshot'] = dict(row)
    store.rows[JOB][go_native_record.MARKER] = {'lookup': True}
    if marker_value != 'absent':
        row['retained_without_transcription_at'] = marker_value
        monkeypatch.setattr(go_native_record, '_admission_time', lambda *args: pytest.fail('retained admission'))
        monkeypatch.setattr(
            go_native_record, 'require_record_audio_barrier', lambda *args: pytest.fail('retained barrier')
        )

    def authority(tx, uid, cid, generation):
        tx.check_privacy(uid, (cid,), generation)
        return {'conversations': {cid: dict(row)}, 'user': store.rows['users', uid]} if reuse else {}

    monkeypatch.setattr(go_native_record, '_claim_authority', authority)
    now = SEALED.timestamp() + 1
    marker = {'handle': H1, 'claim_token': T1, 'upload_revision': 3, 'engine_epoch': 9, 'routed_at': now}
    with patch.object(MemoryTransaction, 'get', autospec=True, side_effect=MemoryTransaction.get) as reads:
        result = go_native_record._claim(
            store,
            OWNER,
            CONTENT,
            SEGMENT,
            marker,
            now,
            None,
            None,
            lease_until=now + 180,
            external_evidence=(4, 'en', False),
            declared_server_batch=True,
        )
    assert sum(call.args[1:] == TARGET for call in reads.call_args_list) == (0 if reuse else 1)
    # One more read for the first claim's slot in the daily cap.
    assert reads.call_count == (3 if reuse else 4 + (marker_value == 'absent')) + 1
    if marker_value == 'absent':
        assert result == 'claimed'
        assert store.rows[FENCE]['routed_at'] == now
    else:
        assert result == 'retained'
        assert FENCE not in store.rows


# Per-recording selector for new declared Record intake (go-batch-declared-record-percent).
DECLARED_NAME = go_batch.GO_BATCH_DECLARED_RECORD_PERCENT


def _declared_percent(monkeypatch, value):
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda name, env_default: value if name == DECLARED_NAME else 100)


@pytest.mark.parametrize('value', [0, -1, 0.0, 101, math.nan, math.inf, True, None, '5'])
def test_declared_selector_missing_or_invalid_is_zero(monkeypatch, value):
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda name, env_default: value)
    assert not go_batch.declared_record_selected(OWNER, CONTENT)


@pytest.mark.parametrize(('uid', 'content'), [(OWNER, ''), (OWNER, None), ('', CONTENT), ('_ramp', CONTENT)])
def test_declared_selector_requires_stable_identity(monkeypatch, uid, content):
    _declared_percent(monkeypatch, 100)
    assert not go_batch.declared_record_selected(uid, content)


def test_declared_selector_default_and_stale_grant_are_zero(monkeypatch):
    from database import rollout_cohorts as ramp_store
    from utils.rollout import runtime_percent as rp

    assert DECLARED_NAME in ramp_store.RAMP_NAMES and DECLARED_NAME in ramp_store.FRESH_GRANT_RAMP_NAMES
    fresh = rp.RampSnapshot(
        revision=1,
        percents={DECLARED_NAME: 100},
        legacy_sync='dark',
        locked_by=None,
        source='firestore',
        expires=float('inf'),
    )
    assert rp._snapshot_percent(fresh, DECLARED_NAME, 0.0) == 100
    for stale in (
        replace(fresh, source='lkg'),
        replace(fresh, source='env_default'),
        replace(fresh, source='pending'),
        replace(fresh, expires=0.0),
    ):
        assert rp._snapshot_percent(stale, DECLARED_NAME, 0.0) == 0.0
    assert rp._snapshot_percent(replace(fresh, percents={}), DECLARED_NAME, 0.0) == 0.0


def test_declared_selector_is_stable_per_recording_and_near_its_share(monkeypatch):
    _declared_percent(monkeypatch, 1)
    first = [go_batch.declared_record_selected(OWNER, f'content-{i}') for i in range(20000)]
    assert first == [go_batch.declared_record_selected(OWNER, f'content-{i}') for i in range(20000)]
    assert 140 <= sum(first) <= 260  # 1% of 20,000 is 200; hashing gives only an expected share


def _bucket():
    from config.policy.batch import cohort_bucket

    return cohort_bucket(f'{OWNER}/{CONTENT}', DECLARED_NAME)


def _route_declared(store, monkeypatch, posts):
    def call(method, path, uid, body=None, **kwargs):
        if method == 'GET' and path == '/internal/batch/session-native-ready':
            return {'version': 1, 'native_record': True, 'declared_server_batch': True}
        return workerd(posts)(method, path, uid, body)

    monkeypatch.setattr(go_session, '_call', call)
    conv = conversation(
        status='completed', record_audio_closed=True, server_batch_only=True, private_cloud_sync_enabled=True
    )
    store.rows[TARGET] = conv
    return asyncio.run(
        go_native_record.route(store, store.rows[JOB], conv, units(), reader(), now=SEALED.timestamp() + 1)
    )


@pytest.mark.parametrize('engine', ['python', 'to_go', 'go', 'to_python'])
@pytest.mark.parametrize('share', ['zero', 'inside', 'outside', 'all'])
def test_declared_selector_state_table(external_record, monkeypatch, engine, share):
    """cr2-live.md table: outside or 0 stays reserved Python in all four pin states."""
    from database import batch_engine_pin
    from database.batch_engine_pin import read_pin

    monkeypatch.setattr(batch_engine_pin, 'session_log_configured', lambda: True)
    monkeypatch.setattr(batch_engine_pin, 'legacy_sync_mode', lambda uid: 'dark')
    monkeypatch.setattr(batch_engine_pin, 'account_authority_writer_enabled', lambda: True)
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    store = external_record
    store.rows[JOB]['record_snapshot'] = {'language': 'en', 'server_batch_only': True}
    store.rows[PIN] = (
        {'batch_engine': 'python', 'batch_engine_epoch': 9}
        if engine == 'python'
        else {'batch_engine': engine, 'batch_engine_epoch': 9, 'go_batch_external': True}
    )
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: read_pin(store.rows[PIN]))
    percent = {'zero': 0, 'inside': min(100, _bucket() + 1e-9), 'outside': _bucket(), 'all': 100}[share]
    _declared_percent(monkeypatch, percent)
    if share == 'outside' and percent == 0:
        pytest.skip('this recording hashes to bucket 0')
    posts = []
    result = _route_declared(store, monkeypatch, posts)
    selected = share in ('inside', 'all')
    go = selected and engine != 'to_python'
    assert bool(posts) is go
    assert (store.rows.get(FENCE, {}).get('engine') == 'go') is go
    if not go:
        assert result is None and not store.rows.get(FENCE)
        assert store.rows[PIN].get('batch_engine') == engine
    elif engine == 'python':
        assert store.rows[PIN]['batch_engine'] == 'to_go' and store.rows[PIN]['batch_engine_epoch'] == 10


def test_declared_selector_rechecked_at_claim(external_record, monkeypatch):
    # The share closes while audio is prepared: the claim refuses and no fence is written.
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    store = external_record
    store.rows[JOB]['record_snapshot'] = {'language': 'en', 'server_batch_only': True}
    _declared_percent(monkeypatch, 100)
    prepare = go_native_record.unit_wav

    def closing(*args):
        _declared_percent(monkeypatch, 0)
        return prepare(*args)

    monkeypatch.setattr(go_native_record, 'unit_wav', closing)
    posts = []
    assert _route_declared(store, monkeypatch, posts) is None
    assert not posts and not store.rows.get(FENCE)


def test_declared_selector_zero_takes_no_lookup_lease(declared_run, monkeypatch):
    run = declared_run
    run.python_allowed = True
    _declared_percent(monkeypatch, 0)
    run.drain()
    assert go_native_record.MARKER not in run.store.rows[JOB]
    assert not run.posts and run.python == [{}]


@pytest.mark.parametrize('reseal', [False, True])
def test_declared_selector_one_to_zero_keeps_go_recordings_on_go(declared_drains, monkeypatch, reseal):
    run = declared_drains
    store = run.store
    _declared_percent(monkeypatch, 0)
    if reseal:
        run.drain()
        assert store.rows[JOB]['state'] == 'committed'
        store.rows[TARGET]['record_upload_revision'] = 4
        store.rows[JOB]['state'] = 'record_pending'
        run.drain()
        assert store.rows[FENCE]['upload_revision'] == 4
    run.drain()
    assert store.rows[JOB]['state'] == 'committed'
    assert len(run.posts) == 1 + int(reseal) and len(run.hourly) == 1 and not run.python


def _declared_stage(stage, reason='-'):
    return (
        REGISTRY.get_sample_value('omi_batch_pipeline_go_declared_record_total', {'stage': stage, 'reason': reason})
        or 0.0
    )


@pytest.mark.parametrize('case', ['routed', 'unselected', 'claim_changed', 'continued', 'returned'])
def test_declared_counters_by_case(declared_run, monkeypatch, case):
    run = declared_run
    run.python_allowed = True
    stages = ('eligible', 'selected', 'unselected', 'routed', 'completed', 'continued', 'returned')
    before = {stage: _declared_stage(stage) for stage in stages}
    refused = _declared_stage('refused', 'claim_changed')
    if case == 'unselected':
        _declared_percent(monkeypatch, 0)
    elif case == 'claim_changed':
        prepare = go_native_record.unit_wav

        def closing(*args):
            _declared_percent(monkeypatch, 0)
            return prepare(*args)

        monkeypatch.setattr(go_native_record, 'unit_wav', closing)
    elif case == 'returned':

        def lost():
            run.on_post = None
            raise GoAdmissionUnavailable('reply lost')

        run.on_post = lost
    run.drain()
    if case == 'returned':
        monkeypatch.setenv(DECLARED_SWITCH, 'false')
        run.drain('failed')
    elif case in ('routed', 'continued'):
        run.drain()
    if case == 'continued':
        run.store.rows[TARGET]['record_upload_revision'] = 4
        run.store.rows[JOB]['state'] = 'record_pending'
        run.drain()
    delta = {stage: _declared_stage(stage) - before[stage] for stage in stages}
    assert delta['eligible'] == 1
    assert delta['selected'] + delta['unselected'] == 1
    assert delta['unselected'] == int(case == 'unselected')
    assert delta['routed'] == int(case in ('routed', 'continued', 'returned'))
    assert delta['completed'] == int(case in ('routed', 'continued'))
    assert delta['continued'] == int(case == 'continued')
    assert delta['returned'] == int(case == 'returned')
    assert _declared_stage('refused', 'claim_changed') - refused == int(case == 'claim_changed')


def _quota_day():
    # Keyed by the UTC day the claim commits in.
    return ('declared_record_quota', datetime.now(timezone.utc).strftime('%Y%m%d'))


@pytest.mark.parametrize(
    ('cap', 'used', 'claims'), [('0', None, False), ('1', None, True), ('1', 1, False), ('2', 1, True)]
)
def test_declared_daily_cap_bounds_new_claims(external_record, monkeypatch, cap, used, claims):
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    monkeypatch.setattr(go_native_record, 'DECLARED_DAILY_CLAIM_CAP', int(cap))
    store = external_record
    store.rows[JOB]['record_snapshot'] = {'language': 'en', 'server_batch_only': True}
    if used is not None:
        store.rows[_quota_day()] = {'claims': used, 'cap': int(cap), 'day': _quota_day()[1]}
    posts = []
    result = _route_declared(store, monkeypatch, posts)
    assert bool(posts) is claims
    if claims:
        assert store.rows[FENCE]['engine'] == 'go'
        assert store.rows[_quota_day()]['claims'] == (used or 0) + 1
    else:
        assert result is None and not store.rows.get(FENCE)
        assert store.rows.get(_quota_day(), {}).get('claims') == used


def test_declared_recording_takes_one_daily_slot_across_handback_and_reclaim(external_record, monkeypatch):
    """A cleared fence (handback to Python, then a retry) must not charge the cap a second time."""
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    store = external_record
    store.rows[JOB]['record_snapshot'] = {'language': 'en', 'server_batch_only': True}
    posts = []
    assert _route_declared(store, monkeypatch, posts)['outcome'] == 'go'
    assert store.rows[_quota_day()]['claims'] == 1
    fence = store.rows[FENCE]
    now = SEALED.timestamp() + 7200
    result = go_native_record._handback(
        store, OWNER, CONTENT, JOB, fence['job_id'], fence['claim_token'], now, observed='failed'
    )
    assert result == 'handed_back' and not store.rows[FENCE]
    store.rows[JOB]['state'] = 'record_pending'
    assert _route_declared(store, monkeypatch, posts)['outcome'] == 'go'
    assert store.rows[FENCE]['engine'] == 'go'
    assert store.rows[_quota_day()]['claims'] == 1


def test_declared_recording_already_counted_today_is_not_blocked_by_a_spent_cap(external_record, monkeypatch):
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    store = external_record
    store.rows[JOB]['record_snapshot'] = {'language': 'en', 'server_batch_only': True}
    posts = []
    assert _route_declared(store, monkeypatch, posts)['outcome'] == 'go'
    fence = store.rows[FENCE]
    go_native_record._handback(
        store, OWNER, CONTENT, JOB, fence['job_id'], fence['claim_token'], SEALED.timestamp() + 7200, observed='failed'
    )
    store.rows[JOB]['state'] = 'record_pending'
    monkeypatch.setattr(go_native_record, 'DECLARED_DAILY_CLAIM_CAP', 1)
    assert _route_declared(store, monkeypatch, posts)['outcome'] == 'go'
    assert store.rows[_quota_day()]['claims'] == 1


def test_declared_daily_cap_never_blocks_recordings_already_on_go(declared_drains, monkeypatch):
    run = declared_drains
    store = run.store
    assert store.rows[_quota_day()]['claims'] == 1
    monkeypatch.setattr(go_native_record, 'DECLARED_DAILY_CLAIM_CAP', 0)
    run.drain()
    assert store.rows[JOB]['state'] == 'committed'
    store.rows[TARGET]['record_upload_revision'] = 4
    store.rows[JOB]['state'] = 'record_pending'
    run.drain()
    run.drain()
    assert store.rows[JOB]['state'] == 'committed' and store.rows[FENCE]['upload_revision'] == 4
    assert store.rows[_quota_day()]['claims'] == 1
    assert len(run.posts) == 2 and len(run.hourly) == 1


def test_continuation_reruns_live_privacy_authority(declared_drains, monkeypatch):
    # A Go-billed recording's reseal skips the intake switch, never the privacy authority.
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction

    run = declared_drains
    store = run.store
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'false')
    run.drain()
    assert store.rows[JOB]['state'] == 'committed'
    store.rows[TARGET]['record_upload_revision'] = 4
    store.rows[JOB]['state'] = 'record_pending'
    checks = []

    def purging(tx, uid, ids, generation):
        checks.append(generation)
        raise BatchPrivacyBlocked('purging')

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', purging)
    run.drain()
    assert checks == [store.rows[JOB]['privacy_generation']]
    assert len(run.posts) == 1 and store.rows[FENCE]['upload_revision'] == 3
    assert len(run.hourly) == 1
