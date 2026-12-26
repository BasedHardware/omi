"""SCA-3508 (c') Step 3 (Lead2's 12-05 BLOCK, drill E1): executor work stays covered past the scope.

The summary permit wraps process_conversation, which runs model calls through
``utils.executors.submit_with_context`` and stops waiting at the request
deadline. The worker keeps its model request open, so the external drain count
must stay held until the worker ends. A worker that inherited the permit and
dispatches after the scope ended must not bypass the check: an enforcing permit
rechecks (or refuses), an observing (shadow) permit records it and never reads.
"""

import ast
import contextvars
import importlib
import concurrent.futures
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import openai
import pytest

from database import batch_pipeline_privacy as privacy
from database import batch_privacy_cert as cert
from tests.unit.test_bpp_cert import EPOCH, UID, World, count
from tests.unit.test_bpp_cert_dispatch import model_handler, openai_client, revoke, summarize, token_reads
from utils import executor_marks, executors
from utils.other import request_deadline


@pytest.fixture(autouse=True)
def _bpp_shadow_not_expired(monkeypatch):
    """These tests exercise BPP_CERT_MODE=shadow itself, so they must not depend on the wall clock.

    config/shadow_expiry.py turns an expired shadow into off from its registry date
    (BPP_CERT_MODE: 2026-12-11), which turned main red at 00:00Z that day. The expiry
    behaviour keeps its own test (test_bpp_cert.py::test_expired_shadow_is_off).
    """
    from config import refactor_modes

    monkeypatch.setitem(refactor_modes.SHADOW_EXPIRES, 'BPP_CERT_MODE', '2999-01-01')


WAIT = 120  # seconds; generous for loaded CI hosts, never reached on the happy path


@pytest.fixture
def w(monkeypatch):
    world = World(monkeypatch)
    yield world
    world.redis.close()


@pytest.fixture
def now(monkeypatch):
    """The certificate module's monotonic clock only; executors and request deadlines keep the real one."""
    clock = [1000.0]
    monkeypatch.setattr(cert, 'time', SimpleNamespace(monotonic=lambda: clock[0], time=time.time))
    return clock


@pytest.fixture(scope='module', autouse=True)
def warm_model_sdk():
    """Pay one-time costs in setup, never in a test's call phase (the fast-unit CPU guard counts every thread).

    A failing ``submit_with_context`` worker late-binds the BYOK and provider-failure classifiers
    (``utils.executors``); imported first on a worker thread they cost about a second of CPU.
    """
    importlib.import_module('utils.llm.gateway_error_contract')
    importlib.import_module('utils.conversations.processing_retry')

    def call():  # one prior call in the handler's count, so the mock answers 200
        return summarize(openai_client(model_handler(['warm']), max_retries=0)).choices[0].message.content

    def failing_call():
        return summarize(openai_client(model_handler([]), max_retries=0))

    assert call() == 'summary'
    warm_pool = executors.MonitoredThreadPoolExecutor('bpp_cert_tracking_warm', max_workers=1)
    try:
        assert warm_pool.submit(call).result(WAIT) == 'summary'
        failed = executors.submit_with_context(warm_pool, failing_call)
        assert isinstance(failed.exception(WAIT), openai.InternalServerError)
    finally:
        warm_pool.shutdown(wait=True)  # its done callbacks (the failure log) finish here, in setup


@pytest.fixture
def pool():
    executor = executors.MonitoredThreadPoolExecutor('bpp_cert_tracking_test', max_workers=2)
    yield executor
    executor.shutdown(wait=True)


def summary_permit(w):
    w.check()  # mint while serving
    permit = cert.authorize_precall(w.db, UID, ('source',), 'summary_precall')
    assert permit.source == 'certificate' and permit.enforce
    return permit


def settled_inflight() -> int:
    """External holds after done callbacks ran: a Future wakes its waiters before it runs its callbacks."""
    deadline = time.monotonic() + WAIT
    while cert.inflight('external') and time.monotonic() < deadline:
        time.sleep(0.005)
    return cert.inflight('external')


def stall_past_deadline(future):
    token = request_deadline.set_request_deadline(0.5)
    try:
        request_deadline.future_result_within_request_deadline(future)
    finally:
        request_deadline.reset_request_deadline(token)


