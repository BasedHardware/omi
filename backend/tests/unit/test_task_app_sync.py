"""Tasks Omi created in Todoist or Google Tasks follow that app, and the app wins."""

import asyncio
import base64
import functools
import hashlib
import hmac
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_DIR / 'testing' / 'e2e'))
pytest.importorskip('fake_firestore')

import database.action_items as action_items_db  # noqa: E402
import database.task_app_sync as sync_db  # noqa: E402
import database.users as users_db  # noqa: E402
from fakes.firestore import setup_fake_firestore, teardown_fake_firestore  # noqa: E402
from routers import task_app_sync as sync_router  # noqa: E402
from tests.support.fake_task_apps import FakeGoogleTasks, FakeTodoist  # noqa: E402
from utils import task_app_sync, task_integrations_ops, task_sync  # noqa: E402
from utils.conversations.action_item_identity import CARRIED_FIELDS  # noqa: E402

UID = 'person'
SECRET = 'client-secret'
CLIENT = httpx.AsyncClient
DUE = datetime(2031, 3, 4, 15, 30, tzinfo=timezone.utc)


class World:
    """One person, one connected app, and what their phone and search index were told."""

    def __init__(self, app_key, server, store):
        self.app_key, self.server, self.store = app_key, server, store
        self.reminders, self.vectors = [], []

    @property
    def connection(self):
        return self.store.collection('users').document(UID).collection('task_integrations').document(self.app_key)

    def connect(self, **fields):
        self.connection.set({'connected': True, 'access_token': self.server.token, **fields})

    def export(self, title='Buy milk', due_at=None, item_id='task-1'):
        action_items_db.create_action_item(UID, {'description': title, 'due_at': due_at}, document_id=item_id)
        result = asyncio.run(task_sync.auto_sync_action_item(UID, {**self.row(item_id), 'id': item_id}))
        assert result['synced'] is True, result
        return self.row(item_id)['external_task_id']

    def row(self, item_id='task-1'):
        return action_items_db.get_action_item(UID, item_id)

    def edit(self, item_id='task-1', **fields):
        assert action_items_db.update_action_item(UID, item_id, fields)

    def run(self):
        self.connection.update({'pull_at': datetime.now(timezone.utc) - timedelta(seconds=1)})
        return asyncio.run(task_app_sync.sync_due_connections())

    def settle(self):
        """Two more passes with nothing new must neither write outside nor change Omi."""
        before, written = [self.row(row['id']) for row in self.rows()], len(self.server.executed)
        self.run()
        self.run()
        assert [self.row(row['id']) for row in self.rows()] == before
        assert len(self.server.executed) == written

    def rows(self):
        docs = self.store.collection('users').document(UID).collection('action_items').stream()
        return [{**doc.to_dict(), 'id': doc.id} for doc in docs]

    # The person acting in the outside app.
    def outside(self, task_id, title=None, due='same', done=None, recurring=False):
        fields = {}
        if self.app_key == 'todoist':
            if title is not None:
                fields['content'] = title
            if due != 'same':
                fields['due'] = {'date': due, 'is_recurring': recurring} if due else None
            if done is not None:
                fields['checked'] = done
        else:
            if title is not None:
                fields['title'] = title
            if due != 'same':
                fields['due'] = f'{due}T00:00:00.000Z' if due else None
            if done is not None:
                fields['status'] = 'completed' if done else 'needsAction'
        self.server.put(task_id, **fields)

    def remove_outside(self, task_id):
        if self.app_key == 'todoist':
            self.server.put(task_id, is_deleted=True)
        else:
            self.server.delete(task_id)

    def outside_state(self, task_id):
        if self.app_key == 'todoist':
            item = self.server.items[task_id]
            return item['content'], (item['due'] or {}).get('date'), item['checked']
        item = self.server.lists['inbox'][task_id]
        return item['title'], (item.get('due') or '')[:10] or None, item['status'] == 'completed'


