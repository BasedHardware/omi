"""An app or a webhook is sent what an app could read at that moment, however long the send waited."""

import asyncio
import json
import zlib
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from google.api_core.exceptions import ServiceUnavailable

from database.conversation_markers import ConversationMarkersUnavailable
from tests.unit.test_integration_deleted_pieces import _claim
from tests.unit.test_recording_reader_visibility import UID, store  # noqa: F401
from tests.unit.test_share_email_reader_rule import CUT, UNCUT, _said, cards, unreadable  # noqa: F401
from utils import app_integrations, webhooks
from utils.conversations.factory import deserialize_conversation
from utils.conversations.outgoing import as_sent

URL = 'https://receiver.example/hook'


@pytest.fixture
def made(cards):
    """The conversation a sender holds: made before anything was deleted."""

    def made(cid='whole'):
        return deserialize_conversation(cards(cid)[0])

    return made


def _cut_whole(store):
    store._rows['whole-source'].update(claims=[_claim('whole', 1)], deleted_spans=[_claim('past', 0, 1)])


def _delete_whole(store):
    store.tombstones.add('whole')


def _delete_a_source_of_whole(store):
    store._rows['whole']['external_data'] = {'merge_metadata': {'source_conversation_ids': ['donor']}}
    store.tombstones.add('donor')


def _lock_whole(store):
    store._rows['whole']['is_locked'] = True


def _lose_the_recording(store):
    store._rows['whole']['v3_recording_ids'] = ['whole-source', 'lost']


NOTHING = [_delete_whole, _delete_a_source_of_whole, _lock_whole, _lose_the_recording]


def test_a_conversation_nothing_was_taken_from_is_sent_whole(made):
    conversation = made()
    assert as_sent(UID, conversation) == conversation


def test_words_that_were_taken_out_of_the_stored_card_itself_are_not_sent(made, store):
    conversation = made()
    left = [{'start': 1, 'end': 2, 'is_user': True, 'text': 'retained'}]
    store._rows['whole']['transcript_segments'] = zlib.compress(json.dumps(left).encode())
    assert _said(as_sent(UID, conversation))[-1] == ['retained']


def test_a_cut_conversation_is_sent_without_the_deleted_words(made):
    assert _said(as_sent(UID, made('card'))) == CUT


@pytest.mark.parametrize('change', NOTHING)
def test_what_no_app_can_read_is_not_sent(made, store, change):
    conversation = made()
    change(store)
    assert as_sent(UID, conversation) is None


def test_a_conversation_that_is_not_stored_is_not_sent(made, monkeypatch):
    monkeypatch.setattr('database.conversations.get_conversation', lambda *_: None)
    assert as_sent(UID, made()) is None


def test_a_conversation_that_cannot_be_checked_now_is_neither_sent_nor_given_up(made, unreadable):
    with pytest.raises(ConversationMarkersUnavailable):
        as_sent(UID, made())


def test_a_conversation_that_cannot_be_read_now_is_neither_sent_nor_given_up(made, monkeypatch):
    conversation = made()
    unread = MagicMock(side_effect=ServiceUnavailable('synthetic'))
    monkeypatch.setattr('database.conversations.get_conversation', unread)
    with pytest.raises(ConversationMarkersUnavailable):
        as_sent(UID, conversation)


# Every send asks again.


@pytest.fixture
def receiver(made, monkeypatch):
    """One app and one webhook at the same address. ``waiting`` runs while the first send waits for its turn."""
    state = SimpleNamespace(bodies=[], queued=[], answers=[200], waiting=lambda: None, breaker=MagicMock())

    class Turn:
        async def __aenter__(self):
            state.waiting()

        async def __aexit__(self, *_):
            return None

    async def post(url, json, **_):
        state.bodies.append(json)
        return httpx.Response(state.answers.pop(0) if len(state.answers) > 1 else state.answers[0], json={})

    app = MagicMock(id='app', uid=UID, enabled=True)
    app.external_integration.webhook_url = URL
    names = {
        'get_webhook_semaphore': Turn,
        'get_webhook_circuit_breaker': lambda _: state.breaker,
        'safe_request_target': lambda url: (url, {'headers': {}, 'extensions': {}}),
        'safe_request_targets': lambda url: [(url, {'headers': {}, 'extensions': {}})],
        'get_webhook_client': lambda: SimpleNamespace(post=post),
        'get_pinned_delivery_client': lambda: SimpleNamespace(post=post),
        'get_available_apps': lambda *_, **__: [app],
        'account_deletion_blocks_user_work': lambda _: False,
        'is_app_webhook_disabled': lambda _: False,
        'record_app_webhook_success': lambda *_: None,
        'record_app_usage': lambda *_, **__: None,
        'user_webhook_status_db': lambda *_: True,
        'get_user_webhook_db': lambda *_: URL,
        'record_dev_webhook_success': lambda *_: None,
        'record_dev_webhook_failure': lambda *_: False,
        'enqueue_dev_webhook_dlq': lambda **entry: state.queued.append(entry['payload']),
        'populate_speaker_names': lambda *_: None,
        'populate_folder_names': lambda *_: None,
        '_get_dev_webhook_retry_delays': lambda: (0.0,),
    }
    for module in (app_integrations, webhooks):
        for name, stand_in in names.items():
            if hasattr(module, name):
                monkeypatch.setattr(module, name, stand_in)
    return state


def _to_an_app(conversation):
    asyncio.run(app_integrations.trigger_external_integrations(UID, conversation, require_delivery=True))


def _to_the_webhook(conversation):
    asyncio.run(webhooks.conversation_created_webhook(UID, conversation))


both = pytest.mark.parametrize('send', [_to_an_app, _to_the_webhook])


@both
def test_a_whole_conversation_is_sent(receiver, made, send):
    send(made())
    assert [_said(body) for body in receiver.bodies] == [UNCUT]


@both
def test_words_deleted_while_a_send_waits_are_not_sent(receiver, made, store, send):
    receiver.waiting = lambda: _cut_whole(store)
    send(made())
    assert [_said(body) for body in receiver.bodies] == [('whole', '', '', ['retained'])]


@both
@pytest.mark.parametrize('change', NOTHING)
def test_a_conversation_no_app_can_read_any_more_is_not_sent(receiver, made, store, send, change):
    receiver.waiting = lambda: change(store)
    send(made())
    assert receiver.bodies == receiver.queued == []
    receiver.breaker.release_unused_probe.assert_called_once_with()


def test_the_webhook_is_asked_about_again_before_a_retry_and_before_the_queue(receiver, made, store):
    receiver.answers = [503]
    conversation = made()
    turns = iter([lambda: None, lambda: _cut_whole(store)])
    receiver.waiting = lambda: next(turns)()
    _to_the_webhook(conversation)
    cut = ('whole', '', '', ['retained'])
    assert [_said(body) for body in receiver.bodies] == [UNCUT, cut]
    assert [_said(body) for body in receiver.queued] == [cut]


def test_what_a_closed_address_would_have_got_is_kept_without_the_deleted_words(receiver, made, store):
    receiver.breaker.allow_request.return_value = False
    conversation = made()
    _cut_whole(store)
    _to_the_webhook(conversation)
    assert receiver.bodies == [] and [_said(body) for body in receiver.queued] == [('whole', '', '', ['retained'])]
