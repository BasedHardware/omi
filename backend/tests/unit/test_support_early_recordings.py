"""The Support confirmation: what each command changes on the account and its recordings, and what it leaves alone."""

import argparse
from datetime import datetime, timedelta, timezone

import pytest
from fake_firestore import MockFirestore

from database.support_actions import ActionContext, ActionRecord
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.support import early_recordings

AT = datetime(2026, 12, 1, tzinfo=timezone.utc)
FIELD = 'early_recordings_confirmed_at'
MARK = {
    'pre_pairing_quarantined': True,
    'pre_pairing_quarantine_expires_at': AT + timedelta(days=30),
    'home_hidden': True,
    'home_hidden_reason': 'pre_account_untrusted_capture',
    'home_list_visible': False,
    'terminal_no_derived_effects': True,
}
ROWS = {
    'card': {**MARK, 'title': 'kept'},
    'source': {**MARK, 'recording': True},
    'short': {'home_hidden': True, 'home_hidden_reason': 'below_minimum', 'home_list_visible': False},
    'plain': {'home_list_visible': True},
}


@pytest.fixture
def store(monkeypatch):
    client = MockFirestore()
    monkeypatch.setattr(early_recordings, '_firestore_client', lambda: client)
    client.collection('users').document('u').set({'name': 'kept'})
    for cid, row in ROWS.items():
        client.collection('users').document('u').collection('conversations').document(cid).set(dict(row))
    return client


def rows(client):
    found = client.collection('users').document('u').collection('conversations').stream()
    return {row.id: row.to_dict() for row in found}


def run(command, *, apply=True, uid='u'):
    ctx = ActionContext(ticket='t', actor='a', reason='r', agent='x', apply=apply)
    record = ActionRecord(action_id='act')
    return getattr(early_recordings, command)(argparse.Namespace(uid=uid), ctx, record), record.summary


def test_confirm_opens_the_marked_recordings_and_undo_closes_them(store):
    result, summary = run('confirm')
    assert result['confirmed'] and summary == {'confirmed_before': False, 'changed_rows': 2}
    assert result['closed'] == {'conversations': 0, 'source_recordings': 0}
    assert result['opened'] == {'conversations': 1, 'source_recordings': 1}
    opened = rows(store)
    assert not any(is_pre_pairing_quarantined(row) for row in opened.values())
    assert not any('pre_pairing_quarantine_expires_at' in row for row in opened.values())
    card = opened['card']
    assert (card['title'], card['home_hidden'], card['home_list_visible']) == ('kept', False, True)
    assert card['terminal_no_derived_effects'], 'opening must not start processing'
    assert opened['source']['home_list_visible'] is False
    assert {cid: opened[cid] for cid in ('short', 'plain')} == {cid: ROWS[cid] for cid in ('short', 'plain')}

    result, summary = run('undo')
    assert not result['confirmed'] and summary == {'confirmed_before': True, 'changed_rows': 2}
    without_expiry = {
        cid: {key: value for key, value in row.items() if key != 'pre_pairing_quarantine_expires_at'}
        for cid, row in ROWS.items()
    }
    assert rows(store) == without_expiry
    account = store.collection('users').document('u').get().to_dict()
    # The in-memory store keeps the subcollection inside the document.
    assert {key: value for key, value in account.items() if key != 'conversations'} == {'name': 'kept'}


@pytest.mark.parametrize('command', ['status', 'confirm', 'undo'])
def test_a_dry_run_only_counts(store, command):
    result, _ = run(command, apply=False)
    assert not result['confirmed'] and result['closed'] == {'conversations': 1, 'source_recordings': 1}
    assert rows(store) == ROWS and FIELD not in store.collection('users').document('u').get().to_dict()


def test_confirming_again_opens_what_a_stopped_run_left(store, monkeypatch):
    monkeypatch.setattr(early_recordings, '_BATCH', 1)
    store.collection('users').document('u').update({FIELD: AT})
    result, summary = run('confirm')
    assert result['confirmed_at'] == AT and summary == {'confirmed_before': True, 'changed_rows': 2}
    assert run('confirm')[1]['changed_rows'] == 0


@pytest.mark.parametrize(
    'command, uid, message',
    [('confirm', 'gone', 'account not found'), ('undo', 'gone', 'account not found'), ('confirm', 'u', 'deletion')],
)
def test_what_is_refused(store, command, uid, message):
    store.collection('account_deletions').document('u').set({'wipe_status': 'pending'})
    with pytest.raises(early_recordings.EarlyRecordingsCommandError, match=message):
        run(command, uid=uid)
    assert rows(store) == ROWS


def test_a_recording_that_does_not_change_stops_the_command(store, monkeypatch):
    monkeypatch.setattr(early_recordings, '_open', lambda row: {'home_hidden': True})
    with pytest.raises(early_recordings.EarlyRecordingsCommandError, match='did not change'):
        run('confirm')