@pytest.fixture
def store(monkeypatch):
    fake = setup_fake_firestore()
    for module in (action_items_db, users_db):
        monkeypatch.setattr(module, 'db', fake)
    for module in (action_items_db, sync_db):
        monkeypatch.setattr(module, 'get_firestore_client', lambda: fake)
    monkeypatch.setattr(action_items_db, '_purge_proactivity_source', lambda *args: None)
    monkeypatch.setattr(task_integrations_ops.notifications_db, 'resolve_user_timezone', lambda uid: 'America/New_York')
    monkeypatch.setattr(task_app_sync, 'provider_dispatch_blocked_by_account_deletion', lambda uid: False)
    monkeypatch.setenv('TASK_INTEGRATIONS_PULL_ENABLED', 'true')
    monkeypatch.setenv('GOOGLE_TASKS_CLIENT_ID', 'client')
    monkeypatch.setenv('GOOGLE_TASKS_CLIENT_SECRET', SECRET)
    monkeypatch.setenv('TODOIST_CLIENT_SECRET', SECRET)
    yield fake
    teardown_fake_firestore()


def _world(app_key, store, monkeypatch):
    server = FakeTodoist() if app_key == 'todoist' else FakeGoogleTasks()
    monkeypatch.setattr(httpx, 'AsyncClient', functools.partial(CLIENT, transport=httpx.MockTransport(server)))
    world = World(app_key, server, store)
    monkeypatch.setattr(task_app_sync, 'sync_action_item_reminder', lambda **fields: world.reminders.append(fields))
    monkeypatch.setattr(task_app_sync, 'upsert_action_item_vector', lambda *args: world.vectors.append(args))
    monkeypatch.setattr(task_app_sync, 'delete_action_item_vector', lambda *args: world.vectors.append(args))
    extra = {} if app_key == 'todoist' else {'default_list_id': 'inbox', 'refresh_token': 'refresh'}
    if app_key == 'google_tasks':
        extra['expires_at'] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    world.connect(**extra)
    store.collection('users').document(UID).set({'default_task_integration': app_key}, merge=True)
    return world


@pytest.fixture(params=['todoist', 'google_tasks'])
def world(request, store, monkeypatch):
    return _world(request.param, store, monkeypatch)


@pytest.fixture
def todoist(store, monkeypatch):
    return _world('todoist', store, monkeypatch)


@pytest.fixture
def google(store, monkeypatch):
    return _world('google_tasks', store, monkeypatch)


def _failures(app_key, reason):
    return REGISTRY.get_sample_value('omi_task_app_failures_total', {'app': app_key, 'reason': reason}) or 0


# --- What happens in the outside app reaches Omi ----------------------------------------------


@pytest.mark.parametrize('first_pass_before_change', [True, False])
def test_outside_changes_reach_omi_once(world, first_pass_before_change):
    task = world.export(due_at=DUE)
    if first_pass_before_change:
        world.run()
        assert not world.reminders

    world.outside(task, title='Buy oat milk', due='2031-03-09', done=True)
    assert world.run() == {'synced': 1}

    row = world.row()
    assert (row['description'], row['completed'], row['status']) == ('Buy oat milk', True, 'completed')
    assert row['completed_at'] is not None
    # 10:30 in New York stays 10:30 across the change to summer time on 9 March.
    assert row['due_at'] == datetime(2031, 3, 9, 14, 30, tzinfo=timezone.utc)
    assert world.vectors == [(UID, 'task-1', 'Buy oat milk')]
    assert [reminder['completed'] for reminder in world.reminders] == [True]
    world.settle()

    world.outside(task, done=False)
    world.run()
    row = world.row()
    assert (row['completed'], row['status'], row['completed_at']) == (False, 'active', None)
    assert world.server.executed == []
    world.settle()


def test_a_date_removed_or_first_set_outside(world):
    task = world.export(due_at=DUE)
    world.outside(task, due=None)
    world.run()
    assert world.row()['due_at'] is None
    world.outside(task, due='2031-05-06')
    world.run()
    # A date without a time is the end of that day where the person lives.
    assert world.row()['due_at'] == datetime(2031, 5, 7, 3, 59, tzinfo=timezone.utc)
    world.settle()


def test_deleted_outside_is_deleted_in_omi_and_cancels_the_reminder(world):
    task = world.export()
    world.run()
    world.remove_outside(task)
    world.run()
    assert world.row() is None
    assert [(sent['action_item_id'], sent['completed']) for sent in world.reminders] == [('task-1', True)]
    world.settle()
    assert 'pull_deletes' not in world.connection.get().to_dict()


