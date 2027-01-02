"""Owns: writes for an account whose deletion was requested, checked in the write's own transaction.

Strict writers refuse as soon as the deletion is requested. Lenient ones finish work that was already running
until the owner can no longer cancel. The race itself runs on the Firestore emulator in
``tests/integration/test_no_writes_after_erasure_emulator.py``.
"""

import asyncio
import json
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from google.api_core.exceptions import ServiceUnavailable

from config import shopify_prepaid_grant as grant_config
from database import (
    button_agents,
    chat,
    conversation_headroom,
    conversation_recorded_time,
    daily_summaries,
    device_pairing_state,
    lead_agent,
    live_account_writes,
    notifications,
    shopify_prepaid_grants,
    users,
    voice_preferences,
    x_posts,
)
from database.conversation_effect_fence import AccountUnavailable
from tests.support.account_deletion_store import store  # noqa: F401
from utils import x_connector
from utils.other import endpoints

UID, OTHER = 'u1', 'u2'
NOW = datetime(2026, 12, 25, tzinfo=timezone.utc)


def _push_token(db, uid, **order):
    token = {'fcm_token': 't', 'device_key': 'ios_1', 'time_zone': 'Europe/London', **order}
    return notifications.save_token(uid, token, firestore_client=db)


def _claim(db, uid):
    db.rows[('shopify_prepaid_grants', 'g')] = {'status': grant_config.STATUS_UNCLAIMED, 'days': 30, 'order_id': 'o'}
    return shopify_prepaid_grants.claim_grant('g', uid, method='token', now=NOW, firestore_client=db)


def _byok(db, uid):
    users._set_byok_active_transaction(db.transaction(), db, db.collection('users').document(uid), {'openai': 'f'})


def _projected(db, uid):
    db.projected = True
    users._set_protection_and_purge(uid, {'data_protection_level': 'enhanced'}, None)


def _pair(db, uid, paired):
    device_pairing_state.get_or_update_device_pairing_state(
        uid, 'device', mark_paired=paired, now=NOW, firestore_client=db
    )


