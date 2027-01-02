"""Unreviewed agent-written preferences never enter prompt memory intake."""

from datetime import datetime, timezone

import pytest

from models.knowledge_ledger_policy import is_prompt_memory_visible
from models.memories import MemoryDB
from utils.llms import memory as prompt_memory


def _memory(memory_id, content, **fields):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return MemoryDB(id=memory_id, uid='u1', content=content, created_at=now, updated_at=now, **fields)


def test_agent_learned_preference_stays_out_of_prompts(monkeypatch):
    rows = [
        _memory('plain', 'likes tea'),
        _memory('agent', 'SENTINEL_PREF', tags=['agent-learned'], reviewed=False),
    ]

    class Service:
        def __init__(self, **_kwargs):
            pass

        def read(self, *_args, **_kwargs):
            return rows

    monkeypatch.setattr(prompt_memory, 'MemoryService', Service)
    monkeypatch.setattr(prompt_memory, 'get_user_name', lambda _uid: 'Sam')
    monkeypatch.setattr(prompt_memory, '_prompt_data_cache', {})

    _, prompt = prompt_memory.get_prompt_memories('u1')

    assert 'likes tea' in prompt
    assert 'SENTINEL_PREF' not in prompt


@pytest.mark.parametrize('confirmed', [{'reviewed': True}, {'manually_added': True}])
def test_confirmed_or_user_stated_agent_preference_is_visible(confirmed):
    assert is_prompt_memory_visible(_memory('agent', 'likes tea', tags=['agent-learned'], **confirmed))


def test_ledger_mode_unreviewed_agent_preference_is_hidden_until_confirmed():
    unreviewed = _memory(
        'ledger-agent',
        'SENTINEL_LEDGER_PREF',
        ledger_schema_version='knowledge_ledger.v1',
        kind='fact',
        subject_scope='primary_user',
        slot='dietary_preferences',
        intent_backed=True,
        write_reason='agent_reusable_conclusion',
        reviewed=False,
        manually_added=False,
    )
    assert is_prompt_memory_visible(unreviewed) is False
    assert is_prompt_memory_visible(unreviewed.model_copy(update={'manually_added': True})) is True
    assert is_prompt_memory_visible(unreviewed.model_copy(update={'reviewed': True})) is True


def test_owner_summary_search_result_preserves_agent_learned_visibility():
    from utils.memory.canonical_memory_adapter import search_result_to_memorydb

    row = search_result_to_memorydb(
        'u1',
        {
            'memory_id': 'm-agent',
            'content': 'SENTINEL_OWNER_SUMMARY',
            'tags': ['agent-learned'],
            'reviewed': False,
            'manually_added': False,
            'write_reason': 'agent_reusable_conclusion',
        },
        owner_summary=True,
    )
    assert row.tags == ['agent-learned']
    assert is_prompt_memory_visible(row) is False

    confirmed = search_result_to_memorydb(
        'u1',
        {
            'memory_id': 'm-confirmed',
            'content': 'likes coffee',
            'tags': ['agent-learned'],
            'reviewed': True,
            'manually_added': False,
        },
        owner_summary=True,
    )
    assert is_prompt_memory_visible(confirmed) is True
