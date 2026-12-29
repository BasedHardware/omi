"""Check live coverage, bounded labels and lookup gates using synthetic recordings."""

from datetime import datetime, timezone
import json
import zlib

import pytest

from utils import executors, omi_flags
from utils.batch_pipeline import zero_span_sample as sample

OWNER = 'synthetic'


def test_all_sample_series_exist_at_import():
    from utils import metrics
    from utils.batch_pipeline import go_session_intake as edge

    assert edge.zero_span_sample is sample

    languages = {'ja', 'ko', 'zh', 'ar', 'multi', 'other'}
    outcomes = {
        'covered',
        'gap',
        'miss',
        'excluded_account',
        'excluded_row_state',
        'excluded_consent_missing',
        'excluded_consent_off',
        'quota',
        'busy',
        'disabled',
        'invalid',
        'unavailable',
    }
    for counter, label, names in (
        (sample.PIECES, 'outcome', outcomes),
        (sample.SECONDS, 'kind', {'matched', 'uncovered'}),
    ):
        assert b'_created' not in metrics.generate_latest(counter)
        samples = counter.collect()[0].samples
        assert {(s.labels['language'], s.labels[label]) for s in samples} == {
            (lang, name) for lang in languages for name in names
        }
        assert len(samples) == len(languages) * len(names)


def live(start, end, text='声', **kw):
    return dict(start=start, end=end, text=text, speaker_id_scope='a' * 32 + ':0', **kw)


def recording(*lines):
    return {
        'recording': True,
        'started_at': datetime.fromtimestamp(100, timezone.utc),
        'transcript_segments': list(lines),
    }


def test_only_genuine_live_words_and_unions_on_the_capture_clock():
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
        live(float('nan'), 8),
        *[dict(live(5, 8), speaker_id_scope=s) for s in ['sync:key', 'final:batch:key', None, 'a' * 32 + ':bad']],
    )
    assert sample._coverage(OWNER, row, 100, 110) == 7
    assert sample._coverage(OWNER, row, 105, 108) == 0


def test_compressed_enhanced_and_unreadable_do_not_log(monkeypatch, caplog):
    from utils.encryption import encrypt

    row = recording(live(0, 5))
    raw = zlib.compress(json.dumps(row['transcript_segments']).encode())
    row['transcript_segments_compressed'] = True
    for data in (raw, encrypt(raw.hex(), OWNER)):
        row['transcript_segments'] = data
        assert sample._coverage(OWNER, row, 100, 110) == 5
    enable_sample(monkeypatch, row)
    count = sample.PIECES.labels('ja', 'unavailable')._value
    before = count.get()
    for data in ('invalid-sealed-string', {'parts': 2}):
        row['transcript_segments'] = data
        sample._sample(OWNER, None, 'ja', 100, 10)
    assert count.get() == before + 2
    assert OWNER not in caplog.text and 'invalid-sealed-string' not in caplog.text


def enable_sample(monkeypatch, row, draws=(0,)):
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(1))
    monkeypatch.setattr(sample, '_reserve', lambda day: True)
    monkeypatch.setattr(sample, '_read', lambda *_: row)
    monkeypatch.setattr(sample.random, 'random', iter(draws).__next__)
    monkeypatch.setattr(executors, 'submit_with_context', lambda pool, fn, *args: fn(*args))


def test_quota_kill_and_budget_failure_do_not_read(monkeypatch):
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
    enable_sample(monkeypatch, recording(live(0, 4), live(3, 6)), draws=(0.05, 0.04999, 0.01))
    metrics = [
        sample.PIECES.labels('other', 'gap'),
        sample.SECONDS.labels('other', 'matched'),
        sample.SECONDS.labels('other', 'uncovered'),
        sample.PIECES.labels('other', 'busy'),
    ]
    before = [m._value.get() for m in metrics]
    args = (OWNER, None, 'unbounded-input', 100, 30)
    sample.observe(*args)
    sample.observe(*args)

    def busy(*_):
        raise RuntimeError

    monkeypatch.setattr(executors, 'submit_with_context', busy)
    sample.observe(*args)
    assert [m._value.get() - n for m, n in zip(metrics, before)] == [1, 30, 24, 1]