def test_an_empty_outside_title_is_ignored(world):
    task = world.export()
    world.outside(task, title='  ')
    world.run()
    assert world.row()['description'] == 'Buy milk'
    world.settle()


# --- What happens in Omi goes out once --------------------------------------------------------


def test_omi_changes_go_out_once(world):
    task = world.export(due_at=DUE)
    world.run()
    world.edit(description='Buy rice', due_at=DUE + timedelta(days=2), completed=True, completed_at=DUE)
    world.run()
    assert world.outside_state(task) == ('Buy rice', '2031-03-06', True)
    world.settle()

    world.edit(completed=False, completed_at=None, due_at=None)
    world.run()
    assert world.outside_state(task) == ('Buy rice', None, False)
    world.settle()


def test_an_edit_in_omi_makes_the_connection_due(world):
    world.export()
    world.run()
    later = datetime.now(timezone.utc) + timedelta(minutes=30)
    assert world.connection.get().to_dict()['pull_at'] > later
    world.edit(sort_order=4)
    assert world.connection.get().to_dict()['pull_at'] > later
    world.edit(description='Buy rice')
    assert world.connection.get().to_dict()['pull_at'] < later


def test_a_new_time_on_the_same_day_is_not_sent_to_a_date_only_app(world):
    world.export(due_at=DUE)
    world.run()
    world.edit(due_at=DUE + timedelta(hours=2))
    world.run()
    assert world.server.executed == []
    world.settle()
    assert world.row()['due_at'] == DUE + timedelta(hours=2)


def test_a_task_the_person_deletes_in_omi_is_deleted_outside(world):
    task = world.export()
    world.export('Call Sam', item_id='task-2')
    world.run()
    assert action_items_db.delete_action_item(UID, 'task-1')
    world.run()
    items = world.server.items if world.app_key == 'todoist' else world.server.lists['inbox']
    assert items[task].get('is_deleted') or items[task].get('deleted')
    assert world.row('task-2')['description'] == 'Call Sam'
    assert world.connection.get().to_dict()['pull_deletes'] == []
    world.settle()


def test_a_rewrite_from_the_transcript_never_deletes_or_retitles_outside(world):
    task = world.export()
    world.run()
    prior = world.row()
    action_items_db.delete_action_items_for_conversation(UID, 'none')
    store = world.store.collection('users').document(UID).collection('action_items').document('task-1')
    kept = {name: prior[name] for name in CARRIED_FIELDS if prior.get(name) is not None}
    store.set({'description': 'Purchase milk', 'completed': False, 'updated_at': datetime.now(timezone.utc), **kept})
    world.run()
    assert world.row()['description'] == 'Buy milk'
    assert world.outside_state(task)[0] == 'Buy milk'
    assert world.server.executed == []


# --- Conflicts --------------------------------------------------------------------------------


def test_both_sides_changed_the_outside_app_wins(world):
    task = world.export(due_at=DUE)
    world.run()
    world.edit(description='Omi title', due_at=DUE + timedelta(days=1), completed=True, completed_at=DUE)
    world.outside(task, title='Outside title', due='2031-04-01')
    world.run()
    row = world.row()
    assert row['description'] == 'Outside title'
    assert row['due_at'].date().isoformat() == '2031-04-01'
    # Only Omi ticked it, so that goes out.
    assert world.outside_state(task) == ('Outside title', '2031-04-01', True)
    world.settle()


def test_deleted_on_both_sides_asks_nothing_more(world):
    task = world.export()
    world.run()
    action_items_db.delete_action_item(UID, 'task-1')
    world.remove_outside(task)
    world.run()
    assert world.server.executed == []
    assert world.connection.get().to_dict()['pull_deletes'] == []
    assert world.rows() == []


def test_deleted_in_omi_but_changed_outside_stays_outside(world):
    task = world.export()
    world.run()
    action_items_db.delete_action_item(UID, 'task-1')
    world.outside(task, title='Still needed')
    world.run()
    assert world.outside_state(task)[0] == 'Still needed'
    assert world.rows() == [] and world.server.executed == []
    world.settle()


def test_edited_in_omi_but_deleted_outside_is_deleted(world):
    task = world.export()
    world.run()
    world.edit(description='Edited')
    world.remove_outside(task)
    world.run()
    assert world.rows() == [] and world.server.executed == []


