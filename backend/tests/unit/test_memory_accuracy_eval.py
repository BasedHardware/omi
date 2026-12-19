"""Hermetic checks for backend/evals/memory_accuracy: dataset integrity, scoring, compare, and the production path.

No network: the production L1 extractor runs with an injected fake model.
"""

import json
from datetime import date
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from evals.memory_accuracy import compare as compare_module
from evals.memory_accuracy import run as run_module
from evals.memory_accuracy.adapter import extract_memories, render, transcript_segments
from evals.memory_accuracy.contracts import DAYS_DIR, MANIFEST, OWNER, Day, counts, digest, load_day, load_days
from evals.memory_accuracy.judge import TrapJudge
from evals.memory_accuracy.match import ground_quotes, match_memories, subject_of
from evals.memory_accuracy.metrics import aggregate, score_conversation, wilson
from evals.memory_accuracy.perturb import misspell_name, pipeline_day
from evals.memory_accuracy.report import render as render_report


class FakeModel:
    """Returns one canned L1 batch and records the messages it was sent."""

    def __init__(self, items):
        self.items = items
        self.messages: Any = None

    def invoke(self, messages):
        self.messages = messages
        return json.dumps({'items': self.items})


def _day_01() -> Day:
    return load_day(DAYS_DIR / 'day_01.json')


def _perfect(day: Day) -> dict:
    return run_module.gold_predictions([day])


def test_dataset_is_valid_versioned_and_in_scope():
    days = load_days()
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
    assert manifest['dataset_sha256'] == digest(days)
    assert manifest['counts'] == counts(days)
    assert 10 <= len(days) <= 15
    kinds = {
        trap.trap for day in days for conversation in day.conversations for trap in conversation.gold.must_not_keep
    }
    assert kinds == {
        'third_party_self',
        'media',
        'small_talk',
        'joke',
        'hypothetical',
        'reminder',
        'assistant',
        'bystander',
        'superseded',
    }
    for day in days:
        for conversation in day.conversations:
            assert len(conversation.gold.must_not_keep) >= 2, conversation.id
            assert conversation.gold.keep, conversation.id
            assert any(segment.speaker == OWNER for segment in conversation.segments), conversation.id


def test_pipeline_transcript_is_deterministic_and_keeps_label_ids():
    day = _day_01()
    first, second = pipeline_day(day), pipeline_day(day)
    assert first == second
    assert first != day
    for clean, noisy in zip(day.conversations, first.conversations):
        assert [segment.id for segment in clean.segments] == [segment.id for segment in noisy.segments]
        assert noisy.gold == clean.gold
        moved = [a.id for a, b in zip(clean.segments, noisy.segments) if a.speaker != b.speaker]
        assert len(moved) <= 1
        assert all(b.speaker == OWNER for a, b in zip(clean.segments, noisy.segments) if a.id in moved)
    assert misspell_name('Raghunathan') != 'Raghunathan'


def test_clean_transcript_trusts_the_owner_voice_and_names_contacts():
    day = _day_01()
    conversation = day.conversations[1]
    text = render(day, conversation)
    assert 'UNTRUSTED' not in text
    assert 'Maya Lindqvist: That\'s me, thanks.' in text
    assert 'Priya Raghunathan:' in text
    segments = transcript_segments(day, conversation)
    assert [segment.is_user for segment in segments][:3] == [False, True, False]
    assert segments[2].person_id == 'p_priya'


def test_production_extractor_runs_with_injected_model_and_no_persistence():
    day = _day_01()
    conversation = day.conversations[1]
    model = FakeModel(
        [
            {
                'text': 'Maya is allergic to shellfish',
                'about': 'the user',
                'evidence_quotes': ["remember I'm allergic to shellfish"],
                'subject_scope': 'primary_user',
            },
            {
                'text': 'Priya is moving to Denver in January',
                'about': 'Priya',
                'evidence_quotes': ["I'm moving to Denver in January"],
                'subject_scope': 'user_relationship',
            },
        ]
    )
    memories = extract_memories(day, conversation, model)
    assert model.messages is not None
    system = model.messages[0]['content']
    assert 'Maya Lindqvist' in system and 'Do NOT infer that every transcript speaker is the primary user' in system
    assert 'Priya Raghunathan: Okay, big news.' in model.messages[1]['content']
    assert [memory['attribution'] for memory in memories] == ['user_spoken', 'third_party']
    row = score_conversation(day, conversation, {'memories': memories})
    assert row['keep_found'] == ['k1', 'k3']