# --- E1: a deadline-exceeded caller leaves the hold to its worker -------------------------------------------
@pytest.mark.parametrize('submit', [executors.submit_with_context, executors.submit_with_context_retry])
def test_a_deadline_exceeded_caller_leaves_the_external_hold_until_the_worker_ends(w, pool, submit):
    permit = summary_permit(w)
    release = threading.Event()
    with pytest.raises(request_deadline.RequestDeadlineExceeded):
        with permit:
            future = submit(pool, lambda: release.wait(WAIT) and 'late summary')
            stall_past_deadline(future)
    assert not future.done()
    assert cert.inflight('external') == 1, 'the scope ended but the model request has not'
    release.set()
    assert future.result(timeout=WAIT) == 'late summary'
    assert settled_inflight() == 0, 'the worker ended: nothing left to drain'


def test_the_deadline_helpers_track_an_abandoned_call(w):
    permit = summary_permit(w)
    release = threading.Event()
    started = threading.Event()

    def model_call():
        started.set()
        release.wait(WAIT)

    token = request_deadline.set_request_deadline(0.5)
    try:
        with pytest.raises(request_deadline.RequestDeadlineExceeded):
            with permit:
                request_deadline.call_within_request_deadline(model_call)
    finally:
        request_deadline.reset_request_deadline(token)
    assert started.wait(WAIT)
    assert cert.inflight('external') == 1
    release.set()
    assert settled_inflight() == 0


def test_work_submitted_outside_a_scope_is_not_bound(w, pool):
    future = executors.submit_with_context(pool, cert._WORKER.get)
    assert future.result(timeout=WAIT) is None
    assert settled_inflight() == 0


def test_a_permit_tracked_after_its_future_finished_releases_at_once(w):
    permit = summary_permit(w)
    done: concurrent.futures.Future = concurrent.futures.Future()
    done.set_result(None)
    with permit:
        permit.track(done)
        assert cert.inflight('external') == 1
    assert settled_inflight() == 0


def test_executors_reach_the_certificate_module_without_importing_it(monkeypatch):
    source = Path(executors.__file__).read_text()
    imported = {
        alias.name if isinstance(node, ast.Import) else node.module or ''
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in getattr(node, 'names', [])
    }
    assert not any('batch_privacy_cert' in name for name in imported), 'no import cycle through executors'
    # A scope is running, so a reference executors kept to the module (not through sys.modules) would bind.
    token = cert._DISPATCH.set(SimpleNamespace())
    try:
        assert executors.bind_privacy_worker(contextvars.copy_context()) is not None, 'loaded: the scope binds'
        monkeypatch.delitem(sys.modules, 'database.batch_privacy_cert')
        assert executors.bind_privacy_worker(contextvars.copy_context()) is None
    finally:
        cert._DISPATCH.reset(token)


# --- after the scope: an enforcing permit never dispatches silently -----------------------------------------
def late_model_call(calls, started, release):
    """A postprocess task (goal extraction): sends its model request once the scope is gone."""

    def run():
        started.set()
        assert release.wait(WAIT)
        return summarize(openai_client(model_handler(calls), max_retries=0))

    return run


def run_after_close(w, pool, now, *, advance=0.0, revoked=False, submit=executors.submit_with_context):
    permit = summary_permit(w)
    calls, started, release = [], threading.Event(), threading.Event()
    with permit:
        future = submit(pool, late_model_call(calls, started, release))
        assert started.wait(WAIT)
    assert cert.inflight('external') == 1, 'the postprocess worker still counts'
    now[0] += advance
    if revoked:
        revoke(w)
    w.reads.clear()
    release.set()
    return permit, future, calls


def test_a_tracked_worker_inside_the_window_sends_under_its_counted_hold(w, pool, now):
    permit, future, calls = run_after_close(w, pool, now, advance=1.0)
    assert isinstance(future.exception(timeout=WAIT), openai.InternalServerError), 'sent: the mock answers 500'
    assert len(calls) == 1 and token_reads(w) == 0, 'a fresh, counted permit sends without reading'
    assert settled_inflight() == 0


