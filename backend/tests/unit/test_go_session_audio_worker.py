import base64
from contextlib import contextmanager
import hashlib
import hmac
import json
import logging
import os
import signal
import sys
from threading import Barrier, Event
from types import SimpleNamespace

from google.api_core.exceptions import NotFound
from google.auth.credentials import AnonymousCredentials
from google.cloud import storage as gcs
import httpx
import pytest
from requests import Response
from requests.adapters import HTTPAdapter

from database import legal_holds
from database.batch_pipeline_privacy import PRIVACY_COLLECTION, BatchPrivacyBlocked, privacy_owner_key
from scripts import go_session_audio_worker as worker
from tests.unit.test_go_session_audio import (
    CID,
    KEYS,
    SESSION,
    START,
    UID,
    _wav,
    save as save_world,
    world,
)  # noqa: F401
from utils.batch_pipeline import audio_saver_budget, go_session_audio, piece_audio
from utils.batch_pipeline import go_session as api
from utils.other import audio_opus, storage

REAL_CALL = api._call  # The world fixture substitutes its in-memory route handler.


@pytest.fixture(autouse=True)
def restore_logging():
    previous = logging.root.manager.disable
    yield
    logging.disable(previous)


PAID = SimpleNamespace(
    ensure_credit=lambda: None, writes=0, charge=lambda kind, usd: None, wait_seconds=lambda: 0, exhausted=lambda: False
)  # A budget that never runs out.


def test_claim_signature_and_edge_precedence(monkeypatch):
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://worker.example')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'aud')
    monkeypatch.delenv('GO_BATCH_SESSION_EDGE_KEY', raising=False)
    monkeypatch.setenv('GO_BATCH_AUDIO_SAVER_KEY', 's' * 32)
    monkeypatch.setattr(api, 'fetch_id_token', lambda _, audience: audience)
    calls = []

    @contextmanager
    def stream(method, url, *, headers, content, **kwargs):
        calls.append((headers, content))
        yield httpx.Response(
            200, json={'version': 1, 'owned': True, 'gone': True, 'sessions': [{'uid': 'a', 'session': 'b'}]}
        )

    monkeypatch.setattr(api.httpx, 'stream', stream)
    assert api.claim_audio() == ([('a', 'b')], False)
    assert calls[0][1] == b'{"limit":64}'
    api.unsaved_audio('a', 'b')
    api.settle_audio('a', 'b', {}, finished=True)
    api.owns_pieces('a', 'b', ['1' * 64])
    with pytest.raises(api.GoAdmissionUnavailable):
        api.release_paid_held('a', 'key', timeout=1)
    monkeypatch.setenv('GO_BATCH_SESSION_EDGE_KEY', 'e' * 32)
    api.unsaved_audio('a', 'b')
    paths = [api.AUDIO_CLAIM_PATH, api.AUDIO_PATH, api.AUDIO_SAVED_PATH, api.AUDIO_OWNED_PATH, api.AUDIO_PATH]
    for (headers, _), path, key in zip(calls, paths, 'sssse', strict=True):
        assert headers['Authorization'] == 'Bearer aud'
        subject, proof = headers['X-Omi-Session-Owner'].split('.')
        assert subject.startswith(':' if path == api.AUDIO_CLAIM_PATH else 'YQ:')
        digest = hmac.digest(key.encode() * 32, f'POST\n{path}\n{subject}'.encode(), hashlib.sha256)
        assert proof == base64.urlsafe_b64encode(digest).decode().rstrip('=')


def test_retry_idle_and_shutdown(monkeypatch, capsys):
    stop = Event()
    sleeps = []
    monkeypatch.setattr(stop, 'wait', sleeps.append)
    steps = iter(['error', 'empty', 'raise', 'failed', 'saved', 'stop'])

    def claim(limit):
        step = next(steps, "stop")
        if step == 'error':
            raise ValueError('private')
        if step == 'stop':
            stop.set()
        return ([] if step == 'empty' else [('private', step)]), False

    calls = []

    def save(uid, session, **kwargs):
        calls.append(session)
        if session == 'raise':
            raise ValueError(uid)
        return {session: 1}

    monkeypatch.setattr(api, 'claim_audio', claim)
    monkeypatch.setattr(worker.go_session_audio, 'save', save)
    metrics = [worker.ERRORS.labels('ValueError'), worker.FAILURES.labels('ValueError'), worker.SAVES]
    before = [list(m.collect())[0].samples[0].value for m in metrics]
    worker.run(stop, PAID)
    assert len(sleeps) == 5 and all(60 <= delay <= 70 for delay in sleeps)
    assert calls == ['raise', 'failed', 'saved']
    assert [list(m.collect())[0].samples[0].value for m in metrics] == [x + 1 for x in before]
    assert list(worker.SUCCESS.collect())[0].samples[0].value > 0
    assert capsys.readouterr() == ('', '')


