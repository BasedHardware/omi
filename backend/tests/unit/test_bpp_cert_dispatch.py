"""SCA-3508 (c'): the pre-call permit re-checked at actual dispatch (goal owner 01a23a66, panel F1).

Every outbound httpx request inside a permit scope (each vendor or model attempt,
the client library's own retries included) checks the permit right before it is
sent; past its 5 s window it reads the token again. Observing owners (shadow)
never block or change a provider call; enforcing owners (the serving cohort while
on) send nothing once refused. Also: the 1 % serving sample reaches the live
comparator, and a timed-out vendor call cannot publish after a freeze or an edit.
"""

import asyncio
import concurrent.futures
import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from database import batch_pipeline_privacy as privacy
from database import batch_privacy_cert as cert
from tests.unit.test_bpp_cert import EPOCH, TOKEN, TOMBSTONE, UID, World, count
from tests.unit.test_soniox_batch import FILE, TRANSCRIPT, TRANSCRIPTION
from utils.stt import soniox_batch


@pytest.fixture(autouse=True)
def _bpp_shadow_not_expired(monkeypatch):
    """These tests exercise BPP_CERT_MODE=shadow itself, so they must not depend on the wall clock.

    config/shadow_expiry.py turns an expired shadow into off from its registry date
    (BPP_CERT_MODE: 2026-12-11), which turned main red at 00:00Z that day. The expiry
    behaviour keeps its own test (test_bpp_cert.py::test_expired_shadow_is_off).
    """
    from config import refactor_modes

    monkeypatch.setitem(refactor_modes.SHADOW_EXPIRES, 'BPP_CERT_MODE', '2999-01-01')


@pytest.fixture
def w(monkeypatch):
    world = World(monkeypatch)
    yield world
    world.redis.close()


@pytest.fixture
def now(monkeypatch):
    """The certificate module's monotonic clock only (asyncio keeps the real one)."""
    clock = [1000.0]
    monkeypatch.setattr(cert, 'time', SimpleNamespace(monotonic=lambda: clock[0], time=time.time))
    return clock


@pytest.fixture
def soniox(monkeypatch):
    monkeypatch.setenv('SONIOX_API_KEY', 'synthetic-only-key')
    monkeypatch.setenv('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', 'true')
    soniox_batch._DEFERRED_CLEANUP.clear()
    yield
    soniox_batch._DEFERRED_CLEANUP.clear()


def revoke(w):
    """A fenced revocation: the token rotates and the conversation is tombstoned."""
    w.db.rows[TOKEN] = {**w.db.rows[TOKEN], 'memo_token': 'c' * 32}
    w.db.rows[TOMBSTONE] = {}


def token_reads(w):
    return sum(1 for path in w.reads if path == TOKEN)


class SlowSemaphore:
    """The vendor client's HTTP permit; ``on_enter`` runs while the caller waits for it."""

    def __init__(self, on_enter):
        self.on_enter = on_enter

    async def __aenter__(self):
        self.on_enter()

    async def __aexit__(self, *_exc):
        return False


def soniox_handler(calls, first_upload_status=None):
    state = {'uploads': 0}

    async def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == 'DELETE':
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            state['uploads'] += 1
            if first_upload_status and state['uploads'] == 1:
                return httpx.Response(first_upload_status)
            return httpx.Response(201, json={'id': FILE})
        if request.method == 'POST':
            return httpx.Response(201, json={'id': TRANSCRIPTION, 'status': 'completed'})
        return httpx.Response(200, json=TRANSCRIPT)

    return handler


async def run_soniox(permit, handler, *, semaphore=None, sleep=None):
    async def no_sleep(_seconds):
        await asyncio.sleep(0)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with permit:
            return await soniox_batch.transcribe_async(
                b'synthetic',
                5,
                failover=False,
                client=client,
                semaphore=semaphore or asyncio.Semaphore(1),
                sleep=sleep or no_sleep,
            )


# --- F1: STT vendor dispatch --------------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_slow_pre_dispatch_step_rechecks_before_the_vendor_request(w, now, soniox):
    w.check()  # mints the certificate
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    assert permit.source == 'certificate'
    w.reads.clear()
    calls = []

    def slow_then_revoked():
        if not calls:  # the first wait for the HTTP permit takes 6 s; privacy is revoked meanwhile
            now[0] += cert.PRECALL_MARGIN_SECONDS + 1
            revoke(w)

    with pytest.raises(privacy.BatchPrivacyBlocked):
        await run_soniox(permit, soniox_handler(calls), semaphore=SlowSemaphore(slow_then_revoked))
    assert calls == [], 'nothing reached the vendor'
    assert token_reads(w) >= 1 and permit.denied is not None
    assert cert.inflight('external') == 0


