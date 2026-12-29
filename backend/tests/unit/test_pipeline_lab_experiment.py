"""Hill-climb metrics and the experiment runner/scorecard, on synthetic run directories."""

import json
from pathlib import Path

import pytest

from testing.pipeline_lab import experiment
from testing.pipeline_lab.cli import main as cli_main
from testing.pipeline_lab.quality_metrics import (
    all_lane_cost,
    dup_adjacent_title,
    experiment_metrics,
    hidden_real_min,
    recording_topic_burial,
    title_lag,
    title_lang_mismatch,
)

ENGLISH = 'so we should ship the package today and then I will check the tracking number with you later okay'


def card(minute, title, *, shown=True, minutes=5, text=ENGLISH, overview='', cid=None, language='en', **v3):
    start = f'2026-12-07T20:{minute:02d}:00+00:00'
    end_minute = minute + minutes
    end = f'2026-12-07T{20 + end_minute // 60}:{end_minute % 60:02d}:00+00:00'
    return {
        'id': cid or f'c{minute}',
        'started_at': start,
        'finished_at': end,
        'shown_on_home': shown,
        'language': language,
        'structured': {'title': title, 'overview': overview, 'sections': []},
        'segments': [{'start': 0, 'end': 5, 'text': text, 'is_user': True}],
        'v3': {'kind': 'conversation', **v3},
    }


# ---- dup_adjacent_title (bc) ---------------------------------------------------------------------------------


def test_dup_adjacent_title_counts_neighbours_in_start_order_only():
    rows = [
        card(10, 'Driving and scooter controls'),
        card(0, 'Driving and scooter controls'),  # out of order on disk: sorted by started_at
        card(5, 'DRIVING and scooter controls!'),  # same normalized tokens
        card(20, 'Lunch'),
        card(25, 'Driving and scooter controls', shown=False),  # hidden cards do not count
        card(30, 'Lunch'),  # the hidden card in between is skipped: the previous shown card is Lunch
    ]
    assert dup_adjacent_title(rows) == 3


def test_dup_adjacent_title_ignores_empty_titles():
    assert dup_adjacent_title([card(0, ''), card(5, '')]) == 0


# ---- title_lang_mismatch (N05) -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('title', 'expected'),
    [
        ('Brief Japanese exchange', 1),
        ('Japanese speech and package chat', 1),
        ('Norwegian captions', 1),
        ('Korean speech', 1),
        ('Foreign-language audio', 1),
        ('Conversation in Chinese', 1),
        ('Japanese food tour planning', 0),
        ('Trip to Japan and Japanese culture', 0),
        ('Japanese lesson homework', 0),
        ('Package tracking', 0),
    ],
)
def test_title_lang_mismatch_flags_language_labels_on_english_cards(title, expected):
    assert title_lang_mismatch([card(0, title)]) == expected


def test_title_lang_mismatch_spares_cards_that_really_are_in_that_language():
    rows = [
        card(0, 'Japanese speech', text='今日はいい天気ですね。そうですね、散歩に行きましょう。', language='ja'),
        card(5, 'Norwegian captions', text='det er en fin dag i dag og vi skal gå på tur', language='no'),
        card(10, 'Norwegian captions', text='det er en fin dag i dag og vi skal gå på tur', language=''),
        card(15, 'Brief Japanese exchange', shown=False),
    ]
    assert title_lang_mismatch(rows) == 0


# ---- title_lag ------------------------------------------------------------------------------------------------


def test_title_lag_counts_titles_that_name_only_the_previous_card():
    long_text = ' '.join(['word'] * 150)
    rows = [
        card(0, 'Coffee', text=long_text, overview='wedding photos and coffee beans'),
        card(5, 'Wedding photos', text=long_text, overview='experiment pipeline charts and staffing'),  # lag
        card(10, 'Experiment pipeline', text=long_text, overview='experiment pipeline review'),  # own match
        card(15, 'Staffing budget', text='too short', overview='nothing'),  # under 150 words
    ]
    assert title_lag(rows) == {'title_lag': 1, 'title_lag_eligible': 3}


