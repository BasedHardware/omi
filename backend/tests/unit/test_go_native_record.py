"""Go Batch Phase 2a Part 4: the Python native_record dual-route and its custody fence."""

import asyncio
from datetime import datetime, timezone
from typing import Any, cast
import hashlib
import io
import json
import logging
import wave

import pytest
from prometheus_client import REGISTRY

from config import go_batch
from config.record_audio import record_identity
from database.batch_engine_pin import EnginePin
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import go_native_record, go_session, go_session_intake
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.conversations.v3.policy import NATIVE_MANUAL_STOP

OWNER = 'synthetic-owner'
CID = 'synthetic-conversation'
CONTENT, SEGMENT = record_identity(OWNER, CID)
FENCE = ('content', f'{OWNER}/{CONTENT}')
JOB = ('jobs', SEGMENT)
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
    monkeypatch.setattr(go_native_record, '_recording_allowed', lambda store, uid: True)
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: EnginePin('go', 9))


def routed(outcome):
    return REGISTRY.get_sample_value('omi_batch_pipeline_go_native_record_total', {'outcome': outcome}) or 0.0


class ClientStore(MemoryStore):
    client: Any = None


def store_with(pending=None, fence=None):
    store = ClientStore()
    store.rows[JOB] = pending or pending_row()
    if fence is not None:
        store.rows[FENCE] = fence
    return store


def workerd(posts, *, admit=None, status=None):
    def call(method, path, uid, body=None, *, byok=None):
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
    if raw:
        assert raw not in caplog.text.replace('GO_BATCH_NATIVE_RECORD_ROUTE', '').replace('on or off', '')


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
        ({'server_batch_only': True}, {}, 'untrusted_language'),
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
    assert asyncio.run(go_native_record.route(NoStore(), pending_row(), conversation(), units(), None, now=NOW)) is None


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
    # The fence was durable before workerd saw any audio.
    assert fences_at_post[0]['engine'] == 'go' and fences_at_post[0]['job_id'] == outcome['job_id']
    fence, job = store.rows[FENCE], store.rows[JOB]
    assert (fence['kind'], fence['upload_revision'], fence['status']) == ('native_record', 3, 'go_session_receipt')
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


@pytest.mark.parametrize('refusal', [GoAdmissionUnavailable('refused'), None])
def test_refused_admission_hands_back_to_python_in_the_same_pass(cohort, monkeypatch, refusal):
    posts = []

    def admit(envelope):
        if refusal is not None:
            raise refusal
        return None  # 404/410

    monkeypatch.setattr(go_session, '_call', workerd(posts, admit=admit, status=lambda handle: None))
    store = store_with()
    outcome = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    assert outcome is None
    assert store.rows[FENCE] == {}
    assert go_native_record.MARKER not in store.rows[JOB]
    assert store.rows[JOB]['state'] == 'record_pending'


def test_ambiguous_admission_stays_go_owned(cohort, monkeypatch):
    def admit(envelope):
        raise GoAdmissionUnavailable('5xx')

    monkeypatch.setattr(
        go_session, '_call', workerd([], admit=admit, status=lambda handle: {'job_id': handle, 'status': 'queued'})
    )
    store = store_with()
    outcome = asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW))
    assert outcome is not None and outcome['outcome'] == 'go_pending'
    assert go_native_record.go_owned(store.rows[FENCE])


def test_a_python_owned_recording_never_moves(cohort, monkeypatch):
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('no workerd call'))
    store = store_with(fence={'dispatch_protocol': 'batch_v1', 'job_id': 'bp_' + CONTENT})
    assert asyncio.run(go_native_record.route(store, pending_row(), conversation(), units(), reader(), now=NOW)) is None


def test_pin_must_already_be_go(cohort, monkeypatch):
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: EnginePin('to_go', 9))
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


def go_owned_store(**pending):
    marker = {'handle': 'bp_go_' + 'a' * 64, 'upload_revision': 3, 'engine_epoch': 9, 'routed_at': NOW}
    fence = {
        'engine': 'go',
        'kind': 'native_record',
        'job_id': marker['handle'],
        'status': 'go_session_receipt',
        'upload_revision': 3,
        'routed_at': NOW,
    }
    return store_with(pending_row(**{go_native_record.MARKER: marker}, **pending), fence), marker


@pytest.mark.parametrize(('failed', 'outcome'), [(0, 'completed'), (1, 'completed_partial')])
def test_completed_session_closes_the_obligation(monkeypatch, failed, outcome):
    store, marker = go_owned_store()
    status = {'job_id': marker['handle'], 'status': 'completed', 'failed_segments': failed}
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: status))
    before = routed(outcome)
    result = asyncio.run(go_native_record.resume(store, store.rows[JOB], conversation(), now=NOW + 700))
    assert result == {'outcome': 'go_completed', 'job_id': marker['handle']}
    assert store.rows[JOB]['state'] == 'completed'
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
    current = conversation(record_upload_revision=4)
    assert asyncio.run(go_native_record.resume(store, store.rows[JOB], current, now=NOW)) is None
    outcome = asyncio.run(go_native_record.route(store, store.rows[JOB], current, units(), reader(), now=NOW))
    assert outcome is not None and outcome['outcome'] == 'go'
    assert {r['revision'] for r in posts[0]['record_ranges']} == {4}
    assert store.rows[FENCE]['upload_revision'] == 4


def test_ineligible_reseal_of_a_go_owned_recording_is_held_not_split(cohort, monkeypatch):
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('no workerd call'))
    store, _ = go_owned_store()
    current = conversation(record_upload_revision=4, record_wal_handoff_present=True)
    outcome = asyncio.run(go_native_record.route(store, store.rows[JOB], current, units(), reader(), now=NOW))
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


def test_partial_reseal_of_a_go_owned_recording_is_held_before_partial_drain(cohort, monkeypatch):
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('no workerd call'))
    store, _ = go_owned_store()
    current = conversation(record_upload_revision=4, record_audio_partial=True)
    assert asyncio.run(go_native_record.resume(store, store.rows[JOB], current, now=NOW)) == {'outcome': 'go_held'}


def test_untrusted_language_pin_stays_on_python():
    assert (
        go_native_record.ineligible(pending_row(), conversation(), units(), untrusted_pin=True) == 'untrusted_language'
    )


@pytest.mark.parametrize('prior', [{'status': 'processing'}, GoAdmissionUnavailable('down')])
def test_reseal_is_held_while_the_prior_go_session_can_still_publish(cohort, monkeypatch, prior):
    posts = []
    reply = prior if isinstance(prior, Exception) else {'job_id': 'bp_go_' + 'a' * 64, **prior}
    monkeypatch.setattr(go_session, '_call', workerd(posts, status=lambda handle: reply))
    store, marker = go_owned_store()
    current = conversation(record_upload_revision=4)
    assert asyncio.run(go_native_record.resume(store, store.rows[JOB], current, now=NOW)) == {'outcome': 'go_held'}
    assert posts == []
    assert store.rows[FENCE]['job_id'] == marker['handle']


def test_claim_never_replaces_a_different_go_session(cohort):
    claim = getattr(go_native_record, '_claim')
    store, marker = go_owned_store()
    new = {**marker, 'handle': 'bp_go_' + 'b' * 64, 'upload_revision': 4}
    assert not claim(store, OWNER, CONTENT, SEGMENT, new, NOW, 'bp_go_' + 'c' * 64)
    assert claim(store, OWNER, CONTENT, SEGMENT, new, NOW, marker['handle'])
    assert store.rows[FENCE]['job_id'] == new['handle']
