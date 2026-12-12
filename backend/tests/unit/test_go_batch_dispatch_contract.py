"""Session GPU leases cross the paid boundary once and recheck every ASR dispatch."""

import hashlib
import io
import time
import wave
from types import SimpleNamespace

import httpx
import pytest

from config.batch_pipeline_providers import ProviderConfig
from diarizer.batch_pipeline_models import ParakeetWords, StagedAudio
from tests.unit.test_batch_pipeline_remote_scheduler import IDENTITY, claim, go_server
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from tests.unit.test_batch_pipeline_worker import setup_worker
from utils.batch_pipeline.compute_client import InvalidReceipt
from utils.batch_pipeline.contracts import PoolCapacity, ValidationFailureWork
from utils.batch_pipeline.remote_scheduler import MixedSchedulerPump, RemoteScheduler
from utils.batch_pipeline.scheduler import Scheduler

SEGMENT = 'a' * 64
OWNER_HASH = hashlib.sha256(IDENTITY['owner_id'].encode()).hexdigest()
STAGING = f'gs://synthetic/batch-pipeline/batch_pipeline_dev/session-staging/owners/{OWNER_HASH}/{SEGMENT}/audio'


def session_claim(uri=STAGING):
    wire = claim()
    wire['segment_id'] = SEGMENT
    wire['job_key'] = wire['job_key'].replace(IDENTITY['segment_id'], SEGMENT)
    wire['item'].update(segment_id=SEGMENT, language='en', duration_seconds=2)
    wire['item']['audio']['uri'] = uri
    return wire


def audio():
    # Go session WAVs carry no Python intake context. The wire is the language authority.
    out = io.BytesIO()
    with wave.open(out, 'wb') as handle:
        handle.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        handle.writeframes(b'\x00\x40' * 32000)
    return StagedAudio(lambda _: out.getvalue())


