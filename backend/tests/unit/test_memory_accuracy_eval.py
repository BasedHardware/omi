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
