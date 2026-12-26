"""Owns: writes for an account whose deletion was requested, checked in the write's own transaction.

Strict writers refuse as soon as the deletion is requested. Lenient ones finish work that was already running
until the owner can no longer cancel. The race itself runs on the Firestore emulator in
``tests/integration/test_no_writes_after_erasure_emulator.py``.
"""

import asyncio
import json
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import ServiceUnavailable

from config import shopify_prepaid_grant as grant_config
from database import (
    batch_pipeline_purge,
    chat,
    conversation_headroom,
    conversation_recorded_time,
    daily_summaries,
    device_pairing_state,
    lead_agent,
    notifications,
    shopify_prepaid_grants,
    users,
    voice_preferences,
    x_posts,
)
from database.conversation_effect_fence import AccountUnavailable
from tests.unit.fixtures import strict_firestore_transaction as strict
from utils import x_connector

UID, OTHER = 'u1', 'u2'
NOW = datetime(2026, 12, 25, tzinfo=timezone.utc)


class _Transaction(strict.StrictFirestoreTransaction):
    """The strict read-before-write order, with a flat merge on any path."""

    def set(self, ref, data, *, merge=False):
        self._assert_reference_belongs(ref)
        self.has_written = True
        self._database.rows[ref.path] = {**(self._database.rows.get(ref.path) or {} if merge else {}), **deepcopy(data)}


class _Document(strict.StrictFirestoreDocument):
    def collection(self, name):
        return _Collection(self._database, (*self.path, name))

    def get(self, transaction=None, *, field_paths=None, **kwargs):
        if self.path[0] == 'account_deletions' and self._database.unreadable:
            raise ServiceUnavailable('marker unreadable')
        return super().get(transaction, **kwargs)


class _Collection(strict.StrictFirestoreCollection):
    def document(self, name):
        return _Document(self._database, (*self._path, name))


class _Store(strict.StrictFirestore):
    unreadable = projected = False

    def collection(self, name):
        return _Collection(self, (name,))

    def transaction(self, max_attempts=None):
        return _Transaction(self)

    def written(self, uid):
        """Rows that belong to ``uid``, without the seeded grant and deletion marker."""
        return {
            path: row
            for path, row in self.rows.items()
            if uid in path and path[0] != 'account_deletions' or row.get('claimed_by_uid') == uid
        }


@pytest.fixture
def store(monkeypatch):
    fake = _Store()
    for module in (users, notifications, chat, daily_summaries, x_posts, x_connector):
        monkeypatch.setattr(module, 'db', fake)
    monkeypatch.setattr(users, 'get_data_plane_firestore_client', lambda: fake)
    monkeypatch.setattr(users, 'try_acquire_client_device_write_lock', lambda *_: True)
    monkeypatch.setattr(users, 'try_acquire_user_platform_write_lock', lambda *_: True)
    monkeypatch.setattr(notifications, 'get_memory_cache', MagicMock)
    monkeypatch.setattr(users, 'invalidate', lambda *_: None)
    monkeypatch.setattr(users, 'legacy_projection_enabled', lambda: fake.projected)
    monkeypatch.setattr(users, 'account_authority_writer_enabled', lambda: False)
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda *_, **__: None)
    monkeypatch.setattr(device_pairing_state, '_resolve_account_created_at', lambda *_: None)
    monkeypatch.setattr(device_pairing_state, '_has_prior_non_untrusted_conversation', lambda _: False)
    monkeypatch.setattr(shopify_prepaid_grants, 'writing', lambda *_: nullcontext())
    monkeypatch.setattr(shopify_prepaid_grants.go_paid_release, 'owe', lambda *_: None)
    monkeypatch.setattr(x_posts, 'account_deletion_blocks_user_work', lambda _: False)
    return fake


def _ordered_token(db, uid):
    token = {'fcm_token': 't', 'device_key': 'ios_1', 'time_zone': 'Europe/London', 'registration_order': 1}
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
    'location': lambda db, uid: users.set_user_location_context_consent(uid, enabled=True, firestore_client=db),
    'default_tasks': lambda db, uid: users.set_default_task_integration(uid, 'todoist'),
    'task_integration': lambda db, uid: users.set_task_integration(uid, 'todoist', {'access_token': 's'}),
    'integration': lambda db, uid: users.set_integration(uid, 'notion', {'access_token': 's'}),
    'x_connect': lambda db, uid: x_connector._store_tokens(uid, {'access_token': 's'}),
    'push_token': _ordered_token,
    'summary_hour': lambda db, uid: notifications.set_daily_summary_hour_local(uid, 9, firestore_client=db),
    'mentor': lambda db, uid: notifications.set_mentor_notification_frequency(uid, 2),
    'pairing_seen': lambda db, uid: _pair(db, uid, False),
    'pairing_marked': lambda db, uid: _pair(db, uid, True),
    'voice': lambda db, uid: voice_preferences.set_assistant_voice(uid, 'x', firestore_client=db),
    'lead_agent': lambda db, uid: lead_agent.set_lead_agent_key_id(uid, 'k', firestore_client=db),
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
    'x_token_refresh': lambda db, uid: x_connector._store_tokens(uid, {'access_token': 's'}, during_grace=True),
    'new_conversation': lambda db, uid: conversation_recorded_time.create_if_absent(
        uid, dict(_CONVERSATION), firestore_client=db
    ),
}
RAISING = {**STRICT, **LENIENT}
ALL = {**RAISING, **QUIET}
ERASING = ('retrying', 'running', 'failed', 'completed', 'deleting_auth', 'blocked_operational_hold', 'garbled')


def _refused(store, name, error):
    if name in QUIET:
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


@pytest.mark.parametrize('headroom', [False, True])
def test_a_full_conversation_write_always_asks_for_the_owner(store, monkeypatch, headroom):
    monkeypatch.setattr(conversation_headroom, 'enabled', lambda: headroom)
    store.rows[('account_deletions', UID)] = {'wipe_status': 'completed'}
    with pytest.raises((AccountUnavailable, ValueError)):
        conversation_headroom.guard_owner(store.transaction(), store, UID)
    conversation_headroom.guard_owner(store.transaction(), store, OTHER)


def test_a_refused_write_answers_403():
    from main import app

    response = asyncio.run(app.exception_handlers[AccountUnavailable](None, AccountUnavailable('erasing')))
    assert response.status_code == 403
    assert json.loads(response.body) == {'detail': {'code': 'account_deletion_in_progress', 'retryable': False}}
