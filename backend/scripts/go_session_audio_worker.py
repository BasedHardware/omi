#!/usr/bin/env python3
"""One save at a time per pod, no faster than its budget. Only workerd decides when a claim can be retried."""

import os
from pathlib import Path
from random import uniform
import signal
from time import monotonic, sleep
import sys
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omi_logging import configure_logging

configure_logging('go-playback-saver', default_format='json')

from prometheus_client import Counter, Gauge, start_http_server

from utils.batch_pipeline import audio_saver_budget, go_session, go_session_audio
from utils.batch_pipeline.audio_saver_budget import Budget
from utils.batch_pipeline.record_seal_cluster_repair import silent_dependencies

SPENT = Counter(
    'omi_go_audio_saver_spent_usd', 'Estimated Google Cloud cost of playback saves, at list prices.', ['kind']
)
CLAIMS = Counter('omi_go_audio_saver_claims', 'Claim attempts, including empty and failed requests.')
SAVES = Counter('omi_go_audio_saver_saves', 'Completed save calls with saved playback.')
SUCCESS = Gauge('omi_go_audio_saver_last_success_seconds', 'Unix time of the last successful save.')
RECEIVED = Counter('omi_go_audio_saver_sessions_received_total', 'Sessions received from claims.')
LEFT = Counter(
    'omi_go_audio_saver_sessions_left_total',
    'Received sessions that were not started. They stay claimed for 15 minutes and then wait again. '
    'time: the ten minutes of a round were over. money: a trial spent its total. shutdown: the pod was stopped.',
    ['reason'],
)
for _reason in ('time', 'money', 'shutdown'):
    LEFT.labels(_reason)  # Shown as 0 from the start, or the first increase would not be seen.
# Logs are off here (``silent_dependencies``), so the exception's type is the only clue to a cause.
ERRORS = Counter('omi_go_audio_saver_claim_errors', 'Failed claim requests.', ['exception_type'])
FAILURES = Counter('omi_go_audio_saver_save_errors', 'Save calls that raised.', ['exception_type'])


def _paid(stop: Event, budget: Budget, left: int = 0) -> bool:
    """Wait until the saves so far are paid for. False once the pod must not start one of the ``left`` it still has."""
    if budget.exhausted():
        LEFT.labels('money').inc(left)
        stop.wait(60)  # The last scrapes of what the trial spent.
        return False
    if wait := budget.wait_seconds():
        stop.wait(wait)
    if not stop.is_set():
        return True
    if left:
        LEFT.labels('shutdown').inc(left)
        sleep(20)  # One more scrape. They come every 15 seconds, and the pod has 60 to stop.
    return False


def run(stop: Event, budget: Budget):
    while _paid(stop, budget):
        CLAIMS.inc()
        started = monotonic()
        try:
            claims = go_session.claim_audio()
        except Exception as error:
            ERRORS.labels(type(error).__name__).inc()
            stop.wait(60 + uniform(0, 10))
            continue
        RECEIVED.inc(len(claims))
        raised = 0
        for done, (uid, session) in enumerate(claims):
            left = len(claims) - done
            if not _paid(stop, budget, left):
                return
            if monotonic() - started >= 600:
                LEFT.labels('time').inc(left)
                break
            budget.charge('save', audio_saver_budget.SAVE)
            requests = budget.requests
            try:
                result = go_session_audio.save(uid, session)
            except Exception as error:
                FAILURES.labels(type(error).__name__).inc()
                raised += 1
                continue
            if result.get('stored') and budget.requests == requests:
                raise RuntimeError('a save wrote audio that the budget did not see')
            if result.get('handed_back'):
                budget.charge('handed_back', audio_saver_budget.HANDED_BACK)
            if result.get('saved') and not any(result.get(state) for state in go_session_audio.OWED):
                SAVES.inc()
                SUCCESS.set_to_current_time()
        # A full batch that only raised is an outage: claiming on would scan the table in a tight loop.
        if len(claims) < go_session.AUDIO_CLAIM_LIMIT or raised == len(claims):
            stop.wait(60 + uniform(0, 10))


def main():
    stopped = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    spending = Budget(
        int(os.environ['GO_BATCH_AUDIO_SAVER_REPLICAS']),
        float(os.environ.get('GO_BATCH_AUDIO_SAVER_STOP_USD') or 0) or None,
        lambda kind, usd: SPENT.labels(kind).inc(usd),
    )
    spending.meter_storage()
    with silent_dependencies():
        start_http_server(8080)
        run(stopped, spending)


if __name__ == '__main__':
    main()