# ---- hidden_real_min (N01) ------------------------------------------------------------------------------------


def test_hidden_real_min_counts_truth_covered_only_by_hidden_cards():
    rows = [
        card(0, 'a', shown=False, minutes=30),  # 20:00-20:30 hidden
        card(10, 'b', minutes=10),  # 20:10-20:20 shown, overlaps the hidden card
        card(40, 'c', shown=False, minutes=10),  # 20:40-20:50 hidden, outside the truth
    ]
    truth = [
        {'start': '2026-12-07T20:05:00+00:00', 'end': '2026-12-07T20:25:00+00:00', 'label': 'private'},
        {'start': '2026-12-07T20:20:00+00:00', 'end': '2026-12-07T20:28:00+00:00'},  # overlapping truth: union
        {'start': 'garbage', 'end': None},
    ]
    # Truth union 20:05-20:28 (23 min); hidden covers all of it; shown covers 20:10-20:20 -> 13 min hidden-only.
    assert hidden_real_min(rows, truth) == 13.0


# ---- recording_topic_burial (H15 20:34) -----------------------------------------------------------------------


def _burial_rows(title='Coffee and wedding photos', locked=True, kind='conversation'):
    coffee = ' '.join(['coffee wedding photos album'] * 20)
    work = ' '.join(['experiment pipeline charts staffing dashboard'] * 20)
    row = card(16, title, minutes=34, cid='card', title_locked=locked)
    row['v3']['kind'] = kind
    row['recordings'] = ['r1', 'r2']
    row['segments'] = [
        {'start': 0, 'end': 600, 'text': coffee, 'is_user': True},
        {'start': 1100, 'end': 1500, 'text': work, 'is_user': True},  # 20:34:20, inside r2
    ]
    recordings = [
        {'id': 'r1', 'started_at': '2026-12-07T20:16:00+00:00', 'finished_at': '2026-12-07T20:34:00+00:00',
         'words': 400, 'conversations': ['card']},
        {'id': 'r2', 'started_at': '2026-12-07T20:34:00+00:00', 'finished_at': '2026-12-07T20:46:00+00:00',
         'words': 400, 'conversations': ['card']},
    ]  # fmt: skip
    return [row], recordings


def test_recording_topic_burial_catches_an_unrelated_recording_in_a_locked_card():
    rows, recordings = _burial_rows()
    assert recording_topic_burial(rows, recordings) == 1


@pytest.mark.parametrize(
    'variant',
    [
        {'title': 'Coffee, wedding photos and experiment pipeline'},  # the title names the recording
        {'locked': False},
        {'kind': 'media'},
    ],
)
def test_recording_topic_burial_spares_named_unlocked_or_media_cards(variant):
    rows, recordings = _burial_rows(**variant)
    assert recording_topic_burial(rows, recordings) == 0


def test_burial_requires_ten_minutes_inside_card_and_counts_a_split_recording_once():
    rows, recordings = _burial_rows()
    split = {**recordings[1], 'started_at': '2026-12-07T20:34:00+00:00', 'finished_at': '2026-12-07T21:05:00+00:00'}
    rows[0]['finished_at'] = '2026-12-07T20:40:00+00:00'
    assert recording_topic_burial(rows, [split]) == 0
    rows, recordings = _burial_rows()
    assert recording_topic_burial([*rows, {**rows[0], 'id': 'other'}], recordings) == 1


def test_recording_topic_burial_skips_short_recordings_and_majority_recordings():
    rows, recordings = _burial_rows()
    short = [{**recordings[1], 'finished_at': '2026-12-07T20:38:00+00:00', 'words': 100}]
    assert recording_topic_burial(rows, short) == 0
    longer = [{**recordings[1], 'finished_at': '2026-12-07T20:50:00+00:00'}]  # 16 of 34 min: still under half
    assert recording_topic_burial(rows, longer) == 1
    rows[0]['started_at'] = '2026-12-07T20:30:00+00:00'  # card 20:30-20:50: the recording is 12 of its 20 min
    assert recording_topic_burial(rows, recordings[1:]) == 0


