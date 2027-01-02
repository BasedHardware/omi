"""Keep complete cited turns and bound only runaway text supplied to prompt consumers."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from models.conversation_photo import ConversationPhoto
from models.transcript_segment import TranscriptSegment
from utils.conversations import prompt_budget
from utils.conversations import transcript_for_llm as renderer
from utils.conversations.shared_chat import bound_llm_text
from utils.llm import conversation_processing, working_observations
from utils.llm.conversation_prompt_context import build_conversation_prompt_prefix


@pytest.mark.parametrize('size', [0, 1, 80_000, 299_999, 300_000])
def test_hour_long_meeting_text_is_unchanged(size):
    text = 'é' * size
    assert bound_llm_text(text) == text


def test_runaway_budget_includes_marker_and_keeps_both_ends():
    limit = prompt_budget.LLM_TEXT_LIMIT
    assert limit == 300_000
    text = 'a' * 200_000 + 'b' * 200_000
    result = bound_llm_text(text)
    assert len(result) == limit
    head, marker, tail = result.splitlines()
    assert 'truncated' in marker
    assert head == 'a' * int((limit - len(marker) - 2) * 0.6)
    assert tail == 'b' * len(tail)
    for size in range(50):
        assert len(bound_llm_text(text, max_chars=size)) <= size


def test_compact_turns_stay_whole_and_tail_restates_speaker(monkeypatch):
    monkeypatch.setattr(renderer, 'get_user_name', lambda *a, **kw: 'Casey')
    segments = [
        TranscriptSegment(
            id=f's{i}',
            text=f'line {i} ' + 'x' * 2000,
            speaker='SPEAKER_00',
            speaker_match_source='conversation_voice',
            is_user=True,
            start=i,
            end=i + 1,
        )
        for i in range(200)
    ]
    full = '\n'.join(s.text for s in segments)
    conversation = SimpleNamespace(transcript_segments=segments, get_transcript=lambda *a, **kw: full)
    normal, compact, speakers = renderer.conversation_transcripts_for_llm('user', conversation)
    limit = prompt_budget.LLM_TEXT_LIMIT
    assert len(normal) <= limit
    assert segments[0].text in normal and segments[-1].text in normal
    assert segments[130].text not in normal
    assert len(compact) <= limit
    ids = []
    for line in compact.split('\n\n'):
        header, text = line.split('] ', 1)
        index = int(header[2:].split()[0])
        assert text == segments[index].text
        if not ids or index != ids[-1] + 1:
            assert header == f'[s{index} c0'
        ids.append(index)
    assert ids[0] == 0 and ids[-1] == 199
    assert speakers.source_segment_ids == {f's{i}' for i in ids}

    prefix = build_conversation_prompt_prefix(
        conversation_id='test',
        transcript=compact,
        speaker_map=speakers,
        transcript_segment_ids=[s.id for s in segments],
        started_at=datetime.now(timezone.utc),
        timezone_name='UTC',
        language_code='en',
        photos=[ConversationPhoto(base64='', description='p' * 200_000)],
    )
    context = prefix.messages(cache_enabled=False)[1]['content'][0]['text']
    assert len(context) <= limit
    transcript = context.split('FULL TRANSCRIPT\n')[1].split('\n\nCAPTURED PHOTO')[0]
    assert transcript.startswith('[s0 c0]') and transcript.endswith(segments[-1].text)
    context_ids = set()
    for line in transcript.split('\n\n'):
        header, text = line.split('] ', 1)
        idx = int(header[2:].split()[0])
        assert text == segments[idx].text
        context_ids.add(f's{idx}')
    assert prefix.transcript_segment_ids == context_ids

    from utils.llm import conversation_prompt_context

    monkeypatch.setattr(conversation_prompt_context, 'route_for_uid', lambda _uid: 'shaped')
    shaped_prefix = build_conversation_prompt_prefix(
        conversation_id='test-shaped',
        transcript=compact,
        speaker_map=speakers,
        transcript_segment_ids=[s.id for s in segments],
        started_at=datetime.now(timezone.utc),
        timezone_name='UTC',
        language_code='en',
        photos=[ConversationPhoto(base64='', description='p' * 200_000)],
        uid='shaped-user',
    )
    assert shaped_prefix.shaped_context is not None
    assert len(shaped_prefix.shaped_context) <= limit
    shaped_transcript = shaped_prefix.shaped_context.split('\nFULL TRANSCRIPT\n', 1)[1]
    assert shaped_transcript.startswith('[s0 c0]') and shaped_transcript.endswith(segments[-1].text)
    shaped_ids = set()
    for line in shaped_transcript.split('\n\n'):
        header, text = line.split('] ', 1)
        idx = int(header[2:].split()[0])
        assert text == segments[idx].text
        shaped_ids.add(f's{idx}')
    assert shaped_prefix.transcript_segment_ids == shaped_ids


def test_app_result_budgets_combined_photo_and_text(monkeypatch):
    llm = MagicMock()
    llm.invoke.return_value.content = 'summary'
    monkeypatch.setattr(conversation_processing, 'get_llm', lambda *a, **kw: llm)
    monkeypatch.setattr(conversation_processing, '_gpt56_explicit_cache_enabled', lambda: False)
    monkeypatch.setattr(conversation_processing, 'should_route_features_through_gateway', lambda: False)
    app = SimpleNamespace(name='notes', description='notes', memory_prompt='outline')
    photos = [ConversationPhoto(base64='', description='p' * 200_000)]
    conversation_processing.get_app_result('t' * 200_000, photos, app)
    payload = llm.invoke.call_args.args[0]
    assert 't' * 500 in payload and 'p' * 500 in payload
    assert len(payload.split('Conversation:\n    ', 1)[1].strip()) == prompt_budget.LLM_TEXT_LIMIT


def test_external_audio_and_unprefixed_l1_bound_runaway_source_text():
    source = 'first' + 'x' * 400_000 + 'last'
    prefix = build_conversation_prompt_prefix(
        conversation_id='test',
        transcript=source,
        started_at=datetime.now(timezone.utc),
        timezone_name='UTC',
        language_code='en',
    )
    assert prefix.transcript_body == bound_llm_text(source)
    messages = working_observations._build_l1_messages('Casey', 'voice_transcript', source, 'format')
    assert messages[1][1].endswith(bound_llm_text(source))
