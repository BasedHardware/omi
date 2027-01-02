"""A restricted memory never reaches a reader other than its signed-in owner's own list."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import asyncio
import json

import pytest

from models.product_memory import RESTRICTED_SENSITIVITY_LABELS, MemoryItem
from tests.unit.test_own_sensitive_memories import PLAIN, UID, _budget, account, row  # noqa: F401 -- fixture
from utils.memory import canonical_memory_adapter as adapter
from utils.memory import memory_service


@pytest.fixture
def readers(account, monkeypatch):
    """Every restricted label, as processed and as waiting rows, next to one ordinary memory."""
    account.rows[:] = [row('plain', PLAIN, visibility='public')]
    for index, label in enumerate(sorted(RESTRICTED_SENSITIVITY_LABELS)):
        for state in ('processed', 'pending'):
            account.rows.append(
                row(
                    f'{label}-{state}',
                    f'RESTRICTED {label}',
                    [label],
                    minute=index + 1,
                    visibility='public',
                    user_asserted=state == 'pending' or bool(index % 2),
                    source_state='active' if state == 'pending' else 'missing',
                    processing_state=state,
                    promotion={'required': state == 'pending'},
                )
            )
    return account


def only_plain(value):
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    assert PLAIN in text
    assert 'RESTRICTED' not in text


def test_an_app_never_receives_them(readers, monkeypatch):
    from routers import integration

    monkeypatch.setattr(integration, 'firestore_db', readers)
    monkeypatch.setattr(integration, 'check_rate_limit_inline', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(integration, 'verify_api_key', lambda *_: True)
    monkeypatch.setattr(integration.apps_utils, 'get_available_app_by_id', lambda app_id, uid, *, fresh: {'id': app_id})
    monkeypatch.setattr(integration.redis_db, 'get_enabled_apps', lambda _: ['app'])
    monkeypatch.setattr(integration.redis_db, 'get_app_grants', lambda _uid, ids: {app_id: set() for app_id in ids})
    monkeypatch.setattr(integration.apps_utils, 'app_can_read_memories', lambda _: True)
    result = integration.get_memories_via_integration(None, 'app', UID, 100, 0, 'Bearer synthetic')
    only_plain([memory.content for memory in result['memories']])


def test_app_prompts_and_notifications_never_receive_them(readers, monkeypatch):
    # get_prompt_memories feeds utils/app_integrations.py and utils/llm/external_integrations.py.
    from utils import app_integrations
    from utils.llm import external_integrations
    from utils.llms import memory as prompt_memory

    monkeypatch.setattr(prompt_memory, 'firestore_db', readers)
    monkeypatch.setattr(prompt_memory, 'get_user_name', lambda _: 'Sam')
    prompt_memory._prompt_data_cache.pop(UID, None)
    assert app_integrations.get_prompt_memories is external_integrations.get_prompt_memories
    only_plain(app_integrations.get_prompt_memories(UID)[1])
    prompt_memory._prompt_data_cache.pop(UID, None)


def test_the_developer_api_never_receives_them(readers):
    from models.memories import MemoryDB
    from utils.memory.developer_memory_list import read_developer_memories

    for allowed in (None, {'interesting'}):
        rows = read_developer_memories(
            memory_service.MemoryService(db_client=readers),
            UID,
            limit=100,
            offset=0,
            allowed=allowed,
            budget=_budget(),
            response_model=MemoryDB,
            logger=memory_service.logger,
        )
        only_plain([memory.content for memory in rows])


def test_mcp_never_receives_them(readers):
    from utils.mcp_server.handlers import memories as mcp

    service = memory_service.MemoryService(db_client=readers)
    only_plain([memory.content for memory in service.read_page(UID, limit=100).memories])
    snapshots = [SimpleNamespace(id=r['memory_id'], to_dict=lambda r=r: dict(r)) for r in readers.rows]
    slots, _ = adapter.read_canonical_scan_page(UID, db_client=readers, candidate_snapshots=snapshots)
    only_plain([memory.content for memory, _cursor in slots if memory])
    assert 'include_own_sensitive' not in json.dumps(mcp.__dict__.get('TOOLS', ''), default=str)


@pytest.mark.parametrize('choice', [None, 'public_only', 'allowed'])
def test_a_public_persona_never_receives_them(readers, monkeypatch, choice):
    from utils import apps

    monkeypatch.setattr(apps, 'firestore_db', readers)
    monkeypatch.setattr(apps, 'get_conversations', lambda *_, **__: [])
    monkeypatch.setattr(apps, 'condense_conversations', lambda _: '')
    memories, _ = asyncio.run(apps._persona_sources(UID, {'private_sources': choice}))
    only_plain([memory['content'] for memory in memories])
    monkeypatch.setattr(apps, 'generate_persona_description', lambda rows, _name: json.dumps(rows, default=str))
    only_plain(apps.generate_persona_desc(UID, 'Sam', choice))


def test_notifications_never_receive_them(readers, monkeypatch):
    from utils.llm import notifications

    monkeypatch.setattr(notifications, 'firestore_db', readers)
    only_plain([memory['content'] for memory in asyncio.run(notifications.get_relevant_memories(UID))])


def test_the_daily_recap_never_receives_them(readers):
    from utils.memory.learned_today import memories_learned_for_summary

    now = datetime.now(timezone.utc)
    service = memory_service.MemoryService(db_client=readers)
    learned = memories_learned_for_summary(
        UID,
        conversation_ids=[],
        window_start=now - timedelta(days=1),
        window_end=now + timedelta(days=1),
        limit=50,
        read_memories=service.read,
    )
    assert [memory.memory_id for memory in learned] == ['plain']


def test_the_search_index_never_receives_them(readers, monkeypatch):
    from utils.memory import canonical_vector_sync
    from utils.memory.atom_keyword_index import is_indexable_long_term_atom

    deleted = []
    monkeypatch.setattr(canonical_vector_sync, 'pinecone_enabled', lambda: True)
    monkeypatch.setattr(
        canonical_vector_sync, 'delete_canonical_memory_vector', lambda _uid, key: deleted.append(key) or True
    )
    restricted = [MemoryItem.model_validate(r) for r in readers.rows[1:]]
    for item in restricted:
        assert canonical_vector_sync.sync_canonical_memory_vector(item)
        assert not is_indexable_long_term_atom(item)
    assert deleted == [item.memory_id for item in restricted]


def test_chat_tools_never_receive_them(readers, monkeypatch):
    from utils.retrieval.tools import memory_tools

    monkeypatch.setattr(memory_tools, 'firestore_db', readers)
    result = memory_tools.get_memories_tool.invoke({}, config={'configurable': {'user_id': UID}})
    only_plain(result)