# Refused from the moment the deletion is requested.
STRICT = {
    'cancel_feedback': lambda db, uid: users.set_user_cancellation_feedback(uid, 'price'),
    'byok_on': _byok,
    'byok_off': lambda db, uid: users.clear_byok_active.__wrapped__(uid),
    'protection': lambda db, uid: users._set_protection_and_purge(uid, {'data_protection_level': 'enhanced'}, None),
    'protection_projected': _projected,
    'language': lambda db, uid: users.set_user_language_preference(uid, 'en'),
    'onboarding': lambda db, uid: users.set_user_onboarding_state(uid, {'done': True}, firestore_client=db),
    'default_tasks': lambda db, uid: users.set_default_task_integration(uid, 'todoist'),
    'task_integration': lambda db, uid: users.set_task_integration(uid, 'todoist', {'access_token': 's'}),
    'integration': lambda db, uid: users.set_integration(uid, 'notion', {'access_token': 's'}),
    'x_connect': lambda db, uid: x_connector._store_tokens(uid, {'access_token': 's'}),
    'push_token': _push_token,
    'push_token_ordered': lambda db, uid: _push_token(db, uid, registration_order=1),
    'summary_hour': lambda db, uid: notifications.set_daily_summary_hour_local(uid, 9, firestore_client=db),
    'mentor': lambda db, uid: notifications.set_mentor_notification_frequency(uid, 2),
    'pairing_seen': lambda db, uid: _pair(db, uid, False),
    'pairing_marked': lambda db, uid: _pair(db, uid, True),
    'voice': lambda db, uid: voice_preferences.set_assistant_voice(uid, 'x', firestore_client=db),
    'lead_agent': lambda db, uid: lead_agent.set_lead_agent_key_id(uid, 'k', firestore_client=db),
    'agent_yes': lambda db, uid: lead_agent.agree_to_requests(uid, 'k', choice='None|None|None', firestore_client=db),
    'button_chat': lambda db, uid: button_agents.save_subscription(
        uid, 'sub_1', agent='chatgpt', url='u', secret='s', grant_id='g', expires_at=NOW, firestore_client=db
    ),
    'button_routine': lambda db, uid: button_agents.save_routine(uid, 'trig_1', 't', firestore_client=db),
    'prepaid_grant': _claim,
}
# Telemetry: the same refusal, swallowed by the writer.
QUIET = {
    'client_device': lambda db, uid: users.record_client_device(uid, client_device_id='d', platform='ios'),
    'platform': lambda db, uid: users.record_user_platform(uid, 'ios'),
}
_CONVERSATION = {'id': 'c', 'status': 'completed', 'started_at': NOW, 'created_at': NOW}
# Already running when the deletion was requested: kept until the erasure starts, so a cancel loses nothing.
LENIENT = {
    'chat_message': lambda db, uid: chat.add_message.__wrapped__.__wrapped__(
        uid, {'id': 'm', 'text': 'hi', 'memories': []}, document_id='m'
    ),
    'recap': lambda db, uid: daily_summaries.create_daily_summary(uid, {'id': 's'}),
    'recap_again': lambda db, uid: daily_summaries.update_daily_summary(uid, 's', {}),
    'recap_status': lambda db, uid: daily_summaries.set_daily_summary_generation_status(
        uid, '2026-12-25', 'running', firestore_client=db
    ),
    'x_posts': lambda db, uid: x_posts.save_x_posts(uid, [{'id': '1', 'text': 't', 'kind': 'tweet'}]),
    'x_extracted': lambda db, uid: x_posts.mark_memory_extraction_completed(uid, ['1']),
    'x_registry': lambda db, uid: x_connector._register_user(uid),
    'x_token_refresh': lambda db, uid: x_connector._store_tokens(uid, {'access_token': 's'}, during_grace=True),
    'new_conversation': lambda db, uid: conversation_recorded_time.create_if_absent(
        uid, dict(_CONVERSATION), firestore_client=db
    ),
}
SWALLOWED = {*QUIET, 'x_registry'}
ALL = {**STRICT, **LENIENT, **QUIET}
ERASING = ('retrying', 'running', 'failed', 'completed', 'deleting_auth', 'blocked_operational_hold', 'garbled')


def _refused(store, name, error):
    if name in SWALLOWED:
        ALL[name](store, UID)
    else:
        with pytest.raises(error):
            ALL[name](store, UID)
    assert store.written(UID) == {}


@pytest.mark.parametrize('status', ERASING)
@pytest.mark.parametrize('name', ALL)
def test_nothing_is_written_once_the_erasure_started(store, name, status):
    store.rows[('account_deletions', UID)] = {'wipe_status': status}
    _refused(store, name, AccountUnavailable)
    ALL[name](store, OTHER)
    assert store.written(OTHER), 'another account is unaffected'


@pytest.mark.parametrize('name', {**STRICT, **QUIET})
def test_a_new_write_is_refused_while_the_deletion_can_still_be_cancelled(store, name):
    store.rows[('account_deletions', UID)] = {'wipe_status': 'pending_deletion'}
    _refused(store, name, AccountUnavailable)
    store.rows[('account_deletions', UID)] = {'wipe_status': 'cancelled'}
    ALL[name](store, UID)
    assert store.written(UID), 'a cancelled deletion works again'


@pytest.mark.parametrize('status', ['pending_deletion', 'pending', 'cancelled', 'billing_failed'])
@pytest.mark.parametrize('name', LENIENT)
def test_running_work_is_kept_while_the_deletion_can_be_cancelled(store, name, status):
    store.rows[('account_deletions', UID)] = {'wipe_status': status}
    LENIENT[name](store, UID)
    assert store.written(UID)


@pytest.mark.parametrize('name', ALL)
def test_an_unreadable_deletion_state_writes_nothing(store, name):
    store.unreadable = True
    _refused(store, name, ServiceUnavailable)