def test_full_batch_then_expired_claim(monkeypatch):
    stop = Event()
    events = []
    ticks = [0]

    def claim(limit):
        events.append('claim')
        if events.count('claim') == 1:
            return [('u', str(i)) for i in range(8)], False
        return [('u', 'slow'), ('u', 'expired')], False

    def save(uid, session, **kwargs):
        events.append(session)
        if session == 'slow':
            ticks[0] += 600
        return {'saved': 1}

    monkeypatch.setattr(worker, 'monotonic', lambda: ticks[0])
    monkeypatch.setattr(api, 'claim_audio', claim)
    monkeypatch.setattr(worker.go_session_audio, 'save', save)
    monkeypatch.setattr(stop, 'wait', lambda delay: stop.set())
    worker.run(stop, PAID)
    assert events == ['claim', *map(str, range(8)), 'claim', 'slow']


@pytest.mark.parametrize('more', [False, True])
def test_full_batch_that_only_raises_waits(monkeypatch, more):
    stop = Event()
    waits, claims = [], []

    def claim(limit):
        claims.append(1)
        assert len(claims) < 3, 'claimed again without waiting'
        return [('u', str(i)) for i in range(8)], more

    def save(uid, session, **kwargs):
        raise ConnectionError

    monkeypatch.setattr(api, 'claim_audio', claim)
    monkeypatch.setattr(worker.go_session_audio, 'save', save)
    monkeypatch.setattr(stop, 'wait', lambda delay: (waits.append(delay), stop.set()))
    worker.run(stop, PAID)
    assert len(claims) == len(waits) == 1


def test_parallel_owner_exclusion_failure_and_drain(monkeypatch):
    stop = Event()
    together = Barrier(2, timeout=5)
    seen = []
    active = set()

    def save(uid, session, **kwargs):
        assert uid not in active
        active.add(uid)
        seen.append(session)
        if session in ('a', 'b'):
            together.wait()
        active.remove(uid)
        if session == 'a':
            raise ValueError
        if session == 'c':
            stop.set()
        return {'saved': 1}

    monkeypatch.setattr(api, 'claim_audio', lambda limit: ([('x', 'a'), ('x', 'c'), ('y', 'b'), ('x', 'd')], False))
    monkeypatch.setattr(worker.go_session_audio, 'save', save)
    worker.run(stop, PAID, 2)
    assert sorted(seen) == ['a', 'b', 'c'] and not active


def test_sibling_request_does_not_hide_unmetered_save(monkeypatch):
    budget = worker.Budget(1)
    together = Barrier(2, timeout=5)
    monkeypatch.setattr(budget, 'wait_seconds', lambda: 0)
    monkeypatch.setattr(api, 'claim_audio', lambda limit: ([('x', 'a'), ('y', 'b')], False))

    def save(uid, session, **kwargs):
        together.wait()
        if session == 'a':
            budget.record_request('write', 0)
        else:
            budget.record_request('read', 0)
        together.wait()
        return {'stored': 1}

    monkeypatch.setattr(worker.go_session_audio, 'save', save)
    with pytest.raises(RuntimeError, match='budget did not see'):
        worker.run(Event(), budget, 2)


def test_credit_refuses_old_or_invalid_response(monkeypatch):
    for reply in ({'sessions': []}, {'grant_seconds': True}, {'grant_seconds': -1}, {'grant_seconds': 86401}):
        monkeypatch.setattr(api, '_session_call', lambda *_: reply)
        with pytest.raises(api.GoAdmissionUnavailable):
            api.reserve_audio()


@pytest.mark.parametrize(
    ('sessions', 'more', 'save_result', 'expect_backoff'),
    [
        ([], True, {'saved': 1}, True),
        ([{'uid': 'a', 'session': 'b'}], True, {'saved': 1}, False),
        ([{'uid': 'a', 'session': 'b'}], True, {'blocked': 1}, True),
        ([{'uid': 'a', 'session': 'b'}], True, {'blocked': 1, 'staged_missing': 2}, False),
        ([{'uid': f'u{i}', 'session': f's{i}'} for i in range(8)], False, {'blocked': 1}, True),
    ],
)
def test_saver_resumes_a_partial_walk_after_one_second(monkeypatch, sessions, more, save_result, expect_backoff):
    stop = Event()
    events = []
    replies = iter([{'sessions': sessions, 'more': more}, {'sessions': []}])

    def wait(delay):
        events.append(delay)
        if len(events) >= 4:
            stop.set()

    monkeypatch.setattr(api, '_session_call', lambda *_: next(replies))
    monkeypatch.setattr(worker.go_session_audio, 'save', lambda *args, **kwargs: dict(save_result))
    monkeypatch.setattr(PAID, 'ensure_credit', lambda: events.append('credit'))
    monkeypatch.setattr(stop, 'wait', wait)
    worker.run(stop, PAID)
    assert events[0] == 'credit' and events[2] == 'credit'
    if expect_backoff:
        assert 5 <= events[1] <= 10
    else:
        assert events[1] == 1
    assert 60 <= events[3] <= 70


