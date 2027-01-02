#!/usr/bin/env python3
"""Bounded parallel saves sharing one pod budget. Only workerd decides when a claim can be retried."""

from concurrent.futures import FIRST_COMPLETED, wait
from contextlib import contextmanager, nullcontext
import logging
from contextvars import Context
import os
from pathlib import Path
from random import uniform
import signal
from time import monotonic
import sys
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omi_logging import configure_logging

configure_logging('go-playback-saver', default_format='json')

from prometheus_client import Counter, Gauge, start_http_server

from utils.batch_pipeline import audio_saver_budget, go_session, go_session_audio
from utils.batch_pipeline.audio_saver_budget import Budget
from utils.executors import MonitoredThreadPoolExecutor
from utils.other import storage


@contextmanager
def silent_dependencies():
    """Also suppress native SDK output; never store provider errors or inputs."""
    logging.disable(logging.CRITICAL)
    sys.stdout.flush()
    sys.stderr.flush()
    saved = [os.dup(1), os.dup(2)]
    try:
        with open(os.devnull, 'wb') as sink:
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
        yield
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(saved[0], 1)
        os.dup2(saved[1], 2)
        for fd in saved:
            os.close(fd)


SPENT = Counter(
    'omi_go_audio_saver_spent_usd', 'Estimated Google Cloud cost of playback saves, at list prices.', ['kind']
)
CLAIMS = Counter('omi_go_audio_saver_claims', 'Claim attempts, including empty and failed requests.')
SAVES = Counter('omi_go_audio_saver_saves_total', 'Completed save calls with saved playback.')
STOPPED = Gauge('omi_go_audio_saver_stopped', 'Pod stopped taking playback claims.', ['reason'])
SUCCESS = Gauge('omi_go_audio_saver_last_success_seconds', 'Unix time of the last successful save.')
# Logs are off here (``silent_dependencies``), so the exception's type is the only clue to a cause.
ERRORS = Counter('omi_go_audio_saver_claim_errors', 'Failed claim requests.', ['exception_type'])
FAILURES = Counter('omi_go_audio_saver_save_errors', 'Save calls that raised.', ['exception_type'])


def _paid(stop: Event, budget: Budget) -> bool:
    """Wait until the saves so far are paid for. False once the pod must not start another."""
    while not stop.is_set():
        delay = budget.wait_seconds()  # Also counts compute since the last call, so ask it before the limit.
        if budget.exhausted():
            return False
        if delay <= 0.000001:
            return True
        stop.wait(delay)
    return False


def _made_progress(result: dict[str, int]) -> bool:
    if not any(result.get(state) for state in go_session_audio.OWED):
        return True
    return any(result.get(key) for key in ('stored', 'staged_missing', 'no_words', 'saved'))


def _save(budget, uid, session, guard):
    writes = budget.writes
    try:
        result = go_session_audio.save(
            uid,
            session,
            guard=guard,
            before_hand_back=lambda: budget.charge('handed_back', audio_saver_budget.HANDED_BACK),
        )
    except Exception as error:
        FAILURES.labels(type(error).__name__).inc()
        return 1, 0
    if result.get('stored') and budget.writes == writes:
        raise RuntimeError('a save wrote audio that the budget did not see')
    if result.get('saved') and not any(result.get(state) for state in go_session_audio.OWED):
        SAVES.inc()
        SUCCESS.set_to_current_time()
    return 0, 1 if _made_progress(result) else 0


def _batch(stop, budget, claims, started, pool, parallel, guard):
    # Only the coordinator admits work. No queued futures or concurrent saves
    # for an owner whose recordings may have merged into a single target.
    pending, active, raised, progressed = list(claims), {}, 0, 0
    while pending or active:
        available = next((pair for pair in pending if pair[0] not in active.values()), None)
        if active and (not available or len(active) >= parallel):
            for future in wait(active, return_when=FIRST_COMPLETED).done:
                del active[future]
                err, done = future.result()
                raised += err
                progressed += done
            continue
        if guard.reason or not _paid(stop, budget) or monotonic() - started >= 600:
            pending.clear()
            continue
        assert available is not None  # With no active saves, any pending owner is available.
        uid, session = available
        pending.remove(available)
        try:
            budget.charge('save', audio_saver_budget.SAVE)
        except go_session.GoAdmissionUnavailable:
            for future in active:
                future.result()
            raise
        if stop.is_set() or guard.reason:
            pending.clear()
            continue
        if pool is None:
            err, done = _save(budget, uid, session, guard)
            raised += err
            progressed += done
        else:
            active[pool.submit(Context().run, _save, budget, uid, session, guard)] = uid
    return raised, progressed