# ---- all_lane_cost (H15 notes/side jump) and non_200_calls ---------------------------------------------------


def _call(feature=None, stage=None, tokens_in=1_000_000, tokens_out=0, status=200, **extra):
    return {
        'feature': feature,
        'stage': stage,
        'tokens_in': tokens_in,
        'tokens_out': tokens_out,
        'status': status,
        **extra,
    }


def test_all_lane_cost_splits_lanes_at_uniform_rates():
    calls = [
        _call('conversation_v3_outline', tokens_out=1_000_000),  # 0.10 + 0.60
        _call(stage='conversation_v3_single_pass'),  # outline lane: 0.10
        _call('conv_structure', 'v3_notes'),  # notes: 0.10
        _call('memories', 'v3_notes', cache_hit=True),  # side: priced even when the proxy served it
        _call('conversation_v3_live_title'),  # other
        _call('daily_summary', status=502),
        _call('daily_summary', status=None),
    ]
    cost = all_lane_cost(calls)
    assert cost['all_lane_cost_outline_usd'] == pytest.approx(0.8)
    assert cost['all_lane_calls_outline'] == 2
    assert cost['all_lane_cost_notes_usd'] == pytest.approx(0.1)
    assert cost['all_lane_cost_side_usd'] == pytest.approx(0.1)
    assert cost['all_lane_cost_other_usd'] == pytest.approx(0.3)
    assert cost['all_lane_cost_total_usd'] == pytest.approx(1.3)
    assert cost['non_200_calls'] == 1


def test_all_lane_cost_prices_provider_cached_input_from_the_proxy_cache(tmp_path):
    key = 'ab' * 16
    body = {'model': 'm', 'usage': {'prompt_tokens': 1_000_000, 'completion_tokens': 0,
                                    'prompt_tokens_details': {'cached_tokens': 500_000}}}  # fmt: skip
    entry = tmp_path / 'cache' / 'llm' / key[:2] / f'{key}.json'
    entry.parent.mkdir(parents=True)
    entry.write_text(json.dumps({'status': 200, 'body': json.dumps(body)}))
    cost = all_lane_cost([_call('conv_structure', request_key=key, stream=False)], tmp_path)
    assert cost['all_lane_cost_notes_usd'] == pytest.approx(0.5 * 0.10 + 0.5 * 0.01)
    assert all_lane_cost([_call('conv_structure', request_key=key)])['all_lane_cost_notes_usd'] == pytest.approx(0.1)


# ---- synthetic runs ----------------------------------------------------------------------------------------


def write_run(root: Path, run_id: str, rows, calls=(), recordings=(), day='2026-12-07'):
    run = root / 'runs' / run_id
    (run / 'conversations').mkdir(parents=True)
    for row in rows:
        (run / 'conversations' / f'{row["id"]}.json').write_text(json.dumps(row))
    (run / 'llm_calls.jsonl').write_text(''.join(json.dumps(call) + '\n' for call in calls))
    (run / 'v3_recordings.json').write_text(json.dumps({'rows': list(recordings)}))
    (run / 'run.json').write_text(json.dumps({'run_id': run_id, 'day_id': day, 'status': 'complete'}))
    return run


def test_experiment_metrics_reads_a_run_directory(tmp_path):
    rows, recordings = _burial_rows()
    run = write_run(tmp_path, '2026-12-07-h15on', rows, [_call('conv_structure', 'v3_notes')], recordings)
    values = experiment_metrics(run)
    assert values['recording_topic_burial'] == 1
    assert values['all_lane_cost_notes_usd'] == pytest.approx(0.1)
    assert values['non_200_calls'] == 0
    assert 'hidden_real_min' not in values
    assert experiment_metrics(run, ground_truth=[])['hidden_real_min'] == 0


