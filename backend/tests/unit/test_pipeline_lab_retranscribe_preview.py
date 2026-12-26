"""Re-transcription preview: window selection, coverage, cache, budget, failures, outputs, counting.

Synthetic fixtures only (no real ids, text or keys) and a scripted or fake engine (no network).
"""

import json
import os
import stat
import wave
from datetime import datetime, timezone
import pytest

from testing.pipeline_lab import cli
from testing.pipeline_lab.retranscribe import engines, inputs, preview, report, textstats
from testing.pipeline_lab.store import StoreRefused

RATE = 0.12  # USD per audio hour (rate card)
ONE_SECOND = 1.0 / 3600.0 * RATE


class ScriptedEngine:
    name = 'scripted'
    rate_service = 'soniox'
    model = 'scripted-v1'

    def __init__(self, words=None, language='multi', error=None):
        self.words = (
            words
            if words is not None
            else [
                {'text': '我们', 'timestamp': [0.0, 0.5], 'speaker': 'SPEAKER_00'},
                {'text': 'roadmap', 'timestamp': [0.5, 1.0], 'speaker': 'SPEAKER_00'},
            ]
        )
        self.language = language
        self.error = error
        self.calls = 0

    def transcribe(self, audio, seconds):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return list(self.words), self.language


class Boom(Exception):
    def __init__(self, kind, submitted):
        super().__init__('synthetic engine failure')
        self.kind = kind
        self.submitted = submitted


def _wav(path, seconds, channels=1, rate=16000, width=2):
    frames = int(seconds * rate)
    with wave.open(str(path), 'wb') as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(width)
        handle.setframerate(rate)
        handle.writeframes(b'\x00\x00' * frames * channels)


def _row(rid, start, segments, discarded=False):
    return {
        'id': rid,
        'recorded_start': start,
        'discarded': discarded,
        'data_protection_level': 'standard',
        'transcript_segments': segments,
    }


def _seg(text, provider='parakeet'):
    return {'text': text, 'stt_provider': provider, 'start': 0.0, 'end': 1.0}


def _snapshot(tmp_path, rows):
    snap = tmp_path / 'snap'
    (snap / 'v3').mkdir(parents=True)
    with open(snap / 'v3' / 'recordings.jsonl', 'w') as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + '\n')
    return snap


def _fixture(tmp_path):
    """Nine rows covering each selection reason, and WAVs covering each coverage state."""
    rows = [
        _row('rec-a', '2026-11-26T04:00:00+00:00', [_seg('我们今天讨论'), _seg('the roadmap')]),
        _row('rec-b', '2026-11-27T10:00:00Z', [_seg('hello 世界', 'soniox')]),
        _row('rec-c', '2026-11-27T11:00:00+00:00', [_seg('no audio here')]),
        _row('rec-d', '2026-11-27T12:00:00+00:00', [_seg('too long here')]),
        _row('rec-e', '2026-11-27T13:00:00+00:00', [_seg('stereo here')]),
        _row('rec-x', '2026-11-27T14:00:00+00:00', [_seg('discarded')], discarded=True),
        _row('rec-y', '2026-11-27T15:00:00+00:00', []),
        _row('rec-z', '2026-11-25T23:00:00+00:00', [_seg('before window')]),
        _row('rec-w', None, [_seg('no start')]),
    ]
    snap = _snapshot(tmp_path, rows)
    audio = tmp_path / 'audio'
    audio.mkdir()
    _wav(audio / 'rec-a.wav', 1.0)
    _wav(audio / 'rec-b.wav', 1.0)
    _wav(audio / 'rec-d.wav', 2.0)
    _wav(audio / 'rec-e.wav', 1.0, channels=2)
    return snap, audio


def _config(tmp_path, snap, audio, engine, **kwargs):
    base = dict(
        snapshot=snap,
        audio_dir=audio,
        out=tmp_path / 'out',
        engine=engine,
        budget_usd=kwargs.pop('budget_usd', 10.0),
        max_seconds=kwargs.pop('max_seconds', 7200.0),
    )
    base.update(kwargs)
    return preview.Config(**base)


def _start_end():
    return (
        datetime(2026, 11, 26, 3, 43, tzinfo=timezone.utc),
        datetime(2026, 11, 29, 3, 43, tzinfo=timezone.utc),
    )


