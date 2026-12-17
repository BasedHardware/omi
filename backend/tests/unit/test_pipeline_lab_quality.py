from __future__ import annotations

import json
from pathlib import Path

import pytest

from testing.pipeline_lab import cli, determinism
from testing.pipeline_lab.compare_metrics import quality_metrics, report
from testing.pipeline_lab.day.sequence import accumulate
from testing.pipeline_lab.quality_metrics import card_facts, llm_metrics, repeat_loops, summarize, _tokens
from testing.pipeline_lab.scenario import metrics
from testing.pipeline_lab.v3.feed import apply_stt_cassette


def _row(start, end, *, text='', title='Untitled', owner=False, **fields):
    return {
        'started_at': f'2026-01-02T{start}Z',
        'finished_at': f'2026-01-02T{end}Z',
        'structured': {'title': title},
        'segments': [{'text': text, 'is_user': owner}],
        **fields,
    }


def _json(path, payload):
    path.write_text(json.dumps(payload))


def test_quality_card_totals_leakage_and_attribution():
    raw = [
        _row('00:00:00', '00:10:00', text='one blue dot. One blue dot! ONE blue dot.', owner=True),
        _row('00:08:00', '00:12:00', text='uno dos tres', title='Paint colors', v3={'kind': 'media'}),
        _row('00:12:00', '00:12:15', text='uno dos tres', v3={'kind': 'voice_work'}),
    ]
    cards = [
        card_facts(raw[0], shown=True, memories=1, actions=0),
        card_facts(raw[1], shown=True, memories=2, actions=0),
        card_facts(raw[2], shown=False, memories=1, actions=3),
    ]
    scored = summarize(cards, summary={'title': 'Synthetic', 'overview': 'Test'}, hidden_in_recap=1)
    assert scored == {
        'zero_owner_shown_cards': 1,
        'ungrounded_second_person_cards': 0,
        'ungrounded_second_person_rate': 0.0,
        'echo_duplicate_segments_shown': 0,
        'language_or_placeholder_title_shown_count': 1,
        'cards_total': 3,
        'cards_shown_on_home': 2,
        'cards_hidden': 1,
        'cards_under_30s': 1,
        'cards_under_2m': 1,
        'median_card_duration_s': 240,
        'pairwise_overlap_minutes': 2,
        'placeholder_or_generic_title_shown_count': 1,
        'hollow_envelope_shown_count': 1,
        'consecutive_repeat_loops_shown': 1,
        'total_words_shown': 12,
        'owner_word_share': 0.75,
        'r20261026_02_hidden_with_memories': 1,
        'r20261026_02_hidden_with_action_items': 1,
        'r20261026_02_hidden_in_daily_summary': 1,
        'uncertain_background_promoted_shown': 0,
        'r20261026_02_media_or_bg_shown': 1,
        'r20261026_02_total_leaks': 4,
        'memories_from_zero_owner_cards': 3,
        'action_items_from_zero_owner_cards': 3,
        'action_items_from_voice_work_cards': 3,
        'memories_total': 4,
        'action_items_total': 3,
        'daily_summary_present': 1,
        'daily_summary_chars': 13,
        'repeat_loops_min3_shown': 1,
        'short_shown_cards': 0,
        'compound_title_shown_count': 0,
        'language_named_title_shown_count': 0,
        'sections_exceed_segments_shown': 0,
        'zero_owner_dense_label_shown': 0,
    }


@pytest.mark.parametrize(
    ('text', 'count'),
    [
        ('test words move test words move test words move gap otro caso leve otro caso leve otro caso leve', 2),
        ('再測試。再測試！再測試', 1),
        ('συνθετική δοκιμή τώρα Συνθετική δοκιμή τώρα συνθετική δοκιμή τώρα', 1),
        ('a b c d e f a b c a b c d', 0),
        ('once twice once twice once twice', 0),
    ],
)
def test_repeat_loops(text, count):
    assert repeat_loops(_tokens(text)) == count


@pytest.mark.parametrize(
    ('text', 'count'),
    [
        ('test words move test words move test words move gap otro caso leve otro caso leve otro caso leve', 2),
        ('yeah yeah yeah yeah yeah yeah yeah yeah yeah yeah', 0),
        ('ok sure ok sure ok sure ok sure ok sure ok sure', 0),
        ('再測試。再測試！再測試', 1),
        ('好好好好好好好好好好 then one two three one two three one two three', 1),
    ],
)
def test_repeat_loops_min3_skips_short_units(text, count):
    assert repeat_loops(_tokens(text), 3) == count