# ---- runner: sanitizing, fail-fast, cache-preserving retry ---------------------------------------------------


def test_simulated_task_ids_repeat_by_day_and_leave_other_writes_alone(monkeypatch):
    from contextlib import ExitStack

    from google.cloud.firestore_v1.collection import CollectionReference
    from testing.pipeline_lab.v3.product import install_action_item_ids

    monkeypatch.setattr(CollectionReference, 'document', lambda self, document_id=None: document_id)
    tasks = CollectionReference('action_items')
    others = CollectionReference('conversations')

    def sample(day):
        with ExitStack() as stack:
            install_action_item_ids(stack, day)
            assert others.document() is None
            assert tasks.document('imported') == 'imported'
            return tasks.document(), tasks.document()

    first, second = sample('2026-12-12')
    assert first != second and len(first) == len(second) == 20
    assert (first, second) == sample('2026-12-12')
    assert first != sample('2026-12-13')[0]
    assert tasks.document() is None


def test_slug_and_project_id_are_valid_and_distinct():
    assert experiment.slug('H15_On') == 'h15-on'
    assert experiment.project_id('2026-12-07-h15-on') == 'demo-omi-2026-12-07-h15-on'
    long_a = experiment.project_id('2026-12-07-a-very-long-arm-label-one')
    long_b = experiment.project_id('2026-12-07-a-very-long-arm-label-two')
    assert len(long_a) <= 30 and long_a != long_b and long_a.startswith('demo-')
    with pytest.raises(experiment.ExperimentError):
        experiment.slug('__')


@pytest.fixture(autouse=True)
def backend_tree(monkeypatch):
    # The synthetic checkout has no Git history.
    monkeypatch.setattr(experiment.CodeState, '__init__', lambda self, repo: None)
    monkeypatch.setattr(experiment.CodeState, 'tree_key', lambda self: 'tree-a')


class FakeLaunch:
    """Writes a run per launch; ``bad`` lists run ids whose LLM log carries a 502."""

    def __init__(self, root, bad=(), exit_codes=None):
        self.root, self.bad, self.exit_codes, self.runs = root, set(bad), exit_codes or {}, []

    def __call__(self, *, run_id, overlay, day, **_):
        assert json.loads(overlay.read_text())['env']['X'] == '1'
        self.runs.append(run_id)
        calls = [_call('conversation_v3_outline', status=502 if run_id in self.bad else 200)]
        write_run(self.root, run_id, [card(0, 'a')], calls, day=day)
        return self.exit_codes.get(run_id, 0)


def _plan(tmp_path, arms=('S1',)):
    return {arm: {'worktree': str(tmp_path), 'overlay': str(_overlay(tmp_path))} for arm in arms}


def _overlay(tmp_path):
    path = tmp_path / 'overlay.json'
    path.write_text(json.dumps({'env': {'X': '1'}}))
    return path


def _run(tmp_path, launch, arms=('S1',), days=('2026-12-07',)):
    return experiment.run_experiment(
        root=tmp_path, name='exp', plan=_plan(tmp_path, arms), days=list(days), budget_usd=1.0, launch=launch,
        log=lambda line: None,
    )  # fmt: skip


def test_runner_retries_a_502_run_once_against_the_same_cache(tmp_path):
    launch = FakeLaunch(tmp_path, bad={'2026-12-07-s1'})
    manifest = _run(tmp_path, launch)
    assert launch.runs == ['2026-12-07-s1', '2026-12-07-s1-r1']
    assert manifest['status'] == 'ok'
    assert manifest['runs']['2026-12-07/s1']['run_id'] == '2026-12-07-s1-r1'
    saved = json.loads((tmp_path / 'experiments' / 'exp.json').read_text())
    assert saved['measurement_validity'] == 'valid'
    assert saved['runs']['2026-12-07/s1']['status'] == 'ok'


