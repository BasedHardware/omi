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
from utils.transcription_allowance import TranscriptionAllowance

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
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: EnginePin('go', 9))


ALLOWANCES = {
    'unlimited': TranscriptionAllowance('managed', None, 'plan_unlimited', limit_seconds=None),
    'free minutes left': TranscriptionAllowance('managed', 600, 'plan_within_allowance', limit_seconds=18000),
    'free minutes used up': TranscriptionAllowance('on_device', 0, 'plan_allowance_exhausted', limit_seconds=18000),
    'unknown': TranscriptionAllowance('on_device', 0, 'allowance_unavailable', limit_seconds=0),
}


def allow(monkeypatch, name):
    monkeypatch.setattr(
        go_native_record, 'resolve_transcription_allowance', lambda uid, **kw: ALLOWANCES[name], raising=False
    )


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


def workerd(posts, *, admit=None, status=None, grants=None):
    def call(method, path, uid, body=None, *, byok=None, send_by=None, grant=None):
        assert uid == OWNER
        if method == 'POST' and path == go_session.ADMISSION_PATH:
            assert body is not None
            end = body.index(b',"chunks":[')
            envelope = json.loads(body[:end] + b'}')
            posts.append(envelope)
            if grants is not None:
                grants.append(grant)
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
    with pytest.raises(ValueError) as error:
        asyncio.run(live.admit_recording(store, pending, now=NOW, python_admission=False))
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


def test_partial_reseal_of_a_go_owned_recording_is_held_before_partial_drain(cohort, monkeypatch):
    monkeypatch.setattr(go_session, '_call', lambda *args, **kwargs: pytest.fail('no workerd call'))
    store, _ = go_owned_store()
    current = conversation(record_upload_revision=4, record_audio_partial=True)
    assert asyncio.run(go_native_record.resume(store, store.rows[JOB], current, now=NOW)) == {'outcome': 'go_held'}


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


# Race B, ambiguous response: timeout, 5xx or 404 on the POST, while a concurrent drain polls.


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


@pytest.mark.parametrize(('prior', 'terminal'), [(None, False), ('failed', True), ('completed', True)])
def test_race_b_reseal_never_reads_an_ambiguous_prior_absent_as_terminal(cohort, monkeypatch, prior, terminal):
    reply = None if prior is None else {'job_id': H1, 'status': prior}
    monkeypatch.setattr(go_session, '_call', workerd([], status=lambda handle: reply))
    store, _ = go_owned_store(state='ambiguous')
    store.rows[TARGET]['record_upload_revision'] = 4
    current = conversation(record_upload_revision=4)
    result = asyncio.run(go_native_record.resume(store, store.rows[JOB], current, now=NOW + 10**6))
    assert result == {'outcome': 'go_held'}
    assert store.rows[FENCE]['job_id'] == H1


# Race B, crash window: the owning drain dies after sending, before it records any reply.


LEASE = NOW + go_native_record.SUBMIT_LEASE_SECONDS
CRASH_POLLS = [
    (NOW + 5, 'held_in_flight'),
    (LEASE, 'held_unconfirmed'),
    (LEASE + 1, 'held_unconfirmed'),
    (NOW + go_native_record.STALL_SECONDS + 1, 'stalled'),
]


def crash_after_send(monkeypatch, posts, status):
    store, _ = go_owned_store(state='submitting', lease=LEASE)
    monkeypatch.setattr(go_session, '_call', workerd(posts, status=status))
    fence = dict(store.rows[FENCE])
    return store, fence


@pytest.mark.parametrize(('poll_at', 'outcome'), CRASH_POLLS)
def test_race_b_crash_after_send_absent_never_reseals(cohort, monkeypatch, poll_at, outcome):
    posts = []
    store, fence = crash_after_send(monkeypatch, posts, lambda handle: None)
    store.rows[TARGET]['record_upload_revision'] = 4
    current = conversation(record_upload_revision=4)
    result = asyncio.run(go_native_record.resume(store, dict(store.rows[JOB]), current, now=poll_at))
    assert result == {'outcome': 'go_held'}
    assert store.rows[FENCE] == fence
    assert not posts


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
    monkeypatch.setattr(go_batch, 'go_intake_open', lambda: True)
    store = store_with(pending_row(record_snapshot={'language': 'en'}))
    store.rows[PIN]['go_batch_external'] = True
    store.rows[TARGET]['private_cloud_sync_enabled'] = True
    store.rows['users', OWNER] = {'byok': {'active': False}}
    return store


@pytest.mark.parametrize('marker', [None, False, 'malformed', SEALED])
def test_retained_completed_recording_stops_before_resume_or_listing(monkeypatch, marker):
    row = conversation(status='completed', record_audio_closed=True, retained_without_transcription_at=marker)
    live, store, pending = _serving_off_admission(monkeypatch, row)
    monkeypatch.setattr(go_native_record, 'resume', lambda *a, **kw: pytest.fail('resume reached'))
    assert asyncio.run(live.admit_recording(store, pending, now=NOW)) == {'outcome': 'go_held'}


def test_record_custody_marker_merges_without_replacing_revocation_state():
    from database.batch_pipeline_store import FirestoreTransaction
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    key = ('batch_pipeline_privacy', PIN[1])
    client = StrictFirestore({key: {'generation': 7, 'account_epoch': 3}})
    view = FirestoreTransaction(client, 'batch_pipeline_test_live', client.transaction())
    view.put('go_custody', PIN[1], {'go_batch_custody': True})
    view.flush()
    assert client.rows[key] == {'generation': 7, 'account_epoch': 3, 'go_batch_custody': True}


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


class Decision:
    """Stands in for the one routing answer: records what each caller asked, returns what it was told."""

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def cohort(self, uid, *, go_owns=False):
        self.asked.append(('cohort', go_owns))
        return self.answer

    def external(self, uid, *, go_owns=False):
        self.asked.append(('external', go_owns))
        return self.answer


@pytest.mark.parametrize('answer', [True, False])
def test_resume_asks_with_go_owns_and_obeys_the_answer(cohort, monkeypatch, answer):
    posts = []
    monkeypatch.setattr(
        go_session, '_call', workerd(posts, status=lambda handle: {'job_id': handle, 'status': 'completed'})
    )
    decision = Decision(answer)
    monkeypatch.setattr(go_native_record, 'native_record_cohort_contains', decision.cohort)
    store, _ = go_owned_store()
    store.rows[TARGET]['record_upload_revision'] = 4
    result = asyncio.run(
        go_native_record.resume(store, store.rows[JOB], conversation(record_upload_revision=4), now=NOW)
    )
    assert decision.asked == [('cohort', True)]
    assert result == {'outcome': 'go_held'}