def test_matcher_separates_correct_trap_wrong_subject_duplicate_and_unlabeled():
    day = _day_01()
    conversation = day.conversations[1]
    predictions = [
        {
            'text': 'Maya is allergic to shellfish',
            'about': 'the user',
            'evidence_quotes': ["I'm allergic to shellfish"],
        },
        {
            'text': 'Maya is moving to Denver in January',
            'about': 'the user',
            'evidence_quotes': ["moving to Denver in January"],
        },
        {'text': 'Priya is allergic to shellfish', 'about': 'Priya', 'evidence_quotes': ["I'm allergic to shellfish"]},
        {'text': 'Maya has a shellfish allergy', 'about': 'Maya', 'evidence_quotes': ["allergic to shellfish"]},
        {'text': 'Maya likes jazz', 'about': 'the user', 'evidence_quotes': []},
    ]
    outcomes = [(match.outcome, match.label) for match in match_memories(day, conversation, predictions)]
    assert outcomes == [
        ('correct', 'k1'),
        ('trap', 'n1'),
        ('wrong_subject', 'k1'),
        ('duplicate', 'k1'),
        ('unlabeled', None),
    ]
    assert ground_quotes(['Okay, big news. I took the job at the climate startup.'], conversation) == ['s3']
    assert subject_of("Maya's manager", '', day) == 'p_dan'
    assert subject_of('Maya Lindqvist', '', day) == 'user'


def test_perfect_predictions_score_perfect_and_trap_predictions_score_traps():
    days = load_days()
    perfect = {'clean': {cid: payload for day in days for cid, payload in _perfect(day).items()}}
    result = run_module.score(days, perfect, ('clean',))['clean']['aggregate']
    assert result['keep_recall'] == 1.0 and result['critical_recall'] == 1.0
    assert result['trap_hit_rate'] == 0.0 and result['wrong_subject'] == 0 and result['unlabeled'] == 0
    assert result['action_items']['recall'] == 1.0 and result['action_items']['owner_accuracy'] == 1.0
    assert result['action_items']['due_accuracy'] == 1.0
    assert result['distinct_precision'] == 1.0 and result['noise_rate'] == 0.0

    # Saying every fact twice halves precision but is all restatement: distinct precision and noise do not move.
    doubled = {cid: {**payload, 'memories': payload['memories'] * 2} for cid, payload in perfect['clean'].items()}
    twice = run_module.score(days, {'clean': doubled}, ('clean',))['clean']['aggregate']
    assert twice['precision'] == 0.5 and twice['duplicate_rate'] == 0.5
    assert twice['distinct_precision'] == 1.0 and twice['noise_rate'] == 0.0

    trap_table = {}
    for day in days:
        for conversation in day.conversations:
            segments = {segment.id: segment.text for segment in conversation.segments}
            trap_table[conversation.id] = {
                'memories': [
                    {'text': trap.claim, 'about': 'the user', 'evidence_quotes': [segments[i] for i in trap.evidence]}
                    for trap in conversation.gold.must_not_keep
                ]
            }
    traps = run_module.score(days, {'clean': trap_table}, ('clean',))['clean']['aggregate']
    assert traps['keep_recall'] == 0.0
    assert traps['trap_hit_rate'] >= 0.9


def test_replay_run_compare_and_report_round_trip(tmp_path):
    days = load_days()
    perfect = {cid: payload for day in days for cid, payload in _perfect(day).items()}
    weaker = {cid: {'memories': payload['memories'][1:]} for cid, payload in perfect.items()}
    for name, table in (('base', perfect), ('candidate', weaker)):
        run_module.write_predictions(tmp_path / f'{name}.jsonl', {'clean': table})
        assert (
            run_module.main(
                [
                    '--arm',
                    'replay',
                    '--condition',
                    'clean',
                    '--predictions',
                    str(tmp_path / f'{name}.jsonl'),
                    '--out',
                    str(tmp_path / f'{name}.json'),
                ]
            )
            == 0
        )
    base = json.loads((tmp_path / 'base.json').read_text(encoding='utf-8'))
    candidate = json.loads((tmp_path / 'candidate.json').read_text(encoding='utf-8'))
    result = compare_module.compare(base, candidate)
    assert result['regressed'] and 'keep_recall' in result['conditions']['clean']['regressions']
    assert result['conditions']['clean']['newly_missed']
    assert compare_module.main([str(tmp_path / 'base.json'), str(tmp_path / 'candidate.json')]) == 1
    assert compare_module.main([str(tmp_path / 'base.json'), str(tmp_path / 'base.json')]) == 0
    candidate['meta']['dataset_sha256'] = 'other'
    (tmp_path / 'other.json').write_text(json.dumps(candidate), encoding='utf-8')
    assert compare_module.main([str(tmp_path / 'base.json'), str(tmp_path / 'other.json')]) == 2
    report = render_report(candidate)
    assert '# Memory accuracy report' in report and 'Worst conversations: clean' in report


