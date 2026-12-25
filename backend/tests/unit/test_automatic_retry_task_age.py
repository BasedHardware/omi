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

    def run(ended, automatic, quiet=False):
        completed = _explicit_selection_flow_conversation()
        completed.v3_quiet_repair = quiet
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


def test_quiet_retry_makes_no_tasks_and_sends_nothing_then_user_retry_does_both(retry, monkeypatch):
    create = pc.action_items_db.create_action_items_batch
    commit = MagicMock()
    monkeypatch.setattr(pc.action_items_db, 'create_action_items_batch', commit)
    monkeypatch.setattr(pc, 'submit_with_context', lambda _executor, fn, *args, **kwargs: fn(*args, **kwargs))
    monkeypatch.setattr(pc, 'save_structured_vector', MagicMock())
    assert retry(RECENT, True, quiet=True) == (0, 0, 0)
    commit.assert_not_called()
    pc.save_structured_vector.assert_called_once()
    pc.trigger_conversation_apps.assert_not_called()
    pc.sync_action_item_reminder.assert_not_called()
    monkeypatch.setattr(pc.action_items_db, 'create_action_items_batch', create)
    assert retry(RECENT, False, quiet=True) == (1, 1, 1)
    pc.trigger_conversation_apps.assert_called_once()


@pytest.mark.asyncio
async def test_quiet_repair_never_posts_webhook_or_arms_response_notification(monkeypatch):
    from utils import webhooks
    from unittest.mock import AsyncMock

    async def inline(executor, fn, *args):
        return fn(*args)

    monkeypatch.setattr(webhooks, 'run_blocking', inline)
    monkeypatch.setattr(webhooks, 'user_webhook_status_db', lambda *a: True)
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', lambda *a: 'https://example.com')
    monkeypatch.setattr(webhooks, '_build_conversation_webhook_payload_sync', lambda *a: {})
    monkeypatch.setattr(webhooks, 'record_dev_webhook_success', MagicMock())
    monkeypatch.setattr(webhooks, 'get_webhook_circuit_breaker', MagicMock())
    post = AsyncMock(return_value=SimpleNamespace(status_code=200))
    monkeypatch.setattr(webhooks, '_post_dev_webhook', post)
    row = SimpleNamespace(id='c', is_locked=False, v3_quiet_repair=True)
    await webhooks.conversation_created_webhook('u', row)
    post.assert_not_awaited()
    del row.v3_quiet_repair
    await webhooks.conversation_created_webhook('u', row)
    post.assert_awaited_once()


def test_attention_retry_on_recording_fails_without_summarizing_claimed_card(retry, monkeypatch):
    from utils.conversations import lifecycle, factory
    from utils.conversations.v3 import service

    operation = {'generation': 1, 'operation_id': 'attempt', 'conversation_id': 'recording'}
    raw = dict(
        id='recording',
        recording=True,
        status='completed',
        finalization_status='dead_letter',
        transcript_segments=[{'text': 'words from the phone'}],
        claims=[{'conversation_id': 'card'}],
    )
    card = {'v3_process_failed': True, 'structured': {'overview': ''}}
    rows = {'recording': raw, 'card': card}
    monkeypatch.setattr(pending_work, '_claim_item', lambda *a: (operation, True))
    monkeypatch.setattr(pending_work, 'read_product_conversation', lambda fn, uid, cid: rows[cid])
    monkeypatch.setattr(
        factory,
        'deserialize_conversation',
        lambda row: SimpleNamespace(**row, language='en', discarded=False, structured=SimpleNamespace(overview='')),
    )
    monkeypatch.setattr(lifecycle, 'complete', MagicMock(return_value=True))
    monkeypatch.setattr(service.conversations_db, 'get_conversation', lambda uid, cid: rows[cid])
    monkeypatch.setattr(service, 'changed', MagicMock())
    monkeypatch.setattr(pc, '_get_structured', MagicMock())
    assert pending_work.retry('item', BackgroundTasks(), uid='u')['state'] == 'failed'
    pc._get_structured.assert_not_called()
    lifecycle.complete.assert_called_once_with('u', 'recording')
    assert card == {'v3_process_failed': True, 'structured': {'overview': ''}}