def test_a_tracked_worker_past_the_window_rechecks_and_stays_counted(w, pool, now):
    rechecked = count(cert.PRECALL_DISPATCH, 'summary_precall', 'rechecked')
    permit, future, calls = run_after_close(w, pool, now, advance=cert.PRECALL_MARGIN_SECONDS + 1)
    assert isinstance(future.exception(timeout=WAIT), openai.InternalServerError), 'sent: the mock answers 500'
    assert len(calls) == 1 and permit.rechecks == 1
    assert count(cert.PRECALL_DISPATCH, 'summary_precall', 'rechecked') == rechecked + 1
    assert token_reads(w) == 1 and not w.walked(), 'a certificate recheck: one token read'
    assert settled_inflight() == 0, 'the renewed hold ended with the worker'


def test_a_tracked_worker_past_the_window_is_refused_after_a_revocation(w, pool, now):
    refused = count(cert.PRECALL_DISPATCH, 'summary_precall', 'refused')
    permit, future, calls = run_after_close(w, pool, now, advance=cert.PRECALL_MARGIN_SECONDS + 1, revoked=True)
    error = future.exception(timeout=WAIT)
    assert error is not None and not isinstance(error, openai.InternalServerError), 'refused before sending'
    assert calls == [], 'nothing reached the model'
    assert isinstance(permit.denied, privacy.BatchPrivacyBlocked)
    assert count(cert.PRECALL_DISPATCH, 'summary_precall', 'refused') == refused + 1
    assert settled_inflight() == 0


def test_the_retry_submitter_also_rechecks_after_close(w, pool, now):
    permit, future, calls = run_after_close(
        w, pool, now, advance=cert.PRECALL_MARGIN_SECONDS + 1, revoked=True, submit=executors.submit_with_context_retry
    )
    error = future.exception(timeout=WAIT)
    assert error is not None and not isinstance(error, openai.InternalServerError), 'refused before sending'
    assert calls == [] and isinstance(permit.denied, privacy.BatchPrivacyBlocked)
    assert settled_inflight() == 0


def untracked_late_call(w, permit, now, *, revoked):
    """A thread that copied the scope's context by hand: no executor future keeps a hold for it."""
    calls, release, outcome = [], threading.Event(), {}

    def run():
        release.wait(WAIT)
        try:
            outcome['reply'] = summarize(openai_client(model_handler(calls), max_retries=0))
        except Exception as error:
            outcome['error'] = error

    with permit:
        thread = threading.Thread(target=contextvars.copy_context().run, args=(run,))
        thread.start()
    assert settled_inflight() == 0, 'nothing tracked this thread'
    now[0] += 1.0  # still inside the 5 s window
    if revoked:
        revoke(w)
    w.reads.clear()
    release.set()
    thread.join(WAIT)
    assert not thread.is_alive()
    return calls, outcome


def test_an_untracked_dispatch_after_close_walks_live_inside_the_window(w, now):
    permit = summary_permit(w)
    fallbacks = count(cert.FALLBACKS, 'summary_precall', 'scope_ended')
    calls, outcome = untracked_late_call(w, permit, now, revoked=False)
    assert len(calls) == 1 and isinstance(outcome.get('error'), openai.InternalServerError)  # sent; mock 500
    assert w.walked(), 'cached authority nobody counts is never used: it walked live'
    assert permit.source == 'live' and count(cert.FALLBACKS, 'summary_precall', 'scope_ended') == fallbacks + 1
    assert settled_inflight() == 0, 'a live walk holds nothing'


def test_an_untracked_dispatch_after_close_is_refused_when_the_live_walk_refuses(w, now):
    permit = summary_permit(w)
    calls, outcome = untracked_late_call(w, permit, now, revoked=True)
    assert calls == [] and 'error' in outcome, 'the late request was never sent'
    assert isinstance(permit.denied, privacy.BatchPrivacyBlocked)
    assert settled_inflight() == 0


# --- shadow stays observe-only ---------------------------------------------------------------------------
def test_shadow_after_close_records_the_dispatch_and_never_reads_or_blocks(w, pool, now, monkeypatch):
    w.check()
    monkeypatch.setenv('BPP_CERT_MODE', 'shadow')
    permit = cert.authorize_precall(w.db, UID, ('source',), 'summary_precall')
    assert permit.source == 'shadow' and not permit.enforce
    after_close = count(cert.PRECALL_DISPATCH, 'summary_precall', 'after_close')
    calls, started, release = [], threading.Event(), threading.Event()
    with permit:
        future = executors.submit_with_context(pool, late_model_call(calls, started, release))
        assert started.wait(WAIT)
    assert settled_inflight() == 0, 'shadow holds nothing'
    now[0] += cert.PRECALL_MARGIN_SECONDS + 1
    revoke(w)
    w.reads.clear()
    release.set()
    assert isinstance(future.exception(timeout=WAIT), openai.InternalServerError), 'shadow never blocks: sent'
    assert len(calls) == 1 and w.reads == [], 'shadow never reads after its scope'
    assert permit.denied is None and permit.rechecks == 0
    assert count(cert.PRECALL_DISPATCH, 'summary_precall', 'after_close') == after_close + 1


