"""K0 payload, lost responses and unchanged unpinned admission."""

import asyncio
from dataclasses import replace
import gzip
import hashlib
import json
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import httpx
import pytest

from config.policy import BatchUnitPolicy
from database.batch_engine_pin import EnginePin
from database.batch_pipeline_intake import admit
from database.batch_pipeline_staging import artifact_id
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from utils.batch_pipeline import go_engine, go_session, go_session_intake, intake, scheduler
from utils.batch_pipeline.audio import audio_unit, RATE
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.provider_stt_admission import SttRoute, provider_enqueue
from utils.batch_pipeline.scheduler import owner_key
from utils.observability import batch_rollout
from utils.sync import capture_receipt_telemetry


def python_intake_errors():
    """Python admission errors across every reason label."""
    return sum(
        sample.value
        for metric in batch_rollout.INTAKE.collect()
        for sample in metric.samples
        if sample.name.endswith('_total')
        and sample.labels['engine'] == 'python'
        and sample.labels['outcome'] == 'error'
    )


POLICY = BatchUnitPolicy(batch_enabled=True)
NAMESPACE = 'batch_pipeline_test_edge'
OWNER = 'synthetic'
KEY = owner_key(OWNER)


def staged_work():
    return [
        WorkItem(
            'first',
            OWNER,
            100.00000000000001,
            'gs://staged/first#21',
            2.0,
            Priority.RECENT,
            'capture_span',
            'assignment',
            0,
            True,
            timing_store='sync',
        ),
        WorkItem(
            'second',
            OWNER,
            102.0,
            'gs://staged/second#22',
            3.5,
            Priority.RECENT,
            'conversation',
            'assignment',
            0,
            capture_source_conversation_id='source',
        ),
    ]


def envelope():
    items = staged_work()
    return go_engine.admission_envelope(
        EnginePin('to_go', 3),
        ProjectionBinding(OWNER, 'bp_original', 'content', ('first', 'second'), privacy_generation=0),
        items,
        lane='backfill',
        total_files=1,
        archive=[{'uri': 'gs://archive/original', 'generation': 17}],
        now=110.0,
        languages={'first': {'stt_language': 'en'}},
        default_language='multi',
        policy=POLICY,
        unit_routes={'second': SttRoute('provider', 'unsupported_language', 'modulate', 'ja')},
        usage_period='2026-12',
    )


def test_admission_wire_preserves_order_capture_generations_and_route(monkeypatch):
    monkeypatch.setattr(go_engine, 'provider_merge_membership_enabled', lambda: True)
    body = envelope()
    assert body == {
        'version': 1,
        'owner_id': OWNER,
        'engine_epoch': 3,
        'privacy_generation': 0,
        'upload_id': 'bp_go_original',
        'content_id': 'content',
        'lane': 'backfill',
        'total_files': 1,
        'archive': [{'uri': 'gs://archive/original', 'generation': 17}],
        'usage_period': '2026-12',
        'binding': {
            'source': 'omi',
            'is_locked': False,
            'private_cloud_sync_enabled': False,
            'data_protection_level': 'enhanced',
        },
        'units': [
            {
                'segment_id': 'first',
                'ordinal': 0,
                'capture_at': 100.00000000000001,
                'duration_seconds': 2.0,
                'unit_kind': 'capture_span',
                'priority': 1,
                'fresh_capture': True,
                'audio': {'uri': 'gs://staged/first', 'generation': 21},
                'custody_deadline': '1970-03-01T00:01:50Z',
                'requires_compute_admission': True,
                'route': 'parakeet',
                'funding': 'platform',
                'recognizer': 'nvidia/parakeet-tdt-0.6b-v3',
                'language': 'en',
                'route_reason': 'none',
                'conversation_id': 'assignment',
                'timing_store': 'sync',
            },
            {
                'segment_id': 'second',
                'ordinal': 1,
                'capture_at': 102.0,
                'duration_seconds': 3.5,
                'unit_kind': 'conversation',
                'priority': 1,
                'fresh_capture': True,
                'audio': {'uri': 'gs://staged/second', 'generation': 22},
                'custody_deadline': '1970-03-01T00:01:50Z',
                'requires_compute_admission': False,
                'route': 'provider',
                'funding': 'platform',
                'recognizer': 'modulate',
                'language': 'ja',
                'route_reason': 'unsupported_language',
                'conversation_id': 'assignment',
                'capture_source_conversation_id': 'source',
            },
        ],
    }


@pytest.mark.parametrize('provider', [False, True])
def test_unpinned_intake_has_identical_documents_response_bytes_and_reads(monkeypatch, provider):
    monkeypatch.setattr(go_engine, 'switch_open', lambda: pytest.fail('unpinned owner consulted Go switch'))
    monkeypatch.setattr(go_engine, 'submit', lambda *a: pytest.fail('unpinned owner called workerd'))
    original_get = MemoryTransaction.get
    reads = []

    def get(tx, table, key):
        reads.append((table, key))
        return original_get(tx, table, key)

    monkeypatch.setattr(MemoryTransaction, 'get', get)
    item = replace(staged_work()[0], requires_compute_admission=not provider, conversation_id=None)
    binding = ProjectionBinding(OWNER, 'bp_original', 'content', ('first',), privacy_generation=0)
    kwargs = {
        'namespace': NAMESPACE,
        'policy': POLICY,
        'intake': {
            'owner_key': KEY,
            'owner_id': OWNER,
            'lane': 'backfill',
            'total_files': 1,
            'content_id': 'content',
            'segment_ids': ['first'],
        },
    }
    if provider:
        route = SttRoute('provider', 'unsupported_language', 'modulate', 'ja')
        outbox = MagicMock()
        outbox.enqueue.return_value.wake_token = None
        kwargs['enqueue'] = provider_enqueue(route, outbox, {})

    def run(admit_upload):
        reads.clear()
        store = MemoryStore()
        outcome = admit_upload(store, [item], binding, 110, **kwargs)
        assert outcome == {'outcome': 'batch', 'job_id': 'bp_original'}
        response = intake.start_response(intake.durable_status(store, OWNER, 'bp_original'))
        return (response.body, dict(response.headers), store.rows, reads[:])

    with monkeypatch.context() as legacy:
        legacy.setattr(scheduler, 'require_python_admission', lambda owner, **kwargs: None)
        baseline = run(admit)
    edge = run(lambda *a, **kw: go_engine.attempt_python_admission(admit, *a, **kw))
    assert baseline == edge
    assert baseline[3].count(('owners', KEY)) == 1