def test_window_selection_by_recorded_start_and_reasons(tmp_path):
    snap, _ = _fixture(tmp_path)
    rows = inputs.load_recordings(snap)
    start, end = _start_end()
    selected, counts = inputs.select_recordings(rows, start, end)
    assert [record['id'] for _, record in selected] == ['rec-a', 'rec-b', 'rec-c', 'rec-d', 'rec-e']
    assert counts['discarded'] == 1
    assert counts['no_segments'] == 1
    assert counts['outside_window'] == 1
    assert counts['no_start'] == 1
    assert counts['selected'] == 5


def test_limit_keeps_start_order(tmp_path):
    snap, _ = _fixture(tmp_path)
    start, end = _start_end()
    selected, counts = inputs.select_recordings(inputs.load_recordings(snap), start, end, limit=2)
    assert [record['id'] for _, record in selected] == ['rec-a', 'rec-b']
    assert counts['selected'] == 2


def test_naive_instant_is_utc_and_end_is_exclusive(tmp_path):
    assert inputs.parse_instant('2026-11-26T03:43:00') == datetime(2026, 11, 26, 3, 43, tzinfo=timezone.utc)
    snap, _ = _fixture(tmp_path)
    end = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)  # rec-b starts exactly at end: excluded
    selected, _ = inputs.select_recordings(inputs.load_recordings(snap), None, end)
    assert 'rec-b' not in [record['id'] for _, record in selected]


def test_coverage_counts_missing_invalid_and_too_long_without_error(tmp_path):
    snap, audio = _fixture(tmp_path)
    engine = ScriptedEngine()
    start, end = _start_end()
    result = preview.run_preview(_config(tmp_path, snap, audio, engine, start=start, end=end, max_seconds=1.5))
    cov = result.summary['coverage']
    assert cov['selected'] == 5
    assert cov['with_audio'] == 2  # rec-a and rec-b: mono, 16 kHz, 1 s
    assert cov['missing_audio'] == 1  # rec-c has no WAV
    assert cov['too_long_skipped'] == 1  # rec-d is 2 s, over the 1.5 s cap
    assert cov['invalid_audio'] == 1  # rec-e is stereo
    assert cov['audio_hours_with_audio'] == round(2.0 / 3600.0, 3)
    assert engine.calls == 2
    assert result.exit_code == 0


def test_cache_hit_means_no_second_engine_call_and_no_new_spend(tmp_path):
    snap, audio = _fixture(tmp_path)
    start, end = _start_end()
    first = ScriptedEngine()
    one = preview.run_preview(_config(tmp_path, snap, audio, first, start=start, end=end))
    assert first.calls == 3  # rec-a and rec-b (1 s each) and rec-d (2 s): the ready recordings in the window
    spent = one.summary['spend']['settled_usd']
    assert spent == pytest.approx(4 * ONE_SECOND, abs=1e-6)  # the ledger snapshot rounds to 6 decimal places
    second = ScriptedEngine()
    two = preview.run_preview(_config(tmp_path, snap, audio, second, start=start, end=end))
    assert second.calls == 0
    assert two.summary['engine_results']['cache_hits'] == 3
    assert two.summary['spend']['settled_usd'] == pytest.approx(spent, abs=1e-6)
    assert two.summary['after'] == one.summary['after']


def test_budget_stop_exits_4_and_keeps_completed_outputs(tmp_path):
    rows = [_row(f'rec-{i}', f'2026-11-27T0{i}:00:00+00:00', [_seg('hello')]) for i in range(1, 5)]
    snap = _snapshot(tmp_path, rows)
    audio = tmp_path / 'audio'
    audio.mkdir()
    for i in range(1, 5):
        _wav(audio / f'rec-{i}.wav', 1.0)
    engine = ScriptedEngine()
    result = preview.run_preview(_config(tmp_path, snap, audio, engine, budget_usd=ONE_SECOND * 2.5))
    assert result.stop == 'budget'
    assert result.exit_code == 4
    assert engine.calls == 2  # the third reservation is refused before any call
    assert result.summary['engine_results']['not_run_budget'] == 2
    assert result.summary['spend']['settled_usd'] == pytest.approx(ONE_SECOND * 2, abs=1e-6)
    assert (tmp_path / 'out' / 'summary.json').is_file()