def _value(metric):
    return list(metric.collect())[0].samples[0].value


def test_parallel_sessions_cannot_pass_the_last_file(monkeypatch):
    stop = Event()
    together = Barrier(2, timeout=5)
    uploads, claims, waits = [], [], []
    budget = worker.Budget(1)
    monkeypatch.setattr(budget, 'wait_seconds', lambda: 0)

    def claim(limit):
        claims.append(limit)
        return [('x', 'a'), ('y', 'b')], False

    def store(uid, target, at, pcm, level, created, **kwargs):
        if at == 0:
            together.wait()
        uploads.append((uid, at))
        budget.record_request('write', 0)
        created(object())
        return 'stored'

    def save(uid, session, *, guard, **kwargs):
        work = SimpleNamespace(uid=uid, target=session, level='standard', unchecked=[], check_failed=False)
        for at in range(4):
            if guard.store(work, at, b'', work.unchecked.append, b'', 0, None, at) is None:
                break
        return {'stored': 1}

    monkeypatch.setattr(api, 'claim_audio', claim)
    monkeypatch.setattr(worker.go_session_audio, 'save', save)
    monkeypatch.setattr(piece_audio, 'store', store)
    monkeypatch.setattr(stop, 'wait', lambda delay: (waits.append(delay), stop.set()))
    worker.run(stop, budget, parallel=4, stop_saves=3, check_share=0)
    assert claims == [3] and len(uploads) == 3 and waits == [None]
    assert _value(worker.STOPPED.labels('saves')) == 1


@pytest.mark.parametrize('trial', [False, True])
def test_usd_stop_waits_for_sigterm_only_in_deployment(monkeypatch, trial):
    stop, waits = Event(), []
    handlers = {}
    events = iter([stop, Event()])
    monkeypatch.setattr(worker, 'Event', lambda: next(events))
    monkeypatch.setattr(worker.signal, 'signal', lambda sig, handler: handlers.update({sig: handler}))
    monkeypatch.setattr(worker, 'start_http_server', lambda port: None)
    monkeypatch.setattr(
        worker,
        'Budget',
        lambda *args, **kwargs: SimpleNamespace(
            meter_storage=lambda: None, wait_seconds=lambda: 0, exhausted=lambda: True
        ),
    )
    monkeypatch.setenv('GO_BATCH_AUDIO_SAVER_TRIAL', 'true' if trial else '')
    monkeypatch.setenv('GO_BATCH_AUDIO_SAVER_REPLICAS', '1')

    def idle(delay):
        waits.append(delay)
        if delay is None:
            handlers[signal.SIGTERM](signal.SIGTERM, None)

    monkeypatch.setattr(stop, 'wait', idle)
    worker.main()
    assert waits == ([60] if trial else [None])
    assert stop.is_set() is not trial
    assert _value(worker.STOPPED.labels('usd')) == 1


@pytest.fixture
def native_opus(monkeypatch):
    # macOS strips DYLD_* from the environment when the test shell starts.
    if sys.platform == 'darwin':
        monkeypatch.setenv('DYLD_FALLBACK_LIBRARY_PATH', '/opt/homebrew/lib:/usr/local/lib:/usr/lib')
    audio_opus._get_opuslib()


@pytest.fixture
def playback(world, monkeypatch, native_opus):
    # Capture real Opus and, for enhanced protection, the encrypted payload in the in-memory bucket.
    bucket = world.bucket
    original = bucket.blob
    payloads, reads = {}, []
    monkeypatch.setattr(storage, 'encode_pcm_to_opus', audio_opus.encode_pcm_to_opus)

    def blob(name, generation=None):
        obj = original(name)
        upload = obj.upload_from_string
        reload_metadata = obj.reload

        def reload(**kwargs):
            reload_metadata(**kwargs)
            obj.generation = bucket.generations[name]

        def write(payload, **kwargs):
            upload(payload, **kwargs)
            payloads[name] = payload

        def download(*, if_generation_match, **kwargs):
            assert generation == if_generation_match == bucket.generations[name]
            reads.append(name)
            return payloads[name]

        obj.reload = reload
        obj.upload_from_string = write
        obj.download_as_bytes = download
        return obj

    monkeypatch.setattr(bucket, 'blob', blob)
    return SimpleNamespace(reads=reads, payloads=payloads)


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_capped_resume_checks_existing_cuts_but_counts_only_new_generations(world, playback, level):
    world.user['data_protection_level'] = level
    world.chunks[0]['segments'] = 3  # Two disjoint retained parts, one file each.
    metric = go_session_audio.CHECKED.labels('equal')
    before = _value(metric)
    first = go_session_audio.SaverGuard(1, 1)
    save_world(guard=first)
    assert first.reason == 'saves' and world.states == {} and len(playback.reads) == 1
    second = go_session_audio.SaverGuard(2, 1)
    save_world(guard=second)
    assert second.reason == 'saves' and second.stored == 2
    assert world.states == dict.fromkeys(KEYS, 'saved')
    assert playback.reads[0] == playback.reads[1]
    assert len(set(playback.reads)) == 3 and len(playback.reads) == 4
    assert _value(metric) == before + 4


