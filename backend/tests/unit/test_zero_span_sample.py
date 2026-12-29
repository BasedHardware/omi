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


def test_all_sample_series_exist_at_import():
    from utils import metrics

    languages = {'ja', 'ko', 'zh', 'ar', 'multi', 'other'}
    outcomes = {'covered', 'gap', 'miss', 'excluded', 'quota', 'busy', 'disabled', 'invalid', 'unavailable'}
    for counter, label, names in (
        (edge.zero_span_sample.PIECES, 'outcome', outcomes),
        (edge.zero_span_sample.SECONDS, 'kind', {'matched', 'uncovered'}),
    ):
        assert b'_created' not in metrics.generate_latest(counter)
        samples = counter.collect()[0].samples
        assert {(s.labels['language'], s.labels[label]) for s in samples} == {
            (lang, name) for lang in languages for name in names
        }
        assert len(samples) == len(languages) * len(names)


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
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(1))
    monkeypatch.setattr(sample, '_reserve', lambda day: True)


def test_quota_kill_and_budget_failure_do_not_read(monkeypatch):
    from utils.batch_pipeline import zero_span_sample as sample
    from database import redis_db

    monkeypatch.setattr(sample, '_read', lambda *_: pytest.fail('read outside budget'))
    key = sample.SAMPLE_FLAG_KEY
    snapshot = omi_flags.Snapshot(1, {key: omi_flags.FlagRule(key)})
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: snapshot)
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
    assert day.isdecimal() and policy == 'batch-zero-span-sample' and slots == 8_000 and ttl >= 86400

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
        sample.PIECES.labels('other', 'gap'),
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


def test_resolved_speakers_keep_live_coverage():
    from models.transcript_segment import TranscriptSegment
    from utils.batch_pipeline import zero_span_sample as sample

    lines = [TranscriptSegment(**live(t, t + 5), speaker_id=0, is_user=False) for t in (0, 5)]
    for line in lines:
        line.assign_resolved_speaker(1, 'conversation:c1')
        row = recording(*(segment.model_dump() for segment in lines))
        assert sample._coverage(OWNER, row, 100, 110) == 10


def test_inactive_rule_without_cloud_admission(monkeypatch):
    from config.policy.kill_switches import cloud_admission_enabled
    from utils.batch_pipeline import zero_span_sample as sample

    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'false')
    monkeypatch.setattr(omi_flags, '_cache', omi_flags._SnapshotCache())
    monkeypatch.setattr(omi_flags.store, 'store_target', lambda: 'demo')
    monkeypatch.setattr(omi_flags.store, 'read_redis_version', lambda: 1)
    monkeypatch.setattr(omi_flags.store, 'flags_client', object)
    rules = {sample.SAMPLE_FLAG_KEY: {'active': False}}
    monkeypatch.setattr(omi_flags.store, 'read_all', lambda _: (1, rules))
    monkeypatch.setattr(sample, '_reserve', lambda _: False)
    assert not cloud_admission_enabled(OWNER)
    assert sample._measure(OWNER, None, 'ja', 100, 10) == 'disabled'


@pytest.mark.parametrize(('covered', 'outcome'), [(9, 'gap'), (9.25, 'covered'), (10, 'covered')])
def test_total_gap_threshold_and_language_group(monkeypatch, covered, outcome):
    from utils.batch_pipeline import zero_span_sample as sample

    enabled(monkeypatch, sample)
    monkeypatch.setattr(sample.random, 'random', lambda: 0)
    monkeypatch.setattr(executors, 'submit_with_context', lambda pool, fn, *args: fn(*args))
    # Split the uncovered time across both ends of the piece.
    offset = (10 - covered) / 2
    monkeypatch.setattr(sample, '_read', lambda *_: recording(live(offset, offset + covered)))
    pieces = sample.PIECES.labels('zh', outcome)._value
    seconds = sample.SECONDS.labels('zh', 'uncovered')._value
    before = pieces.get(), seconds.get()
    sample.observe(OWNER, None, 'zh-Hant', 100, 10)
    assert (pieces.get() - before[0], seconds.get() - before[1]) == (1, 10 - covered)