@pytest.mark.parametrize('byok', [False, True])
def test_two_hour_capture_uses_bounded_posts_with_one_upload_handle(monkeypatch, byok):
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', OWNER)
    monkeypatch.setenv('BATCH_PIPELINE_UNIT_SECONDS', '7200')
    # Keep the two-hour capture clock and exercise real serialization and splitting
    # with small chunks. Two one-second PCM chunks exceed this scaled body budget.
    assert go_session.MAX_ADMISSION_BYTES < (160 << 20)
    monkeypatch.setattr(go_session, 'MAX_ADMISSION_BYTES', 64 << 10)
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'select_intake_route', lambda *args, **kwargs: (None, False, None))
    posts = []

    def decode(max_seconds):
        assert max_seconds == 3600
        unit = audio_unit(100, bytes(2 * RATE))
        for offset in range(0, 7200, int(max_seconds)):
            yield replace(unit, capture_at=100 + offset, recovery_id='receipt-file' if offset else None)

    funding = byok
    cached = False
    byok_before = batch_rollout.go_byok_intake._value.get()

    def workerd(method, path, uid, body, *, byok, send_by=None):
        # Every request of a BYOK upload signs its funding; none carries a key.
        assert (method, path, uid, byok) == ('POST', go_session.ADMISSION_PATH, OWNER, funding)
        assert send_by is not None  # every request of the upload carries the admission deadline
        assert len(body) <= go_session.MAX_ADMISSION_BYTES
        end = body.index(b',"chunks":[')
        envelope = json.loads(body[:end] + b'}')
        metadata = body[body.rfind(b'","capture_at"') + 2 :]
        posts.append((envelope, json.loads(b'{' + metadata[:-2])))
        handle = hashlib.sha256(''.join(envelope['chunk_keys']).encode()).hexdigest()
        return {
            'version': 1,
            'disposition': 'accepted' if len(posts) == 1 and not cached else 'cache_hit',
            'upload_id': 'bp_go_' + handle,
        }

    monkeypatch.setattr(go_session, '_call', workerd)
    response = asyncio.run(
        go_session_intake.admit_session_upload(
            OWNER,
            ['two-hour.bin'],
            decode,
            EnginePin('go', 1),
            SimpleNamespace(generation=0),
            staged_work()[0],
            POLICY,
            'multi',
            'omi',
            None,
            False,
            'backfill',
            None,
            intake_context=None,
            store=None,
            vendor_table=False,
            unsupported=False,
            record_owned=False,
            user={},
            byok=byok,
        )
    )
    payload = json.loads(response.body)
    assert response.status_code == 202 and payload['total_segments'] == 2
    assert batch_rollout.go_byok_intake._value.get() - byok_before == int(byok)
    # A retry whose every POST is a cache hit is not a new admission.
    before = batch_rollout.go_byok_intake._value.get()
    cached = True
    posts.clear()
    asyncio.run(
        go_session_intake.admit_session_upload(
            OWNER,
            ['two-hour.bin'],
            decode,
            EnginePin('go', 1),
            SimpleNamespace(generation=0),
            staged_work()[0],
            POLICY,
            'multi',
            'omi',
            None,
            False,
            'backfill',
            None,
            intake_context=None,
            store=None,
            vendor_table=False,
            unsupported=False,
            record_owned=False,
            user={},
            byok=byok,
        )
    )
    assert batch_rollout.go_byok_intake._value.get() == before
    assert len(posts) == 2 and posts[0][0] == posts[1][0]
    assert len(posts[0][0]['chunk_keys']) == 2
    assert [metadata['capture_at'] for _, metadata in posts] == [100, 3700]
    trusted, recovered = [metadata['meta'] for _, metadata in posts]
    assert not trusted['untrusted_capture'] and 'recovery_id' not in trusted
    assert recovered['untrusted_capture'] and 'recovery_id' not in recovered
    assert payload['job_id'] == 'bp_go_' + hashlib.sha256(''.join(posts[0][0]['chunk_keys']).encode()).hexdigest()


def admit_one_unit(monkeypatch, *, close_before_send, stall=0.0, check_stall=0.0, real_transport=False):
    """One unit through the session intake; optionally close the cohort while the send task is queued."""
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'select_intake_route', lambda *args, **kwargs: (None, False, None))
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda uid: False)
    admitted = [True]
    now = [1_800_000_000.0]

    def cohort(uid, **_):
        now[0] += check_stall  # a slow cohort check cannot extend the deadline taken before it
        return admitted[0]

    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', cohort)
    queued = go_session_intake.run_blocking

    async def run_blocking(executor, fn, *args, **kwargs):
        if fn is go_session_intake._submit_admitted and close_before_send:
            admitted[0] = False  # the zero is written while the task waits on the executor
        return await queued(executor, fn, *args, **kwargs)

    monkeypatch.setattr(go_session_intake, 'run_blocking', run_blocking)
    monkeypatch.setattr(go_session.time, 'time', lambda: now[0])
    submit = go_session.Upload.submit

    def stalled(upload, *args, **kwargs):
        now[0] += stall  # the task stalls after the send-time cohort check, before any POST
        return submit(upload, *args, **kwargs)

    monkeypatch.setattr(go_session.Upload, 'submit', stalled)
    posts = []

    def workerd(method, path, uid, body, *, byok, send_by=None):
        assert send_by == 1_800_000_000.0 + go_session.ADMISSION_DEADLINE_SECONDS
        posts.append(path)
        end = body.index(b',"chunks":[')
        (key,) = json.loads(body[:end] + b'}')['chunk_keys']  # one chunk: the handle is its key
        return {'version': 1, 'disposition': 'accepted', 'upload_id': 'bp_go_' + key}

    if not real_transport:
        monkeypatch.setattr(go_session, '_call', workerd)
    response = asyncio.run(
        go_session_intake.admit_session_upload(
            OWNER,
            ['one.bin'],
            lambda max_seconds: iter([audio_unit(100, bytes(2 * RATE))]),
            EnginePin('go', 1),
            SimpleNamespace(generation=0),
            staged_work()[0],
            POLICY,
            'multi',
            'omi',
            None,
            False,
            'backfill',
            None,
            intake_context=None,
            store=None,
            vendor_table=False,
            unsupported=False,
            record_owned=False,
            user={},
            content_id='content',
        )
    )
    return response, posts