# --- F1: close() ends the holds atomically with track() ---------------------------------------------------
def test_close_ends_its_holds_under_the_permit_lock(w):
    permit = summary_permit(w)
    hold = permit.hold
    assert hold is not None
    owned = []
    original = hold.close

    def close():
        owned.append(permit._lock._is_owned())
        original()

    hold.close = close
    with permit:
        pass
    assert owned == [True], 'a hold released outside the permit lock lets a racing track() miss it'
    assert settled_inflight() == 0


def test_a_track_racing_close_is_counted_or_sees_the_scope_closed(w):
    """A track() that starts while close() is ending the holds waits for it, then finds the scope closed."""
    permit = summary_permit(w)
    hold = permit.hold
    assert hold is not None
    future: concurrent.futures.Future = concurrent.futures.Future()
    racer = threading.Thread(target=permit.track, args=(future,))
    original = hold.close
    blocked = []

    def close():
        original()  # the hold is released here, before close() returns
        racer.start()
        racer.join(0.2)
        blocked.append(racer.is_alive())

    hold.close = close
    with permit:
        pass
    racer.join(WAIT)
    assert blocked == [True], 'track() ran inside close(): it could see a released hold for an open scope'
    assert permit._closed and not hold.open and cert.inflight('external') == 0
    worker = cert._Worker(permit)
    worker.future = future
    ctx = contextvars.copy_context()
    ctx.run(cert._WORKER.set, worker)
    assert not ctx.run(permit._covered), 'uncounted after close: its dispatch walks live'
    future.set_result(None)


def test_a_track_before_close_keeps_the_hold_until_its_future_ends(w):
    permit = summary_permit(w)
    future: concurrent.futures.Future = concurrent.futures.Future()
    with permit:
        permit.track(future)
    assert cert.inflight('external') == 1
    future.set_result(None)
    assert settled_inflight() == 0


# --- F4: provider work keeps the drain count; a non-provider tail never does ------------------------------
def external_gauge() -> float:
    """This process's exported ``bpp_cert_inflight{kind="external"}``, summed over seqs."""
    return sum(
        sample.value
        for metric in cert.INFLIGHT.collect()
        for sample in metric.samples
        if sample.labels.get('kind') == 'external' and sample.labels.get('pod') == cert.process_labels()[2]
    )


def test_a_timed_out_caller_keeps_the_exported_external_count_until_the_provider_call_ends(w, pool):
    permit = summary_permit(w)
    calls, started, release = [], threading.Event(), threading.Event()
    with pytest.raises(request_deadline.RequestDeadlineExceeded):
        with permit:
            future = executors.submit_with_context(pool, late_model_call(calls, started, release))
            assert started.wait(WAIT)
            stall_past_deadline(future)
    assert not future.done() and external_gauge() == 1, 'the caller timed out; the provider call is still open'
    release.set()
    future.exception(timeout=WAIT)
    assert settled_inflight() == 0 and external_gauge() == 0


def test_model_postprocess_work_is_never_marked_as_a_non_provider_tail():
    """Only exports that never call a model opt out of the hold; goal, memory, task and vector work keep it."""
    source = Path(executors.__file__).parent / 'conversations' / 'process_conversation.py'
    tree = ast.parse(source.read_text())
    marked = [
        ast.unparse(arg)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'no_provider_call'
        for arg in node.args
    ]
    decorated = [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any('no_provider_call' in ast.unparse(d) for d in node.decorator_list)
    ]
    assert set(marked) | set(decorated) == {'_run_auto_sync', '_run_webhook'}
    submitted = {
        ast.unparse(node.args[1])
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'submit_with_context'
    }
    # This helper takes the work first and hands it to submit_with_context under its parameter name.
    assert 'effect' in submitted
    submitted |= {
        ast.unparse(node.args[0])
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'submit_when_permanent'
    }
    for model_work in ('update_goal_progress', 'save_structured_vector', '_save_action_items'):
        assert model_work in submitted, f'{model_work} is still submitted unmarked, so it keeps the hold'


