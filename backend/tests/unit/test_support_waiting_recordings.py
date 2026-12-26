"""``early-recordings status`` tells Support how many recordings wait, since when and why, and nothing about them."""

import argparse
from datetime import datetime, timedelta, timezone
import json

from fake_firestore import MockFirestore
import pytest

from database import legal_holds
from database.support_actions import ActionContext, ActionRecord
from utils.support import early_recordings

DAY = datetime(2026, 12, 28, 9, tzinfo=timezone.utc)
EARLY = {'recording': True, 'title': 'secret', 'transcript': 'secret', 'arrival_at': DAY + timedelta(days=2)}
FLAG = {**EARLY, 'pre_pairing_quarantined': True}
REASON = {**EARLY, 'home_hidden_reason': 'pre_account_untrusted_capture', 'arrival_at': DAY + timedelta(days=1)}
PENDING = {**EARLY, 'pairing_pending': True, 'pairing_pending_since': DAY}
NOTHING = {'recordings': 0, 'since': None}


@pytest.fixture
def account(monkeypatch):
    client = MockFirestore()
    monkeypatch.setattr(early_recordings, '_firestore_client', lambda: client)
    account = client.collection('users').document('u')
    account.set({'created_at': DAY})
    return account


def status(account, **rows):
    for rid, row in rows.items():
        account.collection('conversations').document(rid).set(dict(row))
    before = {row.id: row.to_dict() for row in account.collection('conversations').stream()}
    ctx = ActionContext(ticket='t', actor='a', reason='r', agent='x', apply=False)
    result = early_recordings.status(argparse.Namespace(uid='u'), ctx, ActionRecord(action_id='act'))
    assert {row.id: row.to_dict() for row in account.collection('conversations').stream()} == before
    return result


def test_each_reason_has_its_count_and_first_day(account):
    # Either form of a mark is enough, and a recording with both counts once.
    by_reason = {**EARLY, 'home_hidden_reason': 'pairing_pending', 'pairing_review': True}
    result = status(account, one=FLAG, two=REASON, both={**FLAG, **REASON}, three=PENDING, four=by_reason, open=EARLY)
    assert result['waiting'] == {
        'recordings': 5,
        'since': '2026-12-28',
        'reasons': {
            'from_before_first_pairing': {'recordings': 3, 'since': '2026-12-29'},
            'owner_not_confirmed_yet': {'recordings': 2, 'since': '2026-12-28'},
        },
        'due_for_manual_review': 1,
        'on_hold': 0,
    }
    printed = json.dumps(result)
    assert 'secret' not in printed and not any(f'"{rid}"' in printed for rid in ('one', 'two', 'both', 'three', 'four'))


@pytest.mark.parametrize('more', [{'v3_derived': True}, {'deleted': True}, {'sync_merged_into': 'other'}])
def test_cards_and_deleted_recordings_do_not_count(account, more):
    result = status(account, one=FLAG, other={**FLAG, **more})
    assert result['waiting']['recordings'] == 1 and (result['erased'], result['without_speech']) == (0, 0)


def test_a_deletion_that_is_only_recorded_beside_the_recording_counts_too(account):
    account.collection('deleted_conversations').document('gone').set({'conversation_id': 'gone'})
    assert status(account, gone=FLAG)['waiting']['recordings'] == 0


@pytest.mark.parametrize(
    'more, apart',
    [
        ({'discarded': True}, 'without_speech'),
        ({'v3_audio_erased': True}, 'erased'),
        ({'v3_audio_purge_pending': True}, 'erased'),
    ],
)
def test_what_support_cannot_call_saved_is_counted_apart(account, more, apart):
    result = status(account, one=FLAG, other={**PENDING, **more})
    assert result['waiting']['recordings'] == 1 and result['waiting']['reasons']['owner_not_confirmed_yet'] == NOTHING
    assert {key: result[key] for key in ('without_speech', 'erased')} == {'without_speech': 0, 'erased': 0, apart: 1}


def test_holds_missing_days_and_a_pending_deletion_are_reported(account):
    undated = {'pre_pairing_quarantined': True, 'pre_pairing_quarantine_hold': True, 'created_at': DAY}
    result = status(account, held=undated)
    assert result['waiting']['since'] is None and result['waiting']['on_hold'] == 1
    assert result['account_deletion_pending'] is False
    early_recordings._firestore_client().collection('account_deletions').document('u').set({'wipe_status': 'pending'})
    assert status(account)['account_deletion_pending'] is True


def test_an_account_without_waiting_recordings(account):
    result = status(account, open=EARLY)
    assert result['waiting'] == {
        **NOTHING,
        'reasons': {'from_before_first_pairing': NOTHING, 'owner_not_confirmed_yet': NOTHING},
        'due_for_manual_review': 0,
        'on_hold': 0,
    }


HOLD = {'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION, 'issuer': 'admin', 'active': True}


@pytest.mark.parametrize(
    'rows, beside, because',
    [
        ({'one': PENDING}, {}, []),
        ({'one': PENDING}, {'legal_holds': {**HOLD, 'active': False}}, []),
        ({}, {}, ['nothing is waiting']),
        ({'one': PENDING}, {'account_deletions': {'wipe_status': 'pending'}}, ['account deletion is pending']),
        ({'one': PENDING}, {'legal_holds': HOLD}, ['a legal hold exists']),
        ({'one': {**PENDING, 'pre_pairing_quarantine_hold': True}}, {}, ['a legal hold exists']),
        ({'one': PENDING, 'two': {**PENDING, 'v3_audio_erased': True}}, {}, ['the sound of a recording is erased']),
        ({'one': PENDING, 'two': FLAG}, {}, ['a recording is from before the first pairing']),
    ],
)
def test_when_the_customer_reply_may_be_sent(account, rows, beside, because):
    for collection, row in beside.items():
        early_recordings._firestore_client().collection(collection).document('u').set(row)
    assert status(account, **rows)['customer_reply'] == {'may_be_sent': not because, 'because': because}