@pytest.mark.parametrize(
    'failure,reason',
    [
        ('config', 'preflight'),
        ('token', 'identity'),
        ('connect', 'connect'),
        ('timeout', 'timeout'),
        ('disconnect', 'transport'),
        (401, 'unauthorized'),
        (403, 'forbidden'),
        (404, 'missing'),
        (410, 'gone'),
        (422, 'invalid'),
        (503, 'http'),
        ('read_timeout', 'timeout'),
        ('read_reset', 'transport'),
        ('bad_json', 'receipt_body'),
        ('wrong_handle', 'receipt_mismatch'),
        ('staged', 'staged'),
    ],
)
def test_failed_session_submit_counts_once_and_keeps_retry_boundary(monkeypatch, caplog, failure, reason):
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://workerd.invalid', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: '' if failure == 'config' else 'k' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda *args: '' if failure == 'token' else 'private-token')
    calls = []

    def respond(request):
        calls.append(request.method)
        if failure == 'connect':
            raise httpx.ConnectError('private-detail')
        if failure == 'timeout':
            raise httpx.ReadTimeout('private-detail')
        if failure == 'disconnect':
            raise httpx.RemoteProtocolError('private-detail')
        if isinstance(failure, int):
            return httpx.Response(failure, content=b'private-detail')
        if failure in ('read_timeout', 'read_reset'):

            class InterruptedBody(httpx.SyncByteStream):
                def __iter__(self):
                    yield b'{'
                    if failure == 'read_timeout':
                        raise httpx.ReadTimeout('private-detail')
                    raise httpx.RemoteProtocolError('private-detail')

            return httpx.Response(200, stream=InterruptedBody())
        if failure == 'bad_json':
            return httpx.Response(200, content=b'private-detail')
        disposition = 'staged' if failure == 'staged' else 'accepted'
        return httpx.Response(200, json={'version': 1, 'disposition': disposition, 'upload_id': 'private-detail'})

    counters = (batch_rollout.go_intake_error(reason), batch_rollout.go_intake_ok, batch_rollout.go_intake_deadline)
    before = [c._value.get() for c in counters]
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        with pytest.raises(go_session.GoAdmissionUnavailable) as caught:
            admit_one_unit(monkeypatch, close_before_send=False, real_transport=True)
    assert isinstance(caught.value, go_session.GoAdmissionRefused) == (failure in (401, 403, 422))
    assert calls == ([] if failure in ('config', 'token') else ['POST'])
    assert [c._value.get() for c in counters] == [before[0] + 1, *before[1:]]
    assert [m for m in caplog.messages if m.startswith('event=go_session_submit ')] == [
        f'event=go_session_submit outcome=error reason={reason}'
    ]
    assert 'private-' not in caplog.text


def test_a_cohort_closed_before_the_queued_send_sends_nothing(monkeypatch):
    """SCA-9064 F2: the decision and the POST are separated by the executor queue."""
    response, posts = admit_one_unit(monkeypatch, close_before_send=True)
    unavailable = go_session_intake.sync_unavailable_response()
    assert posts == []
    assert (response.status_code, response.body) == (unavailable.status_code, unavailable.body)


def test_a_cohort_still_open_at_send_time_admits_as_before(monkeypatch):
    response, posts = admit_one_unit(monkeypatch, close_before_send=False)
    assert posts == [go_session.ADMISSION_PATH]
    assert response.status_code == 202 and json.loads(response.body)['status'] == 'queued'


def test_a_stall_after_the_recheck_inside_the_admission_deadline_is_admitted(monkeypatch):
    from utils.observability import batch_rollout

    attempted, refused = (batch_rollout.go_external_submit_attempted, batch_rollout.go_external_submit_deadline)
    before = (attempted._value.get(), refused._value.get())
    response, posts = admit_one_unit(monkeypatch, close_before_send=False, stall=24.0)
    assert posts == [go_session.ADMISSION_PATH] and response.status_code == 202
    assert (attempted._value.get(), refused._value.get()) == (before[0] + 1, before[1])


def test_a_stall_after_the_recheck_past_the_admission_deadline_sends_nothing(monkeypatch):
    """SCA-9064: the cohort check and the acceptance are at most 25 s apart."""
    from utils.observability import batch_rollout

    counters = (
        batch_rollout.go_intake_deadline,
        batch_rollout.go_external_submit_attempted,
        batch_rollout.go_external_submit_deadline,
    )
    before = [c._value.get() for c in counters]
    response, posts = admit_one_unit(monkeypatch, close_before_send=False, stall=25.0)
    unavailable = go_session_intake.sync_unavailable_response()
    assert posts == []
    # The 2% rung reports external deadline refusals against attempted external submits.
    assert [c._value.get() for c in counters] == [n + 1 for n in before]
    assert (response.status_code, response.body) == (unavailable.status_code, unavailable.body)


def test_the_admission_deadline_is_taken_before_the_cohort_check(monkeypatch):
    response, posts = admit_one_unit(monkeypatch, close_before_send=False, stall=15.0, check_stall=10.0)
    assert posts == [] and response.status_code == go_session_intake.sync_unavailable_response().status_code


@pytest.mark.parametrize('send_by, expires', [(None, 1_800_000_030), (1_800_000_010.9, 1_800_000_010)])
def test_the_owner_proof_never_outlives_the_send_deadline(monkeypatch, send_by, expires):
    """The subject format is unchanged (<uid>:<expiry>:<funding>); only the expiry can be earlier."""
    monkeypatch.setattr(go_session.time, 'time', lambda: 1_800_000_000.0)
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://workerd.internal', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'k' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda request, audience: 'token')
    seen = {}

    class Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def stream(method, url, *, headers, **kwargs):
        seen['owner'] = headers['X-Omi-Session-Owner']
        return Response()

    monkeypatch.setattr(go_session.httpx, 'stream', stream)
    monkeypatch.setattr(go_session, 'read_workerd_receipt', lambda response, limit: '{}')
    go_session._call('POST', go_session.ADMISSION_PATH, OWNER, b'{}', byok=False, send_by=send_by)
    subject, expiry, funding = seen['owner'].split('.')[0].split(':')
    assert (subject, int(expiry), funding) == (go_session._b64(OWNER.encode()), expires, 'platform')