def test_runner_fails_fast_when_the_retry_still_has_502s(tmp_path):
    launch = FakeLaunch(tmp_path, bad={'2026-12-07-s1', '2026-12-07-s1-r1'})
    manifest = _run(tmp_path, launch, arms=('S1', 'bc'), days=('2026-12-07', '2026-12-08'))
    assert manifest['status'] == 'failed'
    assert manifest['measurement_validity'] == 'invalid-test'
    assert launch.runs == ['2026-12-07-s1', '2026-12-07-s1-r1']  # nothing after the failure
    assert manifest['runs']['2026-12-07/s1']['status'] == 'failed'


def test_runner_does_not_retry_a_crashed_replay_and_stops(tmp_path):
    launch = FakeLaunch(tmp_path, exit_codes={'2026-12-07-s1': 3})
    manifest = _run(tmp_path, launch, days=('2026-12-07', '2026-12-08'))
    assert manifest['status'] == 'failed' and launch.runs == ['2026-12-07-s1']


def test_runner_resumes_past_accepted_runs(tmp_path):
    _run(tmp_path, FakeLaunch(tmp_path))
    launch = FakeLaunch(tmp_path)
    manifest = _run(tmp_path, launch, days=('2026-12-07', '2026-12-08'))
    assert launch.runs == ['2026-12-08-s1'] and manifest['status'] == 'ok'


def test_runner_keeps_earlier_arms_and_days_in_the_manifest(tmp_path):
    _run(tmp_path, FakeLaunch(tmp_path))
    manifest = _run(tmp_path, FakeLaunch(tmp_path), arms=('bc',), days=('2026-12-08',))
    assert manifest['measurement_validity'] == 'invalid-test'
    assert manifest['arms'] == ['s1', 'bc'] and manifest['days'] == ['2026-12-07', '2026-12-08']


# ---- compare --------------------------------------------------------------------------------------------------


def _arm_runs(root, arm, *, dups, notes_calls, status=200):
    rows = [card(0, 'Same'), *([card(5, 'Same')] if dups else []), card(10, 'Other')]
    calls = [_call('conv_structure', 'v3_notes', status=status) for _ in range(notes_calls)]
    write_run(root, f'2026-12-07-{arm}', rows, calls)


def test_compare_judges_deltas_against_the_noise_floor(tmp_path):
    _arm_runs(tmp_path, 's1', dups=False, notes_calls=10)
    _arm_runs(tmp_path, 's2', dups=False, notes_calls=11)
    _arm_runs(tmp_path, 'bc', dups=True, notes_calls=12)
    card_ = experiment.compare(root=tmp_path, arms=['bc'], days=['2026-12-07'], baseline='S1', noise_arm='S2')
    assert list(card_['totals']) == ['s1', 's2', 'bc']
    assert card_['deltas']['bc']['dup_adjacent_title'] == {'delta': 1, 'pct': None, 'beyond_noise': True}
    notes = card_['deltas']['bc']['all_lane_cost_notes_usd']
    assert notes['beyond_noise'] is True and notes['pct'] == pytest.approx(20.0)
    assert card_['deltas']['s2']['all_lane_cost_notes_usd']['beyond_noise'] is None
    text = experiment.format_markdown(card_)
    assert '| dup_adjacent_title | 0 | 0 (+0) | 1 (+1) ** |' in text
    assert 'Same' not in text and 'Other' not in text  # titles never print


def test_compare_unions_speech_and_weights_fragmentation_by_total_speech(tmp_path):
    first = card(0, 'First')
    first['segments'][0]['end'] = 120
    second = card(1, 'Second')
    second['segments'][0]['end'] = 120
    run = write_run(tmp_path, 'day1-base', [first, second], day='day1')
    summary = {
        'highlights': [{'conversation_ids': ['a', 'b']}, {'conversation_ids': ['b']}],
        'overview': 'Recap\n- One (18m)\n- Two (8m)\n- Three',
    }
    (run / 'day.json').write_text(json.dumps({'daily_summary': summary}))
    write_run(tmp_path, 'day2-base', [first, {**second, 'discarded': True}], day='day2')
    result = experiment.compare(root=tmp_path, arms=['base'], days=['day1', 'day2'], baseline='base')
    totals = result['totals']['base']
    assert totals['daily_highlight_episodes'] == 2
    assert totals['daily_overflow_mentions'] == 2
    assert totals['speech_hours'] == pytest.approx(5 / 60, abs=1e-6)
    assert totals['cards_per_speech_hour'] == 36


