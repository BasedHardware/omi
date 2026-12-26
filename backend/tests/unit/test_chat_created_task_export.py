"""A task the user asks Omi for by voice or chat is exported like any other task (#29690).

Phone voice messages and chat reach ``create_action_item_tool``. Desktop realtime voice reaches
``create_action_item_text`` through ``POST /v1/tools/action-items``. These tests run both real
producers through the real auto-sync code and fake only storage, notifications and the provider call.
"""

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from database import action_items as action_items_db
from database import notifications as notification_db
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from utils import task_sync
from utils.retrieval.tool_services import action_items as service
from utils.retrieval.tools import action_item_tools as tools

UID = 'u1'
TASK_ID = 'task-1'
DUE = datetime(2099, 10, 9, 17, tzinfo=timezone.utc)


def _create_by_tool(**kwargs):
    return tools.create_action_item_tool.func('Buy milk', config={'configurable': {'user_id': UID}}, **kwargs)


def _create_by_service(**kwargs):
    return service.create_action_item_text(UID, 'Buy milk', **kwargs)


@pytest.fixture(params=[_create_by_tool, _create_by_service], ids=['chat_tool', 'tools_endpoint'])
def world(request, monkeypatch):
    rows = {}

    def create(_uid, data, **_kwargs):
        rows[TASK_ID] = {'id': TASK_ID, **data}
        return TASK_ID

    database = SimpleNamespace(
        create_action_item=MagicMock(side_effect=create),
        get_action_item=lambda _uid, item_id: dict(rows[item_id]) if item_id in rows else None,
        update_action_item=lambda _uid, item_id, updates: rows[item_id].update(updates),
        batch_set_sync_requested=MagicMock(),
    )
    for module in (tools, service, task_sync):
        monkeypatch.setattr(module, 'action_items_db', database)
        for sender in ('send_action_item_data_message', 'send_action_item_created_notification'):
            if module is not task_sync:
                monkeypatch.setattr(module, sender, MagicMock())
    monkeypatch.setattr(notification_db, 'get_user_time_zone', lambda *_: 'UTC')
    events = []
    monkeypatch.setattr(tools, 'record_write', lambda *_args: events.append('undo_receipt') or '')

    settings = SimpleNamespace(app='todoist', integration={'connected': True})
    monkeypatch.setattr(task_sync.users_db, 'get_default_task_integration', lambda _uid: settings.app)
    monkeypatch.setattr(task_sync.users_db, 'get_task_integration', lambda _uid, _app: settings.integration)
    provider = AsyncMock(return_value={'success': True, 'external_task_id': 'todoist-9'})
    monkeypatch.setattr(task_sync, 'create_task_internal', provider)
    apple_push = AsyncMock(return_value=True)
    monkeypatch.setattr(task_sync, 'send_apple_reminders_sync_push_async', apple_push)

    queued = []

    def submit(executor, fn):
        assert executor is task_sync.postprocess_executor
        events.append('export_queued')
        queued.append(fn)

    monkeypatch.setattr(task_sync, 'submit_with_context', submit)

    def run_queued():
        while queued:
            queued.pop(0)()

    return SimpleNamespace(
        create=request.param,
        rows=rows,
        settings=settings,
        provider=provider,
        apple_push=apple_push,
        database=database,
        queued=queued,
        run_queued=run_queued,
        events=events,
    )


def test_task_reaches_the_connected_app_with_its_due_date(world):
    assert 'Added: Buy milk' in world.create(due_at=DUE.isoformat())
    world.provider.assert_not_awaited()  # the reply never waits for the provider

    world.run_queued()

    world.provider.assert_awaited_once()
    call = world.provider.await_args.kwargs
    assert (call['uid'], call['app_key'], call['title'], call['due_date']) == (UID, 'todoist', 'Buy milk', DUE)
    saved = world.rows[TASK_ID]
    assert (saved['exported'], saved['export_platform'], saved['external_task_id']) == (True, 'todoist', 'todoist-9')


def test_undated_task_is_exported_too(world):
    world.create()
    world.run_queued()
    assert world.provider.await_args.kwargs['due_date'] is None


def test_apple_reminders_gets_a_device_push(world):
    # The phone did not make this task, so unlike POST /v1/action-items it cannot export it unprompted.
    world.settings.app = 'apple_reminders'
    world.create()
    world.run_queued()
    world.database.batch_set_sync_requested.assert_called_once_with(UID, [TASK_ID])
    world.apple_push.assert_awaited_once()
    world.provider.assert_not_awaited()