# --- Only tasks Omi created -------------------------------------------------------------------


def test_other_tasks_there_are_never_imported_or_touched(world):
    world.export()
    world.server.put('own-1', **({'content': 'Private'} if world.app_key == 'todoist' else {'title': 'Private'}))
    world.run()
    world.outside('own-1', title='Private 2', done=True)
    world.run()
    world.remove_outside('own-1')
    world.run()
    assert [row['id'] for row in world.rows()] == ['task-1']
    assert world.server.executed == []


# --- Reads that fail --------------------------------------------------------------------------


@pytest.mark.parametrize('status, reason', [(429, 'rate_limited'), (500, 'provider_error'), (None, 'no_answer')])
def test_a_failed_read_changes_nothing_and_is_retried(world, status, reason):
    task = world.export()
    world.run()
    world.outside(task, title='New title')
    before = world.connection.get().to_dict()

    def fault(request):
        if status is None:
            raise httpx.ConnectTimeout('down')
        return httpx.Response(status, headers={'retry-after': '7200'}, json={})

    world.server.fault = fault
    counted = _failures(world.app_key, reason)
    assert world.run() == {'failed': 1}
    assert _failures(world.app_key, reason) == counted + 1
    after = world.connection.get().to_dict()
    assert world.row()['description'] == 'Buy milk'
    assert after['pull'] == before['pull'] and after['pull_since'] == before['pull_since']
    wait = after['pull_at'] - datetime.now(timezone.utc)
    assert wait > timedelta(minutes=119) if status else wait > timedelta(minutes=9)

    world.server.fault = None
    world.run()
    assert world.row()['description'] == 'New title'
    assert world.connection.get().to_dict()['pull_failures'] == 0


def test_a_partial_read_deletes_and_finishes_nothing(google):
    first, second = google.export(), google.export('Call Sam', item_id='task-2')
    google.run()
    google.server.page_size = 1
    google.server.delete(first)
    google.outside(second, done=True)
    google.server.fault = lambda request: (
        httpx.Response(503, json={}) if request.url.params.get('pageToken') else None
    )
    assert google.run() == {'failed': 1}
    assert google.row()['completed'] is False and google.row('task-2')['completed'] is False
    google.server.fault = None
    google.run()
    assert google.row() is None and google.row('task-2')['completed'] is True


@pytest.mark.parametrize('body', [{}, {'items': None, 'sync_token': 'x'}, []])
def test_an_answer_without_a_task_list_is_a_failed_read(todoist, body):
    todoist.export()
    todoist.server.fault = lambda request: httpx.Response(200, json=body)
    assert todoist.run() == {'failed': 1}
    assert todoist.row()['completed'] is False


def test_a_task_that_is_missing_or_unreadable_stays_as_it_is(world):
    task = world.export()
    if world.app_key == 'todoist':
        world.server.items.pop(task)
        world.server.log.clear()
    else:
        world.server.lists['inbox'].pop(task)
    world.run()
    assert world.row()['completed'] is False
    if world.app_key == 'todoist':
        world.server.put(task, content=None)
    else:
        world.server.put(task, status='someday')
    world.run()
    assert world.row()['description'] == 'Buy milk'


def test_a_deleted_google_list_leaves_its_tasks_alone(google):
    google.export()
    google.run()
    google.server.lists['other'] = google.server.lists.pop('inbox')
    assert google.run() == {'synced': 1}
    assert google.row()['completed'] is False


# --- Sign-in ----------------------------------------------------------------------------------


def test_sign_in_expiring_halfway_applies_nothing_until_the_person_returns(todoist):
    task = todoist.export()
    todoist.run()
    todoist.edit(description='Omi title')

    def fault(request):
        # The read is answered; the write that follows is refused.
        return httpx.Response(401, json={}) if b'commands' in request.content else None

    todoist.server.fault = fault
    counted = _failures('todoist', 'sign_in_expired')
    assert todoist.run() == {'failed': 1}
    assert _failures('todoist', 'sign_in_expired') == counted + 1
    assert todoist.connection.get().to_dict()['connected'] is False
    todoist.server.fault = None
    asked = len(todoist.server.requests)
    assert todoist.run() == {'signed_out': 1}
    assert len(todoist.server.requests) == asked

    todoist.server.token = 'token-2'
    todoist.connection.update({'connected': True, 'access_token': 'token-2'})
    todoist.run()
    assert todoist.outside_state(task)[0] == 'Omi title'
    assert todoist.row()['description'] == 'Omi title'
    todoist.settle()


