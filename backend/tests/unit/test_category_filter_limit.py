"""One Firestore 'in' filter takes 30 values, so a longer category list must not reach it."""

import os
from unittest.mock import MagicMock, Mock

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database.memories as memories_db
from models.conversation_enums import CategoryEnum
from models.memories import MemoryCategory
from routers import mcp
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import conversations

EVERY_CATEGORY = [category.value for category in CategoryEnum]


@pytest.fixture
def pages(monkeypatch):
    read = Mock(return_value=[])
    monkeypatch.setattr(conversations.mcp_conversation_pages, 'get_mcp_conversation_cards', read)
    return read


def test_hosted_tool_refuses_every_category_at_once(pages):
    with pytest.raises(ToolExecutionError) as error:
        conversations.get_conversations('synthetic-owner', {'categories': EVERY_CATEGORY, 'offset': 1})
    assert error.value.code == -32602
    assert error.value.message == 'categories accepts at most 30 values'
    pages.assert_not_called()


def test_rest_list_refuses_every_category_at_once(pages):
    app = FastAPI()
    app.include_router(mcp.router)
    app.dependency_overrides[mcp.get_uid_with_mcp_conversations_list_read] = lambda: 'synthetic-owner'
    with TestClient(app) as client:
        path = '/v1/mcp/conversations?timezone=UTC&offset=1&categories='
        refused = client.get(path + ','.join(EVERY_CATEGORY))
        assert (refused.status_code, refused.json()['detail']) == (400, 'categories accepts at most 30 values')
        pages.assert_not_called()
        assert client.get(path + ','.join(EVERY_CATEGORY[:30])).status_code == 200
    assert len(pages.call_args.kwargs['categories']) == 30


@pytest.mark.parametrize('read', [memories_db.get_memories])
def test_repeated_memory_categories_become_one_filter_value(monkeypatch, read):
    # There are fewer memory categories than the limit, so only repeats can exceed it.
    filters = []

    class Query(MagicMock):
        def where(self, *, filter):
            filters.append(filter)
            return self

        def _same(self, *args, **kwargs):
            return self

        collection = document = order_by = limit = offset = select = _same

        def stream(self, **kwargs):
            return iter(())

    monkeypatch.setattr(memories_db, '_get_db', lambda *_: Query())
    monkeypatch.setattr(memories_db, 'db', Query(), raising=False)
    names = [category.value for category in list(MemoryCategory)[:3]]
    assert read('synthetic-owner', categories=names * 12) == []
    sent = [f.value for f in filters if f.field_path == 'category']
    assert sent == [names]