def unheld_tail(calls, started, release):
    """A marked export (task sync, webhook) still running long after the scope; it may send anyway."""

    @executor_marks.no_provider_call
    def run():
        started.set()
        assert release.wait(WAIT)
        return summarize(openai_client(model_handler(calls), max_retries=0))

    return run


@pytest.mark.parametrize('submit', [executors.submit_with_context, executors.submit_with_context_retry])
def test_a_non_provider_tail_past_the_drain_cap_holds_no_external_count(w, pool, now, submit):
    permit = summary_permit(w)
    calls, started, release = [], threading.Event(), threading.Event()
    with permit:
        future = submit(pool, unheld_tail(calls, started, release))
        assert started.wait(WAIT)
        assert cert.inflight('external') == 1, 'only the open scope counts'
    now[0] += 121.0  # past the epoch script's 120 s external drain cap
    assert not future.done()
    assert cert.inflight('external') == 0 and external_gauge() == 0, 'the tail never holds the drain'
    unheld = count(cert.FALLBACKS, 'summary_precall', 'unheld')
    w.reads.clear()
    release.set()
    assert isinstance(future.exception(timeout=WAIT), openai.InternalServerError), 'sent after a live walk; mock 500'
    assert len(calls) == 1 and w.walked(), 'nothing counts it, so it never sends under cached authority'
    assert count(cert.FALLBACKS, 'summary_precall', 'unheld') == unheld + 1
    assert settled_inflight() == 0


def test_a_non_provider_tail_that_dispatches_is_refused_when_the_live_walk_refuses(w, pool, now):
    permit = summary_permit(w)
    calls, started, release = [], threading.Event(), threading.Event()
    with permit:
        future = executors.submit_with_context(pool, unheld_tail(calls, started, release))
        assert started.wait(WAIT)
    now[0] += 121.0
    revoke(w)
    release.set()
    error = future.exception(timeout=WAIT)
    assert error is not None and not isinstance(error, openai.InternalServerError), 'refused before sending'
    assert calls == [] and isinstance(permit.denied, privacy.BatchPrivacyBlocked)
    assert settled_inflight() == 0


def test_a_non_provider_task_walks_live_even_while_the_scope_is_open(w, pool, now):
    """The scope's hold ends with the scope, so it never covers a request from a task that outlives it."""
    permit = summary_permit(w)
    calls, started, release = [], threading.Event(), threading.Event()
    with permit:
        future = executors.submit_with_context(pool, unheld_tail(calls, started, release))
        assert started.wait(WAIT)
        now[0] += 1.0  # inside the 5 s window: a held worker would send without reading
        w.reads.clear()
        release.set()
        assert isinstance(future.exception(timeout=WAIT), openai.InternalServerError)
        assert len(calls) == 1 and w.walked()
    assert settled_inflight() == 0


def test_a_non_provider_task_under_a_shadow_permit_never_reads(w, pool, now, monkeypatch):
    w.check()
    monkeypatch.setenv('BPP_CERT_MODE', 'shadow')
    permit = cert.authorize_precall(w.db, UID, ('source',), 'summary_precall')
    calls, started, release = [], threading.Event(), threading.Event()
    with permit:
        future = executors.submit_with_context(pool, unheld_tail(calls, started, release))
        assert started.wait(WAIT)
        w.reads.clear()
        release.set()
        assert isinstance(future.exception(timeout=WAIT), openai.InternalServerError)
    assert len(calls) == 1 and w.reads == [] and permit.rechecks == 0
    assert settled_inflight() == 0