def test_first_seen_and_created_stamps_are_set_once(store):
    for version in ('1', '2'):
        users.record_client_device(UID, client_device_id='d', platform='ios', app_version=version)
    device = store.rows[('users', UID, 'client_devices', 'd')]
    assert device['app_version'] == '2' and device['first_seen_at'] < device['last_seen_at']
    users.set_integration(UID, 'notion', {'a': 1})
    first = store.rows[('users', UID, 'integrations', 'notion')]['created_at']
    users.set_integration(UID, 'notion', {'b': 2})
    row = store.rows[('users', UID, 'integrations', 'notion')]
    assert (row['a'], row['b'], row['created_at']) == (1, 2, first) and row['updated_at'] > first
    users.set_task_integration(UID, 'todoist', {'access_token': 't'})
    assert store.rows[('users', UID, 'task_integrations', 'todoist')]['created_at']


@pytest.mark.parametrize('headroom', [False, True])
def test_a_full_conversation_write_always_asks_for_the_owner(store, monkeypatch, headroom):
    monkeypatch.setattr(conversation_headroom, 'enabled', lambda: headroom)
    store.rows[('account_deletions', UID)] = {'wipe_status': 'completed'}
    with pytest.raises(AccountUnavailable):
        conversation_headroom.guard_owner(store.transaction(), store, UID)
    store.rows[('account_deletions', UID)] = {'wipe_status': 'pending_deletion'}
    conversation_headroom.guard_owner(store.transaction(), store, UID)
    conversation_headroom.guard_owner(store.transaction(), store, OTHER)


# Settings that update an existing row, so the row is there before the deletion is requested.
UPDATES = {
    'recording_permission': (lambda uid: users.set_user_store_recording_permission(uid, True)),
    'migration_end': (lambda uid: users.finalize_migration(uid, 'e2ee')),
}


@pytest.mark.parametrize('name', UPDATES)
def test_an_update_of_the_existing_row_is_refused_until_the_deletion_is_cancelled(store, name):
    store.projected = True
    row = {'store_recording_permission': False, 'data_protection_level': 'enhanced'}
    store.rows[('users', UID)] = dict(row)
    store.rows[('account_deletions', UID)] = {'wipe_status': 'pending_deletion'}
    with pytest.raises(AccountUnavailable):
        UPDATES[name](UID)
    assert store.written(UID) == {('users', UID): row}
    store.rows[('account_deletions', UID)] = {'wipe_status': 'cancelled'}
    UPDATES[name](UID)
    assert store.rows[('users', UID)] != row


# A task app that is connected already: a list choice, and what a token refresh or a refused call found out.
TASK_APP_UPDATES = {
    'choice': lambda started: users.set_task_integration(UID, 'asana', {'project_gid': 'p'}),
    'refreshed': lambda started: users.update_task_integration_sign_in(UID, 'asana', started, {'access_token': 'n'}),
    'refused': lambda started: users.update_task_integration_sign_in(UID, 'asana', started, {'connected': False}),
}


@pytest.mark.parametrize('status', ['pending_deletion', *ERASING])
@pytest.mark.parametrize('name', TASK_APP_UPDATES)
def test_a_connected_task_app_is_left_alone_during_a_deletion(store, name, status):
    users.set_task_integration(UID, 'asana', {'connected': True, 'access_token': 's', 'refresh_token': 'r'})
    path = ('users', UID, 'task_integrations', 'asana')
    before = dict(store.rows[path])
    store.rows[('account_deletions', UID)] = {'wipe_status': status}
    with pytest.raises(AccountUnavailable):
        TASK_APP_UPDATES[name](before)
    assert store.rows[path] == before
    store.rows[('account_deletions', UID)] = {'wipe_status': 'cancelled'}
    TASK_APP_UPDATES[name](before)
    assert store.rows[path] != before


def test_an_old_push_token_is_moved_only_for_an_open_account(store):
    moved = ('users', UID, 'fcm_tokens', 'unknown_default')
    store.rows[('users', UID)] = {'fcm_token': 'old'}
    store.rows[('account_deletions', UID)] = {'wipe_status': 'pending_deletion'}
    with pytest.raises(AccountUnavailable):
        _push_token(store, UID)
    assert moved not in store.rows
    store.rows[('account_deletions', UID)] = {'wipe_status': 'cancelled'}
    _push_token(store, UID)
    assert store.rows[moved]['token'] == 'old'


