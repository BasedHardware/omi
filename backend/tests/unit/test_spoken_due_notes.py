"""The production notes step hands the recording's clock to the date rules, and nothing about it to the model."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from utils.conversations import llm_input_dedupe
from utils.llm import conversation_processing
from utils.llm.conversation_prompt_context import build_conversation_prompt_prefix

START = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=2)


@pytest.mark.parametrize('writer', ['one_shot', 'agent'])
@pytest.mark.parametrize('dedupe', [True, False])
def test_a_spoken_offset_counts_from_the_cited_words(monkeypatch, writer, dedupe):
    text = 'I will call the bank in five hours.'
    conversation = SimpleNamespace(
        id='',
        started_at=START,
        finished_at=START + timedelta(hours=1, minutes=1),
        transcript_segments=[SimpleNamespace(id='s1', start=3600.0, end=3605.0, text=text)],
    )
    prefix = build_conversation_prompt_prefix(
        uid='u1',
        conversation_id='c1',
        transcript=f'[s1 0] {text}',
        started_at=START,
        timezone_name='America/Los_Angeles',
        language_code='en',
        transcript_segment_ids=['s1'],
    )
    answer = {
        'title': 'Bank call',
        'overview': 'A call to make.',
        'emoji': '📞',
        'category': 'personal',
        'sections': [{'heading': 'Bank', 'body_markdown': '- The owner will call.', 'source_segment_ids': ['s1']}],
        'participants': [],
        'events': [],
        'action_items': [
            {
                'description': 'Call the bank',
                'due_at': 'in 5 hours',
                'due_words': 'in five hours',
                'source_segment_ids': ['s1'],
            }
        ],
    }
    prompts = []

    class Model:
        async def ainvoke(self, messages):
            prompts.append(str(messages))
            return SimpleNamespace(content=json.dumps(answer))

    @asynccontextmanager
    async def passthrough(model, **kwargs):
        yield model

    monkeypatch.setenv('OMI_SHAPED_AGENT_MODE', 'on')
    monkeypatch.setattr(conversation_processing, 'isolated_notes_model', passthrough)
    monkeypatch.setattr(conversation_processing, 'get_llm', lambda *a, **k: Model())
    monkeypatch.setattr(
        conversation_processing, '_serve_agentic_notes', lambda **k: answer if writer == 'agent' else None
    )
    monkeypatch.setattr(llm_input_dedupe, 'dedupe_enabled', lambda: dedupe)
    monkeypatch.setattr(llm_input_dedupe, 'record_feature', lambda *a, **k: None)
    hashes = {}
    notes = llm_input_dedupe.notes(
        'u1',
        conversation,
        prefix,
        conversation_processing.get_conversation_notes,
        hashes,
        started_at=START,
        finished_at=conversation.finished_at,
        language_code='en',
        output_language_code='en',
        tz='America/Los_Angeles',
        task_intelligence_capture=False,
    )
    assert notes.action_items[0].due_at == START + timedelta(hours=6)
    assert bool(prompts) == (writer == 'one_shot') and not any('SpokenClock' in prompt for prompt in prompts)
    assert bool(hashes) == dedupe