@pytest.mark.asyncio
async def test_a_slow_pre_dispatch_step_reads_one_token_and_sends_when_still_allowed(w, now, soniox):
    w.check()
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    w.reads.clear()
    calls = []
    waited = []

    def slow_once():
        if not waited:
            waited.append(1)
            now[0] += cert.PRECALL_MARGIN_SECONDS + 1

    words, _language = await run_soniox(permit, soniox_handler(calls), semaphore=SlowSemaphore(slow_once))
    assert words and ('POST', '/v1/files') in calls
    assert permit.rechecks == 1 and permit.source == 'certificate'
    assert w.reads == [TOKEN], 'a stale permit costs one token read at dispatch on a certificate hit'


@pytest.mark.asyncio
async def test_a_vendor_retry_after_a_pause_rechecks_and_a_revocation_stops_it(w, now, soniox):
    w.check()
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    calls = []

    async def pause(_seconds):
        now[0] += cert.PRECALL_MARGIN_SECONDS + 1  # the client's own backoff before its retry
        revoke(w)
        await asyncio.sleep(0)

    refused = count(cert.PRECALL_DISPATCH, 'stt_precall', 'refused')
    with pytest.raises(privacy.BatchPrivacyBlocked):
        await run_soniox(permit, soniox_handler(calls, first_upload_status=503), sleep=pause)
    assert calls == [('POST', '/v1/files')], 'the retry was never sent'
    assert count(cert.PRECALL_DISPATCH, 'stt_precall', 'refused') == refused + 1


def test_the_sync_stt_seam_carries_the_permit_into_its_event_loop(w, now, soniox):
    """provider_stt.transcribe runs the vendor call under asyncio.run; the scope must reach it."""
    w.check()
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    calls = []

    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(soniox_handler(calls))) as client:
            now[0] += cert.PRECALL_MARGIN_SECONDS + 1
            revoke(w)
            return await soniox_batch.transcribe_async(b'synthetic', 5, client=client, semaphore=asyncio.Semaphore(1))

    with pytest.raises(privacy.BatchPrivacyBlocked):
        with permit:
            asyncio.run(call())
    assert calls == []


# --- F1: summary model dispatch -------------------------------------------------------------------
def openai_client(handler, max_retries=1):
    from openai import OpenAI

    return OpenAI(
        api_key='synthetic-only-key',
        base_url='http://model.invalid/v1',
        max_retries=max_retries,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def model_handler(calls, on_first=None):
    def handler(request):
        calls.append((request.method, request.url.path))
        if len(calls) == 1:
            if on_first:
                on_first()
            return httpx.Response(500, headers={'retry-after-ms': '1'}, json={'error': {'message': 'synthetic'}})
        return httpx.Response(
            200,
            json={
                'id': 'c',
                'object': 'chat.completion',
                'created': 0,
                'model': 'm',
                'choices': [
                    {'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'summary'}}
                ],
            },
        )

    return handler


def summarize(client):
    return client.chat.completions.create(model='m', messages=[{'role': 'user', 'content': 'synthetic'}])


def test_a_model_sdk_retry_after_a_pause_rechecks_and_a_revocation_stops_it(w, now):
    w.check()
    permit = cert.authorize_precall(w.db, UID, ('source',), 'summary_precall')
    assert permit.source == 'certificate'
    calls = []

    def pause_and_revoke():
        now[0] += cert.PRECALL_MARGIN_SECONDS + 1
        revoke(w)

    with pytest.raises(privacy.BatchPrivacyBlocked):
        with permit:
            summarize(openai_client(model_handler(calls, pause_and_revoke)))
    assert len(calls) == 1, "the SDK's internal retry was never sent"


def test_a_model_sdk_retry_after_a_pause_rechecks_once_and_sends(w, now):
    w.check()
    permit = cert.authorize_precall(w.db, UID, ('source',), 'summary_precall')
    calls = []

    def pause():
        now[0] += cert.PRECALL_MARGIN_SECONDS + 1

    with permit:
        reply = summarize(openai_client(model_handler(calls, pause)))
    assert reply.choices[0].message.content == 'summary'
    assert len(calls) == 2 and permit.rechecks == 1


def test_a_swallowed_refusal_still_surfaces_when_the_scope_ends(w, now):
    w.check()
    permit = cert.authorize_precall(w.db, UID, ('source',), 'summary_precall')
    calls = []
    with pytest.raises(privacy.BatchPrivacyBlocked):
        with permit:
            now[0] += cert.PRECALL_MARGIN_SECONDS + 1
            revoke(w)
            try:
                summarize(openai_client(model_handler(calls), max_retries=0))
            except Exception:
                pass  # a caller that falls back on any model error
    assert calls == []


def test_cleanup_deletes_are_never_held_back(w, now):
    w.check()
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    calls = []
    revoke(w)
    now[0] += cert.PRECALL_MARGIN_SECONDS + 1
    with pytest.raises(privacy.BatchPrivacyBlocked):
        with permit:
            with httpx.Client(
                transport=httpx.MockTransport(lambda r: calls.append(r.method) or httpx.Response(204))
            ) as c:
                c.delete('http://vendor.invalid/v1/files/x')
                c.post('http://vendor.invalid/v1/files')
    assert calls == ['DELETE']


def test_requests_outside_a_permit_scope_are_untouched(w, now):
    cert._install_dispatch_hook()
    calls = []
    with httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r.method) or httpx.Response(200))) as c:
        c.post('http://vendor.invalid/v1/files')
    assert calls == ['POST'] and w.reads == []


