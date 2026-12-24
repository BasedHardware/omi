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
ERRORS = Counter('omi_go_audio_saver_claim_errors', 'Failed claim requests.')
FAILURES = Counter('omi_go_audio_saver_save_errors', 'Save calls that raised.')


def run(stop: Event):
    while not stop.is_set():
        CLAIMS.inc()
        started = monotonic()
        try:
            claims = go_session.claim_audio()
        except Exception:
            ERRORS.inc()
            stop.wait(60 + uniform(0, 10))
            continue
        for uid, session in claims:
            if stop.is_set():
                return
            if monotonic() - started >= 600:
                break
            try:
                result = go_session_audio.save(uid, session)
            except Exception:
                FAILURES.inc()
                continue
            if result.get('saved') and not any(result.get(state) for state in go_session_audio.OWED):
                SAVES.inc()
                SUCCESS.set_to_current_time()
        if len(claims) < go_session.AUDIO_CLAIM_LIMIT:
            stop.wait(60 + uniform(0, 10))


if __name__ == '__main__':
    stopped = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    with silent_dependencies():
        start_http_server(8080)
        run(stopped)