def test_latency_uses_recorded_paths_excluding_effects_and_unattributed_calls():
    calls = [
        {'id': 'a', 'conversation_id': 'recording', 'stage': 'v3_outline', 'upstream_ms': 40, 'ttft_ms': 10},
        {
            'id': 'b',
            'conversation_id': 'card',
            'feature': 'conversation_v3_live_title',
            'upstream_ms': 25,
            'ttft_ms': 5,
        },
        {
            'id': 'c',
            'conversation_id': 'card',
            'feature': 'conversation_v3_summary',
            'upstream_ms': 80,
            'ttft_ms': 20,
            'tokens_in': 15,
            'tokens_out': 4,
            'usd': 0.002,
        },
        {'id': 'd', 'conversation_id': 'card', 'feature': 'memory', 'upstream_ms': 900},
        {'id': 'e', 'feature': 'memory', 'upstream_ms': 20},
    ]
    scored = llm_metrics(calls, [{'id': 'card', 'recordings': ['recording'], 'llm_call_ids': ['a']}])
    assert scored['llm_calls_total'] == 5
    assert scored['llm_calls_per_shown_card'] == 4
    assert scored['p50_title_ttft_ms'] == scored['p95_title_ttft_ms'] == 5
    assert scored['p50_notes_latency_ms'] == scored['p95_notes_latency_ms'] == 145
    assert scored['total_llm_wall_ms'] == 1065
    assert scored['max_serial_stages_per_card'] == 3
    assert scored['llm_spend_usd'] == 0.002
    assert scored['llm_input_tokens'] == 15
    assert scored['llm_output_tokens'] == 4
    assert (
        llm_metrics([{'id': 'old', 'conversation_id': 'card', 'stage': 'v3_notes'}], [{'id': 'card'}])[
            'notes_latency_samples'
        ]
        == 0
    )


def test_quality_cli_ledger_is_filtered_by_local_day_device_and_overlap(tmp_path, capsys):
    run = tmp_path / 'private_run_marker'
    (run / 'conversations').mkdir(parents=True)
    _json(run / 'quality_inputs.json', {'day': '2026-01-02', 'timezone': 'America/New_York'})
    _json(
        run / 'conversations' / 'private_handle.json',
        _row(
            '14:01:00',
            '14:04:00',
            source='desktop',
            owner=True,
            text='private text marker',
            memories=[{}],
            shown_on_home=True,
        ),
    )
    path = tmp_path / 'ledger.jsonl'
    ledger = [
        {'day': '2026-01-02', 'kind': kind, 'window': '09:02–09:05', 'devices': device, 'tags': ['private tag']}
        for kind, device in [
            ('bystander_capture', ['desktop']),
            ('attribution_error', ['mac']),
            ('title_error', ['omi']),
        ]
    ]
    path.write_text('\n'.join(map(json.dumps, ledger)))
    scored = report([run], path)[0]
    assert scored['ledger_assertions'] == 3
    assert scored['ledger_bystander_capture_flags'] == 2
    assert scored['ledger_attribution_error_flags'] == 1
    assert scored['ledger_pass_rate'] == pytest.approx(1 / 3)
    assert cli.main(['quality-report', str(run), '--ground-truth', str(path)]) == 0
    capture = capsys.readouterr()
    assert 'Run 1' in capture.out
    assert 'ledger_pass_rate' in capture.out
    assert 'private' not in capture.out + capture.err
    path.write_text('{ malformed private input')
    assert cli.main(['quality-report', str(run), '--ground-truth', str(path)]) == 2
    assert 'private' not in capsys.readouterr().err


def test_scenario_quality_registration_and_numeric_private_outputs(tmp_path):
    result = tmp_path / 'case'
    result.mkdir()
    _json(tmp_path / 'verdict.json', {'scenarios': [{'name': 'case'}]})
    _json(result / 'result.json', {'quality': {'cards_total': 2}, 'notes': 'private'})
    assert quality_metrics(tmp_path) == {'scenario_1.cards_total': 2}
    values, errors = metrics.extract(tmp_path, ['quality'])
    assert not errors
    assert values['quality.scenario_1.cards_total'] == 2


def test_cross_day_duplicate_count_follows_normalized_content_keys(tmp_path):
    (tmp_path / 'conversations').mkdir()
    _json(tmp_path / 'quality_inputs.json', {'clock_bleed_cards': 3})
    _json(tmp_path / 'day.json', {'memory_delta': {'added': [{'key': 'same', 'content': 'private text marker'}]}})
    seen = set()
    assert accumulate(tmp_path, seen)['cross_day_memory_duplicates'] == 0
    second = accumulate(tmp_path, seen)
    assert second['cross_day_memory_duplicates'] == 1
    assert second['cross_day_clock_bleed_cards'] == 3
    assert 'private' not in json.dumps(second)