# --- F1 (#28023 panel): per-request external hold & frozen-epoch refusal for unheld exports --------------
def test_a_non_provider_tail_holds_external_count_only_while_its_http_request_is_in_flight(w, pool, now):
    """Queued export holds 0; actual outbound HTTP holds 1 until response handling ends (every send)."""
    import httpx

    permit = summary_permit(w)
    started, release_start = threading.Event(), threading.Event()
    in_flight, release_http = threading.Event(), threading.Event()
    seen_inflight: list[int] = []

    def transport_handler(request: httpx.Request) -> httpx.Response:
        seen_inflight.append(cert.inflight('external'))
        in_flight.set()
        assert release_http.wait(WAIT)
        return httpx.Response(200, json={'ok': True})

    @executor_marks.no_provider_call
    def export_twice():
        started.set()
        assert release_start.wait(WAIT)
        with httpx.Client(transport=httpx.MockTransport(transport_handler)) as client:
            assert client.post('https://example.test/export-1').status_code == 200
            # Second request inside the 5 s window still acquires its own per-request hold.
            assert client.post('https://example.test/export-2').status_code == 200

    with permit:
        future = executors.submit_with_context(pool, export_twice)
        assert started.wait(WAIT)
    assert cert.inflight('external') == 0 and external_gauge() == 0, 'queued export holds nothing'
    release_start.set()
    assert in_flight.wait(WAIT)
    assert cert.inflight('external') == 1 and external_gauge() == 1, 'in-flight HTTP request is held'
    release_http.set()
    future.result(WAIT)
    assert seen_inflight == [1, 1], 'both outbound requests were held while in flight'
    assert settled_inflight() == 0 and external_gauge() == 0


def test_a_non_provider_tail_refuses_to_dispatch_while_the_global_epoch_is_frozen(w, pool, now):
    """Queued export waking during a global epoch freeze is refused before sending a single byte."""
    import httpx

    permit = summary_permit(w)
    started, release = threading.Event(), threading.Event()
    sent: list[str] = []

    @executor_marks.no_provider_call
    def export_once():
        started.set()
        assert release.wait(WAIT)
        with httpx.Client(
            transport=httpx.MockTransport(lambda req: (sent.append(str(req.url)), httpx.Response(200))[1])
        ) as client:
            return client.post('https://example.test/export')

    with permit:
        future = executors.submit_with_context(pool, export_once)
        assert started.wait(WAIT)
    try:
        assert cert.inflight('external') == 0
        # Freeze the global epoch (advancing seq, as bpp_cert_epoch.py freeze does) and expire cache TTL.
        w.db.rows[EPOCH] = {'value': 'f' * 32, 'seq': 2, 'frozen': True}
        now[0] += cert.EPOCH_CACHE_SECONDS + 1
    finally:
        release.set()
    error = future.exception(timeout=WAIT)
    assert isinstance(error, privacy.BatchPrivacyBlocked), f'expected BatchPrivacyBlocked, got {error!r}'
    assert sent == [], 'frozen epoch must refuse the export before sending'
    assert settled_inflight() == 0


# --- F3 (#28023 panel): dev webhook privacy refusal never retries, DLQs, or books a delivery failure ----
def test_dev_webhook_privacy_refusal_never_retries_dlqs_or_records_failure(monkeypatch):
    import asyncio
    from unittest.mock import MagicMock
    import utils.webhooks as webhooks

    monkeypatch.setattr(webhooks.transcript_delivery, 'allowed', lambda *_: True)
    monkeypatch.setattr(webhooks.transcript_delivery, 'account_allowed', lambda *_: True)
    monkeypatch.setattr(webhooks, 'deleted_ids', lambda uid, ids: set())
    dlq_calls: list[dict] = []
    failure_calls: list[tuple] = []
    post_attempts: list[str] = []

    class FakeClient:
        async def post(self, url, **kwargs):
            post_attempts.append(url)
            raise privacy.BatchPrivacyBlocked('conversation_deleted')

    class FakeBreaker:
        def __init__(self):
            self.failures = 0
            self.released = 0

        def release_unused_probe(self):
            self.released += 1

        def allow_request(self):
            return True

        def record_failure(self):
            self.failures += 1

    breaker = FakeBreaker()
    monkeypatch.setattr(
        webhooks,
        'safe_request_targets',
        lambda _url: [
            ('https://93.184.216.34/hook', {'headers': {'Host': 'example.test'}, 'extensions': {}}),
            ('https://93.184.216.35/hook', {'headers': {'Host': 'example.test'}, 'extensions': {}}),
        ],
    )
    monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: FakeClient())
    monkeypatch.setattr(webhooks, 'enqueue_dev_webhook_dlq', lambda **kw: dlq_calls.append(kw))
    monkeypatch.setattr(webhooks, 'user_webhook_status_db', lambda _uid, _t: True)
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', lambda _uid, _t: 'https://example.test/hook')
    monkeypatch.setattr(webhooks, 'get_webhook_circuit_breaker', lambda _url: breaker)
    monkeypatch.setattr(webhooks, 'record_dev_webhook_failure', lambda *a, **kw: failure_calls.append(a) or False)
    monkeypatch.setattr(
        webhooks, '_build_conversation_webhook_payload_sync', lambda _uid, _m: {'id': 'c1', 'secret': 'text'}
    )

    with pytest.raises(privacy.BatchPrivacyBlocked):
        asyncio.run(
            webhooks._post_dev_webhook(
                'memory_created_webhook',
                'https://example.test/hook',
                retry_delays=(0.01, 0.01),
                json={'id': 'c1'},
                headers={'Content-Type': 'application/json'},
                dlq_uid='u1',
            )
        )
    assert len(post_attempts) == 1, 'must not retry across pinned addresses or retry schedule on privacy refusal'
    assert dlq_calls == [], 'refused conversation payload must never be written to the dev-webhook DLQ'

    post_attempts.clear()
    asyncio.run(webhooks.conversation_created_webhook('u1', MagicMock(id='c1', is_locked=False, client_platform=None)))
    assert len(post_attempts) == 1
    assert dlq_calls == []
    assert breaker.released == 1
    assert failure_calls == [] and breaker.failures == 0, 'privacy refusal must not penalize webhook health'