@pytest.mark.parametrize('app,integration', [(None, None), ('todoist', None), ('todoist', {'connected': False})])
def test_nothing_is_sent_without_a_connected_app(world, app, integration):
    world.settings.app, world.settings.integration = app, integration
    assert 'Added: Buy milk' in world.create()
    world.run_queued()
    world.provider.assert_not_awaited()
    assert 'exported' not in world.rows[TASK_ID]


def test_provider_failure_leaves_the_task_unexported(world):
    world.provider.return_value = {'success': False, 'error': 'nope', 'error_code': 'api_error', 'status_code': 503}
    assert 'Added: Buy milk' in world.create()
    world.run_queued()
    assert 'exported' not in world.rows[TASK_ID]


def test_a_full_queue_never_turns_a_saved_task_into_an_error(world, monkeypatch, caplog):
    monkeypatch.setattr(task_sync, 'submit_with_context', MagicMock(side_effect=RuntimeError('queue full')))
    fallback = MagicMock()
    monkeypatch.setattr(task_sync, 'record_fallback', fallback)
    with caplog.at_level(logging.ERROR):
        assert 'Added: Buy milk' in world.create()
    fallback.assert_called_once()
    assert fallback.call_args.kwargs['outcome'] == 'degraded'
    assert 'Buy milk' not in caplog.text


def test_failed_create_queues_no_export(world):
    world.database.create_action_item.side_effect = RuntimeError('write failed')
    assert world.create().startswith('Error')
    assert world.queued == []


def test_chat_undo_receipt_is_saved_before_the_export_is_queued(world):
    world.create()
    if world.create is _create_by_tool:
        assert world.events == ['undo_receipt', 'export_queued']
    else:
        assert world.events == ['export_queued']


# Undo of a chat-created task compares the stored row with the one the user saw. The export marker now
# lands on that row a moment later, and must not count as a change the user made.


@pytest.fixture
def undo(monkeypatch):
    read = StrictFirestoreDocument.get

    def read_with_reference(document, *args, **kwargs):  # the undo reads ``snapshot.id``, as real snapshots allow
        snapshot = read(document, *args, **kwargs)
        snapshot.reference = document
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', read_with_reference)
    store = StrictFirestore()
    monkeypatch.setattr(action_items_db, 'db', store)
    monkeypatch.setattr(action_items_db, 'bump_action_items_list_version', lambda _uid: None)
    monkeypatch.setattr(action_items_db, '_purge_proactivity_source', lambda *_: None)
    path = ('users', UID, 'action_items', TASK_ID)
    now = datetime(2026, 12, 23, tzinfo=timezone.utc)
    store.rows[path] = {'description': 'Buy milk', 'completed': False, 'created_at': now, 'updated_at': now}
    created = action_items_db.prepare_action_item_for_read({**store.rows[path], 'id': TASK_ID})

    def change(**fields):
        store.rows[path].update(updated_at=now + timedelta(seconds=2), **fields)

    return SimpleNamespace(
        change=change,
        run=lambda: action_items_db.restore_channel_write(UID, TASK_ID, created, None),
        exists=lambda: path in store.rows,
    )


CLOUD_MARKER = {
    'exported': True,
    'export_platform': 'todoist',
    'export_date': DUE,
    'external_task_id': 'todoist-9',
    'sync_requested': False,
}


@pytest.mark.parametrize(
    'marker',
    [
        CLOUD_MARKER,
        {'sync_requested': True},
        {**CLOUD_MARKER, 'export_platform': 'apple_reminders', 'apple_reminder_id': 'reminder-9'},
    ],
    ids=['cloud', 'apple_requested', 'apple_exported'],
)
def test_undo_still_works_after_the_export_marker_lands(undo, marker):
    undo.change(**marker)
    assert undo.run() is True
    assert not undo.exists()


@pytest.mark.parametrize('edit', [{'description': 'Buy oat milk'}, {'completed': True}, {'due_at': DUE}])
def test_undo_still_refuses_a_task_edited_after_its_export(undo, edit):
    undo.change(**CLOUD_MARKER, **edit)
    assert undo.run() is False
    assert undo.exists()


def test_undo_of_an_untouched_task(undo):
    assert undo.run() is True
    assert not undo.exists()


def test_undo_still_refuses_an_unexplained_later_write(undo):
    undo.change()
    assert undo.run() is False
    assert undo.exists()