def test_compare_refuses_a_manifest_run_recorded_as_failed(tmp_path):
    _arm_runs(tmp_path, 's1', dups=False, notes_calls=1)
    _arm_runs(tmp_path, 'bc', dups=False, notes_calls=1)
    (tmp_path / 'experiments').mkdir()
    manifest = {
        'runs': {
            '2026-12-07/s1': {'status': 'ok', 'run_id': '2026-12-07-s1'},
            '2026-12-07/bc': {'status': 'failed', 'run_id': '2026-12-07-bc'},
        }
    }
    (tmp_path / 'experiments' / 'exp.json').write_text(json.dumps(manifest))
    with pytest.raises(experiment.ExperimentError, match='recorded as failed'):
        experiment.compare(root=tmp_path, arms=['bc'], days=['2026-12-07'], baseline='S1', name='exp')


def test_compare_refuses_a_502_poisoned_run(tmp_path):
    _arm_runs(tmp_path, 's1', dups=False, notes_calls=1)
    _arm_runs(tmp_path, 'h15on', dups=False, notes_calls=1, status=502)
    with pytest.raises(experiment.ExperimentError, match='h15on'):
        experiment.compare(root=tmp_path, arms=['h15on'], days=['2026-12-07'], baseline='s1')


def test_cli_compare_prints_numbers_only(tmp_path, capsys):
    _arm_runs(tmp_path, 's1', dups=False, notes_calls=1)
    _arm_runs(tmp_path, 'bc', dups=True, notes_calls=1)
    truth = tmp_path / 'truth.jsonl'
    truth.write_text(json.dumps({'start': '2026-12-07T20:00:00+00:00', 'end': '2026-12-07T20:01:00+00:00',
                                 'label': 'secret label'}) + '\n')  # fmt: skip
    code = cli_main(['--root', str(tmp_path), 'experiment', 'compare', '--arms', 'bc', '--baseline', 's1',
                     '--days', '2026-12-07', '--ground-truth', str(truth), '--json'])  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0
    body = json.loads(out)
    assert body['totals']['bc']['hidden_real_min'] == 0
    assert 'secret' not in out and 'Same' not in out and 'c0' not in out
    code = cli_main(['--root', str(tmp_path), 'experiment', 'compare', '--arms', 'zz', '--baseline', 's1',
                     '--days', '2026-12-07'])  # fmt: skip
    assert code == 2


@pytest.mark.parametrize('days', [[], [''], ['day', 'day'], ['D_1', 'd-1']])
def test_bad_days_never_launch_or_score(tmp_path, days):
    launch = FakeLaunch(tmp_path)
    with pytest.raises(experiment.ExperimentError, match='day'):
        _run(tmp_path, launch, days=days)
    assert not launch.runs
    with pytest.raises(experiment.ExperimentError, match='day'):
        experiment.compare(root=tmp_path, arms=['x'], baseline='x', days=days)


def test_colliding_arms_and_noise_are_refused(tmp_path):
    labels = ['H15_on', 'h15-on']
    plan = tmp_path / 'plan.json'
    plan.write_text(json.dumps(_plan(tmp_path, labels)))
    with pytest.raises(experiment.ExperimentError, match='duplicate arm'):
        experiment.load_plan(plan)
    with pytest.raises(experiment.ExperimentError, match='duplicate arm'):
        _run(tmp_path, FakeLaunch(tmp_path), arms=labels)
    with pytest.raises(experiment.ExperimentError, match='duplicate arm'):
        experiment.compare(root=tmp_path, arms=labels, baseline='base', days=['d'])
    with pytest.raises(experiment.ExperimentError, match='noise arm'):
        experiment.compare(root=tmp_path, arms=['bc'], baseline=labels[0], noise_arm=labels[1], days=['d'])