def test_v3_stt_cassette_override_and_default(tmp_path):
    rows = [{'id': 'synthetic-a', 'transcript_segments': [{'text': 'stored'}]}, {'id': 'synthetic-b'}]
    assert apply_stt_cassette(rows, tmp_path, None) == {'stored': 2, 'replayed': 0}
    path = tmp_path / 'ingest'
    path.mkdir(mode=0o700)
    tmp_path.chmod(0o700)
    _json(
        path / 'synthetic-a.json',
        {
            'outcome': 'transcript',
            'language': 'en',
            'segments': [{'text': 'replacement', 'is_user': True, 'start': 2, 'end': 3}],
        },
    )
    assert apply_stt_cassette(rows, tmp_path, True) == {'stored': 1, 'replayed': 1}
    assert rows[0]['transcript_segments'][0]['text'] == 'replacement'
    assert rows[0]['transcript_segments'][0]['is_user'] is True
    assert 'transcript_segments' not in rows[1]
    assert apply_stt_cassette(rows, Path('/unused'), str(tmp_path)) == {'stored': 1, 'replayed': 1}


def test_determinism_ignores_wall_latency_fields_but_compares_llm_outputs(tmp_path):
    for side, timing in [('a', 5), ('b', 200)]:
        run = tmp_path / side
        run.mkdir()
        (run / 'llm_calls.jsonl').write_text(
            json.dumps({'output': 'synthetic', 'upstream_ms': timing, 'ttft_ms': timing})
        )
    traces = tuple(artifact for artifact in determinism.ARTIFACTS if artifact.pattern == 'llm_calls.jsonl')
    assert determinism.compare_runs(tmp_path / 'a', tmp_path / 'b', traces).same


def test_day_sequence_reuses_isolation_and_budgets_across_days(tmp_path, monkeypatch):
    from argparse import Namespace
    from contextlib import nullcontext
    from os import environ
    from types import SimpleNamespace

    from testing.pipeline_lab.day import sequence

    class SyntheticStore:
        root = tmp_path

        def read_day(self, day):
            return SimpleNamespace(day_id=day, date=day, timezone='UTC')

        def run_dir(self, run_id):
            return tmp_path / run_id

        def ledger_path(self, run_id):
            return self.run_dir(run_id) / 'ledger.json'

    store = SyntheticStore()
    peers = SimpleNamespace(redis='unused', env=lambda: {'OMI_PIPELINE_LAB_REDIS': 'unused'})
    isolation = SimpleNamespace(env=lambda: {'OMI_PIPELINE_LAB_PROJECT_ID': 'demo-unit'})
    monkeypatch.setattr(sequence, 'local_stack', lambda _: nullcontext(peers))
    monkeypatch.setattr(sequence, 'RedisSlots', lambda _: None)
    monkeypatch.setattr(sequence, 'isolated_run', lambda *_, **__: nullcontext(isolation))
    monkeypatch.setattr(sequence, 'day_has_v3', lambda *_: True)
    monkeypatch.setattr(sequence.worktrees, 'resolve_ref', lambda *_: 'pinned')
    observed = []

    def fake_run(step, overlay):
        assert overlay['model_config']['pipeline'] == 'v3'
        assert step.no_cache and step.ref == 'pinned' and step.from_stage == 'discard'
        observed.append((environ[sequence.STEP_ENV], environ['OMI_PIPELINE_LAB_PROJECT_ID'], step.budget_usd))
        directory = store.run_dir(step.day)
        directory.mkdir()
        _json(directory / 'chain_entry.json', {'pipeline': 'v3', 'driver': {'status': 'ok'}})
        _json(directory / 'day.json', {'memory_delta': {'added': [{'key': 'same'}]}})
        _json(directory / 'ledger.json', {'settled_usd': 0.123456789})
        return {'run_id': step.day, 'spend_usd': 0.123457}, 0

    args = Namespace(
        days=['2026-01-02', '2026-01-03'],
        engine='product',
        out=None,
        repo=None,
        ref='HEAD',
        tree=None,
        in_place=True,
        from_stage=None,
        stages=None,
        budget_usd=1,
    )
    result, code = sequence.run_sequence(args, store, {}, fake_run)
    assert code == 0
    assert observed == [('first', 'demo-unit', 1), ('continue', 'demo-unit', 0.876543211)]
    assert result['cross_day_memory_duplicates'] == 1
    assert result['spend_usd'] == 0.246913578
    assert sequence.STEP_ENV not in environ


