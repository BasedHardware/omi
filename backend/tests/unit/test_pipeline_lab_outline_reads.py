"""The offline token benchmark: how often the outline model reads each spoken token, per arm."""

import pytest

from testing.pipeline_lab import experiment, outline_reads
from utils.conversations.v3 import outline_incremental


@pytest.fixture(scope='module')
def streams():
    return outline_reads.benchmark(outline_reads.approximate_tokens)['streams']


def test_a_growing_stretch_is_read_about_once(streams):
    for name in ('grow_2h_every_10min', 'grow_2h_every_3min'):
        rows = streams[name]
        assert rows['main']['speech_reads'] > 6
        assert rows['incremental']['speech_reads'] < 1.15
        assert rows['incremental']['input_per_audio_hour'] < rows['main']['input_per_audio_hour'] / 3


def test_revised_and_late_speech_is_reread_only_from_the_change(streams):
    for name in ('revised_tail_1h_every_6min', 'late_fill_1h_every_10min'):
        assert streams[name]['incremental']['speech_reads'] < 1.75 < streams[name]['main']['speech_reads']


def test_a_stretch_that_never_grows_costs_the_same(streams):
    rows = streams['short_4min_once']
    ours, main = ({k: v for k, v in rows[arm].items() if k != 'same_cuts'} for arm in ('incremental', 'main'))
    assert ours == main


def test_the_saving_is_the_products_own_continuation(monkeypatch, streams):
    monkeypatch.setattr(outline_incremental, 'carried', lambda *args: None)
    passes = outline_reads.streams()['grow_2h_every_10min']
    without = outline_reads.measure(passes, 'incremental', outline_reads.approximate_tokens)
    assert without['input'] == streams['grow_2h_every_10min']['main']['input']


def test_every_stream_ends_on_the_same_cuts(streams):
    assert all(rows['incremental']['same_cuts'] for rows in streams.values())


def test_live_replays_two_controls_and_one_incremental_arm(monkeypatch, tmp_path, capsys):
    ran = {}
    monkeypatch.setenv('OMI_PIPELINE_LAB_ROOT', str(tmp_path))
    monkeypatch.setattr(experiment, 'run_experiment', lambda **kw: ran.update(kw) or {'status': 'ok'})
    monkeypatch.setattr(experiment, 'compare', lambda **kw: ran.update(compare=kw) or {})
    monkeypatch.setattr(experiment, 'format_markdown', lambda card: 'scorecard')
    argv = '--live --days d1,d2 --name x --budget-usd 0.3 --llm-upstream http://lab.invalid'.split()
    assert outline_reads.main(argv) == 0 and 'scorecard' in capsys.readouterr().out
    switches = {arm: spec['env']['OMI_V3_OUTLINE_INCREMENTAL_PERCENT'] for arm, spec in ran['plan'].items()}
    assert switches == {'x-main': '0', 'x-noise': '0', 'x-incremental': '100'}
    assert ran['budget_usd'] == 0.3 and ran['compare']['noise_arm'] == 'x-noise'


def test_live_refuses_to_run_without_a_budget():
    with pytest.raises(SystemExit):
        outline_reads.main(['--live', '--days', 'd1', '--llm-upstream', 'http://lab.invalid'])
