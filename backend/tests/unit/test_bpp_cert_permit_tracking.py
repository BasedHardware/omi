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
import concurrent.futures
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from database import batch_pipeline_privacy as privacy
from database import batch_privacy_cert as cert
from tests.unit.test_bpp_cert import UID, World, count
from tests.unit.test_bpp_cert_dispatch import model_handler, openai_client, revoke, summarize, token_reads
from utils import executors
from utils.other import request_deadline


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


def stall_past_deadline(future):
    token = request_deadline.set_request_deadline(0.02)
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
            future = submit(pool, lambda: release.wait(5) and 'late summary')
            stall_past_deadline(future)
    assert not future.done()
    assert cert.inflight('external') == 1, 'the scope ended but the model request has not'
    release.set()
    assert future.result(timeout=5) == 'late summary'
    assert cert.inflight('external') == 0, 'the worker ended: nothing left to drain'


def test_the_deadline_helpers_track_an_abandoned_call(w):
    permit = summary_permit(w)
    release = threading.Event()
    started = threading.Event()

    def model_call():
        started.set()
        release.wait(5)

    token = request_deadline.set_request_deadline(0.05)
    try:
        with pytest.raises(request_deadline.RequestDeadlineExceeded):
            with permit:
                request_deadline.call_within_request_deadline(model_call)
    finally:
        request_deadline.reset_request_deadline(token)
    assert started.wait(5)
    assert cert.inflight('external') == 1
    release.set()
    for _ in range(500):
        if cert.inflight('external') == 0:
            break
        time.sleep(0.01)
    assert cert.inflight('external') == 0


def test_work_submitted_outside_a_scope_is_not_bound(w, pool):
    future = executors.submit_with_context(pool, cert._WORKER.get)
    assert future.result(timeout=5) is None
    cert.track_current(future)  # no scope: nothing to keep
    assert cert.inflight('external') == 0


def test_track_current_keeps_the_running_permit(w, pool):
    permit = summary_permit(w)
    release = threading.Event()
    with permit:
        future = pool.submit(release.wait, 5)
        cert.track_current(future)
    assert cert.inflight('external') == 1
    release.set()
    future.result(timeout=5)
    assert cert.inflight('external') == 0


def test_a_permit_tracked_after_its_future_finished_releases_at_once(w):
    permit = summary_permit(w)
    done: concurrent.futures.Future = concurrent.futures.Future()
    done.set_result(None)
    with permit:
        permit.track(done)
        assert cert.inflight('external') == 1
    assert cert.inflight('external') == 0


def test_executors_reach_the_certificate_module_without_importing_it(monkeypatch):
    source = Path(executors.__file__).read_text()
    imported = {
        alias.name if isinstance(node, ast.Import) else node.module or ''
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in getattr(node, 'names', [])
    }
    assert not any('batch_privacy_cert' in name for name in imported), 'no import cycle through executors'
    monkeypatch.delitem(sys.modules, 'database.batch_privacy_cert')
    assert executors.bind_privacy_worker(contextvars.copy_context()) is None


# --- after the scope: an enforcing permit never dispatches silently -----------------------------------------
def late_model_call(calls, started, release):
    """A postprocess task (goal extraction): sends its model request once the scope is gone."""

    def run():
        started.set()
        assert release.wait(5)
        return summarize(openai_client(model_handler(calls), max_retries=0))

    return run


def run_after_close(w, pool, now, *, advance=0.0, revoked=False, submit=executors.submit_with_context):
    permit = summary_permit(w)
    calls, started, release = [], threading.Event(), threading.Event()
    with permit:
        future = submit(pool, late_model_call(calls, started, release))
        assert started.wait(5)
    assert cert.inflight('external') == 1, 'the postprocess worker still counts'
    now[0] += advance
    if revoked:
        revoke(w)
    w.reads.clear()
    release.set()
    return permit, future, calls


def test_a_tracked_worker_inside_the_window_sends_under_its_counted_hold(w, pool, now):
    permit, future, calls = run_after_close(w, pool, now, advance=1.0)
    with pytest.raises(Exception):  # the mock model answers 500 first; the request itself was sent
        future.result(timeout=5)
    assert len(calls) == 1 and token_reads(w) == 0, 'a fresh, counted permit sends without reading'
    assert cert.inflight('external') == 0