def _facts(*, title='Topic', overview='', gist='', segments=(), shown=True):
    return card_facts(
        {'structured': {'title': title, 'gist': gist, 'overview': overview}, 'segments': segments},
        shown=shown,
        memories=0,
        actions=0,
    )


def test_second_person_fields_owner_visibility_and_rate():
    cards = [
        _facts(title="YOU'VE packed"),
        _facts(gist='Yourself'),
        _facts(overview='Young people'),
        _facts(overview='You', segments=[{'is_user': True, 'text': 'One'}]),
        _facts(title='Yourself', shown=False),
    ]
    scores = summarize(cards)
    assert scores['zero_owner_shown_cards'] == 3
    assert scores['ungrounded_second_person_cards'] == 2
    assert scores['ungrounded_second_person_rate'] == 0.6667
    assert summarize([])['ungrounded_second_person_rate'] == 0.0
    assert summarize([_facts(overview="You'll finish")])['ungrounded_second_person_cards'] == 1


@pytest.mark.parametrize(
    ('title', 'expected'),
    [
        ('', 1),
        ('Untitled conversation', 1),
        ('Recording · noon', 1),
        ('Recording - evening', 1),
        ('Unclear interview', 1),
        ('Fragmentary speech', 1),
        ('Unintelligible audio', 1),
        ('Norwegian closing credits', 1),
        ('Indonesian sign-off', 1),
        ('Danish spoken fragments', 1),
        ('Japanese fragments', 1),
        ('Japanese garden design', 0),
        ('Recording studio plans', 0),
    ],
)
def test_placeholder_titles(title, expected):
    cards = [_facts(title=title), _facts(title=title, shown=False)]
    assert summarize(cards)['language_or_placeholder_title_shown_count'] == expected


def test_echoes_require_adjacent_different_speakers_close_starts_and_tokens():
    def seg(start, speaker, text):
        return {'start': start, 'speaker': speaker, 'text': text}

    segments = [
        seg(3, 'a', 'ONE, two Three!'),
        seg(1, 'b', 'one two three four five'),
        seg(2, 'b', 'one two three'),
        seg(4.01, 'c', 'one two three'),
        seg(4, 'd', 'one two'),
        seg(4, 'e', 'alpha beta gamma'),
        seg(4, 'f', 'other words here'),
        seg(4, 'g', 'alpha beta gamma'),
        seg(4, None, 'alpha beta gamma'),
        seg(None, 'h', 'alpha beta gamma'),
    ]
    cards = [_facts(segments=segments), _facts(segments=segments, shown=False)]
    assert summarize(cards)['echo_duplicate_segments_shown'] == 1
    boundary = [seg(0, 'a', 'a b c d'), seg(2, 'b', 'a b c e')]
    assert summarize([_facts(segments=boundary)])['echo_duplicate_segments_shown'] == 1


def test_day_item_pairs_include_hidden_exclude_deleted_and_keep_private_text_out(tmp_path, capsys):
    from testing.pipeline_lab.chain.export import normalize_conversation
    from testing.pipeline_lab.quality_metrics import write_day_quality

    run = tmp_path / 'synthetic-private'
    rows = run / 'conversations'
    rows.mkdir(parents=True)
    corpus = tmp_path / 'corpus'
    (corpus / 'start_state').mkdir(parents=True)
    _json(corpus / 'start_state/meta.json', {'profile': {'language': 'en'}})
    for i, (shown, deleted) in enumerate([(True, False), (False, False), (True, True)]):
        tasks = ['Buy green apples', 'one'] if i == 0 else ['buy GREEN apples today', 'buy green apples', 'one']
        memories = (
            ['Synthetic private marker'] if i == 0 else ['marker synthetic private', 'private marker synthetic note']
        )
        row = normalize_conversation(
            {'id': str(i)},
            action_items=[{'description': t} for t in tasks],
            memories=[{'content': t, 'attribution' if i else 'subject_attribution': 'third_party'} for t in memories],
        )
        row.update(shown_on_home=shown, v3={'deleted': deleted})
        _json(rows / f'{i}.json', row)
    scores = write_day_quality(run, corpus)
    assert scores['action_item_duplicate_pairs'] == 3
    assert scores['memory_duplicate_pairs'] == 3
    assert scores['memory_third_party_count'] == 3
    assert cli.main(['quality-report', str(run), str(run), '--json']) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == [scores, scores]
    assert all(type(value) in (int, float) for value in scores.values())
    assert 'synthetic' not in (captured.out + captured.err).casefold()
    assert json.loads((run / 'quality.json').read_text()) == scores


