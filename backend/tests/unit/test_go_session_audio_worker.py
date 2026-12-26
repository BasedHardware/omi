import base64
from contextlib import contextmanager
import hashlib
import hmac
import subprocess
import sys
from threading import Event
from types import SimpleNamespace

import httpx
import pytest

from scripts import go_session_audio_worker as worker
from utils.batch_pipeline import go_session as api

PAID = SimpleNamespace(
    requests=0, charge=lambda kind, usd: None, wait_seconds=lambda: 0, exhausted=lambda: False
)  # A budget that never runs out.


def counts():
    """Sessions received, and left over for lack of time, for lack of money and at a shutdown."""
    reasons = [worker.LEFT.labels(reason) for reason in ('time', 'money', 'shutdown')]
    return [list(metric.collect())[0].samples[0].value for metric in (worker.RECEIVED, *reasons)]


def counted(before):
    return [now - then for now, then in zip(counts(), before, strict=True)]


def test_left_over_sessions_are_shown_as_0_before_the_first():
    # Without this a scrape first sees the reason with its first count, and an increase misses it.
    script = 'import scripts.go_session_audio_worker, prometheus_client as p; print(p.generate_latest().decode())'
    shown = subprocess.run([sys.executable, '-c', script], check=True, capture_output=True, text=True).stdout
    for reason in ('time', 'money', 'shutdown'):
        assert f'omi_go_audio_saver_sessions_left_total{{reason="{reason}"}} 0.0' in shown
    assert 'omi_go_audio_saver_sessions_received_total 0.0' in shown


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
    assert api.claim_audio() == [('a', 'b')]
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

    def claim():
        step = next(steps, "stop")
        if step == 'error':
            raise ValueError('private')
        if step == 'stop':
            stop.set()
        return [] if step == 'empty' else [('private', step)]

    calls = []

    def save(uid, session):
        calls.append(session)
        if session == 'raise':
            raise ValueError(uid)
        return {session: 1}

    monkeypatch.setattr(api, 'claim_audio', claim)
    monkeypatch.setattr(worker.go_session_audio, 'save', save)
    metrics = [worker.ERRORS.labels('ValueError'), worker.FAILURES.labels('ValueError'), worker.SAVES]
    before = [list(m.collect())[0].samples[0].value for m in metrics]
    had, last_scrape = counts(), []
    monkeypatch.setattr(worker, 'sleep', last_scrape.append)
    worker.run(stop, PAID)
    assert counted(had) == [4, 0, 0, 1] and last_scrape == [20]
    assert len(sleeps) == 5 and all(60 <= delay <= 70 for delay in sleeps)
    assert calls == ['raise', 'failed', 'saved']
    assert [list(m.collect())[0].samples[0].value for m in metrics] == [x + 1 for x in before]
    assert list(worker.SUCCESS.collect())[0].samples[0].value > 0
    assert capsys.readouterr() == ('', '')


def test_full_batch_then_expired_claim(monkeypatch):
    stop = Event()
    events = []
    ticks = [0]

    def claim():
        events.append('claim')
        if events.count('claim') == 1:
            return [('u', str(i)) for i in range(64)]
        return [('u', 'slow'), ('u', 'expired')]

    def save(uid, session):
        events.append(session)
        if session == 'slow':
            ticks[0] += 600
        return {'saved': 1}

    monkeypatch.setattr(worker, 'monotonic', lambda: ticks[0])
    monkeypatch.setattr(api, 'claim_audio', claim)
    monkeypatch.setattr(worker.go_session_audio, 'save', save)
    monkeypatch.setattr(stop, 'wait', lambda delay: stop.set())
    before = counts()
    worker.run(stop, PAID)
    assert counted(before) == [66, 1, 0, 0]
    assert events == ['claim', *map(str, range(64)), 'claim', 'slow']


def test_full_batch_that_only_raises_waits(monkeypatch):
    stop = Event()
    waits, claims = [], []

    def claim():
        claims.append(1)
        assert len(claims) < 3, 'claimed again without waiting'
        return [('u', str(i)) for i in range(64)]

    def save(uid, session):
        raise ConnectionError

    monkeypatch.setattr(api, 'claim_audio', claim)
    monkeypatch.setattr(worker.go_session_audio, 'save', save)
    monkeypatch.setattr(stop, 'wait', lambda delay: (waits.append(delay), stop.set()))
    worker.run(stop, PAID)
    assert len(claims) == len(waits) == 1