def test_a_tracked_worker_past_the_window_rechecks_and_stays_counted(w, pool, now):
    rechecked = count(cert.PRECALL_DISPATCH, 'summary_precall', 'rechecked')
    permit, future, calls = run_after_close(w, pool, now, advance=cert.PRECALL_MARGIN_SECONDS + 1)
    with pytest.raises(Exception):
        future.result(timeout=5)
    assert len(calls) == 1 and permit.rechecks == 1
    assert count(cert.PRECALL_DISPATCH, 'summary_precall', 'rechecked') == rechecked + 1
    assert token_reads(w) == 1 and not w.walked(), 'a certificate recheck: one token read'
    assert cert.inflight('external') == 0, 'the renewed hold ended with the worker'


def test_a_tracked_worker_past_the_window_is_refused_after_a_revocation(w, pool, now):
    refused = count(cert.PRECALL_DISPATCH, 'summary_precall', 'refused')
    permit, future, calls = run_after_close(w, pool, now, advance=cert.PRECALL_MARGIN_SECONDS + 1, revoked=True)
    with pytest.raises(Exception):
        future.result(timeout=5)
    assert calls == [], 'nothing reached the model'
    assert isinstance(permit.denied, privacy.BatchPrivacyBlocked)
    assert count(cert.PRECALL_DISPATCH, 'summary_precall', 'refused') == refused + 1
    assert cert.inflight('external') == 0


def test_the_retry_submitter_also_rechecks_after_close(w, pool, now):
    permit, future, calls = run_after_close(
        w, pool, now, advance=cert.PRECALL_MARGIN_SECONDS + 1, revoked=True, submit=executors.submit_with_context_retry
    )
    with pytest.raises(Exception):
        future.result(timeout=5)
    assert calls == [] and isinstance(permit.denied, privacy.BatchPrivacyBlocked)
    assert cert.inflight('external') == 0


def untracked_late_call(w, permit, now, *, revoked):
    """A thread that copied the scope's context by hand: no executor future keeps a hold for it."""
    calls, release, outcome = [], threading.Event(), {}

    def run():
        release.wait(5)
        try:
            outcome['reply'] = summarize(openai_client(model_handler(calls), max_retries=0))
        except Exception as error:
            outcome['error'] = error

    with permit:
        thread = threading.Thread(target=contextvars.copy_context().run, args=(run,))
        thread.start()
    assert cert.inflight('external') == 0, 'nothing tracked this thread'
    now[0] += 1.0  # still inside the 5 s window
    if revoked:
        revoke(w)
    w.reads.clear()
    release.set()
    thread.join(5)
    return calls, outcome


def test_an_untracked_dispatch_after_close_walks_live_inside_the_window(w, now):
    permit = summary_permit(w)
    fallbacks = count(cert.FALLBACKS, 'summary_precall', 'scope_ended')
    calls, outcome = untracked_late_call(w, permit, now, revoked=False)
    assert len(calls) == 1 and 'error' in outcome  # sent; the mock answers 500
    assert w.walked(), 'cached authority nobody counts is never used: it walked live'
    assert permit.source == 'live' and count(cert.FALLBACKS, 'summary_precall', 'scope_ended') == fallbacks + 1
    assert cert.inflight('external') == 0, 'a live walk holds nothing'


def test_an_untracked_dispatch_after_close_is_refused_when_the_live_walk_refuses(w, now):
    permit = summary_permit(w)
    calls, outcome = untracked_late_call(w, permit, now, revoked=True)
    assert calls == [] and 'error' in outcome, 'the late request was never sent'
    assert isinstance(permit.denied, privacy.BatchPrivacyBlocked)
    assert cert.inflight('external') == 0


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
        assert started.wait(5)
    assert cert.inflight('external') == 0, 'shadow holds nothing'
    now[0] += cert.PRECALL_MARGIN_SECONDS + 1
    revoke(w)
    w.reads.clear()
    release.set()
    with pytest.raises(Exception) as raised:
        future.result(timeout=5)
    assert not isinstance(raised.value, privacy.BatchPrivacyBlocked), 'shadow never blocks'
    assert len(calls) == 1 and w.reads == [], 'shadow never reads after its scope'
    assert permit.denied is None and permit.rechecks == 0
    assert count(cert.PRECALL_DISPATCH, 'summary_precall', 'after_close') == after_close + 1