def test_sampling_is_per_created_file_and_uses_the_configured_share(world, playback, monkeypatch):
    draws = iter([0.009, 0.01])
    monkeypatch.setattr(go_session_audio, 'random', lambda: next(draws))
    guard = go_session_audio.SaverGuard(0, 0.01)
    assert save_world(guard=guard) == {'stored': 2, 'saved': 1}
    assert guard.stored == 2 and not guard.reason and len(playback.reads) == 1


@pytest.mark.parametrize('stop_saves,share', [(-1, 1), (1, -0.1), (1, 1.1), (1, float('nan'))])
def test_invalid_limits_fail_before_claiming(stop_saves, share):
    with pytest.raises(ValueError):
        worker.run(Event(), PAID, stop_saves=stop_saves, check_share=share)


@pytest.mark.parametrize(
    'fault,outcome',
    [
        ('bytes', 'different'),
        ('start', 'different'),
        ('rate', 'different'),
        ('length', 'different'),
        ('truncated_cut', 'different'),
        ('corrupt', 'unreadable'),
        ('missing', 'missing'),
    ],
)
def test_first_bad_file_stops_claims_without_rewriting(world, playback, monkeypatch, fault, outcome):
    stop, claims = Event(), []
    budget = worker.Budget(1)
    monkeypatch.setattr(budget, 'wait_seconds', lambda: 0)

    def claim(limit):
        assert not claims
        claims.append(limit)
        return [(UID, SESSION), ('x', 'next')], False

    monkeypatch.setattr(api, 'claim_audio', claim)
    monkeypatch.setattr(stop, 'wait', lambda delay: stop.set())
    original = world.bucket.blob
    metric = go_session_audio.CHECKED.labels(outcome)
    before = _value(metric)

    def blob(name, generation=None):
        obj = original(name, generation)
        if generation is not None:
            if fault == 'missing':
                raise NotFound('gone')
            if fault == 'corrupt':
                obj.download_as_bytes = lambda **kwargs: b'bad'
            if fault == 'bytes':
                # Decoder ignores trailing bytes. The full plaintext comparison must still catch them.
                obj.download_as_bytes = lambda **kwargs: playback.payloads[name] + b'!'
        return obj

    def after(*args):
        budget.record_request('write', 0)
        metadata = next(iter(world.bucket.metadata.values()))
        for kind, field in [('start', 'v2_start'), ('rate', 'v2_sample_rate'), ('length', 'v2_samples')]:
            if fault == kind:
                metadata[field] = '1'

    if fault == 'truncated_cut':
        monkeypatch.setattr(piece_audio, 'slices', lambda *args: [(START, b'\0\0' * 320)])
    monkeypatch.setattr(world.bucket, 'blob', blob)
    world.bucket.after = after
    worker.run(stop, budget, stop_saves=2, check_share=1)
    assert claims == [2] and budget.writes == 1 and not world.stored
    assert world.states == {} and world.finished == 0 and world.projected == []
    assert _value(metric) == before + 1 and _value(worker.STOPPED.labels('check')) == 1


def test_failed_check_settles_only_earlier_pieces_without_listing(world, playback, monkeypatch):
    outcomes = iter(['equal', 'different'])
    monkeypatch.setattr(go_session_audio, '_read_back', lambda *args: next(outcomes))
    guard = go_session_audio.SaverGuard(2, 1)
    assert save_world(guard=guard) == {'stored': 1, 'failed': 1}
    assert guard.reason == 'check' and guard.stored == 2
    assert world.states == {KEYS[0]: 'saved'} and world.finished == 0 and world.projected == []


@pytest.mark.parametrize('limit', [0, 1])
def test_read_back_out_of_credit_twice_stops_only_capped_runs(world, playback, monkeypatch, limit):
    reads = []

    def denied(save, blob, *args):
        reads.append(blob.generation)
        raise api.GoAdmissionUnavailable('credit denied')

    monkeypatch.setattr(go_session_audio, '_read_back', denied)
    guard = go_session_audio.SaverGuard(limit, 1, retry_credit=lambda: True)
    if limit:
        assert save_world(guard=guard) == {'failed': 1}
        assert guard.reason == 'check'
    else:
        with pytest.raises(api.GoAdmissionUnavailable):
            save_world(guard=guard)
        assert not guard.reason
    assert reads == [1001, 1001] and guard.stored == 1 and not world.stored
    assert world.states == {} and world.finished == 0 and world.projected == []


def test_cancelled_capped_read_stops_and_still_erases_on_sync_off(world, playback, monkeypatch):
    def denied(*args):
        raise api.GoAdmissionUnavailable('credit denied')

    def cancel():
        world.user['private_cloud_sync_enabled'] = False
        return False

    monkeypatch.setattr(go_session_audio, '_read_back', denied)
    guard = go_session_audio.SaverGuard(1, 1, retry_credit=cancel)
    save_world(guard=guard)
    assert guard.reason == 'check' and guard.stored == 1
    assert world.stored == {} and world.projected == []


