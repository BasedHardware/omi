"""Only accepted uploads may submit a sample, without waiting for a response."""

import asyncio
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from database.batch_engine_pin import EnginePin
from tests.unit.test_batch_go_engine import OWNER, POLICY, staged_work
from utils import executors
from utils.batch_pipeline import go_session_intake as edge, recovery_disposition
from utils.batch_pipeline.audio import audio_unit, RATE


def test_observation_error_cannot_change_accepted_response(monkeypatch):
    admit, pending = intake(monkeypatch, [], False, False)

    def fail(*_):
        raise RuntimeError

    monkeypatch.setattr(edge.zero_span_sample, 'observe', fail)
    assert admit('accepted').status_code == 202
    assert not pending


@pytest.mark.parametrize(
    'spans,byok,locked,seen',
    [([], False, False, 1), ([], True, False, 0), ([], False, True, 0), ([{'start': 0, 'end': 0.1}], False, False, 0)],
)
def test_zero_span_intake(monkeypatch, spans, byok, locked, seen):
    admit, pending = intake(monkeypatch, spans, byok, locked)
    assert admit('accepted').status_code == 202
    # No background task has run. Only the capture coordinates, owner and language can leave the caller.
    assert pending == [(OWNER, None, 'ja', 100, 1)] * seen


def test_only_accepted_upload_is_sampled(monkeypatch):
    admit, pending = intake(monkeypatch, [], False, False)
    assert admit(None).status_code == 503
    assert admit('accepted').status_code == 202
    assert admit('cache_hit').status_code == 202
    assert pending == [(OWNER, None, 'ja', 100, 1)]


def intake(monkeypatch, spans, byok, locked):
    import random

    monkeypatch.setattr(random, 'random', lambda: 0)
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', OWNER)
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://synthetic.invalid')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic')
    monkeypatch.setenv('GO_BATCH_SESSION_EDGE_KEY', 'q' * 32)
    monkeypatch.setattr(
        edge, 'select_intake_route', lambda *a, **kw: (SimpleNamespace(provider_service='soniox'), True, None)
    )
    monkeypatch.setattr(recovery_disposition, 'inspect_audio', lambda *_: (b'', 1, spans))
    pending = []

    def enqueue(pool, fn, *args):
        if fn.__name__ == '_sample':
            pending.append(args)

    monkeypatch.setattr(executors, 'submit_with_context', enqueue)

    def submit(disposition, uid, upload, *args):
        upload._file.seek(0)
        body = json.loads(upload._file.read())
        assert body['meta']['vendor_spans'] == spans and body['meta']['vendor_skip']
        if disposition is None:
            return None
        return {'disposition': disposition, 'upload_id': 'bp_go_' + '0' * 64}

    def admit(disposition):
        monkeypatch.setattr(edge, '_submit_admitted', lambda *args: submit(disposition, *args))
        unit = audio_unit(100, bytes(2 * RATE))
        return asyncio.run(
            edge.admit_session_upload(
                OWNER,
                ['synthetic'],
                lambda _: iter([unit]),
                EnginePin('go', 1),
                SimpleNamespace(generation=0),
                replace(staged_work()[0], conversation_id=None),
                POLICY,
                'ja',
                'omi',
                None,
                locked,
                'fresh',
                None,
                intake_context=None,
                store=None,
                vendor_table=False,
                unsupported=False,
                record_owned=False,
                user={},
                byok=byok,
            )
        )

    return admit, pending