@pytest.mark.parametrize('change', ['overlay', 'backend', 'code', 'llm_mode', 'llm_upstream', 'budget_usd', 'day'])
def test_resume_rejects_changed_inputs_without_disclosing_them(tmp_path, change, monkeypatch):
    launch = FakeLaunch(tmp_path)
    plan = _plan(tmp_path)
    options = dict(root=tmp_path, name='exp', days=['d'], plan=plan, budget_usd=1.0, launch=launch)
    manifest = experiment.run_experiment(**options)
    assert str(tmp_path) not in json.dumps(manifest)
    if change == 'overlay':
        Path(plan['S1']['overlay']).write_text('{"env":{"X":"secret"}}')
    elif change == 'backend':
        plan['S1']['worktree'] = str(tmp_path / 'other')
    elif change == 'code':
        monkeypatch.setattr(experiment.CodeState, 'tree_key', lambda self: 'tree-b')
    elif change == 'day':
        folder = tmp_path / 'corpus/d'
        folder.mkdir(parents=True)
        (folder / 'day.json').write_text('{"source_snapshot":"changed"}')
    else:
        options[change] = {'llm_mode': 'replay', 'llm_upstream': 'secret', 'budget_usd': 2.0}[change]
    with pytest.raises(experiment.ExperimentError, match='inputs') as error:
        experiment.run_experiment(**options)
    assert 'secret' not in str(error.value) and launch.runs == ['d-s1']


def test_resume_requires_an_intact_accepted_run(tmp_path):
    launch = FakeLaunch(tmp_path)
    _run(tmp_path, launch)
    (tmp_path / 'runs/2026-12-07-s1/run.json').unlink()
    with pytest.raises(experiment.ExperimentError, match='missing'):
        _run(tmp_path, launch)
    assert len(launch.runs) == 1


def test_zero_exit_without_artifacts_is_invalid(tmp_path):
    receipt = _run(tmp_path, lambda **kw: 0)
    assert receipt['measurement_validity'] == 'invalid-test' and receipt['status'] == 'failed'


def test_named_compare_requires_acceptance_except_explicit_other_store(tmp_path):
    other = tmp_path / 'other'
    _arm_runs(tmp_path, 's1', dups=False, notes_calls=1)
    _arm_runs(tmp_path, 'bc', dups=False, notes_calls=1)
    _arm_runs(other, 'bc', dups=True, notes_calls=2)
    options = dict(root=tmp_path, arms=['bc'], days=['2026-12-07'], baseline='s1', name='exp')
    with pytest.raises(experiment.ExperimentError, match='manifest'):
        experiment.compare(**options)
    (tmp_path / 'experiments').mkdir()
    runs = {'2026-12-07/s1': {'status': 'ok', 'run_id': '2026-12-07-s1'}}
    path = tmp_path / 'experiments/exp.json'
    path.write_text(json.dumps({'runs': runs}))
    with pytest.raises(experiment.ExperimentError, match='no accepted run'):
        experiment.compare(**options)
    result = experiment.compare(**options, roots={'bc': other})
    assert result['measurement_validity'] == 'valid' and result['totals']['bc']['live_cards'] == 3
    runs['2026-12-07/bc'] = runs['2026-12-07/s1']
    path.write_text(json.dumps({'runs': runs}))
    with pytest.raises(experiment.ExperimentError, match='duplicate run'):
        experiment.compare(**options)


def test_cli_rejected_comparison_is_invalid(tmp_path, capsys):
    code = cli_main(
        [
            '--root',
            str(tmp_path),
            'experiment',
            'compare',
            '--name',
            'x',
            '--arms',
            'bc',
            '--days',
            'd,',
            '--baseline',
            'base',
            '--json',
        ]
    )
    assert code == 2
    assert json.loads(capsys.readouterr().err)['measurement_validity'] == 'invalid-test'