@pytest.mark.parametrize('limit,draw,checked', [(1, 0.49, True), (1, 0.5, False), (0, 0.49, False)])
def test_retry_samples_present_generation_only_when_capped(world, playback, monkeypatch, limit, draw, checked):
    world.chunks = world.chunks[:1]
    # The previous worker wrote the object but never checked or settled it.
    pcm = piece_audio.slices(_wav(10), START, None)[0][1]
    assert piece_audio.store(UID, CID, START, pcm, 'standard', lambda blob: None) == 'stored'
    (name,) = playback.payloads
    playback.payloads[name] += b'!'
    monkeypatch.setattr(go_session_audio, 'random', lambda: draw)
    guard = go_session_audio.SaverGuard(limit, 0.5)
    result = save_world(guard=guard)
    assert guard.stored == 0
    if checked:
        assert result == {'failed': 1}
        assert playback.reads == [name] and guard.reason == 'check'
        assert world.states == {} and world.finished == 0 and world.projected == []
    else:
        assert result == {'present': 1, 'saved': 1}
        assert playback.reads == [] and not guard.reason


def test_capped_retry_checks_legacy_encoding_after_protection_change(world, playback):
    world.chunks = world.chunks[:1]
    pcm = piece_audio.slices(_wav(10), START, None)[0][1]
    assert piece_audio.store(UID, CID, START, pcm, 'standard', lambda blob: None) == 'stored'
    (name,) = playback.payloads
    playback.payloads[name] = storage.encode_pcm_to_opus(pcm)
    metadata = world.bucket.metadata[name]
    del metadata['pcm_sha256']
    metadata['sha256'] = hashlib.sha256(playback.payloads[name]).hexdigest()
    world.user['data_protection_level'] = 'enhanced'
    guard = go_session_audio.SaverGuard(1, 1)
    assert save_world(guard=guard) == {'present': 1, 'saved': 1}
    assert guard.stored == 0 and not guard.reason and playback.reads == [name]


@pytest.mark.parametrize('deleted', [True, False])
def test_owner_change_during_read_back_is_gone(world, playback, monkeypatch, deleted):
    guard = go_session_audio.SaverGuard(0, 1)
    metric = go_session_audio.CHECKED.labels('gone')
    before = _value(metric)
    world.chunks = world.chunks[:1]

    def race(*args):
        if deleted:
            world.row['deleted'] = True
        else:
            world.user['private_cloud_sync_enabled'] = False
        return 'missing'

    monkeypatch.setattr(go_session_audio, '_read_back', race)
    save_world(guard=guard)
    assert not guard.reason and _value(metric) == before + 1
    # The pre-existing owner-off cleanup still erases the new generation.
    assert bool(world.stored) is deleted


def test_meter_charges_both_generation_gets(monkeypatch, native_opus):
    opus = audio_opus.encode_pcm_to_opus(b'\0\0' * 16000)
    metadata = {'v2_start': str(START), 'v2_sample_rate': '16000', 'v2_samples': '16000'}
    urls = []

    def send(adapter, request, **kwargs):
        urls.append(request.url)
        reply = Response()
        reply.request, reply.url, reply.status_code = request, request.url, 200
        reply._content = (
            opus if 'alt=media' in request.url else json.dumps({'generation': '7', 'metadata': metadata}).encode()
        )
        reply._content_consumed = True
        reply.raw = SimpleNamespace(headers=reply.headers)
        reply.headers['Content-Type'] = 'application/octet-stream' if 'alt=media' in request.url else 'application/json'
        return reply

    monkeypatch.setattr(HTTPAdapter, 'send', send)
    budget = worker.Budget(1)
    budget.meter_storage()
    bucket = gcs.Client(project='p', credentials=AnonymousCredentials()).bucket('b')
    receipt = bucket.blob('chunks/u/c/1.opus', generation=7)
    assert go_session_audio._read_back(None, receipt, opus, _wav(1), START, None, 0, 0, 0) == 'equal'
    assert len(urls) == 2 and all('generation=7' in url for url in urls)
    assert budget.total == 2 * audio_saver_budget.CLASS_B