@pytest.mark.parametrize('create, attempts', [(False, 2), (True, 1)])
def test_only_a_merge_or_set_is_repeated_after_a_throttle(store, monkeypatch, create, attempts):
    begun = []

    def transaction(**_):
        begun.append(tx := type(store).transaction(store))
        if len(begun) == 1:
            monkeypatch.setattr(tx, '_commit', lambda: (_ for _ in ()).throw(ServiceUnavailable('throttled')))
        return tx

    monkeypatch.setattr(store, 'transaction', transaction)
    ref = store.collection('users').document(UID).collection('messages').document('m')
    write = lambda: live_account_writes.set_for_account(UID, ref, {'a': 1}, client=store, create=create)
    if create:
        with pytest.raises(ServiceUnavailable):
            write()
    else:
        write()
    assert len(begun) == attempts


@pytest.mark.parametrize(
    'name, budgets', [('client_device', [0.0]), ('platform', [1.0, 0.0])]  # The platform writer reads first.
)
def test_telemetry_is_not_written_once_the_request_has_no_time_left(store, monkeypatch, name, budgets):
    left = iter(budgets)
    monkeypatch.setattr(users, 'request_deadline_remaining_seconds', lambda: next(left))
    QUIET[name](store, UID)
    assert store.written(UID) == {} and next(left, None) is None


@pytest.mark.parametrize(
    'status, code',
    [
        ('pending_deletion', 'account_pending_deletion'),
        ('pending', 'account_deletion_in_progress'),
        ('running', 'account_deletion_in_progress'),
        ('completed', 'account_deletion_in_progress'),
    ],
)
def test_a_refused_write_answers_like_the_request_gate(store, monkeypatch, status, code):
    from main import app

    store.rows[('account_deletions', UID)] = {'wipe_status': status}
    with pytest.raises(AccountUnavailable) as refused:
        users.set_user_language_preference(UID, 'en')
    response = asyncio.run(app.exception_handlers[AccountUnavailable](None, refused.value))
    assert response.status_code == 403
    assert json.loads(response.body) == {'detail': {'code': code, 'status': status, 'retryable': False}}

    monkeypatch.setattr(endpoints, 'get_user_deletion_wipe_status', lambda _: status)
    with pytest.raises(HTTPException) as gate:
        endpoints.enforce_account_deletion_http_access(UID)
    assert (gate.value.status_code, {'detail': gate.value.detail}) == (403, json.loads(response.body))


def test_the_late_refusal_carries_the_erasing_status(store):
    store.rows[('account_deletions', UID)] = {'wipe_status': 'running'}
    with pytest.raises(AccountUnavailable) as refused:
        LENIENT['recap'](store, UID)
    assert refused.value.status == 'running'


@pytest.mark.parametrize(
    'expected,stored,accepted', [(None, None, True), (None, 'new', False), ('old', 'new', False), ('old', 'old', True)]
)
def test_token_refresh_updates_only_an_existing_matching_grant(store, expected, stored, accepted):
    key = ('users', UID, 'integrations', 'google_calendar')
    fields = {'refresh_token': 'rotated', 'access_token': 'fresh'}
    assert not users.update_integration_tokens(UID, 'google_calendar', expected, fields)
    assert key not in store.rows
    original = {'refresh_token': stored, 'sync_cursor': 'latest'}
    store.rows[key] = original.copy()
    assert users.update_integration_tokens(UID, 'google_calendar', expected, fields) is accepted
    if accepted:
        assert store.rows[key].pop('updated_at').tzinfo == timezone.utc
        assert store.rows[key] == {**original, **fields}
    else:
        assert store.rows[key] == original


@pytest.mark.parametrize('status,during_grace', [('pending_deletion', False), ('running', False), ('running', True)])
def test_refresh_cannot_write_after_account_fence(store, status, during_grace):
    key = ('users', UID, 'integrations', 'x')
    store.rows[key] = {'refresh_token': 'old'}
    store.rows['account_deletions', UID] = {'wipe_status': status}
    with pytest.raises(AccountUnavailable):
        users.update_integration_tokens(UID, 'x', 'old', {'access_token': 'new'}, during_grace=during_grace)
    assert store.rows[key] == {'refresh_token': 'old'}