def test_engine_failure_releases_unsent_and_settles_submitted(tmp_path):
    snap, audio = _fixture(tmp_path)
    start, end = _start_end()
    unsent = preview.run_preview(
        _config(tmp_path, snap, audio, ScriptedEngine(error=Boom('rate_limited', False)), start=start, end=end)
    )
    assert unsent.summary['engine_results']['errors_by_kind'] == {'rate_limited': 3}
    assert unsent.summary['spend']['settled_usd'] == 0
    assert unsent.summary['spend']['committed_usd'] == 0
    assert unsent.exit_code == 0

    sent_dir = tmp_path / 'sent'
    sent_dir.mkdir()
    snap2, audio2 = _fixture(sent_dir)
    submitted = preview.run_preview(
        _config(sent_dir, snap2, audio2, ScriptedEngine(error=Boom('error_5xx', True)), start=start, end=end)
    )
    # 1 s + 1 s + 2 s kept (a submitted failure keeps its spend)
    assert submitted.summary['spend']['settled_usd'] == pytest.approx(4 * ONE_SECOND, abs=1e-6)


def test_five_failures_in_a_row_stop_with_transport_exit_3(tmp_path):
    rows = [_row(f'rec-{i:02d}', f'2026-11-27T{i:02d}:00:00+00:00', [_seg('hi')]) for i in range(1, 11)]
    snap = _snapshot(tmp_path, rows)
    audio = tmp_path / 'audio'
    audio.mkdir()
    for i in range(1, 11):
        _wav(audio / f'rec-{i:02d}.wav', 1.0)
    engine = ScriptedEngine(error=Boom('error', False))
    result = preview.run_preview(_config(tmp_path, snap, audio, engine))
    assert result.stop == 'transport'
    assert result.exit_code == 3
    assert engine.calls == 5  # a batch of four, then only the one call still allowed to fail
    assert result.summary['engine_results']['not_run_transport'] == 5


@pytest.mark.parametrize(
    'extra,reason',
    [
        ({'data_protection_level': 'private'}, 'protection_level'),
        ({'uses_custom_stt': True}, 'custom_stt'),
        ({'listen_finalization_requires_byok': True}, 'custom_stt'),
        ({'deleted': True}, 'deleted'),
        ({'sync_merged_into': 'other'}, 'deleted'),
        ({'data_protection_level': None}, 'protection_level'),
        ({'excluded_speakers': ['SPEAKER_01']}, 'excluded_speakers'),
        ({'deleted_spans': [{'start': 1.0, 'end': 2.0}]}, 'deleted_spans'),
        ({'is_locked': True}, 'locked'),
    ],
)
def test_audio_that_must_not_reach_a_vendor_is_never_selected(extra, reason):
    row = {**_row('rec-p', '2026-11-27T14:00:00+00:00', [_seg('secret')]), **extra}
    selected, counts = inputs.select_recordings([row])
    assert not selected and counts[reason] == 1


def test_cjk_and_latin_counting_and_joining():
    assert textstats.profile('我们今天讨论 the roadmap') == {'cjk_chars': 6, 'latin_words': 2}
    assert textstats.profile("don't stop 한국어 かな") == {'cjk_chars': 5, 'latin_words': 2}
    assert textstats.is_code_switched(textstats.profile('我们 the roadmap'))
    assert not textstats.is_code_switched(textstats.profile('just english'))
    assert textstats.join_tokens(['hello', 'world']) == 'hello world'
    assert textstats.join_tokens(['我们', '今天']) == '我们今天'
    assert textstats.join_tokens(['我们', 'project', '今天']) == '我们 project 今天'
    assert textstats.join_tokens(['我们', '。', 'roadmap']) == '我们。roadmap'
    assert textstats.join_tokens(['roadmap', '2026', '', '  ', 'q4']) == 'roadmap 2026 q4'


def test_production_view_joins_segments_and_names_dominant_provider():
    record = _row('rec-p', '2026-11-27T10:00:00+00:00', [_seg('hello'), _seg('世界', 'soniox'), _seg('again')])
    view = preview.production_view(record)
    assert view['text'] == 'hello 世界 again'
    assert view['dominant_provider'] == 'parakeet'
    assert view['providers'] == ['parakeet', 'soniox']
    assert view['cjk_chars'] == 2 and view['latin_words'] == 2


def test_outputs_are_private_and_summary_holds_counts_only(tmp_path):
    snap, audio = _fixture(tmp_path)
    start, end = _start_end()
    result = preview.run_preview(_config(tmp_path, snap, audio, ScriptedEngine(), start=start, end=end))
    out = tmp_path / 'out'
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o700
    for path in [out / 'report.md', out / 'summary.json', out / 'ledger.json', *(out / 'recordings').glob('*.json')]:
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600, path.name
    summary_text = (out / 'summary.json').read_text(encoding='utf-8')
    assert '我们' not in summary_text and 'roadmap' not in summary_text
    for rid in ('rec-a', 'rec-b', 'rec-c', 'rec-d', 'rec-e'):
        assert rid not in summary_text
    assert set(result.summary) >= {'coverage', 'engine_results', 'before', 'after', 'spend', 'by_production_provider'}
    assert sorted(p.name for p in (out / 'recordings').iterdir()) == [
        'rec-a.json',
        'rec-b.json',
        'rec-c.json',
        'rec-d.json',
        'rec-e.json',
    ]