def test_a_new_sign_in_is_not_marked_expired_by_the_old_token(todoist):
    todoist.connection.update({'access_token': 'token-2'})
    sync_db.mark_signed_out(UID, 'todoist', 'token-1')
    assert todoist.connection.get().to_dict()['connected'] is True


def test_google_token_expiring_between_pages_is_refreshed(google):
    first, second = google.export(), google.export('Call Sam', item_id='task-2')
    google.run()
    google.server.page_size = 1
    google.outside(first, done=True)
    google.outside(second, done=True)

    def fault(request):
        if request.url.params.get('pageToken') and google.server.token == 'token-1':
            google.server.token = 'expired-meanwhile'
        return None

    google.server.fault = fault
    assert google.run() == {'synced': 1}
    assert google.row()['completed'] and google.row('task-2')['completed']


def test_google_sign_in_revoked_between_pages_applies_nothing(google):
    first, second = google.export(), google.export('Call Sam', item_id='task-2')
    google.run()
    google.server.page_size = 1
    google.server.can_refresh = False
    google.server.delete(first)
    google.outside(second, done=True)

    def fault(request):
        if request.url.params.get('pageToken'):
            google.server.token = 'revoked'
        return None

    google.server.fault = fault
    counted = _failures('google_tasks', 'sign_in_expired')
    assert google.run() == {'failed': 1}
    assert _failures('google_tasks', 'sign_in_expired') == counted + 1
    assert google.row()['completed'] is False and google.row('task-2')['completed'] is False
    assert google.connection.get().to_dict()['connected'] is False


# --- Writes that fail -------------------------------------------------------------------------


def test_a_lost_answer_does_not_skip_a_round_of_a_repeating_task(todoist):
    task = todoist.export()
    todoist.outside(task, due='2031-01-01', recurring=True)
    todoist.run()
    todoist.edit(completed=True, completed_at=DUE)
    todoist.server.lose_answer = True
    assert todoist.run() == {'failed': 1}
    todoist.run()
    assert [kind for kind, _ in todoist.server.executed] == ['item_close']
    assert todoist.outside_state(task)[1] == '2032-01-01'


def test_ticking_a_repeating_task_brings_its_next_round_to_omi(todoist):
    task = todoist.export()
    todoist.outside(task, due='2031-01-01', recurring=True)
    todoist.run()
    for year in (2032, 2033):
        todoist.edit(completed=True, completed_at=datetime.now(timezone.utc))
        todoist.run()
        todoist.run()
        row = todoist.row()
        assert row['completed'] is False and row['due_at'].year == year
    assert [kind for kind, _ in todoist.server.executed] == ['item_close', 'item_close']
    todoist.settle()


def test_a_date_set_in_omi_does_not_end_a_repeat(todoist):
    task = todoist.export()
    todoist.outside(task, due='2031-01-01', recurring=True)
    todoist.run()
    todoist.edit(due_at=DUE)
    todoist.run()
    assert todoist.server.items[task]['due'] == {'date': '2031-01-01', 'is_recurring': True}
    assert todoist.row()['due_at'].year == 2031 and todoist.row()['due_at'].month == 1


def test_a_refused_write_is_counted_and_does_not_block_the_rest(todoist):
    todoist.export()
    other = todoist.export('Call Sam', item_id='task-2')
    todoist.run()
    todoist.server.refuse = {'item_update': {'error': 'Too long', 'http_code': 400}}
    todoist.edit(description='x')
    todoist.edit('task-2', completed=True, completed_at=DUE)
    counted = _failures('todoist', 'rejected')
    assert todoist.run() == {'synced': 1}
    assert _failures('todoist', 'rejected') == counted + 1
    assert todoist.row()['description'] == 'x'
    assert todoist.outside_state(other)[2] is True


