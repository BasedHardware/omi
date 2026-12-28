import base64
from contextlib import contextmanager
import hashlib
import hmac
from threading import Barrier, Event
from types import SimpleNamespace

import httpx
import pytest

from scripts import go_session_audio_worker as worker
from utils.batch_pipeline import go_session as api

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


@pytest.mark.parametrize('sessions', [[], [{'uid': 'a', 'session': 'b'}]])
def test_saver_resumes_a_partial_walk_after_one_second(monkeypatch, sessions):
    stop = Event()
    events = []
    replies = iter([{'sessions': sessions, 'more': True}, {'sessions': []}])

    def wait(delay):
        events.append(delay)
        if len(events) >= 4:
            stop.set()

    monkeypatch.setattr(api, '_session_call', lambda *_: next(replies))
    monkeypatch.setattr(worker.go_session_audio, 'save', lambda *args, **kwargs: {'saved': 1})
    monkeypatch.setattr(PAID, 'ensure_credit', lambda: events.append('credit'))
    monkeypatch.setattr(stop, 'wait', wait)
    worker.run(stop, PAID)
    assert events[:3] == ['credit', 1, 'credit']
    assert 60 <= events[3] <= 70