def run(stop: Event, budget: Budget, parallel: int = 1, *, stop_saves=0, check_share=0.01, trial=False):
    if not 1 <= parallel <= 8:
        raise ValueError('invalid audio saver parallelism')
    guard = go_session_audio.SaverGuard(
        stop_saves,
        check_share,
        retry_credit=lambda: not stop.wait(60 + uniform(0, 10)),
        before_check=lambda: budget.charge('save', audio_saver_budget.ALLOW),
    )
    credit_denied = False
    with (
        MonitoredThreadPoolExecutor(
            name='audio_saver',
            max_workers=parallel,
            thread_name_prefix='audio_saver',
            initializer=storage.isolate_worker_storage,
        )
        if parallel > 1
        else nullcontext()
    ) as pool:
        while not guard.reason and _paid(stop, budget):
            # Even a single owner can drain eight 45 s saves inside a 15 min lease.
            limit = min(8, stop_saves - guard.stored) if stop_saves else 8
            try:
                budget.ensure_credit()
                if credit_denied:
                    STOPPED.labels('usd').set(0)
                    credit_denied = False
                if stop.is_set():
                    return
                CLAIMS.inc()
                started = monotonic()
                claims, more = go_session.claim_audio(limit)
            except audio_saver_budget.DailyStop:
                # Zero also means pull is off. Stay idle until a fresh grant, including across UTC midnight.
                if credit_denied:
                    STOPPED.labels('usd').set(1)
                credit_denied = True
                stop.wait(60 + uniform(0, 10))
                continue
            except Exception as error:
                ERRORS.labels(type(error).__name__).inc()
                stop.wait(60 + uniform(0, 10))
                continue
            try:
                raised, progressed = _batch(stop, budget, claims, started, pool, parallel, guard)
            except go_session.GoAdmissionUnavailable as error:
                ERRORS.labels(type(error).__name__).inc()
                stop.wait(60 + uniform(0, 10))
                continue
            if stop.is_set():
                return
            if guard.reason or budget.exhausted():
                break
            if more and not claims:
                # Avoid a tight 1 s multi-pod spin while workerd walks a cold skipped prefix.
                stop.wait(5 + uniform(0, 5))
            elif raised < len(claims) and not progressed and (more or len(claims) == limit):
                # Back off when every claimed session was blocked/deferred without settling progress.
                stop.wait(5 + uniform(0, 5))
            elif more and raised < len(claims):
                stop.wait(1)
            elif len(claims) < limit or raised == len(claims):
                stop.wait(60 + uniform(0, 10))

    if not stop.is_set():
        STOPPED.labels(guard.reason or 'usd').set(1)
        # Keep serving metrics. Exiting a Deployment would restart it with fresh limits.
        stop.wait(60 if trial else None)


def main():
    stopped = Event()
    stop_saves = int(os.environ.get('GO_BATCH_AUDIO_SAVER_STOP_SAVES') or 0)
    trial = os.environ.get('GO_BATCH_AUDIO_SAVER_TRIAL') == 'true'
    armed = Event()

    def terminate(*_):
        stopped.set()
        armed.set()

    signal.signal(signal.SIGTERM, terminate)
    if stop_saves > 0 and not trial:
        # The operator arms just this process. A replacement has no inherited permission to start a new batch.
        signal.signal(signal.SIGUSR1, lambda *_: armed.set())
    else:
        armed.set()
    spending = Budget(
        int(os.environ['GO_BATCH_AUDIO_SAVER_REPLICAS']),
        float(os.environ.get('GO_BATCH_AUDIO_SAVER_STOP_USD') or 0) or None,
        lambda kind, usd: SPENT.labels(kind).inc(usd),
        reserve=go_session.reserve_audio,
    )
    spending.meter_storage()
    with silent_dependencies():
        start_http_server(8080)
        armed.wait()
        if stopped.is_set():
            return
        run(
            stopped,
            spending,
            int(os.environ.get('GO_BATCH_AUDIO_SAVER_PARALLEL', '1')),
            stop_saves=stop_saves,
            check_share=float(os.environ.get('GO_BATCH_AUDIO_SAVER_CHECK_SHARE') or '0.01'),
            trial=trial,
        )


if __name__ == '__main__':
    main()