def test_a_write_that_may_pass_later_is_tried_again(todoist):
    task = todoist.export()
    todoist.run()
    todoist.edit(description='New')
    todoist.server.refuse = {'item_update': {'error': 'Busy', 'http_code': 503}}
    assert todoist.run() == {'failed': 1}
    todoist.server.refuse = {}
    todoist.run()
    assert todoist.outside_state(task)[0] == 'New'


@pytest.mark.parametrize('reason', ['rateLimitExceeded', 'quotaExceeded', 'dailyLimitExceeded'])
def test_a_spent_google_quota_delays_a_write_instead_of_dropping_it(google, reason):
    task = google.export()
    google.run()
    google.edit(description='New')
    answer = httpx.Response(403, json={'error': {'errors': [{'reason': reason}]}})
    google.server.fault = lambda request: answer if request.method == 'PATCH' else None
    counted = _failures('google_tasks', 'rate_limited')
    assert google.run() == {'failed': 1}
    assert _failures('google_tasks', 'rate_limited') == counted + 1
    google.server.fault = None
    google.run()
    assert google.outside_state(task)[0] == 'New'


# --- Todoist times and first reads ------------------------------------------------------------


@pytest.mark.parametrize('date', ['2031-06-01T09:00:00', '2031-06-01T13:00:00Z', '2031-06-01T13:00:00.000000Z'])
def test_todoist_times_are_kept_both_ways(todoist, date):
    task = todoist.export()
    todoist.outside(task, due=date)
    todoist.run()
    assert todoist.row()['due_at'] == datetime(2031, 6, 1, 13, tzinfo=timezone.utc)
    todoist.edit(due_at=datetime(2031, 6, 1, 15, tzinfo=timezone.utc))
    todoist.run()
    assert todoist.outside_state(task)[1] == '2031-06-01T11:00:00'
    todoist.settle()


def test_tasks_linked_before_the_switch_catch_up_on_the_first_read(world):
    task, open_task = world.export(due_at=DUE), world.export('Call Sam', item_id='task-2')
    ticked = world.export('Pay rent', item_id='task-3')
    for item_id in ('task-1', 'task-2', 'task-3'):
        ref = world.store.collection('users').document(UID).collection('action_items').document(item_id)
        data = ref.get().to_dict()
        for name in ('external_app_state', 'external_omi_state', 'external_list_id'):
            data.pop(name)
        ref.set(data)
    world.outside(task, done=True)
    world.outside(open_task, title='Call Sam back')
    world.edit('task-3', completed=True, completed_at=DUE)
    world.run()
    assert world.row()['completed'] is True
    assert world.row('task-2')['description'] == 'Call Sam back'
    # Done in Omi before the two were compared: it is not reopened, it is finished there too.
    assert world.row('task-3')['completed'] is True and world.outside_state(ticked)[2] is True
    world.settle()


# --- Moved lists ------------------------------------------------------------------------------


@pytest.mark.parametrize('new_id', ['same', 'different'])
def test_a_google_task_moved_to_another_list_is_followed(google, new_id):
    task = google.export()
    google.run()
    moved = task if new_id == 'same' else 'moved-1'
    google.server.put(moved, list_id='work', title='Buy milk')
    google.server.delete(task)
    google.run()
    row = google.row()
    assert (row['external_task_id'], row['external_list_id']) == (moved, 'work')
    google.server.put(moved, list_id='work', status='completed')
    google.run()
    assert google.row()['completed'] is True


def test_a_move_that_cannot_be_checked_deletes_nothing(google):
    task = google.export()
    google.run()
    google.server.delete(task)
    google.server.fault = lambda request: httpx.Response(500) if request.url.path.endswith('@me/lists') else None
    assert google.run() == {'failed': 1}
    assert google.row() is not None


# --- Locked tasks -----------------------------------------------------------------------------


@pytest.mark.parametrize('change', ['finish', 'delete'])
def test_a_locked_task_waits_for_its_unlock(world, change):
    task = world.export()
    world.run()
    ref = world.store.collection('users').document(UID).collection('action_items').document('task-1')
    ref.update({'is_locked': True})
    world.outside(task, done=True) if change == 'finish' else world.remove_outside(task)
    world.run()
    world.run()
    assert world.row()['completed'] is False
    ref.update({'is_locked': False, 'updated_at': datetime.now(timezone.utc)})
    world.run()
    assert world.row() is None if change == 'delete' else world.row()['completed'] is True


