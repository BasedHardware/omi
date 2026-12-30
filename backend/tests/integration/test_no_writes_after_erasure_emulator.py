"""Owns the race between a running write and the erasure of its account, on a real Firestore.

A write reads the deletion marker, is held there, and the wipe claims the marker and removes the account
meanwhile. Whichever commits first, nothing of the account may be left. The rules per writer are in
``tests/unit/test_no_writes_after_account_deletion.py``.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import partial
from threading import Event
from uuid import uuid4

import pytest

from database import (
    _client,
    chat,
    conversation_effect_fence as fence,
    conversation_recorded_time,
    conversations,
    daily_summaries,
    lead_agent,
    notifications,
    users,
)
from database.conversation_effect_fence import AccountUnavailable

NOW = datetime(2026, 12, 25, tzinfo=timezone.utc)
CONVERSATION = {
    'id': 'c',
    'status': 'completed',
    'source': 'omi',
    'created_at': NOW,
    'started_at': NOW,
    'finished_at': NOW,
    'transcript_segments': [],
    'structured': {'title': 'Synthetic', 'overview': 'Synthetic'},
    'data_protection_level': 'standard',
}
# writer -> (marker before the wipe claims it, the write)
WRITERS = {
    'user_row': ('billing_failed', lambda uid: users.set_user_language_preference(uid, 'en')),
    'integration': ('billing_failed', lambda uid: users.set_integration(uid, 'notion', {'access_token': 's'})),
    'push_token': (
        'billing_failed',
        lambda uid: notifications.save_token(
            uid, {'fcm_token': 't', 'device_key': 'ios_1', 'time_zone': 'Europe/London', 'registration_order': 1}
        ),
    ),
    'chat_message': (
        'pending_deletion',
        lambda uid: chat.add_message(
            uid, {'id': 'm', 'text': 'hi', 'memories': [], 'data_protection_level': 'standard'}
        ),
    ),
    'recap': ('pending_deletion', lambda uid: daily_summaries.create_daily_summary(uid, {'id': 's'})),
    'new_conversation': (
        'pending_deletion',
        lambda uid: conversation_recorded_time.create_if_absent(
            uid, dict(CONVERSATION), firestore_client=_client.get_firestore_client()
        ),
    ),
    'processed_conversation': (
        'pending_deletion',
        lambda uid: conversations.upsert_conversation_with_lifecycle(uid, dict(CONVERSATION)),
    ),
}


@pytest.fixture
def account(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    monkeypatch.setattr(users, 'push_owner_privacy', lambda *_: None)
    monkeypatch.setattr(conversations, '_sync_conversation_search_index', lambda *_: None)
    client = _client.get_firestore_client()
    user = client.collection('users').document('synthetic-' + uuid4().hex)
    marker = fence.account_deletion_document(user.id, firestore_client=client)
    yield client, user, marker
    client.recursive_delete(user)
    marker.delete()


def _mark(marker, status):
    due = datetime.now(timezone.utc) - timedelta(minutes=1)
    fields = {'wipe_due_at': due, 'wipe_job_id': 'synthetic-job', 'grace_actions_complete': True}
    marker.set({'wipe_status': status, **fields})


def _left(user):
    return [user.path] * user.get().exists + [doc.path for rows in user.collections() for doc in rows.list_documents()]


@pytest.mark.parametrize('name', WRITERS)
def test_a_write_held_at_its_check_leaves_nothing_after_the_wipe(account, monkeypatch, name):
    client, user, marker = account
    before, write = WRITERS[name]
    _mark(marker, before)
    checked, go = Event(), Event()
    document = fence.account_deletion_document

    class HeldMarker:
        def __init__(self, ref):
            self.ref = ref

        def get(self, **kwargs):
            snapshot = self.ref.get(**kwargs)
            checked.set()
            assert go.wait(20)
            return snapshot

    monkeypatch.setattr(fence, 'account_deletion_document', lambda *a, **k: HeldMarker(document(*a, **k)))

    def erase():
        assert users.claim_deletion_wipe_for_task(user.id) == 'claimed'
        client.recursive_delete(user)
        _mark(marker, 'completed')

    with ThreadPoolExecutor(2) as pool:
        writing = pool.submit(write, user.id)
        assert checked.wait(20), 'the write never read the deletion marker'
        erasing = pool.submit(erase)
        # Unfenced, the wipe would be over by now and the held write would land after it.
        Event().wait(1.5)
        go.set()
        error = writing.exception(60)
        erasing.result(60)

    assert error is None or isinstance(error, AccountUnavailable), error
    assert _left(user) == []


@pytest.mark.parametrize('name', WRITERS)
def test_a_write_after_the_wipe_is_refused_and_one_after_a_cancel_lands(account, name):
    _client_, user, marker = account
    _, write = WRITERS[name]
    _mark(marker, 'completed')
    with pytest.raises(AccountUnavailable):
        write(user.id)
    assert _left(user) == []
    _mark(marker, 'cancelled')
    write(user.id)
    assert _left(user)


def test_an_app_answer_that_is_delivered_again_is_stored_once(account):
    _, user, _ = account
    user.set({'data_protection_level': 'standard'})
    for delivery_key in ('d1', 'd1', 'd2'):
        chat.add_app_message('hello', 'app-1', user.id, delivery_key=delivery_key)
    assert len(list(user.collection('messages').stream())) == 2


def test_a_yes_for_an_agent_does_not_outlive_choosing_omi_at_the_same_moment(account, monkeypatch):
    client, user, _ = account
    user.set({'language': 'en'})
    read, go = Event(), Event()
    consent = lead_agent._request_consent

    def held(row):
        read.set()
        assert go.wait(20)
        return consent(row)

    monkeypatch.setattr(lead_agent, '_request_consent', held)
    with ThreadPoolExecutor(2) as pool:
        yes = partial(lead_agent.agree_to_requests, choice='None|None|None', firestore_client=client)
        agreeing = pool.submit(yes, user.id, 'agent:claude')
        assert read.wait(20), 'the yes never read the stored choice'
        choosing = pool.submit(lead_agent.set_lead_agent_key_id, user.id, None, firestore_client=client)
        # Without a transaction the choice would be saved by now, and the yes would land after it.
        Event().wait(1.5)
        go.set()
        agreeing.result(60)
        choosing.result(60)
    assert user.get().to_dict()['agent_requests_agreed'] == []


def test_a_yes_takes_the_button_only_from_the_choice_it_was_asked_about(account):
    client, user, _ = account
    agree = partial(lead_agent.agree_to_requests, user.id, 'agent:claude', firestore_client=client)
    choices = []
    for _ in range(2):
        lead_agent.set_lead_agent_key_id(user.id, None, firestore_client=client)
        choices.append(lead_agent.read_request_consent(user.id, firestore_client=client).choice)
    assert agree(choice=choices[0]) is False
    assert lead_agent.stored_lead_agent_id(user.id, firestore_client=client) is None
    assert agree(choice=choices[1]) is True
    assert lead_agent.stored_lead_agent_id(user.id, firestore_client=client) == 'agent:claude'
