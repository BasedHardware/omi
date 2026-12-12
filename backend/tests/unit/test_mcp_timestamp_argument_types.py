"""Non-string timestamp arguments to hosted MCP tools are typed -32602 errors.

Hosted MCP tool arguments arrive as raw JSON and are not schema-validated
before the handler runs. ``parse_mcp_datetime`` (utils/mcp_memories.py:153)
called ``value.replace('Z', '+00:00')`` on whatever it was given, so a client
sending an epoch number (``"updated_since": 1733800000``) raised
``AttributeError``. Every caller only converts ``ValueError`` into
``ToolExecutionError(-32602)``:

- ``get_action_items`` ``updated_since`` (handlers/action_items.py:144, via
  ``parse_sync_timestamp``),
- ``get_deleted_conversations`` ``deleted_since`` (handlers/sync.py:100),
- ``get_memories`` ``updated_after`` (handlers/memories.py:234),

so the AttributeError escaped to the transport's catch-all
(transport.py:263) and the client was told "Tool temporarily unavailable.
Retry shortly." -- an internal error inviting a retry that can never succeed,
logged as a server exception. A malformed string already got -32602; a
non-string must get the same.
"""

import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest

from utils import mcp_memories
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import action_items as action_items_handler
from utils.mcp_server.handlers import memories as memories_handler
from utils.mcp_server.handlers import sync as sync_handler

UID = "uid-timestamp-types"
NON_STRINGS = [1733800000, 1733800000.5, ["2026-06-01T00:00:00Z"], {"ts": "2026-06-01T00:00:00Z"}, 0, False, [], {}]


@pytest.mark.parametrize("value", NON_STRINGS)
def test_parse_mcp_datetime_rejects_non_string_with_value_error(value):
    with pytest.raises(ValueError, match="updated_after"):
        mcp_memories.parse_mcp_datetime(value, "updated_after")


@pytest.mark.parametrize("value", NON_STRINGS)
def test_parse_sync_timestamp_rejects_non_string_with_value_error(value):
    with pytest.raises(ValueError, match="updated_since"):
        mcp_memories.parse_sync_timestamp(value, "updated_since")


def test_string_inputs_unchanged():
    parsed = mcp_memories.parse_sync_timestamp("2026-06-01T00:00:00Z", "updated_since")
    assert parsed.isoformat() == "2026-06-01T00:00:00+00:00"
    assert mcp_memories.parse_mcp_datetime(None, "updated_after") is None
    assert mcp_memories.parse_mcp_datetime("", "updated_after") is None


@pytest.mark.parametrize(
    "handler,arguments",
    [
        (action_items_handler.get_action_items, {"updated_since": 1733800000}),
        (action_items_handler.get_action_items, {"updated_since": 0}),
        (sync_handler.get_deleted_conversations, {"deleted_since": 1733800000}),
        (memories_handler.get_memories, {"updated_after": 1733800000}),
    ],
)
def test_tools_answer_epoch_number_with_invalid_params(handler, arguments):
    # Validation runs before any storage read, so no database seam is needed.
    with pytest.raises(ToolExecutionError) as exc:
        handler(UID, arguments)
    assert exc.value.code == -32602