# --- shadow observes only -----------------------------------------------------------------------
def provider_sequence(w, monkeypatch, now, mode):
    """A pre-call, a slow first wait, a vendor retry and a model retry, with a revocation midway."""
    monkeypatch.setenv('BPP_CERT_MODE', mode)
    calls = []

    def slow_then_revoked():
        if ('POST', '/v1/files') not in calls:
            now[0] += cert.PRECALL_MARGIN_SECONDS + 1
            revoke(w)

    async def pause(_seconds):
        now[0] += cert.PRECALL_MARGIN_SECONDS + 1
        await asyncio.sleep(0)

    w.db.rows[TOMBSTONE] = {}  # the live walk already refuses at the pre-call
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    stt = asyncio.run(
        run_soniox(
            permit,
            soniox_handler(calls, first_upload_status=503),
            semaphore=SlowSemaphore(slow_then_revoked),
            sleep=pause,
        )
    )
    summary = cert.authorize_precall(w.db, UID, ('source',), 'summary_precall')
    with summary:
        reply = summarize(openai_client(model_handler(calls, lambda: now.__setitem__(0, now[0] + 6))))
    return calls, stt[1], reply.choices[0].message.content, permit, summary


def test_shadow_and_off_give_identical_provider_call_sequences(w, now, soniox, monkeypatch):
    w.check()
    off = provider_sequence(w, monkeypatch, now, 'off')
    w.db.rows.pop(TOMBSTONE, None)
    w.db.rows[TOKEN] = {**w.db.rows[TOKEN], 'memo_token': 'a' * 32}
    before = {
        (site, point, outcome): count(cert.PRECALL_OBSERVED, site, point, outcome)
        for site in ('stt_precall', 'summary_precall')
        for point in cert.OBSERVED_POINTS
        for outcome in cert.OBSERVED_OUTCOMES
    }
    shadow = provider_sequence(w, monkeypatch, now, 'shadow')
    assert off[:3] == shadow[:3], 'same requests, same order, same results'
    assert off[3].source == 'off' and shadow[3].source == 'shadow' and not shadow[3].enforce
    assert shadow[3].denied is None and shadow[3].rechecks >= 1, 'shadow re-observed at dispatch'
    would_deny = {
        key: count(cert.PRECALL_OBSERVED, *key) - value for key, value in before.items() if key[2] == 'would_deny'
    }
    assert would_deny[('stt_precall', 'precall', 'would_deny')] == 1
    assert would_deny[('stt_precall', 'dispatch', 'would_deny')] >= 1
    assert would_deny[('summary_precall', 'precall', 'would_deny')] == 1


def test_shadow_never_raises_even_when_authority_is_unreadable(w, now, monkeypatch):
    from google.api_core import exceptions as google_errors

    from database import privacy_check_metrics as metrics

    monkeypatch.setenv('BPP_CERT_MODE', 'shadow')

    def broken(*args, **kwargs):
        raise google_errors.ServiceUnavailable('synthetic outage')

    monkeypatch.setattr(metrics, 'read_snapshot', broken)
    unavailable = count(cert.PRECALL_OBSERVED, 'summary_precall', 'precall', 'unavailable')
    with cert.authorize_precall(w.db, UID, ('source',), 'summary_precall') as permit:
        assert permit.source == 'shadow'
    assert count(cert.PRECALL_OBSERVED, 'summary_precall', 'precall', 'unavailable') == unavailable + 1


def test_outside_the_serving_cohort_on_only_observes(w, now, monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({'bpp_shared_owner_cache': 0}))
    w.db.rows[TOMBSTONE] = {}
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    assert permit.source == 'shadow' and not permit.enforce


