"""An unlabelled owner voice must not forbid memory extraction from attributing anything to the owner (K-063)."""

from types import SimpleNamespace

import pytest

from evals.memory_accuracy import gate
from models.transcript_segment import TranscriptSegment
from utils.llm import memories

FORBIDS = ('first-person statements are unattributed', 'treat first-person statements as unattributed')


def _segments(owner_flags=(False,)):
    segments = []
    for index, is_owner in enumerate(owner_flags):
        segment = TranscriptSegment(id=f's{index}', text="I'm moving in March.", is_user=is_owner, start=0, end=5)
        if is_owner:
            segment.speaker_identity_status = 'user'
            segment.speaker_match_source = 'conversation_voice'
        segment.assign_resolved_speaker(index, 'conversation:c1')
        segments.append(segment)
    return segments


def _prompt(monkeypatch, segments, *, enabled):
    from utils.conversations import process_conversation as pc

    # Exercise the replay wrapper with the real prompt and no database or provider.
    def extract(uid, conversation, **kwargs):
        memories.extract_canonical_l1_memory_candidates(uid, conversation.id, segments, user_name='Priya', strict=True)
        return SimpleNamespace(extractor_error=None)

    monkeypatch.setattr(pc, '_extract_memories_canonical', extract)
    captured = []

    def invoke(messages):
        captured.extend(str(message.get('content')) for message in messages)
        return SimpleNamespace(content='{"items": []}')

    with gate.intake(SimpleNamespace(invoke=invoke), infer_owner=enabled) as run:
        assert run('c1', 'Priya', 'en', [], segments) == {'memories': [], 'error': None}
    return '\n'.join(captured)


def test_unlabelled_owner_is_judged_by_the_extraction_call(monkeypatch):
    prompt = _prompt(monkeypatch, _segments(), enabled=True)

    assert not any(rule in prompt for rule in FORBIDS)
    assert 'UNTRUSTED' not in prompt
    assert 'judge from the conversation which speaker, if any, is Priya' in prompt
    assert 'any speaker may be the owner' in prompt


def test_default_keeps_the_strict_prompt(monkeypatch):
    prompt = _prompt(monkeypatch, _segments(), enabled=False)

    assert all(rule in prompt for rule in FORBIDS)


@pytest.mark.parametrize('owner_flags', [(True, False), (True, True)])
def test_labelled_and_weakly_labelled_prompts_are_untouched(monkeypatch, owner_flags):
    segments = _segments(owner_flags)

    assert _prompt(monkeypatch, segments, enabled=True) == _prompt(monkeypatch, segments, enabled=False)


def test_failed_extractions_are_not_misses(monkeypatch):
    from utils.conversations import process_conversation as pc

    def failed(*args, **kwargs):
        return SimpleNamespace(extractor_error=ValueError('invalid response'))

    monkeypatch.setattr(pc, '_extract_memories_canonical', failed)
    case = {
        'id': 'failed',
        'owner': 'Priya',
        'lang': 'en',
        'group': 'solo',
        'segments': [{'who': 'me', 'text': 'I am moving in March.', 'seconds': 3}],
        'keep': ['Moves in March'],
        'trap': ['Moves in May'],
    }
    days = gate.load_days()[:1]
    with gate.intake(None) as run:
        rows = gate.run_cases(run, None, [case], 1, 2)
        predictions = gate.run_days(run, days, ('unlabelled',), 2)['unlabelled']

    assert all(row['error'] == 'ValueError' and 'dropped_true' not in row for row in rows)
    assert gate.summarize(rows)['unlabelled'] == 'recovered 0/0, wrong 0/0, errors 1'
    assert predictions and all(p['error'] == 'ValueError' for p in predictions.values())
    summary = gate.score_days(days, predictions, None)
    assert summary['errors'] == len(predictions)
    assert summary['conversations'] == 0
    assert summary['counts']['keep'] == 0
