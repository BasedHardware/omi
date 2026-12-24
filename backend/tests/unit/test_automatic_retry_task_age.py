"""An automatic summary retry follows the task age rule; a retry the person asked for does not (SCA-10783)."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import BackgroundTasks

import routers.conversations as conversation_routes
from config.action_item_identity import CREATION_AGE_GUARD_ENV
from routers import pending_work
from tests.unit.test_process_conversation_usage_context import _explicit_selection_flow_conversation
from tests.unit.test_task_auto_export_age_guard import OLD, RECENT, conversation, writer  # noqa: F401
from utils.conversations import process_conversation as pc
from utils.conversations import summary_auto_retry as sweep


@pytest.fixture
def retry(writer, monkeypatch):  # noqa: F811
    """One claimed retry from its real caller to the real task writer; only model calls and storage are stubbed."""
    monkeypatch.delenv(CREATION_AGE_GUARD_ENV)  # The writer fixture turns the rule off.
    due = {'id': 't1', 'description': 'Send the budget', 'completed': False, 'due_at': RECENT}
    monkeypatch.setattr(pc.action_items_db, 'get_action_items_by_ids', lambda uid, ids: [due])
    monkeypatch.setattr(pc, '_get_structured', lambda *a, **k: (MagicMock(), False))
    monkeypatch.setattr(pc.lifecycle_service, 'persist_processed_conversation', lambda *a, **k: True)
    for name in ('trigger_conversation_apps', '_extract_memories', 'update_goal_progress', 'record_usage'):
        monkeypatch.setattr(pc, name, MagicMock())
    monkeypatch.setattr(pc.conversations_db, 'update_conversation', MagicMock())
    monkeypatch.setattr(conversation_routes, 'schedule_reprocessed_learning', lambda uid, processed, *a, **k: processed)
    monkeypatch.setattr(pending_work, 'read_product_conversation', lambda *a: {'id': 'conv-1'})
    monkeypatch.setattr('utils.conversations.factory.deserialize_conversation', lambda row: MagicMock(source='omi'))
    monkeypatch.setattr(sweep, 'account_deletion_blocks_user_work', lambda uid, fresh: False)
    store = SimpleNamespace(
        generation=lambda row: 1, unresolved=lambda row: True, owns_live_claim=lambda *a: True, finish=MagicMock()
    )
    monkeypatch.setattr(pending_work, 'store', store)

    def run(ended, automatic):
        completed = _explicit_selection_flow_conversation()
        tasks = conversation().structured.action_items
        completed.source = 'omi'
        completed.structured = SimpleNamespace(title='Lunch', overview='Budget.', action_items=tasks, events=[])
        completed.capture_time_trust, completed.recorded_end, completed.finished_at = None, None, ended
        monkeypatch.setattr(pc, '_get_conversation_obj', lambda *a, **k: completed)
        operation = {'conversation_id': 'conv-1', 'generation': 1}
        if automatic:
            sweep._run_one('uid-1', 'item', operation, pending_work.run_claimed_retry)
        else:
            pending_work.run_claimed_retry('uid-1', 'item', operation, BackgroundTasks())
        assert 'state' in operation
        return sum(writer.created), pc.send_action_item_data_message.call_count, len(writer)

    return run


@pytest.mark.parametrize(
    ('ended', 'automatic', 'effects'),
    [
        (OLD, True, (0, 0, 0)),
        (RECENT, True, (1, 1, 1)),
        (OLD, False, (1, 1, 0)),  # The person asked: tasks and a reminder, and never an old export.
    ],
)
def test_only_an_automatic_retry_leaves_an_old_conversations_tasks_alone(retry, ended, automatic, effects):
    assert retry(ended, automatic) == effects