def test_go_pinned_intake_refuses_private_cloud_sync_off_before_decoding(monkeypatch):
    store = MemoryStore()
    monkeypatch.setattr(intake, 'current_stage', lambda: 'test')
    monkeypatch.setattr(intake, 'FirestoreStore', lambda namespace: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda store: store)
    monkeypatch.setattr(intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
    monkeypatch.setattr(intake, 'requires_python_byok', lambda user: False)

    def authorize(store, seed, *, snapshots):
        snapshots['user'] = {'private_cloud_sync_enabled': False}
        return SimpleNamespace(generation=0)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    response = asyncio.run(
        intake.accept_upload(
            uid=OWNER,
            job_id='original',
            content_id='content',
            paths=['synthetic.bin'],
            lane='backfill',
            recording_age_seconds=None,
            source='omi',
            should_lock=False,
            conversation_id=None,
            client_device_id=None,
            client_platform=None,
            routing_pin=EnginePin('go', 1),
            decode=lambda _: pytest.fail('privacy denial reached decoding'),
            policy=POLICY,
        )
    )
    assert response.status_code == 409
    assert json.loads(response.body)['code'] == 'sync_batch_privacy_blocked'
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR) == (
        'sync_batch_privacy_blocked',
        'recording_policy_changed',
        '-',
    )


@pytest.mark.parametrize(
    'percent,request_keys,user_byok,code',
    [
        ('0', True, False, ('sync_batch_unavailable', 'go_intake_ineligible')),
        ('0', False, True, ('sync_batch_unavailable', 'go_byok')),
        ('100', True, False, ('sync_batch_privacy_blocked', 'recording_policy_changed')),
        ('100', False, True, ('sync_batch_privacy_blocked', 'recording_policy_changed')),
    ],
)
def test_byok_switch_admits_go_pinned_byok_uploads_to_the_session_route(
    monkeypatch, percent, request_keys, user_byok, code
):
    """Off keeps both BYOK refusals; on reaches Go admission (stopped here by its privacy check)."""
    store = MemoryStore()
    monkeypatch.setenv('GO_BATCH_BYOK_SYNC_PERCENT', percent)
    monkeypatch.setattr(intake, 'current_stage', lambda: 'test')
    monkeypatch.setattr(intake, 'FirestoreStore', lambda namespace: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda store: store)
    monkeypatch.setattr(intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
    admitted = []

    async def admit_session(*args, **kwargs):
        admitted.append(kwargs['byok'])
        raise intake.BatchPrivacyBlocked('recording_policy_changed')

    monkeypatch.setattr(intake, 'admit_session_upload', admit_session)

    def authorize(store, seed, *, snapshots):
        snapshots['user'] = {'byok': {'active': user_byok}}
        return SimpleNamespace(generation=0)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    response = asyncio.run(
        intake.accept_upload(
            uid=OWNER,
            job_id='original',
            content_id='content',
            paths=['synthetic.bin'],
            lane='fresh',
            recording_age_seconds=None,
            source='omi',
            should_lock=False,
            conversation_id=None,
            client_device_id=None,
            client_platform=None,
            byok_enabled=request_keys,
            routing_pin=EnginePin('go', 1),
            decode=lambda _: pytest.fail('decoded outside the Go session route'),
            policy=POLICY,
        )
    )
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR)[:2] == code
    # Go funding is the request's keys, exactly as Python's provider_reason='byok'.
    assert admitted == ([request_keys] if percent == '100' else [])


@pytest.mark.parametrize(
    'status,disposition,handle',
    [
        (200, 'accepted', 'bp_first'),
        (200, 'cache_hit', 'bp_first'),
        (409, 'busy', 'bp_first'),
        (422, 'refused_422', None),
        (503, 'retry_503', ''),
    ],
)
def test_oidc_post_uses_k0_receipt_and_single_bounded_attempt(monkeypatch, status, disposition, handle):
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://synthetic.invalid/')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic-workerd')
    receipt = {'version': 1, 'disposition': disposition, 'upload_id': handle}
    request_handler = MagicMock(return_value=httpx.Response(status, json=receipt))
    token = MagicMock(return_value='synthetic-oidc')
    body = envelope()
    with httpx.Client(transport=httpx.MockTransport(request_handler)) as client:
        send = MagicMock(wraps=client.stream)
        assert go_engine.submit(body, send=send, token=token) == receipt
    token.assert_called_once_with('synthetic-workerd')
    request_handler.assert_called_once()
    request = request_handler.call_args.args[0]
    assert (request.method, str(request.url)) == ('POST', 'https://synthetic.invalid/internal/batch/admissions')
    assert json.loads(request.content) == body
    assert request.headers['Authorization'] == 'Bearer synthetic-oidc'
    assert not send.call_args.kwargs['follow_redirects']
    assert request.extensions['timeout'] == {'connect': 3, 'read': 8, 'write': 8, 'pool': 8}


@pytest.mark.parametrize(
    'raw',
    [
        b'private upstream error',
        b'{"version":1,"disposition":"accepted","upload_id":"bp_first"}'.ljust(4097),
        b'{"version":1,"disposition":"busy","upload_id":""}',
    ],
)
def test_untrusted_or_uncertain_upstream_never_acknowledges_custody(monkeypatch, raw):
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://synthetic.invalid/')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic-workerd')
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, content=raw))) as client:
        with pytest.raises(go_engine.GoAdmissionUnavailable, match='^unusable workerd admission receipt$'):
            go_engine.submit(envelope(), send=client.stream, token=lambda _: 'synthetic-oidc')


