"""HTTP-contract tests for independent recovery; synthetic bytes, no network."""

import asyncio
import json
from unittest.mock import Mock

import httpx
import pytest

from utils.stt import soniox_batch as module
from config.prerecorded_stt import PrerecordedSTTConfigurationError

# Keep the real allowance observation path, but pay its demonstrated first-use
# imports during collection rather than inside the measured provider call.
# observe_request intentionally keeps these imports lazy for serving startup.
from utils.byok import get_byok_uid as _get_byok_uid  # noqa: F401
from utils.stt.allowance_session import current as _allowance_session_current  # noqa: F401
from utils.stt.allowance_watch import observe_request as _observe_request  # noqa: F401
from utils.stt_cap_dispatch import customer_funded as _customer_funded  # noqa: F401

FILE = '11111111-1111-4111-8111-111111111111'
TRANSCRIPTION = '22222222-2222-4222-8222-222222222222'
TRANSCRIPT = {
    'text': 'Synthetic fixture.',
    'tokens': [
        {'text': 'Syn', 'start_ms': 100, 'end_ms': 200, 'speaker': '1', 'language': 'vi'},
        {'text': 'thetic', 'start_ms': 200, 'end_ms': 300, 'speaker': '1', 'language': 'vi'},
        {'text': ' fixture', 'start_ms': 400, 'end_ms': 500, 'speaker': '1', 'language': 'vi'},
        {'text': '.', 'start_ms': 500, 'end_ms': 510, 'speaker': '1', 'language': 'vi'},
    ],
}


def client(handler):
    return lambda **kwargs: httpx.Client(transport=httpx.MockTransport(handler), **kwargs)


@pytest.fixture(autouse=True)
def empty_deferred_cleanup():
    module._DEFERRED_CLEANUP.clear()
    yield
    module._DEFERRED_CLEANUP.clear()


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv('SONIOX_API_KEY', 'synthetic-only-key')
    monkeypatch.setenv('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', 'true')


@pytest.mark.parametrize('hint,expected', [('vi-VN', ['vi']), ('xx-unsupported', None), (None, None)])
def test_single_submission_hints_timestamps_and_cleanup(key, hint, expected):
    calls, bodies = [], []

    def handler(request):
        calls.append((request.method, request.url.path))
        assert request.headers['authorization'] == 'Bearer synthetic-only-key'
        if request.method == 'DELETE':
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            assert b'synthetic-pcm-fixture' in request.content
            return httpx.Response(201, json={'id': FILE})
        if request.method == 'POST':
            body = json.loads(request.content)
            bodies.append(body)
            assert body.get('language_hints') == expected
            assert body['model'] == module.MODEL and body['file_id'] == FILE
            assert 'audio_url' not in body and 'client_reference_id' not in body
            assert not body.get('language_hints_strict')
            return httpx.Response(201, json={'id': TRANSCRIPTION, 'status': 'queued'})
        if request.url.path.endswith('/transcript'):
            return httpx.Response(200, json=TRANSCRIPT)
        return httpx.Response(200, json={'status': 'completed'})

    words, language = module.transcribe(
        b'synthetic-pcm-fixture',
        5,
        language=hint,
        client_factory=client(handler),
        sleep=lambda _: None,
    )
    assert [w['text'] for w in words] == ['Synthetic', 'fixture.']
    assert [w['timestamp'] for w in words] == [[0.1, 0.3], [0.4, 0.51]]
    assert language == 'vi'
    assert [method for method, _ in calls].count('POST') == 2
    assert calls[-2:] == [('DELETE', f'/v1/transcriptions/{TRANSCRIPTION}'), ('DELETE', f'/v1/files/{FILE}')]


def test_valid_empty_reply_retains_unknown_language_without_fabrication(key):
    assert module.transcript_words({'text': '', 'tokens': []}, 5) == ([], 'multi')


@pytest.mark.parametrize('parts', [('Hello ', 'world'), ('Hello', ' ', 'world'), ('Hello', '<end>', 'world')])
def test_whitespace_and_finalization_boundaries_do_not_join_distinct_words(parts):
    tokens = [
        {'text': text, 'start_ms': i * 100, 'end_ms': (i + 1) * 100, 'speaker': '1'} for i, text in enumerate(parts)
    ]
    words, _ = module.transcript_words({'text': 'Hello world', 'tokens': tokens}, 5)
    assert [w['text'] for w in words] == ['Hello', 'world']
    assert all(w['speaker'] == 'SPEAKER_00' for w in words)