# --- Webhook, schedule and switch -------------------------------------------------------------


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(sync_router.router)
    return TestClient(app)


def _deliver(client, event, secret=SECRET):
    body = json.dumps(event).encode()
    signature = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    return client.post('/v2/integrations/todoist/webhook', content=body, headers={'X-Todoist-Hmac-SHA256': signature})


def _event(name, item_id, **data):
    return {'event_name': name, 'user_id': FakeTodoist.user_id, 'event_data': {'id': item_id, **data}}


def test_duplicate_and_reordered_webhooks_end_in_the_current_state(todoist, client):
    task = todoist.export()
    todoist.run()
    due = lambda: todoist.connection.get().to_dict()['pull_at'] <= datetime.now(timezone.utc)
    assert not due()

    todoist.outside(task, title='Second', done=True)
    todoist.outside(task, done=False)
    # The finish arrives after the reopen, twice, and with an old title.
    for name in ('item:uncompleted', 'item:completed', 'item:completed'):
        assert _deliver(client, _event(name, task, content='First', checked=True)).status_code == 200
    assert due() and todoist.row()['description'] == 'Buy milk'
    assert asyncio.run(task_app_sync.sync_due_connections()) == {'synced': 1}
    assert asyncio.run(task_app_sync.sync_due_connections()) == {}
    row = todoist.row()
    assert (row['description'], row['completed']) == ('Second', False)
    assert len(todoist.reminders) == 1


def test_a_webhook_about_another_task_or_with_a_bad_signature_does_nothing(todoist, client):
    task = todoist.export()
    todoist.run()
    before = todoist.connection.get().to_dict()
    assert _deliver(client, _event('item:updated', 'own-1')).status_code == 200
    assert _deliver(client, _event('item:updated', task), secret='wrong').status_code == 401
    assert client.post('/v2/integrations/todoist/webhook', content=b'{}').status_code == 401
    assert todoist.connection.get().to_dict() == before


def test_a_change_noted_during_a_pass_is_not_lost(todoist):
    todoist.export()
    now = datetime.now(timezone.utc)
    claimed = sync_db.claim(UID, 'todoist', now)
    assert sync_db.claim(UID, 'todoist', now) is None
    sync_db.request_pull(UID, 'todoist')
    noted = todoist.connection.get().to_dict()['pull_at']
    sync_db.finish(UID, 'todoist', claimed, next_at=now + timedelta(hours=6), fields={})
    assert todoist.connection.get().to_dict()['pull_at'] == noted
    assert sync_db.claim(UID, 'todoist', datetime.now(timezone.utc)) is not None


def test_a_quiet_connection_is_read_four_times_a_day(world):
    world.export()
    world.run()
    world.connection.update({'pull_active_at': datetime.now(timezone.utc) - timedelta(days=8)})
    asked = len(world.server.requests)
    world.run()
    assert len(world.server.requests) == asked + 1
    wait = world.connection.get().to_dict()['pull_at'] - datetime.now(timezone.utc)
    assert timedelta(hours=5) < wait <= timedelta(hours=6)


def test_switched_off_nothing_is_read_written_or_stored(world, client, monkeypatch):
    monkeypatch.delenv('TASK_INTEGRATIONS_PULL_ENABLED')
    task = world.export()
    created = len(world.server.requests)
    row = world.row()
    assert not {'external_app_state', 'external_omi_state', 'external_list_id'} & set(row)
    connection = world.connection.get().to_dict()
    world.edit(description='Omi title')
    world.outside(task, done=True)
    assert _deliver(client, _event('item:completed', task)).json() == {'status': 'ok'}
    assert world.connection.get().to_dict() == connection
    assert world.run() == {}
    action_items_db.delete_action_item(UID, 'task-1')
    assert 'pull_deletes' not in world.connection.get().to_dict()
    assert len(world.server.requests) == created


def test_an_account_being_deleted_is_left_alone(world, monkeypatch):
    world.export()
    monkeypatch.setattr(task_app_sync, 'provider_dispatch_blocked_by_account_deletion', lambda uid: True)
    asked = len(world.server.requests)
    assert world.run() == {'blocked': 1}
    assert len(world.server.requests) == asked
