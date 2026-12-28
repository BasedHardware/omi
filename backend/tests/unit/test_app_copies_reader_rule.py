"""An app and a persona get no more of a conversation than an app can read with its key."""

import asyncio
from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import conversations as conversations_db
from database.conversation_markers import ConversationMarkersUnavailable
from database.transcript_pointer import MultipartPointerReadExpired
from models.finalization_owner import ENGINE_FIELD
from tests.unit.test_recording_reader_visibility import AT, UID, store  # noqa: F401
from tests.unit.test_share_email_reader_rule import CUT, UNCUT, _said, cards, unreadable  # noqa: F401
from utils import apps
from utils.conversations import outgoing
from utils.conversations.outgoing import as_sent
from utils.conversations.v3 import created

# The delivery of a new conversation to apps.


@pytest.fixture
def deliver(cards, store, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return AT

    monkeypatch.setattr(created.writers, 'datetime', Clock)
    state = SimpleNamespace(sent=[], finished=[], wakes=[], meanwhile=lambda: None)

    async def trigger(uid, conversation, *, still_owed, on_refused, **_):
        state.meanwhile()
        if as_sent(uid, conversation, still_owed=still_owed):
            state.sent.append(_said(conversation))
        else:
            on_refused()

    def run(cid, meanwhile=lambda: None):
        state.meanwhile = meanwhile
        store._rows[cid].update(v3_notes_written=True)
        monkeypatch.setattr(created.writers, 'pending_created', lambda uid, after: ([cid], None))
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


@pytest.mark.parametrize(
    'change',
    [
        {'home_hidden': True},
        {'hidden': True},
        {'finished_at': AT - timedelta(days=8)},
        {'data_protection_level': 'private'},
        {'is_locked': True},
        {'deleted': True},
        {'v3_process_failed': True},
        {ENGINE_FIELD: 'go'},
        {'v3_recording_ids': ['whole-source', 'lost']},
    ],
)
def test_a_conversation_that_changed_while_its_send_waited_is_not_marked_delivered(deliver, store, change):
    """It may qualify again later, and a delivered one never does."""
    state = deliver('whole', lambda: store._rows['whole'].update(change))
    assert state.sent == [] and state.finished == [{'delivered': False, 'dropped': True}] and state.wakes == []


def test_a_delivery_that_cannot_be_checked_stays_owed(deliver, unreadable):
    state = deliver('whole')
    assert state.sent == [] and state.finished == [{'delivered': False}] and state.wakes == ['created_retry']


def test_a_delivery_whose_words_cannot_be_decoded_stays_owed(deliver, store):
    store._rows['whole'].update(transcript_segments=b'broken', transcript_segments_compressed=True)
    state = deliver('whole')
    assert state.sent == [] and state.finished == [{'delivered': False}] and state.wakes == ['created_retry']


def test_a_delivery_that_needs_too_many_reads_stays_owed(deliver, monkeypatch):
    """Its own check stops, before any app is asked for."""
    monkeypatch.setattr(created, 'trigger_external_integrations', Mock(side_effect=AssertionError))
    monkeypatch.setattr(outgoing, 'MAX_DOCUMENTS', 1)
    assert deliver('whole').finished == [{'delivered': False}]
    created.trigger_external_integrations.assert_not_called()


def test_a_conversation_no_app_is_sent_costs_no_check(deliver, store, monkeypatch):
    monkeypatch.setattr(created, 'visible_cards', Mock(side_effect=AssertionError))
    store._rows['whole']['home_hidden'] = True
    assert deliver('whole').finished == [{'delivered': False, 'dropped': True}]


# What a persona is built from.


@pytest.fixture
def condensed(cards, monkeypatch):
    read = []
    stand_ins = {
        'MemoryService': lambda **_: SimpleNamespace(read=lambda *_, **__: []),
        'get_conversations': conversations_db.get_conversations,
        'track_usage': lambda *_: nullcontext(),
        'condense_conversations': lambda texts: read.extend(texts) or 'condensed',
        'conversations_to_string': lambda conversations: [_said(one) for one in conversations],
    }
    for name, stand_in in stand_ins.items():
        monkeypatch.setattr(apps, name, stand_in)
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


def test_a_row_that_does_not_hold_its_id_does_not_stop_a_persona(condensed, store):
    store._rows['gone']['is_locked'] = True
    del store._rows['gone']['id']
    asyncio.run(apps._persona_sources(UID, {}))
    assert condensed == [[CUT, UNCUT]]


def test_a_persona_is_not_built_from_conversations_that_cannot_be_checked(condensed, unreadable):
    with pytest.raises(ConversationMarkersUnavailable):
        asyncio.run(apps._persona_sources(UID, {}))
    assert condensed == []


def test_a_persona_is_not_built_when_that_needs_too_many_reads(condensed, monkeypatch):
    monkeypatch.setattr(outgoing, 'MAX_DOCUMENTS', 1)
    with pytest.raises(ConversationMarkersUnavailable):
        asyncio.run(apps._persona_sources(UID, {}))
    assert condensed == []


@pytest.fixture
def reads(condensed, monkeypatch):
    """The reads of conversations that a refresh makes."""
    monkeypatch.setattr(apps, 'get_conversations', reads := Mock(side_effect=conversations_db.get_conversations))
    return reads


def _refresh(monkeypatch, *personas, update=None, mark='its mark'):
    """What the daily refresh of these personas did: the marks of the day, and the personas it saved."""
    seen = []

    async def refreshed_prompt(persona, recent):
        if update is not None:
            seen.append('failed')
            raise update
        await apps._persona_sources(UID, persona, refresh=True, recent=recent)
        return 'made', False

    names = {
        'generated_compute_configured': lambda: False,
        'generated_compute_allowed': lambda *_, **__: True,
        'can_update_persona': lambda _: True,
        'get_omi_personas_by_uid_db': lambda _: [{'uid': UID, 'name': 'synthetic', **persona} for persona in personas],
        'set_persona_update_timestamp': lambda *_: seen.append('set') or mark,
        'clear_persona_update_timestamp': lambda _, mark: seen.append('clear' if mark == 'its mark' else mark),
        '_persona_gate_zone': lambda _: None,
        '_refreshed_prompt': refreshed_prompt,
        'generate_persona_desc': lambda *_: 'made',
        'save_persona_build': lambda persona, fields, **_: seen.append(persona['id']) or True,
        'delete_app_cache_by_id': lambda _: None,
        'invalidate_approved_apps_cache': lambda: None,
    }
    for name, stand_in in names.items():
        monkeypatch.setattr(apps, name, stand_in)
    apps.update_personas_async(UID)
    return seen


FIRST, SECOND, PUBLIC = (
    {'id': 'first'},
    {'id': 'second', 'private_sources': 'allowed'},
    {'private_sources': 'public_only'},
)


def test_the_personas_of_an_account_share_one_read(condensed, reads, store, monkeypatch):
    store._rows['card']['is_locked'] = True
    assert sorted(_refresh(monkeypatch, FIRST, SECOND)) == ['first', 'second', 'set']
    assert reads.call_count == 1 and sorted(condensed, key=len) == [[UNCUT], [CUT, UNCUT]]


def test_a_refreshed_prompt_is_built_from_the_conversations_already_read(monkeypatch):
    sources = AsyncMock(side_effect=InterruptedError)
    monkeypatch.setattr(apps, '_persona_sources', sources)
    with pytest.raises(InterruptedError):
        asyncio.run(apps._refreshed_prompt({'uid': UID}, READ := [{'id': 'read'}]))
    assert sources.await_args.kwargs['recent'] is READ


@pytest.mark.parametrize('error', [ServiceUnavailable('synthetic'), MultipartPointerReadExpired('synthetic')])
def test_nothing_is_generated_when_the_conversations_cannot_be_read(condensed, reads, monkeypatch, error):
    reads.side_effect = error
    assert _refresh(monkeypatch, FIRST, SECOND) == ['set', 'clear'] and condensed == []


def test_nothing_is_generated_when_the_conversations_cannot_be_checked(condensed, unreadable, monkeypatch):
    assert _refresh(monkeypatch, FIRST, SECOND) == ['set', 'clear'] and condensed == []


def test_a_persona_of_public_facts_reads_no_conversation(reads, monkeypatch):
    assert _refresh(monkeypatch, {'id': 'open', **PUBLIC}) == ['set', 'open']
    reads.assert_not_called()


OWN_PROMPT = {'id': 'own', 'persona_prompt': 'typed by its owner'}


def test_a_persona_that_waits_only_for_its_description_reads_no_conversation(reads, monkeypatch):
    assert _refresh(monkeypatch, {**OWN_PROMPT, 'persona_rebuild': ['description']}) == ['set', 'own']
    reads.assert_not_called()


@pytest.mark.parametrize(
    'persona',
    [
        OWN_PROMPT,
        {**OWN_PROMPT, 'persona_rebuild': ['persona_prompt', 'description']},
        {**OWN_PROMPT, 'persona_rebuild': ['description'], 'connected_accounts': ['omi']},
    ],
)
def test_a_persona_whose_prompt_is_made_too_reads_them(condensed, unreadable, monkeypatch, persona):
    assert _refresh(monkeypatch, persona) == ['set', 'clear']


@pytest.mark.parametrize('error', [RuntimeError(), ConversationMarkersUnavailable()])
def test_a_refresh_that_failed_after_the_read_waits_for_tomorrow(condensed, monkeypatch, error):
    assert _refresh(monkeypatch, FIRST, update=error) == ['set', 'failed']


def test_only_one_of_two_refreshes_that_start_together_goes_on(condensed, monkeypatch):
    assert _refresh(monkeypatch, FIRST, mark=None) == ['set'] and condensed == []