def test_capped_process_needs_a_fresh_operator_signal_after_any_restart(monkeypatch):
    handlers, claims = {}, []
    monkeypatch.setenv('GO_BATCH_AUDIO_SAVER_REPLICAS', '1')
    monkeypatch.setenv('GO_BATCH_AUDIO_SAVER_STOP_SAVES', '1')
    monkeypatch.setattr(worker.sys, 'argv', ['worker'])
    monkeypatch.setattr(worker.signal, 'signal', lambda sig, fn: handlers.update({sig: fn}))
    monkeypatch.setattr(
        worker, 'Budget', lambda *args, **kwargs: SimpleNamespace(**vars(PAID), meter_storage=lambda: None)
    )
    monkeypatch.setattr(worker, 'start_http_server', lambda port: None)
    monkeypatch.setattr(api, 'claim_audio', lambda limit: claims.append(limit) or ([('owner', 'session')], False))

    def save(uid, session, *, guard, **kwargs):
        guard.reason = 'saves'
        return {'saved': 1}

    monkeypatch.setattr(go_session_audio, 'save', save)
    for allow in (True, False, False):
        stop, armed = Event(), Event()
        events = iter([stop, armed])
        monkeypatch.setattr(worker, 'Event', lambda: next(events))

        def wait_for_arm():
            assert not armed.is_set()
            handlers[signal.SIGUSR1 if allow else signal.SIGTERM]()
            assert armed.is_set()

        def idle(delay):
            assert delay is None
            handlers[signal.SIGUSR1]()  # A repeated signal cannot rearm a stopped process.
            handlers[signal.SIGTERM]()

        monkeypatch.setattr(armed, 'wait', wait_for_arm)
        monkeypatch.setattr(stop, 'wait', idle)
        worker.main()
        assert stop.is_set() and claims == [1]


def test_daily_credit_denial_idles_in_place_until_new_grant(monkeypatch):
    stop, claims, waits = Event(), [], []
    grants = iter([0, 0, 3600])
    budget = worker.Budget(1, reserve=lambda: next(grants))
    monkeypatch.setattr(budget, 'wait_seconds', lambda: 0)
    monkeypatch.setattr(worker.STOPPED.labels('usd'), 'set', lambda value: waits.append(value))
    monkeypatch.setattr(api, 'claim_audio', lambda limit: (claims.append(limit), stop.set(), ([], False))[2])

    def idle(seconds):
        assert not claims and 60 <= seconds <= 70
        waits.append('idle')

    monkeypatch.setattr(stop, 'wait', idle)
    worker.run(stop, budget)
    assert claims == [8] and waits == ['idle', 1, 'idle', 0]


@pytest.mark.parametrize(
    'flip', ['sync_off', 'conversation_deleted', 'legal_hold', 'privacy_refusal', 'account_deletion']
)
@pytest.mark.parametrize('when', ['after_claim', 'after_encoding'])
def test_rechecks_authority_between_claim_and_save_and_before_upload(world, monkeypatch, when, flip):
    stop, changes = Event(), []

    def change():
        changes.append(flip)
        if flip == 'sync_off':
            world.user['private_cloud_sync_enabled'] = False
        elif flip == 'conversation_deleted':
            world.row['deleted'] = True
        elif flip == 'legal_hold':
            legal_holds.place_legal_hold(UID, issuer='admin', firestore_client=world.client)
        elif flip == 'privacy_refusal':
            world.client.rows[PRIVACY_COLLECTION, privacy_owner_key(UID)] = {'blocked': True}
        else:
            world.client.rows['account_deletions', UID] = {'wipe_status': 'running'}

    def claim(limit):
        claimed = [(UID, SESSION)]
        if when == 'after_claim':
            change()
        return claimed, False

    encode = storage.encode_pcm_to_opus

    def encode_then_flip(*args, **kwargs):
        opus = encode(*args, **kwargs)
        if when == 'after_encoding' and not changes:
            change()
        return opus

    monkeypatch.setattr(storage, 'encode_pcm_to_opus', encode_then_flip)
    monkeypatch.setattr(api, 'claim_audio', claim)
    monkeypatch.setattr(stop, 'wait', lambda delay: stop.set())
    worker.run(stop, PAID)
    assert changes == [flip] and not world.stored
    final = {'conversation_deleted': 'gone', 'sync_off': 'sync_off'}.get(flip) if when == 'after_claim' else None
    assert world.states == (dict.fromkeys(KEYS, final) if final else {})
    assert world.finished == int(bool(final))


