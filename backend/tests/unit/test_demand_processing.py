"""What still answers after demand scheduling was removed."""

from unittest.mock import Mock

import pytest

from utils.conversations import demand_processing as demand


def test_tool_auth_bounds_and_disabled_answer():
    with pytest.raises(PermissionError):
        demand.process_recent('')
    for kwargs in [{'hours': 7}, {'hours': True}, {'limit': 21}, {'limit': -1}]:
        with pytest.raises(ValueError):
            demand.process_recent('owner', **kwargs)
    assert demand.process_recent('owner') == {'status': 'disabled', 'ready': False}


@pytest.fixture
def tool_adapters():
    from utils.retrieval.tools.demand_processing_tools import process_recent_conversations
    from utils.mcp_server.handlers import other
    from utils.mcp_server.errors import ToolExecutionError

    return process_recent_conversations, other, ToolExecutionError


def test_chat_tool_binds_injected_owner_without_uid_argument(monkeypatch, tool_adapters):
    process_recent_conversations, _, _ = tool_adapters

    assert set(process_recent_conversations.args) == {'hours', 'limit'}
    called = Mock(return_value={'ready': False, 'status': 'processing'})
    monkeypatch.setattr(demand, 'process_recent', called)
    process_recent_conversations.invoke({'hours': 2, 'limit': 3}, config={'configurable': {'user_id': 'owner'}})
    called.assert_called_once_with('owner', hours=2, limit=3)
    with pytest.raises(PermissionError):
        process_recent_conversations.invoke({})


def test_mcp_tool_rejects_an_owner_argument(tool_adapters):
    _, other, ToolExecutionError = tool_adapters

    with pytest.raises(ToolExecutionError):
        other.process_recent_conversations('owner', {'uid': 'other'})
