"""Zero-span observations must not change admission, hold a response or expose content."""

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import json
from types import SimpleNamespace
import zlib

import pytest

from database.batch_engine_pin import EnginePin
from tests.unit.test_batch_go_engine import OWNER, POLICY, staged_work
from utils import executors, omi_flags
from utils.batch_pipeline import go_session_intake as edge, recovery_disposition
from utils.batch_pipeline.audio import audio_unit, RATE


@pytest.mark.parametrize(
    'spans,byok,locked,seen',
    [([], False, False, 1), ([], True, False, 0), ([], False, True, 0), ([{'start': 0, 'end': 0.1}], False, False, 0)],
)
def test_zero_span_intake(monkeypatch, spans, byok, locked, seen):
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
    monkeypatch.setattr(executors, 'submit_with_context', lambda pool, fn, *args: pending.append((fn.__name__, args)))

    def submit(uid, upload, *args):
        upload._file.seek(0)
        body = json.loads(upload._file.read())
        assert body['meta']['vendor_spans'] == spans and body['meta']['vendor_skip']
        return {'disposition': 'accepted', 'upload_id': 'bp_go_' + '0' * 64}

    monkeypatch.setattr(edge, '_submit_admitted', submit)
    unit = audio_unit(100, bytes(2 * RATE))
    response = asyncio.run(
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
    assert response.status_code == 202
    # No background task has run. Only the capture coordinates, owner and language can leave the caller.
    assert [args for name, args in pending if name == '_sample'] == [(OWNER, None, 'ja', 100, 1)] * seen


def live(start, end, text='声', **kw):
    return dict(start=start, end=end, text=text, speaker_id_scope='a' * 32 + ':0', **kw)


def recording(*lines):
    return {
        'recording': True,
        'started_at': datetime.fromtimestamp(100, timezone.utc),
        'transcript_segments': list(lines),
    }


def test_only_genuine_live_words_and_unions_on_the_capture_clock():
    from utils.batch_pipeline import zero_span_sample as sample

    row = recording(
        live(-1, 4),
        live(2, 5),
        live(2, 3),
        live(7, 10, audio_capture_start=108, audio_capture_end=112),
        live(5, 8, deleted=True),
        live(5, 8, ' !! '),
        live(5, 8, ' '),
        live(10, 11),
        live(3, 1),
        live(5, 8, audio_capture_start=106),
        live(float('nan'), 8),
        *[dict(live(5, 8), speaker_id_scope=s) for s in ['sync:key', 'final:batch:key', None, 'a' * 32 + ':bad']],
    )
    assert sample._coverage(OWNER, row, 100, 110) == 7
    assert sample._coverage(OWNER, row, 105, 108) == 0


def test_compressed_enhanced_and_unreadable_do_not_log(monkeypatch, caplog):
    from utils.batch_pipeline import zero_span_sample as sample
    from utils.encryption import encrypt

    row = recording(live(0, 5))
    raw = zlib.compress(json.dumps(row['transcript_segments']).encode())
    row['transcript_segments_compressed'] = True
    for data in (raw, encrypt(raw.hex(), OWNER)):
        row['transcript_segments'] = data
        assert sample._coverage(OWNER, row, 100, 110) == 5
    enabled(monkeypatch, sample)
    monkeypatch.setattr(sample, '_read', lambda *_: row)
    count = sample.PIECES.labels('ja', 'unavailable')._value
    before = count.get()
    for data in ('invalid-sealed-string', {'parts': 2}):
        row['transcript_segments'] = data
        sample._sample(OWNER, None, 'ja', 100, 10)
    assert count.get() == before + 2
    assert OWNER not in caplog.text and 'invalid-sealed-string' not in caplog.text


def enabled(monkeypatch, sample):
    monkeypatch.setattr(omi_flags, 'cached_snapshot', lambda: omi_flags.Snapshot(1))
    monkeypatch.setattr(sample, '_reserve', lambda day: True)


def test_quota_kill_and_budget_failure_do_not_read(monkeypatch):
    from utils.batch_pipeline import zero_span_sample as sample
    from database import redis_db

    monkeypatch.setattr(sample, '_read', lambda *_: pytest.fail('read outside budget'))
    key = sample.SAMPLE_FLAG_KEY
    snapshot = omi_flags.Snapshot(1, {key: omi_flags.FlagRule(key)})
    monkeypatch.setattr(omi_flags, 'cached_snapshot', lambda: snapshot)
    args = (OWNER, None, 'ko', 100, 30)
    assert sample._measure(*args) == 'disabled'
    # A cold snapshot uses the registered open default and must still reserve quota.
    snapshot = omi_flags.EMPTY
    calls = []

    def reserve(*args):
        if calls:
            raise TimeoutError
        calls.append(args)
        return False, 0, None

    monkeypatch.setattr(redis_db, 'reserve_rate_limit_slot', reserve)
    quota = sample.PIECES.labels('ko', 'quota')._value
    before = quota.get()
    sample._sample(*args)
    assert quota.get() == before + 1 and len(calls) == 1
    day, policy, slots, ttl = calls[0]
    assert day.isdecimal() and policy == 'batch-zero-span-sample' and slots == 10_000 and ttl >= 86400

    unavailable = sample.PIECES.labels('ko', 'unavailable')._value
    before = unavailable.get()
    sample._sample(*args)
    assert unavailable.get() == before + 1


def test_sample_boundary_busy_labels_and_totals(monkeypatch):
    from utils.batch_pipeline import zero_span_sample as sample

    enabled(monkeypatch, sample)
    monkeypatch.setattr(sample, '_read', lambda *_: recording(live(0, 4), live(3, 6)))
    monkeypatch.setattr(executors, 'submit_with_context', lambda pool, fn, *args: fn(*args))
    metrics = [
        sample.PIECES.labels('other', 'matched'),
        sample.SECONDS.labels('other', 'matched'),
        sample.SECONDS.labels('other', 'uncovered'),
        sample.PIECES.labels('other', 'busy'),
    ]
    before = [m._value.get() for m in metrics]
    args = (OWNER, None, 'unbounded-input', 100, 30)
    monkeypatch.setattr(sample.random, 'random', iter([0.05, 0.04999, 0.01]).__next__)
    sample.observe(*args)
    sample.observe(*args)

    def busy(*_):
        raise RuntimeError

    monkeypatch.setattr(executors, 'submit_with_context', busy)
    sample.observe(*args)
    assert [m._value.get() - n for m, n in zip(metrics, before)] == [1, 30, 24, 1]
