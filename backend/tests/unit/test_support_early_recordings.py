"""The Support command for early recordings: it opens what the list names, and nothing else on the account."""

import argparse
from datetime import datetime, timedelta, timezone

import pytest
from fake_firestore import MockFirestore

from database.support_actions import ActionContext, ActionRecord
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.conversations import media_disclosure
from utils.support import early_recordings

AT = datetime(2026, 12, 1, tzinfo=timezone.utc)
MARK = {
    'capture_time_trust': 'untrusted',
    'started_at': AT - timedelta(days=3),
    'finished_at': AT - timedelta(days=3),
    'pre_pairing_quarantined': True,
    'pre_pairing_quarantine_expires_at': AT + timedelta(days=30),
    'home_hidden': True,
    'home_hidden_reason': 'pre_account_untrusted_capture',
    'home_list_visible': False,
    'terminal_no_derived_effects': True,
}
ROWS = {
    'a': {**MARK, 'recording': True},
    'b': {**MARK, 'recording': True},
    'c': {**MARK, 'recording': True},
    'whole': {**MARK, 'v3_derived': True, 'v3_recording_ids': ['a'], 'title': 'kept'},
    'mixed': {**MARK, 'v3_derived': True, 'v3_recording_ids': ['a', 'b']},
    'other': {**MARK, 'v3_derived': True, 'v3_recording_ids': ['c']},
    'single': dict(MARK),
    'held': {**MARK, 'recording': True, 'pre_pairing_quarantine_hold': True},
    'erased': {**MARK, 'recording': True},
    'short': {'home_hidden': True, 'home_hidden_reason': 'below_minimum', 'home_list_visible': False},
}
Refused = early_recordings.EarlyRecordingsCommandError


@pytest.fixture
def store(monkeypatch):
    client = MockFirestore()
    monkeypatch.setattr(early_recordings, 'PROOF_RULE_APPROVED', True)
    monkeypatch.setattr(early_recordings, '_firestore_client', lambda: client)
    account = client.collection('users').document('u')
    account.set({'first_device_paired_at': AT})
    for cid, row in ROWS.items():
        account.collection('conversations').document(cid).set(dict(row))
    account.collection('deleted_conversations').document('erased').set({'conversation_id': 'erased'})
    return client


def rows(client):
    found = client.collection('users').document('u').collection('conversations').stream()
    return {row.id: row.to_dict() for row in found}


def opened(client):
    return {cid for cid, row in rows(client).items() if row.get('early_recording_opened')}


def run(command, *ids, apply=True, uid='u', sha256=None):
    ctx = ActionContext(ticket='t', actor='a', reason='r', agent='x', apply=apply)
    record = ActionRecord(action_id='act')
    args = argparse.Namespace(uid=uid, recordings=list(ids), sha256=sha256 or early_recordings.checksum(ids))
    return getattr(early_recordings, command)(args, ctx, record), record.summary


def test_only_the_listed_recordings_open_and_the_cards_made_of_nothing_else(store):
    result, summary = run('open_listed', 'a', 'single', 'a')
    assert opened(store) == {'a', 'single', 'whole'}
    after = rows(store)
    for cid in set(ROWS) - opened(store):
        assert after[cid] == ROWS[cid], cid
    for cid in opened(store):
        assert not is_pre_pairing_quarantined(after[cid]) and 'pre_pairing_quarantine_expires_at' not in after[cid]
        assert after[cid]['terminal_no_derived_effects'], 'opening must not start processing'
    card = after['whole']
    assert (card['title'], card['home_hidden'], card['home_list_visible']) == ('kept', False, True)
    assert after['a']['home_list_visible'] is False
    assert (result['opened_now'], result['cards_opened'], result['cards_stay_closed']) == (2, 1, 1)
    digest = early_recordings.checksum(['single', 'a'])
    assert summary == {'listed': 2, 'sha256': digest, 'opened': 2, 'cards_opened': 1, 'cards_stay_closed': 1}


def test_the_live_check_serves_an_opened_recording_and_no_other(store):
    run('open_listed', 'a')
    after = rows(store)
    for cid in set(ROWS) - {'short'}:
        unmarked = {k: v for k, v in after[cid].items() if k not in ('pre_pairing_quarantined', 'home_hidden_reason')}
        assert media_disclosure.pairing_allows('u', unmarked, firestore_client=store) == (cid in {'a', 'whole'}), cid


