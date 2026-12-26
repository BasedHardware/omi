"""``early-recordings status`` tells Support how many recordings wait, since when and why, and nothing about them."""

import argparse
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

from fake_firestore import MockFirestore
from google.api_core.exceptions import ServiceUnavailable
import pytest

from database import legal_holds
from database.support_actions import ActionContext, ActionRecord
from utils.support import early_recordings, waiting_recordings

DAY = datetime(2026, 12, 28, 9, tzinfo=timezone.utc)
EARLY = {'recording': True, 'arrival_at': DAY + timedelta(days=2)}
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
    }


def test_no_id_or_content_is_printed(account):
    content = {
        'title': 'secret-title',
        'transcript': 'secret-text',
        'transcript_segments': [{'text': 'secret-text'}],
        'structured': {'title': 'secret-title', 'overview': 'secret-notes'},
        'audio_files': [{'path': 'secret/file.wav'}],
        'deleted_spans': [{'conversation_id': 'secret-card'}],
        'sync_merged_into': None,
    }
    rows = {'early': FLAG, 'pending': PENDING, 'open': {**EARLY, 'early_recording_opened': True}}
    rows |= {'card': {**FLAG, 'recording': False, 'v3_derived': True, 'v3_recording_ids': ['secret-source']}}
    rows |= {'merged': {**PENDING, 'sync_merged_into': 'secret-target'}}
    rows = {
        f'secret-{name}': {**row, **{key: value for key, value in content.items() if key not in row}}
        for name, row in rows.items()
    }
    result = status(account, **rows)
    assert result['closed'] == {'conversations': 1, 'source_recordings': 1} and result['erased'] == 2
    assert 'secret' not in json.dumps(result)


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
        ({'deleted_spans': [{'start': 0, 'end': 1}]}, 'erased'),
        ({'send_blocked_spans': [{'start': 0, 'end': 1}]}, 'erased'),
    ],
)
def test_what_support_cannot_call_saved_is_counted_apart(account, more, apart):
    result = status(account, one=FLAG, other={**PENDING, **more})
    assert result['waiting']['recordings'] == 1 and result['waiting']['reasons']['owner_not_confirmed_yet'] == NOTHING
    assert {key: result[key] for key in ('without_speech', 'erased')} == {'without_speech': 0, 'erased': 0, apart: 1}


def test_holds_missing_days_and_a_pending_deletion_are_reported(account):
    undated = {'pre_pairing_quarantined': True, 'pre_pairing_quarantine_hold': True, 'created_at': DAY}
    result = status(account, held=undated)
    assert result['waiting']['since'] is None and result['on_hold'] == 1
    assert result['account_deletion_pending'] is False
    early_recordings._firestore_client().collection('account_deletions').document('u').set({'wipe_status': 'pending'})
    assert status(account)['account_deletion_pending'] is True


def test_an_account_without_waiting_recordings(account):
    result = status(account, open=EARLY)
    assert result['waiting'] == {
        **NOTHING,
        'reasons': {'from_before_first_pairing': NOTHING, 'owner_not_confirmed_yet': NOTHING},
        'due_for_manual_review': 0,
    }