@pytest.mark.parametrize('status, size', [(200, 65536), (200, 65537), (302, 65536), (404, 0), (410, 0)])
def test_session_status_bounds_decoded_receipts_and_never_redirects(monkeypatch, status, size):
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://synthetic.invalid/')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic-workerd')
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda request, audience: 'synthetic-oidc')
    handle = 'bp_go_' + 'a' * 64
    receipt = {'job_id': handle}

    def respond(request):
        assert request.headers['Authorization'] == 'Bearer synthetic-oidc'
        assert request.headers['X-Omi-Session-Owner']
        return httpx.Response(
            status,
            headers={'Location': '/redirect', 'Content-Encoding': 'gzip'},
            stream=httpx.ByteStream(gzip.compress(json.dumps(receipt).encode().ljust(size))),
        )

    request_handler = MagicMock(side_effect=respond)
    with httpx.Client(transport=httpx.MockTransport(request_handler)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        if status == 302 or size > 65536:
            with pytest.raises(go_engine.GoAdmissionUnavailable, match='^session workerd request unavailable$'):
                go_session.status(OWNER, handle)
        else:
            assert go_session.status(OWNER, handle) == (receipt if status == 200 else None)
    request_handler.assert_called_once()
    request = request_handler.call_args.args[0]
    assert (request.method, request.url.path) == ('GET', '/internal/batch/session-status/' + handle)


@pytest.mark.parametrize('engine', ['go', 'to_go', 'to_python'])
@pytest.mark.parametrize(
    'marker,failures',
    [({}, 1), ({'go_batch_external': False}, 1), ({'go_batch_external': 1}, 1), ({'go_batch_external': True}, 0)],
)
def test_provider_admission_is_fenced_before_enqueuing_or_waking_work(engine, marker, failures):
    store = MemoryStore()
    owner = {'batch_engine': engine, 'batch_engine_epoch': 4, **marker}
    store.rows['owners', KEY] = owner.copy()
    before = batch_rollout.go_admission_required._value.get()
    errors = python_intake_errors()
    item = staged_work()[1]
    binding = ProjectionBinding(OWNER, 'bp_original', 'content', ('second',), privacy_generation=0)
    outbox = MagicMock()
    route = SttRoute('provider', 'unsupported_language', 'modulate', 'ja')
    wakes = {}
    outcome = go_engine.attempt_python_admission(
        admit,
        store,
        [item],
        binding,
        110,
        namespace=NAMESPACE,
        policy=POLICY,
        enqueue=provider_enqueue(route, outbox, wakes),
    )
    assert outcome == EnginePin(engine, 4)
    assert batch_rollout.go_admission_required._value.get() == before + failures
    assert python_intake_errors() == errors  # redirect can still recover
    assert store.rows == {('owners', KEY): owner}
    outbox.enqueue.assert_not_called()
    assert wakes == {}


def test_dispatch_cannot_reclaim_an_artifact_after_the_orphan_reaper_wins():
    store = MemoryStore()
    store.rows['owners', KEY] = {'batch_engine': 'to_go', 'batch_engine_epoch': 3}
    body = envelope()
    for unit in body['units']:
        uri = unit['audio']['uri']
        key = artifact_id(unit['segment_id'], uri)
        store.rows['artifacts', key] = {'owner_id': OWNER, 'uri': uri, 'privacy_generation': 0}
    store.rows['artifacts', key]['cleanup_after'] = 'scheduled for deletion'
    before = {key: row.copy() for key, row in store.rows.items()}
    with pytest.raises(go_engine.GoAdmissionUnavailable, match='staged audio'):
        go_engine.protect_staging(store, body)
    assert store.rows == before


@pytest.mark.parametrize('value,expected', [(100, True), (99, False), (0, False), (None, False)])
def test_ramp_requires_exact_full_open(monkeypatch, value, expected):
    from database import rollout_cohorts
    from utils.rollout import runtime_percent

    ramp = {'envs': {'dev': {'percents': {'go-batch': value}}}} if value is not None else None
    monkeypatch.setattr(runtime_percent, 'deployment_env', lambda: 'dev')
    monkeypatch.setattr(rollout_cohorts, 'read_ramp', lambda: ramp)
    assert go_engine.switch_open() is expected


def test_upload_pin_read_is_cohort_only_and_disabled_transport_does_not_clear_go_ownership(monkeypatch):
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', OWNER)
    monkeypatch.delenv('GO_BATCH_SESSION_EDGE_KEY', raising=False)
    point_read = MagicMock(return_value=EnginePin('go', 4))
    monkeypatch.setattr(go_session_intake, 'owner_pin', point_read)
    assert asyncio.run(go_session_intake.admission_pin('ordinary-python')) == EnginePin()
    point_read.assert_not_called()
    assert asyncio.run(go_session_intake.admission_pin(OWNER)) == EnginePin('go', 4)
    point_read.assert_called_once_with(OWNER, None)


def test_step0_cap_charges_retries_before_the_pin_read_and_fails_closed(monkeypatch, caplog):
    from database import redis_db
    from redis.exceptions import ConnectionError

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', OWNER)
    point_read = MagicMock(return_value=EnginePin('go', 4))
    monkeypatch.setattr(go_session_intake, 'owner_pin', point_read)
    monkeypatch.setattr(go_session_intake.time, 'time', lambda: go_session_intake.DAY_SECONDS)
    attempts = MagicMock(side_effect=[(True, 1, 86400), (False, 0, None), ConnectionError()])
    monkeypatch.setattr(redis_db, 'reserve_rate_limit_slot', attempts)

    limit_before = go_session_intake.GO_STEP0_REFUSALS.labels('daily_attempt_limit')._value.get()
    unavail_before = go_session_intake.GO_STEP0_REFUSALS.labels('counter_unavailable')._value.get()

    assert asyncio.run(go_session_intake.admission_pin('ordinary-python')) == EnginePin()
    attempts.assert_not_called()

    assert asyncio.run(go_session_intake.admission_pin(OWNER)) == EnginePin('go', 4)
    with caplog.at_level('WARNING', logger=go_session_intake.__name__):
        with pytest.raises(go_session_intake.GoAdmissionUnavailable, match='daily attempt limit'):
            asyncio.run(go_session_intake.admission_pin(OWNER))
        with pytest.raises(go_session_intake.GoAdmissionUnavailable, match='counter unavailable'):
            asyncio.run(go_session_intake.admission_pin(OWNER))
    point_read.assert_called_once_with(OWNER, None)
    assert attempts.call_count == 3
    key, policy, limit, window = attempts.call_args.args
    assert key.startswith('1:') and OWNER not in key
    assert (policy, limit, window) == ('batch-session-step0', 20000, 86400)
    assert go_session_intake.GO_STEP0_REFUSALS.labels('daily_attempt_limit')._value.get() == limit_before + 1
    assert go_session_intake.GO_STEP0_REFUSALS.labels('counter_unavailable')._value.get() == unavail_before + 1
    assert any('reason=daily_attempt_limit limit=20000' in rec.message for rec in caplog.records)
    assert any('reason=counter_unavailable' in rec.message for rec in caplog.records)
    assert all(OWNER not in rec.message for rec in caplog.records)

    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', f'{OWNER},other')
    assert asyncio.run(go_session_intake.admission_pin('other')) == EnginePin()
    assert asyncio.run(go_session_intake.admission_pin(OWNER)) == EnginePin()
    assert attempts.call_count == 3


def test_percent_decides_only_the_first_move_and_the_pause_stops_the_pin_read(monkeypatch):
    from config import go_batch

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', OWNER)
    percent = [10]
    opened = [True]
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda name, *, env_default: percent[0])
    monkeypatch.setattr(go_batch, 'go_intake_open', lambda: opened[0])
    monkeypatch.setattr(go_batch, 'cohort_bucket', lambda uid, salt: {'inside': 1, 'outside': 10}[uid])
    pins = {'inside': EnginePin('go', 4), 'outside': EnginePin('go', 6), OWNER: EnginePin('go', 9)}
    point_read = MagicMock(side_effect=lambda uid, store: pins[uid])
    reserve = MagicMock()
    monkeypatch.setattr(go_session_intake, 'owner_pin', point_read)
    monkeypatch.setattr(go_session_intake, '_reserve_step0_attempt', reserve)

    # Outside the bucket, an owner already in Go custody still routes to Go.
    assert asyncio.run(go_session_intake.admission_pin('outside')) == EnginePin('go', 6)
    assert asyncio.run(go_session_intake.admission_pin('inside')) == EnginePin('go', 4)
    # Zero percent is today's production value: it parks and refuses nobody.
    percent[0] = 0
    assert asyncio.run(go_session_intake.admission_pin('inside')) == EnginePin('go', 4)
    assert asyncio.run(go_session_intake.admission_pin('outside')) == EnginePin('go', 6)
    reserve.assert_not_called()
    # A paused intake reads nothing and routes through the Python owner fence.
    opened[0] = False
    point_read.reset_mock()
    assert asyncio.run(go_session_intake.admission_pin('inside')) == EnginePin()
    assert asyncio.run(go_session_intake.admission_pin('outside')) == EnginePin()
    point_read.assert_not_called()
    # The protected Step 0 owner is independent of the external pause.
    assert asyncio.run(go_session_intake.admission_pin(OWNER)) == EnginePin('go', 9)
    reserve.assert_called_once_with(OWNER)