@pytest.mark.parametrize(
    'payload',
    [
        {'text': 'words', 'tokens': []},
        {'tokens': []},
        {'text': '', 'tokens': None},
        {'text': 'x', 'tokens': [{'text': 'x', 'start_ms': -1, 'end_ms': 100}]},
        {'text': 'x', 'tokens': [{'text': 'x', 'start_ms': 1, 'end_ms': 6000}]},
        {'text': 'x', 'tokens': [{'text': 'x', 'start_ms': True, 'end_ms': 10}]},
        {'text': 'x', 'tokens': [{'text': 'x', 'start_ms': float('nan'), 'end_ms': 10}]},
    ],
)
def test_malformed_reply_never_counts_as_empty(payload):
    with pytest.raises(module.SonioxBatchError):
        module.transcript_words(payload, 5)


@pytest.mark.parametrize('failure', ['upload', 'create', 'poll', 'transcript'])
def test_transient_refusal_is_bounded_content_free_and_cleans_known_resources(key, failure, caplog):
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == 'DELETE':
            return httpx.Response(204)
        stage = (
            'upload'
            if request.url.path == '/v1/files'
            else (
                'create'
                if request.method == 'POST'
                else 'transcript' if request.url.path.endswith('/transcript') else 'poll'
            )
        )
        if stage == failure:
            return httpx.Response(429, json={'error_message': 'PRIVATE_SENTINEL'})
        if stage == 'upload':
            return httpx.Response(201, json={'id': FILE})
        if stage == 'create':
            return httpx.Response(201, json={'id': TRANSCRIPTION, 'status': 'queued'})
        return httpx.Response(200, json={'status': 'completed'})

    with pytest.raises(module.SonioxBatchError, match='^soniox_batch_failed$'):
        module.transcribe(b'synthetic', 5, client_factory=client(handler), sleep=lambda _: None)
    assert sum(m == 'POST' and p == '/v1/transcriptions' for m, p in calls) == (
        0 if failure == 'upload' else 3 if failure == 'create' else 1
    )
    assert sum(m == 'POST' and p == '/v1/files' for m, p in calls) == (3 if failure == 'upload' else 1)
    if failure != 'upload':
        assert ('DELETE', f'/v1/files/{FILE}') in calls
    assert 'PRIVATE_SENTINEL' not in caplog.text


def test_deadline_bounds_polling_without_resubmission(key):
    now, calls = [0], []

    def handler(request):
        calls.append(request.method)
        if request.method == 'DELETE':
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        return httpx.Response(
            201 if request.method == 'POST' else 200, json={'id': TRANSCRIPTION, 'status': 'processing'}
        )

    with pytest.raises(module.SonioxBatchError):
        module.transcribe(
            b'synthetic',
            5,
            client_factory=client(handler),
            clock=lambda: now[0],
            sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
        )
    assert now[0] == module.DEADLINE_SECONDS
    assert calls.count('POST') == 2 and calls.count('GET') < 60


def test_an_earlier_bound_ends_the_call_and_the_poll_interval_is_the_callers(key):
    now, calls, naps = [0], [], []

    def handler(request):
        calls.append(request.method)
        if request.method == 'DELETE':
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        return httpx.Response(
            201 if request.method == 'POST' else 200, json={'id': TRANSCRIPTION, 'status': 'processing'}
        )

    def sleep(seconds):
        naps.append(seconds)
        now[0] += seconds

    with pytest.raises(module.SonioxBatchError) as error:
        module.transcribe(
            b'synthetic',
            5,
            client_factory=client(handler),
            clock=lambda: now[0],
            sleep=sleep,
            until=3,
            poll_seconds=0.5,
        )
    assert error.value.kind == 'timeout' and now[0] == 3
    assert naps == [0.5] * 6 and calls.count('POST') == 2


def test_missing_key_refuses_before_http(monkeypatch):
    monkeypatch.delenv('SONIOX_API_KEY', raising=False)
    monkeypatch.setenv('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', 'true')
    factory = Mock()
    with pytest.raises(PrerecordedSTTConfigurationError):
        module.transcribe(b'synthetic', 5, client_factory=factory)
    factory.assert_not_called()


@pytest.mark.parametrize('seconds', [0.5, 61, 7200])
def test_second_chance_is_ship_on_and_separate_from_guarded_cap(key, monkeypatch, seconds):
    monkeypatch.setenv('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', 'false')
    monkeypatch.delenv('BATCH_PIPELINE_SECOND_MULTILINGUAL_ENABLED', raising=False)
    assert module.authorization(seconds, second_chance=True)
    with pytest.raises(module.SonioxBatchError):
        module.authorization(seconds)


@pytest.mark.parametrize('seconds', [0, -1, 7200.1, float('inf'), float('nan'), True])
def test_second_chance_refuses_invalid_duration_before_http(key, seconds):
    factory = Mock()
    with pytest.raises(module.SonioxBatchError):
        module.transcribe(b'synthetic', seconds, second_chance=True, client_factory=factory)
    factory.assert_not_called()