@pytest.mark.parametrize(
    'uri, expected',
    [
        (STAGING, 'en'),
        (STAGING + '#' + IDENTITY['token'], 'en'),
        (f'gs://synthetic/sessions/{SEGMENT}/audio', 'en'),
        (STAGING.replace(OWNER_HASH, 'b' * 64), None),
        (STAGING.replace(SEGMENT, 'c' * 64), None),
        (STAGING.replace('session-staging', 'other'), None),
        (STAGING + '/copy', None),
    ],
)
def test_only_bound_session_audio_uses_go_language(uri, expected):
    item = RemoteScheduler._lease(session_claim(uri)).item
    assert item.session_language == expected
    source = audio()
    worker, words, *_ = setup_worker(decode=source.decode, language_of=source.language, io_concurrency=1)
    results = worker.process_batch([item])
    if expected:
        assert words.calls and results[0].outcome == 'success'
    else:
        assert not words.calls
        assert results == [ValidationFailureWork(SEGMENT, 'vad_windows', 'unsupported_language')]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case', ['microbatches', 'recovery', 'revoked', 'old_server', 'mid_flight_rollback', 'transient', 'exhausted']
)
async def test_remote_offline_admission_then_non_consuming_dispatch(monkeypatch, case):
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED', 'false')
    wire = session_claim()
    dispatched = []
    admission = []

    class Model:
        def transcribe(self, arrays, **kwargs):
            dispatched.append(len(arrays))
            empty = case == 'recovery' and len(dispatched) == 1
            # Recovery prepends two seconds of synthetic silence.
            offset = 2 if case == 'recovery' else 0
            entries = [] if empty else [{'word': 'hello', 'start': offset + 0.25, 'end': offset + 0.75}]
            return [SimpleNamespace(text='' if empty else 'hello', timestamp={'word': entries})]

    def respond(action, body):
        if action == 'pull':
            return 200, {'leases': [wire]}
        if action in {'authorize', 'recheck'}:
            admission.append(action)
            if action == 'recheck' and case in {'old_server', 'mid_flight_rollback'}:
                return 404, {}
            if action == 'recheck':
                if case == 'exhausted' or (case == 'transient' and admission.count('recheck') == 1):
                    return 503, {}
                if case == 'revoked':
                    return 200, {'allowed': [], 'retry_after': {SEGMENT: 47}, 'held_reason': {}}
            return 200, {'allowed': [SEGMENT], 'retry_after': {}, 'held_reason': {}}
        if action == 'defer' and case != 'mid_flight_rollback':
            return 200, {'disposition': 'deferred', 'changed': True}
        if action == 'fail' and case == 'mid_flight_rollback':
            return 200, {'disposition': 'retry', 'changed': True}
        if action == 'complete':
            return 200, {'disposition': 'result_ready', 'changed': True}
        return 409, {'error': 'conflict'}  # Rolled-back workerd cannot defer an authorized lease.

    source = audio()
    provider = ParakeetWords(Model())
    worker, *_, failures = setup_worker(
        decode=source.decode,
        language_of=source.language,
        config=ProviderConfig(batch_size=1, window_seconds=1 if case == 'microbatches' else 30, context_seconds=0),
        words_providers={'parakeet': provider},
        recover_words=provider.recover_empty,
        persist=lambda *_: 'gs://synthetic/result#41',
        io_concurrency=1,
    )
    with go_server(respond, advertise_recheck=(case != 'old_server')) as (remote, calls):
        pump = MixedSchedulerPump(
            Scheduler(MemoryStore()), worker, remote=remote, capacity=lambda: PoolCapacity(time.time(), 1)
        )
        assert await pump.run_once(maintain=False) == (0 if case == 'old_server' else 1)
        if case == 'mid_flight_rollback':
            assert remote._server_supports_recheck is False
    denied = case in {'revoked', 'old_server', 'mid_flight_rollback', 'exhausted'}
    assert not failures
    if case == 'old_server':
        # Never crossed the authorized boundary: Store.Release succeeds with 200 and zero FailGPU attempts.
        assert admission == []
    else:
        checks = {'microbatches': 2, 'recovery': 2, 'transient': 2, 'exhausted': 3}.get(case, 1)
        assert admission == ['authorize'] + ['recheck'] * checks
    assert dispatched == ([] if denied else [1, 1] if case in {'microbatches', 'recovery'} else [1])
    settlements = [(action, body) for action, body, _ in calls if action in {'complete', 'defer', 'fail'}]
    expected = ['defer', 'fail'] if case == 'mid_flight_rollback' else ['defer'] if denied else ['complete']
    assert [action for action, _ in settlements] == expected
    if denied:
        assert settlements[0][1]['admission_refused'] is True
        expected_retry = 47 if case == 'revoked' else 30 if case == 'old_server' else 60
        assert settlements[0][1]['retry_after_s'] == expected_retry
    if case == 'mid_flight_rollback':
        assert settlements[-1][1] == {'version': 1, **{key: wire[key] for key in IDENTITY}}
    for action, body, _ in calls:
        if action in {'authorize', 'recheck'}:
            assert body['leases'] == [{key: wire[key] for key in IDENTITY}]


@pytest.mark.parametrize('status', [409, 200])
def test_authorized_defer_surfaces_conflict_or_exhausted_retry(status):
    def respond(action, body):
        if action == 'fail':
            return status, {'disposition': 'dead_letter', 'changed': True}
        return 409, {}

    lease = RemoteScheduler._lease(session_claim())
    with go_server(respond) as (remote, calls):
        with pytest.raises(InvalidReceipt, match='could not be requeued'):
            remote.defer_authorized(SEGMENT, lease.token, time.time(), 60, admission_refused=True)
    assert [action for action, _, _ in calls] == ['defer', 'fail']


def test_transport_retries_only_live_read_only_rechecks():
    calls = []

    def timeout(method, url, **kwargs):
        calls.append(url.rsplit('/', 1)[-1])
        raise httpx.ReadTimeout('unavailable')

    remote = RemoteScheduler('https://go.invalid', 'synthetic-go', token_source=lambda: 'local-jwt', send=timeout)
    lease = RemoteScheduler._lease(session_claim())
    with pytest.raises(OSError):
        remote.authorize([lease])
    with pytest.raises(OSError):
        remote.recheck([lease])
    expired = RemoteScheduler._lease({**session_claim(), 'lease_until': '2000-01-01T00:00:00Z'})
    with pytest.raises(OSError):
        remote.recheck([expired])
    assert calls == ['authorize', 'recheck', 'recheck', 'recheck', 'recheck']