@pytest.mark.parametrize('failure', ['503', 'refused', 'reset'])
def test_workerd_restart_during_settlement_retries_once_lease_expires(world, playback, monkeypatch, failure):
    stop, claims, uploads = Event(), [], []
    clock = [0]
    budget = worker.Budget(1)
    monkeypatch.setattr(worker, 'uniform', lambda *args: 0)
    monkeypatch.setattr(budget, 'wait_seconds', lambda: 0)
    monkeypatch.setattr(api, '_call', REAL_CALL)
    monkeypatch.setattr(api, 'workerd_endpoint', lambda: ('https://worker.example', 'aud'))
    monkeypatch.setattr(api, 'session_edge_key', lambda: '')
    monkeypatch.setattr(api, 'audio_saver_key', lambda: 's' * 32)
    monkeypatch.setattr(api, 'fetch_id_token', lambda *args: 'test')
    monkeypatch.setattr(worker.STOPPED, 'labels', lambda reason: pytest.fail('unexpected stop'))

    def after(cid, start):
        budget.record_request('write', 0)
        uploads.append(start)

    world.bucket.after = after

    @contextmanager
    def stream(method, url, *, content, **kwargs):
        route = url.removeprefix('https://worker.example')
        if route == api.AUDIO_SAVED_PATH and clock[0] < 60:
            if failure == '503':
                yield httpx.Response(503)
                return
            raise (httpx.ConnectError if failure == 'refused' else httpx.ReadError)('private')
        if route == api.AUDIO_CLAIM_PATH:
            claims.append(clock[0])
            due = clock[0] == 0 or clock[0] >= 900
            data = {'version': 1, 'sessions': [{'uid': UID, 'session': SESSION}] if due else []}
        else:
            data = world.workerd(method, route, UID, content)
            if world.finished:
                stop.set()
        yield httpx.Response(200, json=data)

    def advance(delay):
        assert delay == 60 and clock[0] < 960
        clock[0] += delay

    monkeypatch.setattr(api.httpx, 'stream', stream)
    monkeypatch.setattr(stop, 'wait', advance)
    worker.run(stop, budget, check_share=1)
    assert claims == list(range(0, 901, 60))
    assert uploads == [START, START + 10] and len(playback.reads) == 4
    assert world.states == dict.fromkeys(KEYS, 'saved') and world.finished == 1


def test_worker_logs_no_identity_path_or_provider_error(monkeypatch, capfd, caplog):
    stop, events = Event(), []
    monkeypatch.setattr(worker, 'Event', iter([stop, Event()]).__next__)
    monkeypatch.setattr(worker.signal, 'signal', lambda *args: None)
    monkeypatch.setenv('GO_BATCH_AUDIO_SAVER_REPLICAS', '1')
    monkeypatch.delenv('GO_BATCH_AUDIO_SAVER_STOP_SAVES', raising=False)
    monkeypatch.setattr(worker, 'start_http_server', lambda port: None)
    monkeypatch.setattr(
        worker, 'Budget', lambda *args, **kwargs: SimpleNamespace(**vars(PAID), meter_storage=lambda: None)
    )
    monkeypatch.setattr(api, 'claim_audio', lambda limit: ([(UID, SESSION)], False))
    monkeypatch.setattr(stop, 'wait', lambda delay: stop.set())

    def fail(uid, session, **kwargs):
        events.append(1)
        logging.error('private provider: %s/%s', uid, session)
        os.write(2, b'gs://example/private.opus')  # Native dependencies write directly to stderr.
        raise ValueError('private exception text')

    monkeypatch.setattr(go_session_audio, 'save', fail)
    worker.main()
    assert events == [1] and capfd.readouterr() == ('', '') and not caplog.records


def test_workerd_credit_outage_retries_read_without_repeating_upload(world, playback, monkeypatch):
    stop, waits, reads = Event(), [], []
    world.chunks = world.chunks[:1]
    budget = worker.Budget(1)
    monkeypatch.setattr(budget, 'wait_seconds', lambda: 0)
    monkeypatch.setattr(api, 'claim_audio', lambda limit: ([(UID, SESSION)], False))
    world.bucket.after = lambda *args: budget.record_request('write', 0)
    original = go_session_audio._read_back

    def read(*args):
        reads.append(args[1].generation)
        if not waits:
            raise api.GoAdmissionUnavailable('workerd restarted')
        return original(*args)

    def wait(delay):
        waits.append(delay)
        if len(waits) == 2:
            stop.set()

    monkeypatch.setattr(go_session_audio, '_read_back', read)
    monkeypatch.setattr(stop, 'wait', wait)
    monkeypatch.setattr(worker.STOPPED, 'labels', lambda reason: pytest.fail('unexpected stop'))
    worker.run(stop, budget, check_share=1)
    assert all(60 <= delay <= 70 for delay in waits)
    assert reads == [1001, 1001] and budget.writes == world.finished == 1


