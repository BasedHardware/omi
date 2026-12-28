#!/usr/bin/env python3
"""Bounded parallel saves sharing one pod budget. Only workerd decides when a claim can be retried."""

from concurrent.futures import FIRST_COMPLETED, wait
from contextlib import nullcontext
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
from utils.batch_pipeline.record_seal_cluster_repair import silent_dependencies
from utils.executors import MonitoredThreadPoolExecutor
from utils.other import storage

SPENT = Counter(
    'omi_go_audio_saver_spent_usd', 'Estimated Google Cloud cost of playback saves, at list prices.', ['kind']
)
CLAIMS = Counter('omi_go_audio_saver_claims', 'Claim attempts, including empty and failed requests.')
SAVES = Counter('omi_go_audio_saver_saves', 'Completed save calls with saved playback.')
SUCCESS = Gauge('omi_go_audio_saver_last_success_seconds', 'Unix time of the last successful save.')
# Logs are off here (``silent_dependencies``), so the exception's type is the only clue to a cause.
ERRORS = Counter('omi_go_audio_saver_claim_errors', 'Failed claim requests.', ['exception_type'])
FAILURES = Counter('omi_go_audio_saver_save_errors', 'Save calls that raised.', ['exception_type'])


def _paid(stop: Event, budget: Budget) -> bool:
    """Wait until the saves so far are paid for. False once the pod must not start another."""
    while not stop.is_set():
        delay = budget.wait_seconds()  # Also counts compute since the last call, so ask it before the limit.
        if budget.exhausted():
            stop.wait(60)  # The last scrapes of what the trial spent.
            return False
        if delay <= 0.000001:
            return True
        stop.wait(delay)
    return False


def _save(budget, uid, session):
    writes = budget.writes
    try:
        result = go_session_audio.save(
            uid, session, before_hand_back=lambda: budget.charge('handed_back', audio_saver_budget.HANDED_BACK)
        )
    except Exception as error:
        FAILURES.labels(type(error).__name__).inc()
        return 1
    if result.get('stored') and budget.writes == writes:
        raise RuntimeError('a save wrote audio that the budget did not see')
    if result.get('saved') and not any(result.get(state) for state in go_session_audio.OWED):
        SAVES.inc()
        SUCCESS.set_to_current_time()
    return 0


def _batch(stop, budget, claims, started, pool, parallel):
    # Only the coordinator admits work. No queued futures or concurrent saves
    # for an owner whose recordings may have merged into a single target.
    pending, active, raised = list(claims), {}, 0
    while pending or active:
        available = next((pair for pair in pending if pair[0] not in active.values()), None)
        if active and (not available or len(active) >= parallel):
            for future in wait(active, return_when=FIRST_COMPLETED).done:
                del active[future]
                raised += future.result()
            continue
        if not _paid(stop, budget) or monotonic() - started >= 600:
            pending.clear()
            continue
        uid, session = available
        pending.remove(available)
        try:
            budget.charge('save', audio_saver_budget.SAVE)
        except go_session.GoAdmissionUnavailable:
            for future in active:
                future.result()
            raise
        if stop.is_set():
            pending.clear()
            continue
        if pool is None:
            raised += _save(budget, uid, session)
        else:
            active[pool.submit(Context().run, _save, budget, uid, session)] = uid
    return raised


def run(stop: Event, budget: Budget, parallel: int = 1):
    if not 1 <= parallel <= 8:
        raise ValueError('invalid audio saver parallelism')
    # Even a single owner can drain this many 45 s saves inside a 15 min lease.
    limit = 8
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
        while _paid(stop, budget):
            try:
                budget.ensure_credit()
                if stop.is_set():
                    return
                CLAIMS.inc()
                started = monotonic()
                claims, more = go_session.claim_audio(limit)
            except Exception as error:
                ERRORS.labels(type(error).__name__).inc()
                stop.wait(60 + uniform(0, 10))
                continue
            try:
                raised = _batch(stop, budget, claims, started, pool, parallel)
            except go_session.GoAdmissionUnavailable as error:
                ERRORS.labels(type(error).__name__).inc()
                stop.wait(60 + uniform(0, 10))
                continue
            if stop.is_set():
                return
            if more and (not claims or raised < len(claims)):
                stop.wait(1)
            elif len(claims) < limit or raised == len(claims):
                stop.wait(60 + uniform(0, 10))


def main():
    stopped = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    spending = Budget(
        int(os.environ['GO_BATCH_AUDIO_SAVER_REPLICAS']),
        float(os.environ.get('GO_BATCH_AUDIO_SAVER_STOP_USD') or 0) or None,
        lambda kind, usd: SPENT.labels(kind).inc(usd),
        reserve=go_session.reserve_audio,
    )
    spending.meter_storage()
    with silent_dependencies():
        start_http_server(8080)
        run(stopped, spending, int(os.environ.get('GO_BATCH_AUDIO_SAVER_PARALLEL', '1')))


if __name__ == '__main__':
    main()