def test_card_reprocess_runs_normal_task_delivery_and_arms_created(retry, writer, monkeypatch):
    from contextlib import nullcontext
    from database import processing_attention, conversations_v3
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from utils.conversations.v3 import processing

    key = ('users', 'synthetic', 'conversations', 'c')
    row = dict(
        id='c',
        status='completed',
        v3_derived=True,
        v3_process_failed=True,
        tile_state='failed',
        v3_process_failure_reason='transcription',
        transcript_segments=[{'text': 'saved speech'}],
        sync_content_revision=1,
        summary_retryable=True,
    )
    db = StrictFirestore({key: row})
    monkeypatch.setattr(conversations_v3, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(processing.leases, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(processing.leases, 'keepalive', lambda *a: nullcontext())
    monkeypatch.setattr(processing.models, 'notes_mode', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(processing, 'enqueue', MagicMock())
    monkeypatch.setattr(conversation_routes, '_get_valid_conversation_by_id', lambda *a: dict(row))
    monkeypatch.setattr(conversation_routes.historical_projection, 'admit_reprocess', lambda *a: [])
    monkeypatch.setattr(processing_attention, 'claim', lambda *a, **kw: ({}, True))
    monkeypatch.setattr(processing_attention, 'owns_live_claim', lambda *a: True)
    monkeypatch.setattr(processing_attention, 'finish', MagicMock())
    source = MagicMock(id='c', source='omi', v3_derived=True, is_locked=False, finished_at=OLD)
    source.model_dump.return_value = dict(row)
    monkeypatch.setattr(conversation_routes, 'deserialize_conversation', lambda data: source)
    completed = _explicit_selection_flow_conversation()

    def persist(*args, **kwargs):
        db.rows[key].update(status='completed', structured={'overview': 'Budget.'})
        return True

    monkeypatch.setattr(pc.lifecycle_service, 'persist_processed_conversation', persist)
    completed.id, completed.source, completed.status = 'c', 'omi', 'completed'
    completed.structured = SimpleNamespace(
        title='Lunch', overview='Budget.', action_items=conversation().structured.action_items, events=[]
    )
    completed.capture_time_trust, completed.recorded_end, completed.finished_at = None, None, OLD
    monkeypatch.setattr(pc, '_get_conversation_obj', lambda *a, **kw: completed)
    monkeypatch.setattr(pc, 'conversation_created_webhook', MagicMock())
    result = conversation_routes.reprocess_conversation(
        'c', uid='synthetic', background_tasks=BackgroundTasks(), rate_limit_expiry=42
    )
    assert result.structured.overview and not db.rows[key]['v3_process_failed']
    assert db.rows[key]['v3_created_pending'] and db.rows[key]['tile_state'] == 'done'
    assert writer.created == [1] and not writer
    pc.send_action_item_data_message.assert_called_once()
    pc.conversation_created_webhook.assert_not_called()


def test_quiet_eager_and_lazy_enrichment_never_trigger_apps_or_memory(monkeypatch):
    for name in ('trigger_conversation_apps', 'extract_memories', '_save_action_items', 'update_goal_progress'):
        monkeypatch.setattr(pc, name, MagicMock())
    monkeypatch.setattr(pc, '_conversation_people', lambda *a: [])
    monkeypatch.setattr(pc.ai_profile_refresh, 'refresh_for_finalization', MagicMock())
    card = SimpleNamespace(id='c', v3_quiet_repair=True, language='en')
    pc.apply_settled_enrichment('u', card, include_vector=False)
    pc.apply_eager_sync_enrichment('u', card, effect_source=None)
    for fn in (pc.trigger_conversation_apps, pc.extract_memories, pc._save_action_items, pc.update_goal_progress):
        fn.assert_not_called()
    del card.v3_quiet_repair
    pc.apply_eager_sync_enrichment('u', card, effect_source=None)
    for fn in (pc.trigger_conversation_apps, pc.extract_memories, pc._save_action_items, pc.update_goal_progress):
        fn.assert_called_once()