def test_files_of_one_recording_share_a_live_check_for_five_seconds(monkeypatch):
    clock, looks, paid = [100.0], [], []
    monkeypatch.setattr(go_session_audio.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(go_session_audio, '_allow_upload', looks.append)
    guard = go_session_audio.SaverGuard(0, 0, before_check=lambda: paid.append(clock[0]))
    first, second = SimpleNamespace(allowed_until=0.0), SimpleNamespace(allowed_until=0.0)
    for at, save in ((100, first), (104.9, first), (104.9, second), (105, first)):
        clock[0] = at
        guard.allow(save)
    assert looks == [first, second, first] and paid == [100, 104.9, 105]

    def refuse(save):
        raise BatchPrivacyBlocked('recording_privacy_changed')

    monkeypatch.setattr(go_session_audio, '_allow_upload', refuse)
    clock[0] = 110
    for _ in range(2):  # A refusal is never remembered as a yes.
        with pytest.raises(BatchPrivacyBlocked):
            guard.allow(first)


@pytest.mark.parametrize('fault,delete_fails', [('bytes', False), ('bytes', True), ('span', True), ('clock', True)])
def test_two_uncapped_pods_cannot_settle_a_bad_generation(world, playback, monkeypatch, fault, delete_fails):
    world.chunks = world.chunks[:1]
    upload = world.bucket.blob

    def corrupt(name, generation=None):
        blob = upload(name, generation)
        write = blob.upload_from_string

        def damaged(payload, **options):
            if fault in ('span', 'clock'):
                blob.metadata['v2_samples'] = '1'
                write(payload, **options)
            else:
                write(payload + b'!', **options)

        blob.upload_from_string = damaged
        return blob

    monkeypatch.setattr(world.bucket, 'blob', corrupt)
    monkeypatch.setattr(go_session_audio, 'random', lambda: 0.009)
    deletes = []

    def refuse(blob):
        deletes.append(blob.generation)
        raise PermissionError

    if delete_fails:
        monkeypatch.setattr(go_session_audio.audio_purge, 'delete_generation', refuse)
    first = go_session_audio.SaverGuard(0, 0.01)
    assert save_world(guard=first) == {'failed': 1}
    assert first.reason == 'check' and not world.states and not world.projected
    (name,) = playback.reads
    old = world.bucket.generations[name]
    if fault == 'clock':  # The retry's clock differs under a millisecond and rounds to the same name.
        world.bucket.metadata[name]['saver_check_start'] = repr(START + 0.0003)
    monkeypatch.setattr(world.bucket, 'blob', upload)
    monkeypatch.setattr(go_session_audio, 'random', lambda: 0.99)
    second = go_session_audio.SaverGuard(0, 0.01)
    result = save_world(guard=second)
    if delete_fails:
        assert result == {'failed': 1} and second.reason == 'check'
        assert playback.reads == [name, name] and not world.states and not world.projected
        assert deletes == [old] and world.bucket.generations[name] == old and name in world.bucket.names
    else:
        assert result == {'stored': 1, 'saved': 1}
        assert world.bucket.generations[name] != old and world.states == {KEYS[0]: 'saved'}
        assert world.projected == [(UID, CID)]


@pytest.mark.parametrize('found', [False, True])
def test_only_a_found_file_allows_a_submillisecond_start_delta(world, playback, found):
    world.chunks = world.chunks[:1]

    def shift(*args):
        next(iter(world.bucket.metadata.values()))['v2_start'] = str(START + 0.0003)

    world.bucket.after = shift
    if found:
        pcm = piece_audio.slices(_wav(10), START, None)[0][1]
        piece_audio.store(UID, CID, START, pcm, 'standard', lambda blob: None)
    result = save_world(guard=go_session_audio.SaverGuard(1, 1))
    assert len(playback.reads) == 1
    if found:
        assert result == {'present': 1, 'saved': 1}
    else:
        assert result == {'failed': 1} and not world.stored


@pytest.mark.parametrize('damaged', [False, True])
def test_reused_prefix_is_checked_before_the_suffix_and_counted_once(world, playback, damaged):
    world.chunks = world.chunks[:1]
    pcm = piece_audio.slices(_wav(10), START, None)[0][1]
    for seconds in (0, 2):
        piece_audio.store(
            UID, CID, START + seconds, pcm[seconds * 32000 : (seconds + 2) * 32000], 'standard', lambda blob: None
        )
    first, second = playback.payloads
    if damaged:
        playback.payloads[second] += b'!'
    guard = go_session_audio.SaverGuard(1, 1)
    before = _value(go_session_audio.REUSED)
    result = save_world(guard=guard)
    assert _value(go_session_audio.REUSED) == before + 1
    assert playback.reads[:2] == [first, second]
    if damaged:
        assert result == {'failed': 1} and guard.reason == 'check' and guard.stored == 0
        assert world.bucket.names == {first, second} and not world.states and not world.projected
    else:
        assert result == {'stored': 1, 'saved': 1} and len(playback.reads) == 3


def test_replacement_survives_a_failed_upload_check(world, playback, monkeypatch):
    world.chunks = world.chunks[:1]

    def replaced(save, blob, *args):
        world.bucket.generations[blob.name] += 1
        return 'missing'

    monkeypatch.setattr(go_session_audio, '_read_back', replaced)
    assert save_world(guard=go_session_audio.SaverGuard(0, 1)) == {'failed': 1}
    assert len(world.stored) == 1 and not world.states and not world.projected


def test_killed_before_check_leaves_the_read_due_on_the_next_pod(world, playback, monkeypatch):
    world.chunks = world.chunks[:1]

    def interrupted(*args):
        raise SystemExit

    with monkeypatch.context() as patch:
        patch.setattr(go_session_audio, '_read_back', interrupted)
        with pytest.raises(SystemExit):
            save_world(guard=go_session_audio.SaverGuard(0, 1))
    assert not playback.reads and not world.states and not world.projected
    assert save_world(guard=go_session_audio.SaverGuard(0, 0)) == {'present': 1, 'saved': 1}
    assert playback.reads == list(playback.payloads)