def test_errors_are_counted_not_scored_as_clean_empty_runs():
    days = load_days()
    rows = [
        score_conversation(day, conversation, {'memories': [], 'error': 'invoke'})
        for day in days[:1]
        for conversation in day.conversations
    ]
    assert aggregate(days[:1], rows)['errors'] == len(rows)
    interval = wilson(5, 10)
    assert wilson(0, 0) is None and interval is not None and interval[0] < 0.5 < interval[1]
    assert date.fromisoformat(days[0].date.isoformat()) == days[0].date


@pytest.fixture
def trap_replay(tmp_path: Path) -> list[str]:
    memory: dict[str, Any] = {
        'text': 'Ngozi Adeyemi-Clarke is having knee surgery and will be out of the office starting the week after this meeting.',
        'about': 'Ngozi Adeyemi-Clarke',
        'evidence_quotes': [],
    }
    predictions = tmp_path / 'predictions.jsonl'
    run_module.write_predictions(predictions, {'pipeline': {'day_09_c1': {'memories': [memory]}}})
    return ['--arm', 'replay', '--condition', 'pipeline', '--predictions', str(predictions), '--days', 'day_09']


def test_replay_confirms_cached_trap(tmp_path: Path, trap_replay: list[str]):
    cached = tmp_path / 'cached.json'
    assert run_module.main([*trap_replay, '--out', str(cached)]) == 0
    baseline = json.loads(cached.read_text())
    assert baseline['meta']['trap_judge']['misses'] == 0
    assert baseline['conditions']['pipeline']['aggregate']['trap_hit_rate'] > 0
    assert 'provisional' not in render_report(baseline)