def test_failed_pin_read_outside_the_bucket_falls_to_the_python_fence_but_inside_it_raises(monkeypatch):
    from config import go_batch

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda name, *, env_default: 10)
    monkeypatch.setattr(go_batch, 'go_intake_open', lambda: True)
    monkeypatch.setattr(go_batch, 'cohort_bucket', lambda uid, salt: {'inside': 1, 'outside': 10}[uid])
    monkeypatch.setattr(go_session_intake, 'owner_pin', MagicMock(side_effect=RuntimeError('firestore')))
    assert asyncio.run(go_session_intake.admission_pin('outside')) == EnginePin()
    with pytest.raises(RuntimeError):
        asyncio.run(go_session_intake.admission_pin('inside'))


@pytest.mark.parametrize('engine', ['to_go', 'go', 'to_python'])
@pytest.mark.parametrize('marker', [{}, {'go_batch_external': True}])
def test_ordinary_python_ring_stays_fenced(engine, marker):
    from database.batch_engine_pin import GoAdmissionRequired

    store = MemoryStore()
    pin = {'batch_engine': engine, 'batch_engine_epoch': 4, **marker}
    store.rows['owners', KEY] = pin
    item = staged_work()[0]
    binding = ProjectionBinding(OWNER, 'bp_first', 'content', ('first',), privacy_generation=0)
    with pytest.raises(GoAdmissionRequired):
        admit(cast(Any, store), [item], binding, 110, namespace=NAMESPACE, policy=POLICY)
    assert store.rows == {('owners', KEY): pin}


@pytest.mark.parametrize('marker', [{}, {'go_batch_external': True}])
@pytest.mark.parametrize('engine', ['go', 'to_python'])
def test_sync_result_waits_for_python_handback(marker, engine):
    from utils.batch_pipeline.contracts import WorkResult
    from utils.batch_pipeline.merge import OrderedMerge

    store = MemoryStore()
    queue = scheduler.Scheduler(cast(Any, store))
    item = replace(staged_work()[0], requires_compute_admission=False)
    queue.enqueue(item, 0)
    lease = queue.pull(0)[0]
    assert queue.complete(WorkResult(item.segment_id, 'gs://results/first'), lease.token, 1)
    store.rows['owners', KEY].update(batch_engine=engine, batch_engine_epoch=4, **marker)
    merger = OrderedMerge(cast(Any, store))
    assert merger.commit_next(OWNER, 2) is None
    assert store.rows['jobs', item.segment_id]['state'] == 'result_ready'
    assert ('results', item.segment_id) not in store.rows
    # Simulate the seal completing and reopening Python at the next epoch.
    owner = store.rows['owners', KEY]
    owner.update(batch_engine='python', batch_engine_epoch=5)
    owner.pop('go_batch_external', None)
    entry = merger.commit_next(OWNER, 3)
    assert entry is not None and entry['segment_id'] == item.segment_id


@pytest.mark.parametrize('step0,engine', [(True, 'go'), (True, 'to_python'), (False, 'go'), (False, 'to_go')])
def test_serving_never_parks_an_owner(monkeypatch, step0, engine):
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: step0)
    assert not hasattr(go_session_intake, 'park_external_go_owner')
    finish = MagicMock()
    monkeypatch.setattr(go_session_intake, 'finish_external_go_handback', finish)
    monkeypatch.setattr(go_session_intake, 'settle_parked_go_owner', finish)
    with pytest.raises(go_session.GoAdmissionUnavailable):
        asyncio.run(go_session_intake.resume_external_handback(OWNER, None, EnginePin(engine, 4)))
    finish.assert_not_called()


