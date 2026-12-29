"""Unit tests for the per-conversation action-items count.

GET /v1/conversations/{conversation_id}/action-items/count returns a task-progress
summary (total / completed / incomplete) for one conversation. It counts what the list
can show, so soft-retired (``deleted: true``) and hidden items are left out. The
endpoint's ownership check and passthrough are covered by the Public Developer API
contract check.
"""

import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

import database.action_items as ai_db  # noqa: E402

LIVE = [{"completed": True}, {"completed": False}, {}]


def _count(rows):
    fake_db = MagicMock()
    tasks = fake_db.collection.return_value.document.return_value.collection.return_value
    docs = [MagicMock(**{"to_dict.return_value": row}) for row in rows]
    tasks.where.return_value.select.return_value.stream.return_value = docs
    with patch.object(ai_db, "db", fake_db):
        return ai_db.get_action_items_count_by_conversation("u1", "c1")


def test_count_by_conversation_arithmetic():
    assert _count(LIVE) == {"total": 3, "completed": 1, "incomplete": 2}
    assert _count([]) == {"total": 0, "completed": 0, "incomplete": 0}


@pytest.mark.parametrize("field", ["deleted", "hidden", "suppressed", "pre_pairing_quarantined"])
def test_count_by_conversation_leaves_out_what_the_list_leaves_out(field):
    assert _count([*LIVE, {"completed": True, field: True}, {field: True}]) == _count(LIVE)
