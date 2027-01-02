"""Agent-learned preferences remain visible in prompt memory intake unless locked, rejected, or invalidated."""

from datetime import datetime, timezone

import pytest

from models.knowledge_ledger_policy import is_prompt_memory_visible
from models.memories import MemoryDB
from utils.llms import memory as prompt_memory


def _memory(memory_id, content, **fields):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return MemoryDB(id=memory_id, uid='u1', content=content, created_at=now, updated_at=now, **fields)


def test_agent_learned_preference_remains_visible_in_prompts(monkeypatch):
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
    assert 'SENTINEL_PREF' in prompt


@pytest.mark.parametrize(
    'hidden_fields',
    [
        {'is_locked': True},
        {'user_review': False},
        {'invalid_at': datetime(2026, 1, 2, tzinfo=timezone.utc)},
    ],
)
def test_locked_rejected_or_invalidated_agent_preference_stays_hidden(hidden_fields):
    assert not is_prompt_memory_visible(_memory('agent', 'likes tea', tags=['agent-learned'], **hidden_fields))


def test_ledger_mode_agent_preference_is_visible_when_active():
    active = _memory(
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
    assert is_prompt_memory_visible(active) is True
    assert is_prompt_memory_visible(active.model_copy(update={'user_review': False})) is False


def test_owner_summary_search_result_keeps_agent_learned_memory_visible():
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
    assert is_prompt_memory_visible(row) is True

    rejected = search_result_to_memorydb(
        'u1',
        {
            'memory_id': 'm-rejected',
            'content': 'dislikes coffee',
            'tags': ['agent-learned'],
            'user_review': False,
        },
        owner_summary=True,
    )
    assert is_prompt_memory_visible(rejected) is False