@pytest.mark.parametrize('language,expected', [(None, 7), ('en', 7), ('ja', 0)])
def test_non_latin_task_letters_follow_day_language(tmp_path, language, expected):
    (tmp_path / 'conversations').mkdir()
    descriptions = ['Ж', '漢', 'かなカナ', '한', 'ع', 'अ', 'ก', 'café', 'a\u0301', '123 · 😀']
    _json(
        tmp_path / 'conversations' / 'synthetic.json',
        {
            'language': 'ja',
            'action_items': [{'description': d} for d in descriptions],
            'memories': [{'content': 'too short'}, {'content': 'too short'}],
        },
    )
    _json(tmp_path / 'day.json', {'language': language})
    scored = quality_metrics(tmp_path)
    assert scored['action_item_non_latin_count'] == expected
    assert scored['memory_duplicate_pairs'] == 0


def test_schema_covers_every_day_metric_and_quality_only_reports(tmp_path):
    from testing.pipeline_lab.quality_metrics import day_metrics
    from testing.pipeline_lab.quality_schema import QUALITY_KEYS

    _json(tmp_path / 'firestore_ops.json', {'reads': 0, 'writes': 0, 'noop_writes': 0})
    scores = day_metrics(tmp_path)
    assert set(scores) == QUALITY_KEYS
    _json(tmp_path / 'quality.json', {**scores, 'private synthetic label': 123})
    assert report([tmp_path]) == [scores]


def test_legacy_run_uses_day_owner_language_from_original_corpus(tmp_path):
    run = tmp_path / 'runs' / 'legacy'
    (run / 'conversations').mkdir(parents=True)
    _json(run / 'run.json', {'day_id': 'synthetic'})
    _json(run / 'conversations' / 'one.json', {'action_items': [{'description': '本'}]})
    corpus = tmp_path / 'corpus' / 'synthetic' / 'start_state'
    corpus.mkdir(parents=True)
    _json(corpus / 'meta.json', {'profile': {'language': 'ja'}})
    assert quality_metrics(run)['action_item_non_latin_count'] == 0
    _json(corpus / 'meta.json', {'profile': {}})
    assert quality_metrics(run)['action_item_non_latin_count'] == 1


def test_day_memories_come_from_the_memory_delta_numbers_only(tmp_path, capsys):
    from testing.pipeline_lab.quality_metrics import day_memory_metrics, day_metrics

    (tmp_path / 'conversations').mkdir()
    added = [
        {'content': 'synthetic private marker one', 'subject_attribution': 'third_party'},
        {'content': 'one synthetic private marker'},
        {'content': 'unrelated synthetic fact about tea', 'attribution': 'third_party'},
        'not a mapping',
    ]
    _json(tmp_path / 'day.json', {'memory_delta': {'added': added, 'updated': [], 'removed': []}})
    scores = day_metrics(tmp_path)
    assert scores['memories_added'] == 3
    assert scores['day_memory_duplicate_pairs'] == 1
    assert scores['day_memory_third_party_count'] == 2
    assert scores['memories_total'] == 0  # the per-card join is unchanged
    assert day_memory_metrics({}) == {
        'memories_added': 0,
        'day_memory_duplicate_pairs': 0,
        'day_memory_third_party_count': 0,
    }
    assert day_memory_metrics({'memory_delta': ['bad']})['memories_added'] == 0
    assert cli.main(['quality-report', str(tmp_path), '--json']) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)[0]['memories_added'] == 3
    assert 'synthetic' not in (captured.out + captured.err).casefold()


def test_ledger_timestamp_error_flags_missing_start_cards(tmp_path):
    from testing.pipeline_lab.quality_ledger import evaluate

    _json(tmp_path / 'quality_inputs.json', {'day': '2026-01-02', 'timezone': 'UTC'})
    rows = [
        {
            'started_at': None,
            'finished_at': '2026-01-02T10:00:00Z',
            'source': 'desktop',
            'structured': {'title': 'Topic'},
            'segments': [],
        }
    ]
    ledger = [{'day': '2026-01-02', 'kind': 'timestamp_error', 'window': ['09:00', '11:00'], 'devices': ['desktop']}]
    out = evaluate(tmp_path, rows, ledger)
    assert out['ledger_timestamp_error_windows'] == 1
    assert out['ledger_timestamp_error_flags'] == 1
    assert out['ledger_timestamp_error_passed'] == 0
