"""An unlabelled owner voice must not forbid memory extraction from attributing anything to the owner (K-063)."""

from types import SimpleNamespace

import pytest

from models.transcript_segment import TranscriptSegment
from utils.llm import memories, working_observations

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
    monkeypatch.setenv('MEMORY_L1_OWNER_INFERENCE_ENABLED', 'true' if enabled else 'false')
    captured = []

    def invoke(messages):
        captured.extend(str(message.get('content')) for message in messages)
        return SimpleNamespace(content='{"items": []}')

    monkeypatch.setattr(working_observations, 'get_llm', lambda *a, **k: SimpleNamespace(invoke=invoke))
    monkeypatch.setattr(memories, '_get_language_instruction', lambda *a: 'Write in English.')
    memories.extract_canonical_l1_memory_candidates('uid', 'c1', segments, user_name='Priya', strict=True)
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