def test_second_chance_kill_switch_refuses_before_http(key, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_SECOND_MULTILINGUAL_ENABLED', 'false')
    factory = Mock()
    with pytest.raises(module.SonioxBatchError):
        module.transcribe(b'synthetic', 5, second_chance=True, client_factory=factory)
    factory.assert_not_called()


def test_provider_ids_cannot_escape_authenticated_path(key):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(201, json={'id': 'https://untrusted.example/secrets'})

    with pytest.raises(module.SonioxBatchError):
        module.transcribe(b'synthetic', 5, client_factory=client(handler))
    assert len(calls) == 1


@pytest.mark.parametrize('stage', ['upload', 'create', 'poll', 'transcript'])
def test_prerecorded_failover_stops_at_first_rate_limit(key, stage):
    calls = []

    def handler(request):
        if request.method == 'DELETE':
            return httpx.Response(204)
        operation = (
            'upload'
            if request.url.path == '/v1/files'
            else (
                'create'
                if request.method == 'POST'
                else 'transcript' if request.url.path.endswith('/transcript') else 'poll'
            )
        )
        calls.append(operation)
        if operation == stage:
            return httpx.Response(429)
        if operation == 'upload':
            return httpx.Response(201, json={'id': FILE})
        if operation == 'create':
            return httpx.Response(201, json={'id': TRANSCRIPTION, 'status': 'queued'})
        return httpx.Response(200, json={'status': 'completed'})

    with pytest.raises(module.SonioxBatchError) as raised:
        module.transcribe(
            b'synthetic',
            5,
            language='en',
            failover=True,
            retry_rate_limits=False,
            client_factory=client(handler),
            sleep=lambda _: None,
        )
    assert raised.value.kind == 'rate_limited'
    assert calls.count(stage) == 1


def test_refused_transcription_delete_is_retried_by_the_next_call(key, monkeypatch, caplog):
    monkeypatch.setattr('database.redis_db.r', None)
    calls, refuse = [], [True]

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == 'DELETE':
            if request.url.path.startswith('/v1/transcriptions/') and refuse[0]:
                return httpx.Response(429)
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        if request.method == 'POST':
            return httpx.Response(201, json={'id': TRANSCRIPTION, 'status': 'completed'})
        return httpx.Response(200, json=TRANSCRIPT)

    module.transcribe(b'synthetic', 5, client_factory=client(handler), sleep=lambda _: None)
    assert list(module._DEFERRED_CLEANUP) == [f'/transcriptions/{TRANSCRIPTION}']
    assert 'outcome=failed http_status=429' in caplog.text
    refuse[0], calls[:] = False, []
    module.transcribe(b'synthetic', 5, client_factory=client(handler), sleep=lambda _: None)
    assert calls.count(('DELETE', f'/v1/transcriptions/{TRANSCRIPTION}')) == 2
    assert not module._DEFERRED_CLEANUP


@pytest.mark.parametrize(
    'result,duration,reported_ms,expected',
    [
        ('completed', 5, 4250, ('billable', 4.25)),
        ('completed', 300, 299500, ('billable', 299.5)),
        ('completed', 300, 10**400, ('billable', 300)),
        ('transcript_unavailable', 5, 4250, ('billable', 4.25)),
        ('poll_unavailable', 5, None, ('unknown', 5)),
        ('failed', 5, None, None),
        ('rejected', 5, None, None),
    ],
)
def test_long_finish_billing_at_soniox_attempt_boundary(key, monkeypatch, result, duration, reported_ms, expected):
    from utils.stt import long_finish_metrics

    monkeypatch.setenv('K_SERVICE', 'backend-integration')

    def handler(request):
        path = request.url.path
        if request.method == 'DELETE':
            return httpx.Response(204)
        if path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        if request.method == 'POST':
            if result == 'rejected':
                return httpx.Response(429)
            return httpx.Response(201, json={'id': TRANSCRIPTION, 'status': 'queued'})
        if path.endswith('/transcript'):
            if result == 'transcript_unavailable':
                return httpx.Response(429)
            return httpx.Response(200, json=TRANSCRIPT)
        if result == 'poll_unavailable':
            return httpx.Response(429)
        status = 'error' if result == 'failed' else 'completed'
        return httpx.Response(200, json={'status': status, 'audio_duration_ms': reported_ms})

    billable = long_finish_metrics.AUDIO.labels('soniox', 'initial', 'billable')
    unknown = long_finish_metrics.AUDIO.labels('soniox', 'initial', 'unknown')
    before = billable._value.get(), unknown._value.get()
    with long_finish_metrics.attempt_scope('initial'):
        options = {'client_factory': client(handler), 'retry_rate_limits': False, 'failover': True}
        if result == 'completed':
            module.transcribe(b'fixture', duration, **options)
        else:
            with pytest.raises(module.SonioxBatchError):
                module.transcribe(b'fixture', duration, **options)
    for label, counter, starting in zip(('billable', 'unknown'), (billable, unknown), before):
        assert counter._value.get() - starting == (expected[1] if expected and expected[0] == label else 0)


def test_sync_admission_refusal_cleans_upload_without_paid_post_or_retry(key, monkeypatch):
    calls = []

    def refuse(*args):
        raise module.AdmissionRefused('funds')

    def handler(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(201, json={'id': FILE}) if request.method == 'POST' else httpx.Response(204)

    monkeypatch.setattr(module, 'before_post', refuse)
    with pytest.raises(module.SonioxBatchError) as caught:
        module.transcribe(b'synthetic', 5, failover=True, client_factory=client(handler), sleep=pytest.fail)
    assert caught.value.kind == 'admission_refused' and not caught.value.submitted
    assert calls == [('POST', '/v1/files'), ('DELETE', f'/v1/files/{FILE}')]


LEFTOVERS = 'soniox:batch:leftovers'
OWN = [f'/files/{FILE}', f'/transcriptions/{TRANSCRIPTION}']


@pytest.fixture
def shared(monkeypatch):
    """The Redis that all servers share."""
    import fakeredis

    from database import redis_db

    store = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, 'r', store)
    return store


async def no_wait(_):
    pass


def recognise(way, handler):
    if way == 'worker':
        return module.transcribe(b'synthetic', 5, client_factory=client(handler), sleep=lambda _: None)

    async def ask():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as shared_client:
            return await module.transcribe_async(
                b'synthetic', 5, client=shared_client, semaphore=asyncio.Semaphore(1), sleep=no_wait
            )

    return asyncio.run(ask())


def soniox(deleted, *, at=lambda path: None, delete=204, file=FILE, job=TRANSCRIPTION):
    def handler(request):
        path = request.url.path.removeprefix('/v1')
        if request.method == 'DELETE':
            deleted.append(path)
            return httpx.Response(delete)
        at(path)
        if path == '/files':
            return httpx.Response(201, json={'id': file})
        if path.endswith('/transcript'):
            return httpx.Response(200, json=TRANSCRIPT)
        return httpx.Response(200, json={'id': job, 'status': 'completed' if job in path else 'processing'})

    return handler


NEXT = {'file': '33333333-3333-4333-8333-333333333333', 'job': '44444444-4444-4444-8444-444444444444'}


@pytest.mark.parametrize('way', ['worker', 'loop'])
@pytest.mark.parametrize('stops_at,left', [('/transcriptions', OWN[:1]), (OWN[1], OWN)])
def test_a_server_that_stops_leaves_its_file_and_job_to_the_others(key, shared, way, stops_at, left):
    kept = {}

    def stop(path):  # What Redis holds at the moment the server ends.
        if path == stops_at:
            kept.update(shared.zrange(LEFTOVERS, 0, -1, withscores=True))

    recognise(way, soniox([], at=stop))
    assert sorted(path.decode() for path in kept) == left
    assert shared.zcard(LEFTOVERS) == 0, 'deleted, so there is nothing left to do'

    shared.zadd(LEFTOVERS, kept)
    deleted = []
    recognise(way, soniox(deleted, **NEXT))
    assert not set(deleted) & set(left), 'it can still be in use'

    shared.zadd(LEFTOVERS, {path: score - 601 for path, score in kept.items()})
    deleted = []
    recognise(way, soniox(deleted, **NEXT))
    assert set(left) < set(deleted)
    assert shared.zcard(LEFTOVERS) == 0


@pytest.mark.parametrize('way', ['worker', 'loop'])
def test_what_soniox_did_not_delete_is_tried_again_by_any_server(key, shared, way):
    recognise(way, soniox([], delete=409))
    assert sorted(path.decode() for path in shared.zrange(LEFTOVERS, 0, -1)) == OWN
    assert not module._DEFERRED_CLEANUP

    shared.zadd(LEFTOVERS, {path: 0 for path in OWN})
    deleted = []
    recognise(way, soniox(deleted, delete=404, **NEXT))
    assert set(OWN) < set(deleted)
    assert shared.zcard(LEFTOVERS) == 0


def test_without_redis_this_server_keeps_file_and_job(key, monkeypatch):
    monkeypatch.setattr('database.redis_db.r', None)
    recognise('worker', soniox([], delete=500))
    assert sorted(module._DEFERRED_CLEANUP) == OWN


def test_no_free_thread_for_the_bookkeeping_does_not_cost_the_words(key, monkeypatch):
    async def full(*_):
        raise RuntimeError('cannot schedule new futures after shutdown')

    monkeypatch.setattr(module, 'run_blocking', full)
    deleted = []
    words, _ = recognise('loop', soniox(deleted))
    assert words and sorted(deleted) == OWN