def test_resolved_speakers_keep_live_coverage():
    from models.transcript_segment import TranscriptSegment

    lines = [TranscriptSegment(**live(t, t + 5), speaker_id=0, is_user=False) for t in (0, 5)]
    for line in lines:
        line.assign_resolved_speaker(1, 'conversation:c1')
        row = recording(*(segment.model_dump() for segment in lines))
        assert sample._coverage(OWNER, row, 100, 110) == 10


def test_unreadable_speaker_evidence_rejects_whole_sample_without_logging(monkeypatch, caplog):
    from database.conversations import encode_conversation_for_write
    from models.transcript_segment import TranscriptSegment

    resolved = TranscriptSegment(**live(0, 5), id='first', speaker_id=0, is_user=False)
    resolved.assign_resolved_speaker(1, 'conversation:c1')
    row = encode_conversation_for_write(OWNER, dict(recording(resolved.model_dump(), live(5, 10)), id='c1'))
    lines = json.loads(zlib.decompress(row['transcript_segments']))
    sealed = lines[0]['speaker_grouping_internal']
    assert 'provider_speaker' not in lines[0]
    enable_sample(monkeypatch, row)
    unavailable = sample.PIECES.labels('ja', 'unavailable')._value
    matched = sample.SECONDS.labels('ja', 'matched')._value
    before = unavailable.get(), matched.get()
    caplog.clear()
    for bad in ({'speaker_grouping_internal': 'invalid-sidecar'}, {'id': 'different'}):
        row['transcript_segments'] = zlib.compress(json.dumps([{**lines[0], **bad}, lines[1]]).encode())
        sample._sample(OWNER, None, 'ja', 100, 10)
    assert (unavailable.get() - before[0], matched.get() - before[1]) == (2, 0)
    assert all(value not in caplog.text for value in (OWNER, sealed, 'invalid-sidecar'))


def test_inactive_rule_without_cloud_admission(monkeypatch):
    from config.policy.kill_switches import cloud_admission_enabled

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
    # Split the uncovered time across both ends of the piece.
    offset = (10 - covered) / 2
    enable_sample(monkeypatch, recording(live(offset, offset + covered)))
    pieces = sample.PIECES.labels('zh', outcome)._value
    seconds = sample.SECONDS.labels('zh', 'uncovered')._value
    before = pieces.get(), seconds.get()
    sample.observe(OWNER, None, 'zh-Hant', 100, 10)
    assert (pieces.get() - before[0], seconds.get() - before[1]) == (1, 10 - covered)


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize(('count', 'outcome'), [(256, 'covered'), (257, 'unavailable')])
def test_stored_speaker_limit(monkeypatch, level, count, outcome):
    from database.conversations import encode_conversation_for_write
    from models.transcript_segment import TranscriptSegment

    lines = []
    for i in range(count):
        segment = TranscriptSegment(**live(i, i + 1), id=f's{i}', speaker_id=0, is_user=False)
        segment.assign_resolved_speaker(1, 'conversation:c1')
        lines.append(segment.model_dump())
    row = dict(recording(*lines), id='c1', private_cloud_sync_enabled=True, data_protection_level=level)
    enable_sample(monkeypatch, encode_conversation_for_write(OWNER, row, level))
    pieces = sample.PIECES.labels('ja', outcome)._value
    before = pieces.get()
    sample._sample(OWNER, None, 'ja', 100, 10)
    assert pieces.get() == before + 1


@pytest.mark.parametrize(
    'fields',
    [
        {'provider_speaker': {'id': -1, 'scope': 'ambiguous'}},
        {'speaker_id_scope': 'conversation:old'},
        {'speaker_id_scope': 'legacy-conversation:old'},
        {'audio_capture_start': 101},
        {'audio_capture_end': 'bad', 'audio_capture_start': 101},
    ],
)
def test_only_overlapping_uncertain_words_invalidate_piece(monkeypatch, fields):
    line = dict(live(0, 5), **fields)
    row = recording(line, live(5, 10))
    enable_sample(monkeypatch, row)
    unavailable = sample.PIECES.labels('ja', 'unavailable')._value
    uncovered = sample.SECONDS.labels('ja', 'uncovered')._value
    before = unavailable.get(), uncovered.get()
    sample._sample(OWNER, None, 'ja', 100, 10)
    assert (unavailable.get() - before[0], uncovered.get() - before[1]) == (1, 0)
    assert sample._coverage(OWNER, row, 105, 110) == 5
    line['deleted'] = True
    assert sample._coverage(OWNER, row, 100, 110) == 5
