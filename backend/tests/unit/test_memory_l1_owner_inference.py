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


def _messages(monkeypatch, segments, *, enabled):
    """(system prompt, everything else) as the model receives them; ``enabled=None`` leaves the switch unset."""
    if enabled is None:
        monkeypatch.delenv('MEMORY_L1_OWNER_INFERENCE_ENABLED', raising=False)
    else:
        monkeypatch.setenv('MEMORY_L1_OWNER_INFERENCE_ENABLED', 'true' if enabled else 'false')
    captured = []

    def invoke(messages):
        captured.extend(str(message.get('content')) for message in messages)
        return SimpleNamespace(content='{"items": []}')

    monkeypatch.setattr(working_observations, 'get_llm', lambda *a, **k: SimpleNamespace(invoke=invoke))
    monkeypatch.setattr(memories, '_get_language_instruction', lambda *a: 'Write in English.')
    memories.extract_canonical_l1_memory_candidates('uid', 'c1', segments, user_name='Priya', strict=True)
    return captured[0], '\n'.join(captured[1:])


def _prompt(monkeypatch, segments, *, enabled):
    return '\n'.join(_messages(monkeypatch, segments, enabled=enabled))


@pytest.mark.parametrize('enabled', [None, False])
@pytest.mark.parametrize('owner_flags', [(False, False), (True, False), (True, True)])
def test_system_prompt_and_transcript_agree_about_the_owner(monkeypatch, owner_flags, enabled):
    system, transcript = _messages(monkeypatch, _segments(owner_flags), enabled=enabled)
    infers = 'no voice is labelled' in system

    assert infers is (enabled is None and not any(owner_flags))
    assert infers is ('any speaker may be the owner' in transcript)
    if infers:
        assert 'UNTRUSTED' not in system + transcript
        assert not any(rule in system + transcript for rule in FORBIDS)


def test_switch_off_gives_the_previous_messages(monkeypatch):
    system, transcript = _messages(monkeypatch, _segments(), enabled=False)

    assert (
        '[Diarization marked 0 of 1 speaker clusters as the account owner; owner identity is UNTRUSTED in this '
        'transcript \u2014 treat first-person statements as unattributed]'
    ) in transcript
    assert 'When the header says owner identity is untrusted, first-person statements are unattributed.' in system


def test_unlabelled_owner_is_judged_by_the_extraction_call(monkeypatch):
    prompt = _prompt(monkeypatch, _segments(), enabled=True)

    assert not any(rule in prompt for rule in FORBIDS)
    assert 'UNTRUSTED' not in prompt
    assert 'judge from the conversation which speaker, if any, is Priya' in prompt
    assert 'any speaker may be the owner' in prompt


@pytest.mark.parametrize('owner_flags', [(True, False), (True, True)])
def test_labelled_and_weakly_labelled_prompts_are_untouched(monkeypatch, owner_flags):
    segments = _segments(owner_flags)

    assert _prompt(monkeypatch, segments, enabled=True) == _prompt(monkeypatch, segments, enabled=False)