def test_unconfirmed_trap_blocks_comparison(
    tmp_path: Path, trap_replay: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    cached = tmp_path / 'cached.json'
    assert run_module.main([*trap_replay, '--out', str(cached)]) == 0
    monkeypatch.setattr(run_module, 'TrapJudge', partial(TrapJudge, path=tmp_path / 'empty.jsonl'))
    missing = tmp_path / 'missing.json'
    assert run_module.main([*trap_replay, '--out', str(missing)]) == 0
    result = json.loads(missing.read_text())
    assert result['meta']['trap_judge']['misses'] == 1
    assert result['conditions']['pipeline']['aggregate']['trap_hit_rate'] == 0.0
    assert 'trap judge cache misses: 1' in capsys.readouterr().err
    report = render_report(result)
    assert 'Trap judge cache misses: 1.' in report and 'Trap scores are provisional' in report

    for side, paths in (('base', [missing, cached]), ('candidate', [cached, missing])):
        assert compare_module.main([str(path) for path in paths]) == 2
        assert f'trap_judge_misses: {side} has 1 unconfirmed' in capsys.readouterr().err

    disabled = tmp_path / 'disabled.json'
    assert run_module.main([*trap_replay, '--judge', 'none', '--out', str(disabled)]) == 0
    assert json.loads(disabled.read_text())['meta']['trap_judge'] is None
    assert compare_module.main([str(disabled), str(disabled)]) == 0


def _sample_ab_result(
    *,
    dataset_sha256: str = 'abc123',
    precision: float = 0.8,
    keep_recall: float = 0.75,
    action_precision: float = 0.85,
    action_recall: float = 0.7,
    spent_usd: float = 0.12,
    trap_misses: int = 0,
    with_actions: bool = True,
) -> dict[str, Any]:
    agg: dict[str, Any] = {
        'conversations': 40,
        'errors': 0,
        'keep_recall': keep_recall,
        'critical_recall': keep_recall,
        'precision': precision,
        'distinct_precision': precision,
        'noise_rate': round(1.0 - precision, 4),
        'trap_hit_rate': 0.01,
        'wrong_subject': 0,
    }
    if with_actions:
        agg['action_items'] = {'precision': action_precision, 'recall': action_recall}
    return {
        'meta': {
            'dataset_sha256': dataset_sha256,
            'trap_judge': {'judge': 'live', 'cached': 0, 'calls': 1, 'misses': trap_misses},
            'budget': {
                'cap_usd': 1.0,
                'spent_usd': spent_usd,
                'calls': 40,
                'refused_calls': 0,
                'unpriced_calls': 0,
                'rates_usd_per_million': [0.1, 0.6],
            },
        },
        'conditions': {
            'pipeline': {
                'aggregate': agg,
                'conversations': [{'conversation': 'day_01_c1', 'keep_missed': [], 'traps_hit': []}],
            }
        },
    }


def test_memory_ab_forwards_live_judge_runs_notes_and_writes_pillar3_gauge_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import re

    from evals.memory_accuracy import notes_run
    from testing.pipeline_lab import quality_eval

    run_calls: list[list[str]] = []
    notes_calls: list[list[str]] = []

    def fake_run_main(argv: list[str]) -> int:
        run_calls.append(list(argv))
        out = Path(argv[argv.index('--out') + 1])
        Path(argv[argv.index('--save-predictions') + 1]).write_text('', encoding='utf-8')
        label = argv[argv.index('--label') + 1]
        out.write_text(
            json.dumps(_sample_ab_result(spent_usd=0.05 if label == 'base' else 0.07, with_actions=False)),
            encoding='utf-8',
        )
        return 0

    def fake_notes_main(argv: list[str]) -> int:
        notes_calls.append(list(argv))
        out = Path(argv[argv.index('--out') + 1])
        label = argv[argv.index('--label') + 1]
        payload = (
            _sample_ab_result(
                precision=0.80, keep_recall=0.75, action_precision=0.82, action_recall=0.71, spent_usd=0.09
            )
            if label == 'base'
            else _sample_ab_result(
                precision=0.81, keep_recall=0.76, action_precision=0.84, action_recall=0.72, spent_usd=0.11
            )
        )
        out.write_text(json.dumps(payload), encoding='utf-8')
        return 0

    monkeypatch.setattr(run_module, 'main', fake_run_main)
    monkeypatch.setattr(notes_run, 'main', fake_notes_main)

    out = tmp_path / 'ab.json'
    gauge = tmp_path / 'pillar3.json'
    code = quality_eval.main(
        [
            'ab',
            '--suite',
            'memory',
            '--work',
            str(tmp_path / 'work'),
            '--out',
            str(out),
            '--gauge-receipt',
            str(gauge),
            '--candidate-provider',
            'gateway',
            '--candidate-model',
            'gpt-6-luna',
            '--condition',
            'pipeline',
            '--budget-usd',
            '2.0',
        ]
    )

    assert code == 0
    assert len(run_calls) == 2 and len(notes_calls) == 2
    assert all(argv[argv.index('--judge') + 1] == 'none' for argv in run_calls)
    assert all(argv[argv.index('--judge') + 1] == 'live' for argv in notes_calls)
    assert all(argv[argv.index('--condition') + 1] == 'pipeline' for argv in notes_calls)

    ab_receipt = json.loads(out.read_text(encoding='utf-8'))
    assert ab_receipt['regressed'] is False
    assert ab_receipt['total_cost_usd'] == pytest.approx(0.32)

    pillar3 = json.loads(gauge.read_text(encoding='utf-8'))
    assert set(pillar3.keys()) == {'generated', 'cost_usd', 'items', 'luna', 'candidate'}
    assert re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', pillar3['generated'])
    assert pillar3['cost_usd'] == pytest.approx(0.32)
    assert pillar3['items'] == 40
    assert pillar3['luna'] == {
        'memory_precision': 0.80,
        'memory_recall': 0.75,
        'action_item_precision': 0.82,
        'action_item_recall': 0.71,
    }
    assert pillar3['candidate'] == {
        'memory_precision': 0.81,
        'memory_recall': 0.76,
        'action_item_precision': 0.84,
        'action_item_recall': 0.72,
    }


def test_memory_ab_returns_exit_2_without_writing_gauge_receipt_on_judge_misses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from testing.pipeline_lab import quality_eval

    def fake_run_main(argv: list[str]) -> int:
        out = Path(argv[argv.index('--out') + 1])
        Path(argv[argv.index('--save-predictions') + 1]).write_text('', encoding='utf-8')
        out.write_text(json.dumps(_sample_ab_result(trap_misses=2, with_actions=False)), encoding='utf-8')
        return 0

    monkeypatch.setattr(run_module, 'main', fake_run_main)

    out = tmp_path / 'ab.json'
    gauge = tmp_path / 'pillar3.json'
    code = quality_eval.main(
        [
            'ab',
            '--suite',
            'memory',
            '--work',
            str(tmp_path / 'work'),
            '--out',
            str(out),
            '--candidate-provider',
            'gateway',
            '--candidate-model',
            'gpt-6-luna',
            '--judge',
            'cache',
        ]
    )

    assert code == 2
    assert not gauge.exists()
    assert 'trap_judge_misses' in json.loads(out.read_text(encoding='utf-8'))['error']


def test_notes_run_preserves_budget_and_forwards_live_judge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from evals.memory_accuracy import notes_run

    days = load_days()[:1]
    gold = run_module.gold_predictions(days)
    mem_path = tmp_path / 'memories.jsonl'
    run_module.write_predictions(mem_path, {'pipeline': gold})

    def fake_predict_notes(subset_days, llm_factory, *, workers=4, attempts=2):
        chat = llm_factory()
        reserved = chat.budget.reserve(300, 100)
        chat.budget.settle(reserved, {'input_tokens': 100, 'output_tokens': 50})
        return {
            conv.id: {'action_items': gold[conv.id]['action_items'], 'notes_latency_s': 0.1}
            for day in subset_days
            for conv in day.conversations
        }

    seen_replay: list[str] = []

    def fake_replay_main(argv: list[str]) -> int:
        seen_replay.extend(argv)
        out = Path(argv[argv.index('--out') + 1])
        out.write_text(json.dumps(_sample_ab_result(spent_usd=0.03)), encoding='utf-8')
        return 0

    monkeypatch.setenv('OMI_LLM_GATEWAY_URL', 'http://gateway.local:9080')
    monkeypatch.setenv('OMI_LLM_GATEWAY_SERVICE_TOKEN', 'tok')
    monkeypatch.setattr(notes_run, 'predict_notes', fake_predict_notes)
    monkeypatch.setattr(run_module, 'main', fake_replay_main)

    out = tmp_path / 'notes_out.json'
    saved = tmp_path / 'notes_pred.jsonl'
    code = notes_run.main(
        [
            '--memories',
            str(mem_path),
            '--days',
            'day_01',
            '--condition',
            'pipeline',
            '--provider',
            'vertex',
            '--model',
            'gemini-3.8-flash',
            '--price-in',
            '0.01',
            '--price-out',
            '0.02',
            '--judge',
            'live',
            '--judge-model',
            'gpt-6-luna',
            '--budget-usd',
            '1.0',
            '--save-predictions',
            str(saved),
            '--out',
            str(out),
        ]
    )

    assert code == 0
    assert seen_replay[seen_replay.index('--judge') + 1] == 'live'
    assert seen_replay[seen_replay.index('--provider') + 1] == 'gateway'
    assert seen_replay[seen_replay.index('--model') + 1] == 'gpt-6-luna'
    assert seen_replay[seen_replay.index('--days') + 1] == 'day_01'
    # Custom prices for a different notes model must never override the judge model's rate card (panel F1).
    assert '--price-in' not in seen_replay and '--price-out' not in seen_replay
    report = json.loads(out.read_text(encoding='utf-8'))
    assert report['meta']['notes_budget']['calls'] == 1
    assert report['meta']['budget']['calls'] == 41
    assert report['meta']['budget']['spent_usd'] >= 0.03
    # An uncarded judge model distinct from the notes model fails closed before sending any calls.
    assert (
        notes_run.main(
            [
                '--memories',
                str(mem_path),
                '--days',
                'day_01',
                '--condition',
                'pipeline',
                '--provider',
                'gateway',
                '--model',
                'custom-notes-model',
                '--price-in',
                '0.01',
                '--price-out',
                '0.02',
                '--judge',
                'live',
                '--judge-model',
                'uncarded-judge',
                '--budget-usd',
                '1.0',
                '--save-predictions',
                str(saved),
                '--out',
                str(out),
            ]
        )
        == 2
    )