HELD = {'pre_pairing_quarantine_hold': True}
ERASED = 'the sound of a recording is erased'
BEFORE = 'a recording is from before the first pairing'
UNCLEAR = 'stored details of a recording are unclear'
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
        ({'one': PENDING, 'two': {**PENDING, 'v3_audio_erased': True}}, {}, [ERASED]),
        ({'one': PENDING, 'two': {**PENDING, 'v3_audio_purge_pending': True}}, {}, [ERASED]),
        ({'one': PENDING, 'two': {**PENDING, 'deleted_spans': [{'start': 0, 'end': 1}]}}, {}, [ERASED]),
        ({'one': {**PENDING, 'deleted_spans': [], 'send_blocked_spans': []}}, {}, []),
        ({'one': PENDING, 'two': FLAG}, {}, [BEFORE]),
        ({'one': PENDING, 'two': REASON}, {}, [BEFORE]),
        # What does not wait itself still stops the reply: a card, a merged recording, one without speech.
        ({'one': PENDING, 'two': {**FLAG, 'v3_derived': True}}, {}, [BEFORE]),
        ({'one': PENDING, 'two': {**REASON, 'discarded': True}}, {}, [BEFORE]),
        ({'one': PENDING, 'two': {**PENDING, **HELD, 'v3_derived': True}}, {}, ['a legal hold exists']),
        ({'one': PENDING, 'two': {**PENDING, **HELD, 'discarded': True}}, {}, ['a legal hold exists']),
        ({'one': PENDING, 'two': {**PENDING, **HELD, 'sync_merged_into': 'x'}}, {}, ['a legal hold exists']),
        ({'one': PENDING, 'two': {**PENDING, **HELD, 'v3_audio_erased': True}}, {}, ['a legal hold exists', ERASED]),
        ({'one': PENDING, 'two': {**FLAG, **HELD, 'deleted': True}}, {}, []),
        (
            {
                'one': {**FLAG, **HELD},
                'two': {**PENDING, 'v3_audio_erased': True},
                'three': {**PENDING, 'deleted': 'no'},
            },
            {'account_deletions': {'wipe_status': 'pending'}, 'legal_holds': HOLD},
            ['account deletion is pending', 'a legal hold exists', ERASED, BEFORE, UNCLEAR],
        ),
    ],
)
def test_when_the_customer_reply_may_be_sent(account, rows, beside, because):
    for collection, row in beside.items():
        early_recordings._firestore_client().collection(collection).document('u').set(row)
    assert status(account, **rows)['customer_reply'] == {'may_be_sent': not because, 'because': because}


@pytest.mark.parametrize(
    'more',
    [
        *({field: value} for value in ('true', 'false', 1, 0) for field in waiting_recordings._FLAGS),
        *({field: value} for value in ('', {}, True) for field in waiting_recordings._CUTS),
        {'home_hidden_reason': 'something_else'},
        {'home_hidden_reason': 7},
        {'sync_merged_into': 7},
    ],
    ids=str,
)
def test_a_detail_that_cannot_be_read_stops_the_reply(account, more):
    odd = {**PENDING, 'home_hidden_reason': 'pairing_pending', **more}
    if 'home_hidden_reason' in more:
        odd['pairing_pending'] = True
    reply = status(account, one=PENDING, odd=odd)['customer_reply']
    assert reply['may_be_sent'] is False and UNCLEAR in reply['because']


def test_a_row_without_its_marks_stops_the_reply(account, monkeypatch):
    monkeypatch.setattr(waiting_recordings, '_marked', lambda _account: {'one': dict(PENDING), 'empty': {}})
    result = status(account)
    assert result['customer_reply'] == {'may_be_sent': False, 'because': [UNCLEAR]} and result['unclear'] == 1
    assert result['waiting']['reasons']['owner_not_confirmed_yet']['recordings'] == 1


@pytest.mark.parametrize('broken', [{**HOLD, 'active': 'false'}, {**HOLD, 'schema_version': 0}, {'active': False}])
def test_a_malformed_legal_hold_gives_no_answer(account, broken):
    early_recordings._firestore_client().collection('legal_holds').document('u').set(broken)
    with pytest.raises(legal_holds.LegalHoldAuthorityUnavailable):
        status(account, one=PENDING)


def test_a_failed_read_gives_no_answer(account, monkeypatch):
    def fail(*_args, **_kwargs):
        raise ServiceUnavailable('down')

    for target, name in ((waiting_recordings, '_marked'), (waiting_recordings.legal_holds, 'read_legal_hold')):
        with monkeypatch.context() as patch, pytest.raises(ServiceUnavailable):
            patch.setattr(target, name, fail)
            status(account, one=PENDING)
    client = early_recordings._firestore_client()
    with monkeypatch.context() as patch, pytest.raises(ServiceUnavailable):
        patch.setattr(client, 'get_all', fail)
        status(account, one=PENDING)


def test_an_unclear_deletion_gives_no_answer(account, monkeypatch):
    unclear = SimpleNamespace(id='one', exists='false')
    document = SimpleNamespace(get=lambda: unclear)
    with monkeypatch.context() as patch, pytest.raises(TypeError):
        patch.setattr(waiting_recordings, 'account_deletion_document', lambda *_args, **_kwargs: document)
        status(account, one=PENDING)
    with monkeypatch.context() as patch, pytest.raises(TypeError):
        patch.setattr(early_recordings._firestore_client(), 'get_all', lambda *_args, **_kwargs: [unclear])
        status(account, one=PENDING)