# --- Lead2 #28023 BLOCK regressions: async cancellation & epoch rotation during live walk ---------------
def test_async_cancellation_during_unheld_live_walk_never_strands_an_external_hold(w, now, monkeypatch):
    """Cancelling an async export while its live walk runs in db_executor must not send or strand a hold."""
    import asyncio
    import httpx

    permit = summary_permit(w)
    walk_entered, release_walk = threading.Event(), threading.Event()
    walk_finished = threading.Event()
    sent: list[str] = []
    real_assert = privacy.assert_batch_write_allowed

    def slow_assert(*args, **kwargs):
        walk_entered.set()
        assert release_walk.wait(WAIT)
        try:
            return real_assert(*args, **kwargs)
        finally:
            walk_finished.set()

    monkeypatch.setattr(privacy, 'assert_batch_write_allowed', slow_assert)

    async def run():
        with permit:
            worker_ctx = contextvars.copy_context()
            cert.bind_worker(worker_ctx, hold=False)

        async def do_post():
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda req: (sent.append(str(req.url)), httpx.Response(200))[1])
            ) as client:
                await client.post('https://example.test/webhook')

        task = asyncio.create_task(do_post(), context=worker_ctx)
        # Wait until the db_executor worker has entered the live walk, then cancel the coroutine.
        while not walk_entered.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # Release the blocked db_executor live walk and wait for it to finish cleanly.
        release_walk.set()
        assert await asyncio.to_thread(walk_finished.wait, WAIT)
        # Give the executor wrapper a brief moment to execute its cancel_lock cleanup after real_assert.
        for _ in range(50):
            if cert.inflight('external') == 0:
                break
            await asyncio.sleep(0.01)

    try:
        asyncio.run(run())
    finally:
        release_walk.set()
    assert sent == [], 'cancelled export must never send'
    assert settled_inflight() == 0 and external_gauge() == 0, 'cancelled live walk must never strand an external hold'


def test_epoch_rotation_during_unheld_live_walk_revalidates_or_refuses(w, pool, now, monkeypatch):
    """An epoch rotation during the live walk acquires a hold on the new seq; an unreadable epoch refuses."""
    import httpx

    # Subcase 1: usable epoch rotates from seq=1 to seq=2 during the live walk -> counted under seq=2.
    permit = summary_permit(w)
    seen_seqs: list[tuple[int, int]] = []
    real_assert = privacy.assert_batch_write_allowed

    def rotate_during_walk(*args, **kwargs):
        w.db.rows[EPOCH] = {'value': 'f' * 32, 'seq': 2, 'frozen': False}
        now[0] += cert.EPOCH_CACHE_SECONDS + 1
        return real_assert(*args, **kwargs)

    monkeypatch.setattr(privacy, 'assert_batch_write_allowed', rotate_during_walk)

    def handler(request: httpx.Request) -> httpx.Response:
        total = cert.inflight('external')
        with cert._epoch_lock:
            seq2 = cert._inflight.get(('external', 2), 0)
        seen_seqs.append((total, seq2))
        return httpx.Response(200)

    started1, release1 = threading.Event(), threading.Event()

    @executor_marks.no_provider_call
    def export_once():
        started1.set()
        assert release1.wait(WAIT)
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            return client.post('https://example.test/export')

    with permit:
        future = executors.submit_with_context(pool, export_once)
        assert started1.wait(WAIT)
    release1.set()
    assert future.result(WAIT).status_code == 200
    assert seen_seqs == [(1, 1)], f'expected active external hold on rotated seq=2, got {seen_seqs}'
    assert settled_inflight() == 0