def test_report_has_coverage_totals_provider_breakdown_and_side_by_side(tmp_path):
    snap, audio = _fixture(tmp_path)
    start, end = _start_end()
    result = preview.run_preview(_config(tmp_path, snap, audio, ScriptedEngine(), start=start, end=end))
    text = (tmp_path / 'out' / 'report.md').read_text(encoding='utf-8')
    assert '## Coverage' in text and '## By production stt_provider' in text
    assert '## Largest CJK changes (top 25)' in text
    assert '我们 roadmap' in text  # the engine text: CJK then a Latin word, one space between
    # compared: rec-a (production CJK 6), rec-b (CJK 2), rec-d (no CJK in production, engine CJK 2)
    assert result.summary['compared'] == 3
    assert result.summary['before']['cjk_chars'] == 8
    assert result.summary['after']['cjk_chars'] == 6
    assert result.summary['recordings_zero_to_cjk'] == 1  # only rec-d goes from 0 CJK to more than 0


def test_fake_engine_is_deterministic_and_counts_calls():
    engine = engines.FakeEngine()
    first = engine.transcribe(b'audio-one', 2.0)
    second = engine.transcribe(b'audio-one', 2.0)
    assert first == second
    assert engine.calls == 2


def test_soniox_engine_calls_product_client_with_failover_and_env_key(monkeypatch):
    from utils.stt import soniox_batch

    seen = {}

    def fake_transcribe(audio, duration, **kwargs):
        seen['args'] = (len(audio), duration)
        seen['kwargs'] = kwargs
        seen['env'] = os.environ.get('SONIOX_API_KEY')
        return [{'text': 'hi', 'timestamp': [0.0, 0.5], 'speaker': 'SPEAKER_00'}], 'multi'

    monkeypatch.setenv('SONIOX_API_KEY', 'placeholder-for-restore')
    monkeypatch.setattr(soniox_batch, 'transcribe', fake_transcribe)
    engine = engines.SonioxEngine('synthetic-key')
    words, language = engine.transcribe(b'0123', 1.5)
    assert words[0]['text'] == 'hi' and language == 'multi'
    assert seen['kwargs'] == {'failover': True}
    assert seen['args'] == (4, 1.5)
    assert seen['env'] == 'synthetic-key'
    assert engine.model == 'stt-async-v6'


def test_key_file_must_be_owner_only_and_is_never_echoed(tmp_path):
    key = tmp_path / 'key.env'
    key.write_text('SONIOX_API_KEY=synthetic-key-value\n')
    os.chmod(key, 0o644)
    with pytest.raises(StoreRefused):
        inputs.read_key_file(key)
    os.chmod(key, 0o600)
    assert inputs.read_key_file(key) == 'synthetic-key-value'
    empty = tmp_path / 'empty.env'
    empty.write_text('OTHER=1\n')
    os.chmod(empty, 0o600)
    with pytest.raises(ValueError) as refused:
        inputs.read_key_file(empty)
    assert 'synthetic' not in str(refused.value)


def test_out_inside_a_git_worktree_is_refused(tmp_path):
    repo = tmp_path / 'repo'
    (repo / '.git').mkdir(parents=True)
    snap, audio = _fixture(tmp_path)
    config = _config(tmp_path, snap, audio, ScriptedEngine(), out=repo / 'out')
    with pytest.raises(StoreRefused):
        preview.run_preview(config)


def test_cli_runs_fake_engine_end_to_end_and_refuses_soniox_without_key(tmp_path, capsys):
    snap, audio = _fixture(tmp_path)
    start, end = _start_end()
    base = [
        'retranscribe',
        'preview',
        '--snapshot',
        str(snap),
        '--audio-dir',
        str(audio),
        '--out',
        str(tmp_path / 'out'),
        '--start',
        start.isoformat(),
        '--end',
        end.isoformat(),
        '--budget-usd',
        '10',
    ]
    assert cli.main([*base, '--engine', 'fake', '--json']) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary['engine'] == 'fake'
    assert summary['coverage']['selected'] == 5
    assert cli.main([*base[:-2], '--budget-usd', '10', '--engine', 'soniox', '--out', str(tmp_path / 'o2')]) == 2
    assert 'needs --key-file' in capsys.readouterr().err
