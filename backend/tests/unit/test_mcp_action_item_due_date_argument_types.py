"""Non-string due-date arguments to ``get_action_items`` are typed -32602 errors.

``parse_mcp_date`` (utils/mcp_server/helpers.py:16) passes the raw JSON
argument to ``datetime.strptime``. For a malformed string that raises
``ValueError``, which it converts to ``ToolExecutionError(-32602)``. For a
non-string (``"due_start_date": 20260601``) ``strptime`` raises ``TypeError``,
which it did not catch, so ``get_action_items`` (handlers/action_items.py:135)
let the TypeError reach the transport catch-all (transport.py:263) and the
client got the internal "Tool temporarily unavailable. Retry shortly." error.

The sibling date parser for every other hosted date window,
``local_date_window`` (utils/mcp_dates.py:39), already catches
``(ValueError, TypeError)``; ``parse_mcp_date`` now follows the same rule.
"""

import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest

from utils.mcp_server import helpers
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import action_items as action_items_handler

UID = "uid-due-date-types"
NON_STRINGS = [20260601, 2026.0601, ["2026-06-01"], {"date": "2026-06-01"}, 0, False, [], {}]


@pytest.mark.parametrize("value", NON_STRINGS)
def test_parse_mcp_date_rejects_non_string_as_invalid_params(value):
    with pytest.raises(ToolExecutionError) as exc:
        helpers.parse_mcp_date(value, "due_start_date")
    assert exc.value.code == -32602
    assert "due_start_date" in exc.value.message


def test_parse_mcp_date_string_behaviour_unchanged():
    assert helpers.parse_mcp_date("2026-06-01", "due_start_date").isoformat() == "2026-06-01T00:00:00+00:00"
    assert helpers.parse_mcp_date(None, "due_start_date") is None
    with pytest.raises(ToolExecutionError) as exc:
        helpers.parse_mcp_date("06/01/2026", "due_start_date")
    assert exc.value.code == -32602


@pytest.mark.parametrize("field", ["due_start_date", "due_end_date"])
def test_get_action_items_answers_numeric_due_date_with_invalid_params(field):
    # Argument validation runs before any storage read, so no database seam is needed.
    with pytest.raises(ToolExecutionError) as exc:
        action_items_handler.get_action_items(UID, {field: 20260601})
    assert exc.value.code == -32602
