"""The mail with a summary says no more of a conversation than its shared page shows."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from google.api_core.exceptions import ServiceUnavailable

from database import conversations as conversations_db
from database.transcript_pointer import MultipartPointerReadExpired
from routers import conversations as routes
from tests.unit.test_integration_deleted_pieces import SPEECH, _add, _claim, _cut, _source
from tests.unit.test_recording_reader_visibility import UID, store  # noqa: F401
from utils.conversations import share_email

WHOLE = [line['text'] for line in SPEECH]


@pytest.fixture
def cards(store, monkeypatch):
    """Three cards of three recordings: one lost a second to the card beside it, one is whole, one was deleted."""
    _cut(store)
    for cid in ('whole', 'gone'):
        _source(store, f'{cid}-source', [_claim(cid)])
        _add(store, cid, sources=[f'{cid}-source'])
    store.tombstones.add('gone')

    def rows(*ids):
        return [conversations_db.prepare_conversation_for_read(dict(store._rows[cid]), UID) for cid in ids]

    monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, cid, **_: rows(cid)[0])
    monkeypatch.setattr(conversations_db, 'get_conversations_by_id', lambda uid, ids, **_: rows(*ids))
    monkeypatch.setattr(conversations_db, 'get_conversations', lambda *_, **__: rows('card', 'whole', 'gone'))
    return rows


def _fail(store):
    def fail(*_, **__):
        raise ServiceUnavailable('synthetic')

    store.get_all = fail


@pytest.fixture
def unreadable(cards, store):
    _fail(store)


def _said(row):
    """What a conversation still says: its title, its overview and its lines."""
    row = row if isinstance(row, dict) else row.model_dump()
    lines = [line['text'] for line in row['transcript_segments']]
    return row['id'], row['structured']['title'], row['structured']['overview'], lines


CUT, UNCUT = ('card', '', '', ['retained']), ('whole', 'whole', 'whole', WHOLE)


@pytest.fixture
def mail(cards, monkeypatch):
    state = SimpleNamespace(sent=[], released=[], refunded=[], meanwhile=lambda: None)

    def reserve(uid, cid, asked):
        state.meanwhile()
        return asked, [], []

    monkeypatch.setattr(routes, '_get_valid_conversation_by_id', lambda uid, cid, **_: cards(cid)[0])
    monkeypatch.setattr(conversations_db, 'reserve_share_email_recipients', reserve)
    monkeypatch.setattr(conversations_db, 'confirm_share_email_recipients', lambda *_: None)
    monkeypatch.setattr(
        conversations_db, 'release_share_email_recipients', lambda uid, cid, asked: state.released.extend(asked)
    )
    monkeypatch.setattr(routes.share_email, 'consume_daily_send_quota', lambda *_: True)
    monkeypatch.setattr(routes.share_email, 'refund_daily_send_quota', lambda uid, many: state.refunded.append(many))
    monkeypatch.setattr(routes.share_email, 'send_summary_email', lambda **mail: state.sent.append(mail))
    monkeypatch.setattr(routes, 'emit_posthog_event', lambda *_: None)

    def send(cid):
        request = routes.SendShareEmailRequest(recipient_emails=['sarah@example.com'])
        return routes.send_conversation_share_email(cid, request, uid=UID)

    state.send = send
    return state


def test_the_mail_of_a_whole_conversation_is_as_before(mail):
    assert mail.send('whole') == {'sent_to': ['sarah@example.com']}
    assert [_said(sent['conversation']) for sent in mail.sent] == [UNCUT]


def test_a_whole_conversation_without_a_title_is_mailed_as_before(mail, store):
    store._rows['whole']['structured'] = {'title': '', 'overview': ''}
    assert mail.send('whole') == {'sent_to': ['sarah@example.com']}


def test_the_mail_carries_what_is_stored_when_it_is_sent(mail, store):
    renamed = {'title': 'renamed', 'overview': 'whole'}
    mail.meanwhile = lambda: store._rows['whole'].update(structured=renamed)
    mail.send('whole')
    assert [sent['conversation']['structured']['title'] for sent in mail.sent] == ['renamed']


@pytest.mark.parametrize(
    'notes,said',
    [
        ({'title': 'Plan'}, True),
        ({'title': '', 'overview': 'The plan.'}, True),
        ({'title': ' ', 'overview': ''}, False),
        (None, False),
    ],
)
def test_what_a_mail_can_say(notes, said):
    assert share_email.has_summary({'structured': notes}) is said


def test_no_mail_is_sent_of_a_conversation_that_only_its_owner_is_shown(mail, store):
    store._rows['whole-source']['claims'] = [_claim('another')]  # As before recordings named their conversations.
    assert routes.read_card(UID, 'whole', store._rows['whole']).view
    with pytest.raises(HTTPException) as refused:
        mail.send('whole')
    assert refused.value.status_code == 404 and mail.sent == []


@pytest.mark.parametrize('cid', ['card', 'gone'])
def test_no_mail_is_sent_when_the_shared_page_has_nothing_for_it(mail, cid):
    with pytest.raises(HTTPException) as refused:
        mail.send(cid)
    assert refused.value.status_code == 404 and mail.sent == mail.released == mail.refunded == []


def _cut_whole(store):
    store._rows['whole-source'].update(claims=[_claim('whole', 1)], deleted_spans=[_claim('past', 0, 1)])


def _delete_a_source_of_whole(store):
    store._rows['whole']['external_data'] = {'merge_metadata': {'source_conversation_ids': ['donor']}}
    store.tombstones.add('donor')


def _make_private(store):
    notes = {'title': 'only for its owner', 'overview': ''}
    store._rows['whole'].update(visibility='private', structured=notes)


@pytest.mark.parametrize(
    'change,answer',
    [
        (_cut_whole, 404),
        (_delete_a_source_of_whole, 404),
        (_make_private, 409),
        (_fail, 503),
        (ServiceUnavailable('synthetic'), 503),
        (MultipartPointerReadExpired('synthetic'), 503),
    ],
)
def test_what_changed_after_the_request_stops_the_mail(mail, store, monkeypatch, change, answer):
    def meanwhile():
        if callable(change):
            change(store)
        else:
            monkeypatch.setattr(routes, '_get_valid_conversation_by_id', Mock(side_effect=change))

    mail.meanwhile = meanwhile
    with pytest.raises(HTTPException) as refused:
        mail.send('whole')
    assert refused.value.status_code == answer
    assert ('Retry-After' in (refused.value.headers or {})) is (answer == 503)
    assert mail.sent == [] and mail.released == ['sarah@example.com'] and mail.refunded == [1]


def test_a_conversation_made_public_meanwhile_is_mailed(mail, store):
    mail.meanwhile = lambda: store._rows['whole'].update(visibility='shared')
    assert mail.send('whole') == {'sent_to': ['sarah@example.com']}


def test_a_mail_whose_conversation_cannot_be_checked_is_asked_for_again(mail, unreadable):
    with pytest.raises(HTTPException) as refused:
        mail.send('whole')
    assert refused.value.status_code == 503 and mail.sent == []