@pytest.mark.parametrize(
    'status, tag, expected, reason',
    [
        (410, 'privacy', go_session.AdmissionPrivacyBlocked, 'privacy'),
        (410, 'deleted', go_session.AdmissionPrivacyBlocked, 'deleted'),
        (410, 'untrusted-detail', go_session.GoAdmissionUnavailable, 'http'),
        (404, 'untrusted-detail', go_session.GoAdmissionUnavailable, 'http'),
        (401, 'owner_proof', go_session.GoAdmissionRefused, 'owner_proof'),
        (403, 'byok_disabled', go_session.GoAdmissionRefused, 'byok_disabled'),
        (422, 'vendor_spans', go_session.GoAdmissionRefused, 'vendor_spans'),
        (503, 'store', go_session.GoAdmissionUnavailable, 'store'),
        (503, 'privacy_pending', go_session.AdmissionPrivacyPending, 'privacy_pending'),
        (410, 'privacy_pending', go_session.GoAdmissionUnavailable, 'privacy_pending'),
        (200, 'untrusted-detail', go_session.GoAdmissionUnavailable, 'receipt_mismatch'),
    ],
)
def test_session_admission_logs_only_closed_reasons(monkeypatch, caplog, status, tag, expected, reason):
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://synthetic.invalid', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda request, audience: 'synthetic-oidc')

    def respond(request):
        return httpx.Response(status, headers={'X-Omi-Session-Rejection': tag}, json={'error': 'private-body'})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        with pytest.raises(expected) as caught:
            go_session._submit('private-owner', b'private-request', 'private-handle')
    assert type(caught.value) is expected
    assert [r.message for r in caplog.records if r.name == go_session.__name__] == [
        f'event=go_session_admission status={status} reason={reason}'
    ]


def test_session_timeout_is_ambiguous_and_sanitized(monkeypatch, caplog):
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://synthetic.invalid', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda request, audience: 'synthetic-oidc')
    monkeypatch.setattr(go_session.httpx, 'stream', MagicMock(side_effect=httpx.ReadTimeout('private-detail')))
    with pytest.raises(go_session.GoAdmissionUnavailable) as caught:
        go_session._submit(OWNER, b'{}', 'handle')
    assert type(caught.value) is go_session.GoAdmissionUnavailable
    assert caplog.messages == ['event=go_session_admission status=0 reason=timeout']


def test_session_privacy_fence_is_not_an_intake_outage(monkeypatch):
    def blocked(*args, **kwargs):
        raise go_session.AdmissionPrivacyBlocked

    monkeypatch.setattr(go_session, '_submit', blocked)
    before = batch_rollout.go_intake_error('gone')._value.get(), batch_rollout.go_intake_ok._value.get()
    with pytest.raises(go_session_intake.BatchPrivacyBlocked, match='recording_privacy_changed'):
        admit_one_unit(monkeypatch, close_before_send=False)
    assert (batch_rollout.go_intake_error('gone')._value.get(), batch_rollout.go_intake_ok._value.get()) == before


@pytest.mark.parametrize('tag,branch', [('privacy_pending', 'go_privacy_pending'), ('future_tag', None)])
def test_session_privacy_wait_is_a_retryable_answer(monkeypatch, tag, branch):
    """The real transport: a pending cleanup answers a retryable 503. An edge that does not know a 503 tag also retries."""
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://synthetic.invalid', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda *args: 'synthetic-oidc')
    marked = MagicMock()
    monkeypatch.setattr(go_session_intake.designed_refusal, 'mark_designed_refusal', marked)
    counters = (batch_rollout.go_intake_error('http'), batch_rollout.go_intake_ok)
    before = [c._value.get() for c in counters]
    respond = MagicMock(side_effect=lambda request: httpx.Response(503, headers={'X-Omi-Session-Rejection': tag}))
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        if branch is None:
            with pytest.raises(go_session.GoAdmissionUnavailable) as caught:
                admit_one_unit(monkeypatch, close_before_send=False, real_transport=True)
            # accept_upload turns this into its retryable 503, never the final privacy answer.
            assert type(caught.value) is go_session.GoAdmissionUnavailable
        else:
            response, _ = admit_one_unit(monkeypatch, close_before_send=False, real_transport=True)
            assert response.status_code == 503 and response.headers['Retry-After'] == '30'
            assert json.loads(response.body)['code'] == 'sync_batch_unavailable'
            assert getattr(response, capture_receipt_telemetry.MARKER_ATTR)[:2] == ('sync_batch_unavailable', branch)
            marked.assert_called_once_with(branch)
    respond.assert_called_once()
    assert [c._value.get() for c in counters] == [before[0] + int(branch is None), before[1]]


@pytest.mark.parametrize(
    'status, tag, named', [(503, 'leave_out', True), (503, 'store', False), (502, 'leave_out', False)]
)
def test_only_a_bad_leave_out_list_says_that_nothing_was_recorded(monkeypatch, status, tag, named):
    """A save erases what it wrote on this answer. After any other failure workerd may have recorded it."""
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://synthetic.invalid', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda *args: 'synthetic-oidc')
    respond = lambda _request: httpx.Response(status, headers={'X-Omi-Session-Rejection': tag})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        with pytest.raises(go_session.GoAdmissionUnavailable) as caught:
            go_session.settle_audio('owner', 'session', {'0' * 64: 'saved'}, finished=False)
    assert isinstance(caught.value, go_session.AudioListUnavailable) == named


def _cut_off():
    yield b'{"version": 1, "sa'
    raise httpx.RemoteProtocolError('closed')


@pytest.mark.parametrize(
    'answer',
    [
        httpx.ConnectError('refused'),
        httpx.ConnectTimeout('late'),
        httpx.ReadTimeout('late'),
        httpx.RemoteProtocolError('closed'),
        lambda: httpx.Response(500),
        lambda: httpx.Response(503, text='{"version": 1, "saved": false}'),
        lambda: httpx.Response(504),
        lambda: httpx.Response(200),
        lambda: httpx.Response(200, text='<html>'),
        lambda: httpx.Response(200, text='[]'),
        lambda: httpx.Response(200, text='null'),
        lambda: httpx.Response(200, text='false'),
        lambda: httpx.Response(200, text='{"saved": false}'),
        lambda: httpx.Response(200, text='{"version": 1, "saved": "false"}'),
        lambda: httpx.Response(200, content=_cut_off()),
    ],
)
def test_a_lost_or_unreadable_answer_is_no_refusal(monkeypatch, answer):
    """workerd may have recorded the sound, and a save erases what it wrote only after a clear refusal."""
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://synthetic.invalid', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda *args: 'synthetic-oidc')

    def respond(_request):
        if isinstance(answer, Exception):
            raise answer
        return answer()

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        with pytest.raises(go_session.GoAdmissionUnavailable) as caught:
            go_session.settle_audio('owner', 'session', {'0' * 64: 'saved'}, finished=False)
    assert not isinstance(caught.value, go_session.AudioListUnavailable)