def test_epoch_unreadable_during_unheld_live_walk_refuses_before_sending(w, pool, now, monkeypatch):
    """If the epoch expires and becomes unreadable during the live walk, refuse rather than send uncounted."""
    import httpx

    sent: list[str] = []
    permit2 = summary_permit(w)
    started2, release2 = threading.Event(), threading.Event()
    real_assert = privacy.assert_batch_write_allowed

    def break_epoch_during_walk(*args, **kwargs):
        w.epoch_error = True
        now[0] += cert.EPOCH_CACHE_SECONDS + 1
        return real_assert(*args, **kwargs)

    monkeypatch.setattr(privacy, 'assert_batch_write_allowed', break_epoch_during_walk)

    @executor_marks.no_provider_call
    def export_unreadable():
        started2.set()
        assert release2.wait(WAIT)
        with httpx.Client(
            transport=httpx.MockTransport(lambda req: (sent.append(str(req.url)), httpx.Response(200))[1])
        ) as client:
            return client.post('https://example.test/export')

    with permit2:
        future2 = executors.submit_with_context(pool, export_unreadable)
        assert started2.wait(WAIT)
    release2.set()
    err = future2.exception(timeout=WAIT)
    assert isinstance(err, privacy.BatchPrivacyBlocked), f'expected BatchPrivacyBlocked, got {err!r}'
    assert sent == [], 'must refuse rather than send uncounted when epoch cannot be acquired'
    assert settled_inflight() == 0


def test_epoch_already_unreadable_before_unheld_live_walk_refuses_before_sending(w, pool, now):
    """If the epoch is already unreadable before the live walk starts, refuse fail-closed with 0 sends."""
    import httpx

    sent: list[str] = []
    permit = summary_permit(w)
    started, release = threading.Event(), threading.Event()

    @executor_marks.no_provider_call
    def export_once():
        started.set()
        assert release.wait(WAIT)
        with httpx.Client(
            transport=httpx.MockTransport(lambda req: (sent.append(str(req.url)), httpx.Response(200))[1])
        ) as client:
            return client.post('https://example.test/export')

    with permit:
        future = executors.submit_with_context(pool, export_once)
        assert started.wait(WAIT)
    try:
        # Epoch becomes unreadable before the unheld dispatch even begins its live walk.
        w.epoch_error = True
        now[0] += cert.EPOCH_CACHE_SECONDS + 1
    finally:
        release.set()
    err = future.exception(timeout=WAIT)
    assert isinstance(err, privacy.BatchPrivacyBlocked), f'expected BatchPrivacyBlocked, got {err!r}'
    assert sent == [], 'already-unreadable epoch must refuse before sending'
    assert settled_inflight() == 0


def test_an_untracked_post_close_context_holds_external_count_on_every_send(w, now):
    """Every send from an untracked post-close context takes the per-request hold path, even within 5 s."""
    import httpx

    permit = summary_permit(w)
    seen_inflight: list[int] = []
    with permit:
        copied = contextvars.copy_context()
    assert cert.inflight('external') == 0 and external_gauge() == 0

    def handler(request: httpx.Request) -> httpx.Response:
        seen_inflight.append(cert.inflight('external'))
        return httpx.Response(200)

    def send_twice():
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            assert client.post('https://example.test/first').status_code == 200
            # Advance only 1 s (still inside the 5 s window after the first live transition).
            now[0] += 1.0
            assert client.post('https://example.test/second').status_code == 200

    copied.run(send_twice)
    assert seen_inflight == [1, 1], f'both untracked post-close sends must hold external count, got {seen_inflight}'
    assert permit.rechecks == 2, 'second send must not skip recheck on fresh live source'
    assert settled_inflight() == 0 and external_gauge() == 0
