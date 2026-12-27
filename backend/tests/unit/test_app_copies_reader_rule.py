"""An app and a persona get no more of a conversation than an app can read with its key."""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database import conversations as conversations_db
from database.conversation_markers import ConversationMarkersUnavailable
from tests.unit.test_recording_reader_visibility import UID, store  # noqa: F401
from tests.unit.test_share_email_reader_rule import CUT, UNCUT, _said, cards, unreadable  # noqa: F401
from utils import apps
from utils.conversations.v3 import created

# The delivery of a new conversation to apps.


@pytest.fixture
def deliver(cards, store, monkeypatch):
    state = SimpleNamespace(sent=[], finished=[], wakes=[])

    async def trigger(uid, conversation, **_):
        state.sent.append(_said(conversation))

    def run(cid):
        store._rows[cid].update(v3_notes_written=True)
        monkeypatch.setattr(created.writers, 'pending_created', lambda uid: [cid])
        asyncio.run(created.deliver(UID))
        return state

    monkeypatch.setattr(created.pass_budget, 'checkpoint', lambda: None)
    monkeypatch.setattr(created.writers, 'claim_created', lambda uid, cid: 1)
    monkeypatch.setattr(created.writers, 'finish_created', lambda *_, **outcome: state.finished.append(outcome))
    monkeypatch.setattr(created, 'trigger_external_integrations', trigger)
    monkeypatch.setattr(created, 'enqueue', lambda uid, **wake: state.wakes.append(wake['source']))
    return run


@pytest.mark.parametrize('cid,sent', [('whole', UNCUT), ('card', CUT)])
def test_an_app_is_sent_what_it_can_read(deliver, cid, sent):
    state = deliver(cid)
    assert state.sent == [sent]
    assert state.finished == [{'delivered': True}] and state.wakes == []


def test_a_deleted_conversation_is_not_sent_and_no_longer_owed(deliver):
    state = deliver('gone')
    assert state.sent == [] and state.finished == [{'delivered': False, 'dropped': True}] and state.wakes == []


def test_a_delivery_that_cannot_be_checked_stays_owed(deliver, unreadable):
    state = deliver('whole')
    assert state.sent == [] and state.finished == [{'delivered': False}] and state.wakes == ['created_retry']


def test_a_conversation_no_app_is_sent_costs_no_check(deliver, store, monkeypatch):
    monkeypatch.setattr(created, 'visible_cards', Mock(side_effect=AssertionError))
    store._rows['whole']['home_hidden'] = True
    assert deliver('whole').finished == [{'delivered': False, 'dropped': True}]


# What a persona is built from.


@pytest.fixture
def condensed(cards, monkeypatch):
    read = []
    monkeypatch.setattr(apps, 'MemoryService', lambda **_: SimpleNamespace(read=lambda *_, **__: []))
    monkeypatch.setattr(apps, 'get_conversations', conversations_db.get_conversations)
    monkeypatch.setattr(apps, 'track_usage', lambda *_: nullcontext())
    monkeypatch.setattr(apps, 'condense_conversations', lambda texts: read.extend(texts) or 'condensed')
    monkeypatch.setattr(apps, 'conversations_to_string', lambda conversations: [_said(one) for one in conversations])
    return read


@pytest.mark.parametrize('refresh', [False, True])
def test_a_persona_is_built_from_what_an_app_could_read(condensed, refresh):
    assert asyncio.run(apps._persona_sources(UID, {}, refresh=refresh)) == ([], 'condensed')
    assert condensed == [[CUT, UNCUT]]


@pytest.mark.parametrize('refresh,read', [(True, [CUT, UNCUT]), (False, [UNCUT])])
def test_a_locked_conversation_in_a_persona_is_checked_too(condensed, store, refresh, read):
    for cid in ('card', 'gone'):
        store._rows[cid]['is_locked'] = True
    asyncio.run(apps._persona_sources(UID, {}, refresh=refresh))
    assert condensed == [read]


def test_a_persona_is_not_built_from_conversations_that_cannot_be_checked(condensed, unreadable):
    with pytest.raises(ConversationMarkersUnavailable):
        asyncio.run(apps._persona_sources(UID, {}))
    assert condensed == []


@pytest.mark.parametrize(
    'answer,marks', [(ConversationMarkersUnavailable(), ['set', 'clear']), (RuntimeError(), ['set']), (None, ['set'])]
)
def test_a_refresh_that_could_not_read_the_conversations_does_not_use_up_the_day(monkeypatch, answer, marks):
    seen = []
    names = {
        'generated_compute_allowed': lambda *_, **__: True,
        'can_update_persona': lambda _: True,
        'get_omi_personas_by_uid_db': lambda _: [{'id': 'persona', 'uid': UID}],
        'set_persona_update_timestamp': lambda *_: seen.append('set'),
        'clear_persona_update_timestamp': lambda _: seen.append('clear'),
        '_persona_gate_zone': lambda _: None,
        'update_persona_prompt': AsyncMock(side_effect=answer),
    }
    for name, stand_in in names.items():
        monkeypatch.setattr(apps, name, stand_in)
    apps.update_personas_async(UID)
    assert seen == marks
