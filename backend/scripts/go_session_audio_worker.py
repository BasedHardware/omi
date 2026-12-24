#!/usr/bin/env python3
"""One save at a time per pod. Only workerd decides when a claim can be retried."""

from pathlib import Path
from random import uniform
import signal
from time import monotonic
import sys
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from prometheus_client import Counter, Gauge, start_http_server

from utils.batch_pipeline import go_session, go_session_audio
from utils.batch_pipeline.record_seal_cluster_repair import silent_dependencies

CLAIMS = Counter('omi_go_audio_saver_claims', 'Claim attempts, including empty and failed requests.')
SAVES = Counter('omi_go_audio_saver_saves', 'Completed save calls with saved playback.')
SUCCESS = Gauge('omi_go_audio_saver_last_success_seconds', 'Unix time of the last successful save.')
# Logs are off here (``silent_dependencies``), so the exception's type is the only clue to a cause.
ERRORS = Counter('omi_go_audio_saver_claim_errors', 'Failed claim requests.', ['exception_type'])
FAILURES = Counter('omi_go_audio_saver_save_errors', 'Save calls that raised.', ['exception_type'])


def run(stop: Event):
    while not stop.is_set():
        CLAIMS.inc()
        started = monotonic()
        try:
            claims = go_session.claim_audio()
        except Exception as error:
            ERRORS.labels(type(error).__name__).inc()
            stop.wait(60 + uniform(0, 10))
            continue
        raised = 0
        for uid, session in claims:
            if stop.is_set():
                return
            if monotonic() - started >= 600:
                break
            try:
                result = go_session_audio.save(uid, session)
            except Exception as error:
                FAILURES.labels(type(error).__name__).inc()
                raised += 1
                continue
            if result.get('saved') and not any(result.get(state) for state in go_session_audio.OWED):
                SAVES.inc()
                SUCCESS.set_to_current_time()
        # A full batch that only raised is an outage: claiming on would scan the table in a tight loop.
        if len(claims) < go_session.AUDIO_CLAIM_LIMIT or raised == len(claims):
            stop.wait(60 + uniform(0, 10))


if __name__ == '__main__':
    stopped = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    with silent_dependencies():
        start_http_server(8080)
        run(stopped)