@pytest.mark.parametrize('reply', [{}, {'saved': None}, {'saved': 0}, {'gone': True}])
def test_a_settlement_without_a_clear_answer_is_no_refusal(monkeypatch, reply):
    """A save erases what it wrote when workerd refuses it."""
    monkeypatch.setattr(go_session, '_call', lambda *_args, **_options: {'version': 1, **reply})
    with pytest.raises(go_session.GoAdmissionUnavailable):
        go_session.settle_audio('owner', 'session', {'0' * 64: 'saved'}, finished=False)


@pytest.mark.parametrize('tag', ['deleted', 'privacy', 'untrusted-detail', None])
def test_session_410_submit_accounting(monkeypatch, caplog, tag):
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://synthetic.invalid', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda *args: 'synthetic-oidc')
    fenced = tag in ('deleted', 'privacy')
    headers = {'X-Omi-Session-Rejection': tag} if tag else {}
    respond = MagicMock(side_effect=lambda request: httpx.Response(410, headers=headers))
    counters = (batch_rollout.go_intake_error('gone'), batch_rollout.go_intake_ok, batch_rollout.go_intake_deadline)
    before = [c._value.get() for c in counters]
    expected = go_session_intake.BatchPrivacyBlocked if fenced else go_session.GoAdmissionUnavailable
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        with pytest.raises(expected) as caught:
            admit_one_unit(monkeypatch, close_before_send=False, real_transport=True)
    assert type(caught.value) is expected
    respond.assert_called_once()
    assert [c._value.get() for c in counters] == [before[0] + int(not fenced), *before[1:]]
    detail = tag if fenced else 'http'
    assert [m for m in caplog.messages if m.startswith('event=go_session_')] == [
        f'event=go_session_admission status=410 reason={detail}',
        *([] if fenced else ['event=go_session_submit outcome=error reason=gone']),
    ]


@pytest.mark.parametrize(
    'tag,detail,expected',
    [
        ('invalid_input', 'chunk_kind', 'invalid_chunk_kind'),
        ('invalid_input', 'prepare_manifest_key', 'invalid_prepare_manifest_key'),
        ('manifest', 'record_target', 'invalid_record_target'),
        ('wav', 'wav_header', 'invalid_wav_header'),
        ('receipt_conflict', None, 'receipt_conflict'),
        ('receipt_conflict', 'chunk_kind', 'receipt_conflict'),
        ('invalid_input', None, 'invalid'),
        ('invalid_input', 'private-detail', 'invalid'),
        ('invalid_input', 'receipt_conflict', 'invalid'),
        ('private-tag', 'chunk_kind', 'invalid'),
    ],
)
def test_session_422_detail_keeps_retry_response(monkeypatch, caplog, tag, detail, expected):
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://synthetic.invalid', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda *args: 'synthetic-oidc')
    headers = {'X-Omi-Session-Rejection': tag}
    if detail:
        headers['X-Omi-Session-Rejection-Detail'] = detail
    respond = MagicMock(side_effect=lambda request: httpx.Response(422, headers=headers, content=b'private-body'))
    counter = batch_rollout.INTAKE.labels('go', 'error', expected, batch_rollout._REVISION, '')
    before = counter._value.get()
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        with pytest.raises(go_session.GoAdmissionRefused) as caught:
            admit_one_unit(monkeypatch, close_before_send=False, real_transport=True)
    respond.assert_called_once()
    assert caught.value.reason == expected
    assert counter._value.get() == before + 1
    assert f'event=go_session_submit outcome=error reason={expected}' in caplog.messages
    assert 'private-' not in caplog.text
    response = asyncio.run(
        intake._upload_failure_response(caught.value, 'go_session_admit', 0, True, None, OWNER, 'id', [])
    )
    assert response.status_code == 503
    assert response.headers['Retry-After'] == '30'
    assert json.loads(bytes(response.body))['code'] == 'sync_batch_unavailable'


@pytest.mark.parametrize('deleted', [False, True])
def test_lost_apid_response_replays_before_python_decode(monkeypatch, deleted):
    monkeypatch.setenv('GO_BATCH_SESSION_RECEIPT_LOOKUP', 'on')
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda _, **__: True)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: False)
    content = 'a' * 64
    receipt = {
        'job_id': 'bp_go_' + 'f' * 64,
        'status': 'queued',
        'total_files': 1,
        'total_segments': 1,
        'poll_after_ms': 3000,
        'lane': 'backfill',
    }

    def lookup(method, path, uid, body):
        assert (method, path, uid) == ('POST', '/internal/batch/session-receipt', OWNER)
        assert json.loads(body) == {'epoch': 2, 'content_id': content}
        if deleted:
            raise go_session.AdmissionPrivacyBlocked('deleted')
        return {'version': 1, **json.loads(body), 'receipt': receipt}

    monkeypatch.setattr(go_session, '_call', lookup)
    response = asyncio.run(
        go_session_intake.admit_session_upload(
            OWNER,
            ['audio_pcm16_16000_1800000700.bin'],
            lambda _: pytest.fail('decoded an accepted upload'),
            EnginePin('go', 2),
            SimpleNamespace(generation=0),
            replace(staged_work()[0], conversation_id=None),
            POLICY,
            'multi',
            'omi',
            None,
            False,
            'backfill',
            None,
            intake_context=None,
            store=None,
            vendor_table=False,
            unsupported=False,
            record_owned=False,
            user={},
            content_id=content,
        )
    )
    if deleted:
        assert response.status_code == 409
        assert json.loads(response.body)['code'] == 'sync_batch_privacy_blocked'
        return
    assert response.status_code == 202 and json.loads(response.body) == receipt
    monkeypatch.setattr(go_session, '_call', lambda *_: None)
    with pytest.raises(go_session.GoAdmissionUnavailable):
        go_session.committed_receipt(OWNER, 2, content)


def test_deleted_go_receipts_stop_both_replay_paths(monkeypatch):
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://synthetic.invalid', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'x' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda request, audience: 'synthetic-oidc')
    handle = 'bp_go_' + 'f' * 64

    def respond(request):
        if request.method == 'GET':
            assert request.headers['X-Omi-Session-Replay'] == '1'
        return httpx.Response(409)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
        with pytest.raises(go_session.AdmissionPrivacyBlocked):
            go_session.committed_receipt(OWNER, 2, 'a' * 64)
        previous = {'job_id': handle, 'status': 'go_session_receipt'}
        response = asyncio.run(go_session_intake.prior_go_response(OWNER, previous, None))
        assert response.status_code == 409
        assert json.loads(response.body)['code'] == 'sync_batch_privacy_blocked'