def test_a_second_list_opens_the_card_that_waited_for_it(store):
    run('open_listed', 'a')
    result, _ = run('open_listed', 'b')
    assert opened(store) == {'a', 'b', 'whole', 'mixed'} and result['cards_stay_closed'] == 0


def test_running_a_stopped_list_again_finishes_it(store):
    row = store.collection('users').document('u').collection('conversations').document('a')
    row.update({'pre_pairing_quarantined': False, 'home_hidden_reason': None, 'early_recording_opened': True})
    result, _ = run('open_listed', 'a')
    assert (result['opened_now'], result['cards_opened']) == (0, 1) and opened(store) == {'a', 'whole'}


def test_undo_closes_what_was_open_without_an_expiry_date(store):
    run('open_listed', 'a', 'b', 'single')
    result, summary = run('undo')
    assert summary == {'closed': 5} and result['opened'] == {'conversations': 0, 'source_recordings': 0}
    after = rows(store)
    for cid, row in ROWS.items():
        kept = dict(row)
        if cid in {'a', 'b', 'single', 'whole', 'mixed'}:
            kept.pop('pre_pairing_quarantine_expires_at')
        assert after[cid] == kept, cid


@pytest.mark.parametrize('command', ['status', 'open_listed', 'undo'])
def test_a_dry_run_only_counts(store, command):
    result, _ = run(command, 'a', apply=False)
    assert result['closed'] == {'conversations': 4, 'source_recordings': 5} and rows(store) == ROWS
    if command == 'open_listed':
        assert result['sha256'] == early_recordings.checksum(['a'])
        assert (result['would_open'], result['cards_would_open'], result['cards_stay_closed']) == (1, 1, 1)


@pytest.mark.parametrize(
    'bad, message',
    [
        ('gone', '1 missing or deleted'),
        ('erased', '1 missing or deleted'),
        ('whole', '1 made from recordings; list those instead'),
        ('held', '1 on hold'),
        ('short', '1 not closed as early'),
        ('x/y', 'not a recording id'),
    ],
)
@pytest.mark.parametrize('apply', [False, True])
def test_one_wrong_recording_refuses_the_whole_list(store, bad, message, apply):
    with pytest.raises(Refused, match=message):
        run('open_listed', 'a', bad, apply=apply)
    assert rows(store) == ROWS


def test_what_is_refused_whatever_the_recordings_are(store):
    with pytest.raises(Refused, match='checksum'):
        run('open_listed', 'a', sha256=early_recordings.checksum(['a', 'b']))
    with pytest.raises(Refused, match='account not found'):
        run('open_listed', 'a', uid='nobody')
    with pytest.raises(Refused, match='1 to'):
        run('open_listed')
    store.collection('account_deletions').document('u').set({'wipe_status': 'pending'})
    with pytest.raises(Refused, match='deletion is pending'):
        run('open_listed', 'a')
    assert rows(store) == ROWS


def test_open_refuses_to_change_anything_until_the_proof_rule_is_approved(store, monkeypatch):
    run('open_listed', 'b')
    before = rows(store)
    monkeypatch.undo()
    assert early_recordings.PROOF_RULE_APPROVED is False
    monkeypatch.setattr(early_recordings, '_firestore_client', lambda: pytest.fail('the account was read'))
    with pytest.raises(Refused, match='cannot be opened yet: the rule for proving .* nothing was changed'):
        run('open_listed', 'a')
    monkeypatch.setattr(early_recordings, '_firestore_client', lambda: store)
    result, _ = run('open_listed', 'a', apply=False)
    assert (result['would_open'], result['can_open_now']) == (1, False)
    assert run('status', apply=False)[0]['opened']['source_recordings'] == 1
    assert rows(store) == before
    run('undo')
    assert not opened(store)


def test_a_recording_deleted_after_the_first_look_is_not_opened(store, monkeypatch):
    look = early_recordings._cards

    def delete_then_look(client, account, ids):
        account.collection('deleted_conversations').document('b').set({'conversation_id': 'b'})
        return look(client, account, ids)

    monkeypatch.setattr(early_recordings, '_cards', delete_then_look)
    with pytest.raises(Refused, match='1 missing or deleted'):
        run('open_listed', 'a', 'b')
    assert rows(store) == ROWS


def test_a_list_file_has_one_id_per_line(tmp_path):
    path = tmp_path / 'list.txt'
    path.write_text('b\n\n a \n')
    assert early_recordings._ids_file(str(path)) == ['b', 'a']
    with pytest.raises(argparse.ArgumentTypeError):
        early_recordings._ids_file(str(tmp_path / 'none'))