# --- the 1 % serving sample reaches the live comparator ------------------------------------------
def test_an_accepted_certificate_in_the_serving_sample_is_compared_live(w, monkeypatch):
    w.check()  # mint while serving
    monkeypatch.setattr(cert, 'parallel_sample', lambda _uid: True)
    assert cert.owner_mode(UID) == 'sample'
    for site in ('stt_precall', 'summary_precall'):
        hits = count(cert.HITS, site, 'sample')
        agree = count(cert.DECISIONS, site, 'sample', 'agree')
        w.reads.clear()
        permit = cert.authorize_precall(w.db, UID, ('source',), site)
        assert permit.source == 'live' and w.walked(), 'the sample keeps walking live'
        assert count(cert.HITS, site, 'sample') == hits + 1, 'the certificate was accepted as a candidate'
        assert count(cert.DECISIONS, site, 'sample', 'agree') == agree + 1
    # An unfenced change the certificate cannot see: the sampled comparison counts the unsafe allow.
    w.db.rows[TOMBSTONE] = {}
    unsafe = count(cert.DECISIONS, 'summary_precall', 'sample', 'cert_allow_full_deny')
    with pytest.raises(privacy.BatchPrivacyBlocked):
        cert.authorize_precall(w.db, UID, ('source',), 'summary_precall')
    assert count(cert.DECISIONS, 'summary_precall', 'sample', 'cert_allow_full_deny') == unsafe + 1


def test_an_accepted_certificate_in_the_serving_sample_is_compared_at_a_transactional_site(w, monkeypatch):
    w.check()
    monkeypatch.setattr(cert, 'parallel_sample', lambda _uid: True)
    w.db.rows[TOMBSTONE] = {}
    unsafe = count(cert.DECISIONS, 'store_post_intake', 'sample', 'cert_allow_full_deny')
    w.reads.clear()
    with pytest.raises(privacy.BatchPrivacyBlocked):
        w.check()
    assert TOMBSTONE in w.reads, 'the live walk decided'
    assert count(cert.DECISIONS, 'store_post_intake', 'sample', 'cert_allow_full_deny') == unsafe + 1


# --- drain: a timed-out call cannot publish later ---------------------------------------------------
def test_late_vendor_result_cannot_publish_under_the_freeze_or_after_the_edit(w, now):
    """The caller timed out and its worker exited; the late result is published only by the
    transactional store write (store_post_intake), which accepts no certificate while frozen
    or under a new epoch value, walks live and refuses after the edit."""
    w.check()
    release = threading.Event()
    future = None
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        with pytest.raises(concurrent.futures.TimeoutError):
            with cert.authorize_precall(w.db, UID, ('source',), 'stt_precall') as permit:
                assert permit.source == 'certificate'
                future = pool.submit(lambda: release.wait(5) and 'late words')
                permit.track(future)
                future.result(timeout=0.01)
        release.set()
        assert future is not None and future.result(timeout=5) == 'late words'
    assert cert.inflight('external') == 0, 'the local worker exited: nothing left to drain'
    # Unfenced edit without a freeze: the certificate would still serve the publication.
    w.db.rows[TOMBSTONE] = {}
    w.reads.clear()
    w.check()
    assert not w.walked(), 'this is the hazard the freeze exists for'
    # Freeze (seq + 1, new value) and let this process's 60 s epoch cache lapse.
    w.db.rows[EPOCH] = {'value': 'f' * 32, 'seq': 2, 'frozen': True}
    now[0] += cert.EPOCH_CACHE_SECONDS + 1
    hits = count(cert.HITS, 'store_post_intake', 'on')
    w.reads.clear()
    with pytest.raises(privacy.BatchPrivacyBlocked):
        w.check()  # the late result's content write during the freeze, after the edit
    assert TOMBSTONE in w.reads and count(cert.HITS, 'store_post_intake', 'on') == hits
    # Unfreeze (seq + 2, new value): the old certificate never serves again.
    w.db.rows[EPOCH] = {'value': 'u' * 32, 'seq': 3, 'frozen': False}
    now[0] += cert.EPOCH_CACHE_SECONDS + 1
    w.reads.clear()
    with pytest.raises(privacy.BatchPrivacyBlocked):
        w.check()
    assert TOMBSTONE in w.reads and count(cert.HITS, 'store_post_intake', 'on') == hits


# --- panel F3: a listed site that cannot evaluate is counted -----------------------------------------
def test_a_listed_site_that_exports_a_version_counts_ineligible(w):
    ineligible = count(cert.FALLBACKS, 'projection_session', 'ineligible')
    privacy.assert_batch_write_allowed(
        w.db, w.transaction(), UID, conversation_ids=['source'], live_version_out=[], cert_site='projection_session'
    )
    assert count(cert.FALLBACKS, 'projection_session', 'ineligible') == ineligible + 1
