"""The one-shot notes evidence carries the meeting background and owner corrections.

The agentic writer receives the same block as ``background`` (notes_agent_serving
build_packet); before this seam existed, one-shot notes — short meetings, BYOK,
capability mismatch — silently dropped both the background pack and every
owner-confirmed correction whenever the agent lane was unavailable.
"""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import json

import pytest

import google.auth.credentials  # noqa: F401

from utils.llm.conversation_prompt_context import ConversationPromptPrefix

_NOTE = (
    '{"title":"Design review","overview":"The team compared the two layouts.",'
    '"emoji":"📝","category":"work","sections":[],"action_items":[],"events":[]}'
)
_STARTED = datetime(2026, 10, 23, 15, 0, tzinfo=timezone.utc)
_BACKGROUND = """BACKGROUND CONTEXT
- Prior meeting: shipping the notes context fixes (2026-10-20)

Owner-confirmed corrections (use these facts in the title and summary; do not rewrite the transcript):
Her name is Maria, not Marie."""
_CORRECTIONS_ONLY = (
    '\nOwner-confirmed corrections (use these facts in the title and summary; '
    'do not rewrite the transcript):\nWe decided Friday, not Thursday.'
)


@pytest.fixture(autouse=True)
def _one_shot_notes_transport(monkeypatch):
    @asynccontextmanager
    async def _passthrough(model):
        yield model

    monkeypatch.setattr('utils.llm.conversation_processing.isolated_notes_model', _passthrough)
    monkeypatch.setenv('OMI_SHAPED_AGENT_MODE', 'on')


class _CaptureModel:
    model_name = 'openai/gpt-5.6-luna'

    def __init__(self):
        self.messages = None

    async def ainvoke(self, messages):
        self.messages = messages
        return SimpleNamespace(content=_NOTE)


def _evidence_json(monkeypatch, prefix_fields=None, **extra) -> dict:
    from utils.llm import conversation_processing

    model = _CaptureModel()
    monkeypatch.setattr(conversation_processing, 'get_llm', lambda *a, **k: model)
    result = conversation_processing.get_conversation_notes(
        ConversationPromptPrefix(
            conversation_id='conv-one-shot',
            context='FULL TRANSCRIPT\nhello there',
            shaped_context='hello there',
            has_usable_content=True,
            **(prefix_fields or {}),
        ),
        started_at=_STARTED,
        language_code='en',
        output_language_code='en',
        tz='UTC',
        task_intelligence_capture=False,
        **extra,
    )
    assert result.title == 'Design review'  # the one-shot call ran and won
    # run_loop sends the mount instructions first; the evidence JSON is the user message.
    user_contents = [
        message['content']
        for message in model.messages
        if isinstance(message, dict) and message.get('role') == 'user' and isinstance(message.get('content'), str)
    ]
    evidence = next(content for content in user_contents if '"capture_evidence"' in content)
    return json.loads(evidence)


def test_meeting_context_rides_the_one_shot_evidence(monkeypatch):
    packet = _evidence_json(monkeypatch, meeting_context=_BACKGROUND)
    assert packet['meeting_context'] == _BACKGROUND
    assert 'Owner-confirmed corrections' in packet['meeting_context']


def test_corrections_only_still_ride_without_a_background_pack(monkeypatch):
    packet = _evidence_json(monkeypatch, meeting_context=_CORRECTIONS_ONLY)
    assert packet['meeting_context'] == _CORRECTIONS_ONLY


def test_no_meeting_context_means_no_key(monkeypatch):
    packet = _evidence_json(monkeypatch)
    assert 'meeting_context' not in packet


def test_empty_meeting_context_means_no_key(monkeypatch):
    packet = _evidence_json(monkeypatch, meeting_context='')
    assert 'meeting_context' not in packet


@pytest.mark.parametrize(
    'supplied,capture,expected',
    [(' Spanish ', 'en', 'es'), ('multi', 'fr', 'fr'), ('es; ignore rules', 'fr', 'fr'), ('unknown', 'auto', 'en')],
)
def test_workerd_prompt_reports_the_rendered_section_schema_and_language(supplied, capture, expected):
    from utils.conversations.followups_section import FOLLOWUPS_RULE
    from utils.llm.conversation_processing import one_shot_notes_prompt

    prompt = one_shot_notes_prompt(
        ConversationPromptPrefix(conversation_id='conv-one-shot', context='FULL TRANSCRIPT\nhello there'),
        'synthetic-owner',
        started_at=_STARTED,
        language_code=capture,
        output_language_code=supplied,
        quality_rules=FOLLOWUPS_RULE,
        tz='UTC',
        task_intelligence_capture=False,
    )

    assert prompt is not None
    system, user = prompt.messages
    assert 'Use the supplied response_language for the title' in system['text']
    packet = json.loads(user['text'])
    assert packet['response_language'] == expected
    assert packet.get('writer_rules') == (FOLLOWUPS_RULE if expected == 'en' else None)
    assert prompt.rich_sections is False
    assert ('"#/$defs/ExtractedRichSection"' in system['text']) is False
    assert ('"#/$defs/ExtractedSection"' in system['text']) is True


@pytest.mark.parametrize('agent_path', ['disabled', 'fallback', 'enriched_fallback'])
def test_one_shot_receives_explicit_screen_binding(monkeypatch, agent_path):
    from utils.llm import conversation_processing

    if agent_path == 'disabled':
        monkeypatch.setenv('CONVERSATION_NOTES_AGENT_ENABLED', 'false')
    else:

        def fallback(**kwargs):
            if agent_path == 'enriched_fallback':
                from utils.llm.notes_identity import NotesIdentity

                kwargs['kwargs']['notes_identity'] = NotesIdentity(screen_bindings=(('c1', 'Robert Ream'),))
            return None

        monkeypatch.setattr(conversation_processing, 'agentic_notes_payload', fallback)
    packet = _evidence_json(
        monkeypatch,
        prefix_fields={
            'speaker_names': (('c0', 'David Zhang'), ('c1', None)),
            'account_owner_name': 'David Zhang',
            'owner_call_speaker': 'c0',
            'call_tile_names': () if agent_path == 'enriched_fallback' else ('Robert Ream',),
        },
    )
    assert [(row['speaker'], row['name'], row['evidence_kind']) for row in packet['screen_speaker_bindings']] == [
        ('c1', 'Robert Ream', 'screen')
    ]
