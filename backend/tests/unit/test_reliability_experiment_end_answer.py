"""Experiment ``end_open_conversation``: what End answers once its cut is stored.

Baseline (no stored cut): the answer is whatever the request produced, including the empty listening
recording still in progress that the app reads as "audio not received". With the cut stored, that one
answer becomes the conversation the cut ended, or "accepted, result to come" when none has landed yet.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from database.conversation_markers import ConversationMarkersUnavailable
from models.conversation import CreateConversationResponse
from models.conversation_enums import ConversationStatus
from utils.conversations.v3 import end_answer

AT = datetime(2026, 11, 24, 21, 52, 36, tzinfo=timezone.utc)


def recording(status):
    """The baseline answer: the listening session's own recording."""
    return SimpleNamespace(conversation=SimpleNamespace(id='socket-recording', status=status), messages=[])


def window(cid='open-conversation'):
    return {
        'id': cid,
        'created_at': AT,
        'started_at': AT,
        'finished_at': AT,
        'status': 'in_progress',
        'tile_state': 'live',
        'v3_derived': True,
        'structured': {'title': '', 'overview': ''},
        'transcript_segments': [],
    }


@pytest.fixture
def lookups(monkeypatch):
    asked = []
    state = {'by_id': None, 'active': None}

    def by_id(uid, cid, *, now):
        asked.append(('by_id', uid, cid))
        return state['by_id']

    def active(uid, *, now, max_idle, pick):
        asked.append(('active', uid))
        return state['active']

    monkeypatch.setattr(end_answer.conversations_v3_live, 'live_window_by_id', by_id)
    monkeypatch.setattr(end_answer.conversations_v3_live, 'live_window', active)
    return SimpleNamespace(asked=asked, state=state)


def response():
    return SimpleNamespace(headers={})


def test_without_a_stored_cut_the_answer_is_the_baseline_and_nothing_is_read(lookups):
    baseline, out = recording(ConversationStatus.in_progress), response()
    assert end_answer.answer('u', None, baseline, 'named', response=out) is baseline
    assert lookups.asked == [] and out.headers == {}


@pytest.mark.parametrize('status', [ConversationStatus.processing, ConversationStatus.completed, 'processing'])
def test_an_answer_the_baseline_path_processed_is_left_alone(lookups, status):
    baseline, out = recording(status), response()
    assert end_answer.answer('u', 'cut-1', baseline, None, response=out) is baseline
    assert lookups.asked == [] and out.headers == {}


def test_an_empty_listening_recording_is_answered_with_the_conversation_the_cut_ended(lookups):
    lookups.state['active'] = window()
    out = response()
    answer = end_answer.answer('u', 'cut-1', recording(ConversationStatus.in_progress), None, response=out, now=AT)
    assert isinstance(answer, CreateConversationResponse)
    assert answer.conversation.id == 'open-conversation'
    # Shown as the app shows a conversation whose summary is being written.
    assert answer.conversation.status == ConversationStatus.processing
    assert answer.conversation.tile_state == 'writing'
    assert out.headers == {end_answer.ACCEPTED_HEADER: 'conversation'}
    assert lookups.asked == [('active', 'u')]


def test_the_conversation_the_app_named_is_preferred_and_the_open_one_is_the_fallback(lookups):
    lookups.state.update(by_id=window('named'), active=window('other'))
    answer = end_answer.answer('u', 'cut-1', recording('in_progress'), 'named', now=AT)
    assert answer.conversation.id == 'named'
    assert lookups.asked == [('by_id', 'u', 'named')]

    lookups.asked.clear()
    lookups.state['by_id'] = None  # the named one is no longer open
    answer = end_answer.answer('u', 'cut-1', recording('in_progress'), 'named', now=AT)
    assert answer.conversation.id == 'other'
    assert lookups.asked == [('by_id', 'u', 'named'), ('active', 'u')]


def test_with_no_conversation_landed_yet_the_end_is_marked_accepted_and_the_body_stays(lookups):
    baseline, out = recording(ConversationStatus.in_progress), response()
    assert end_answer.answer('u', 'cut-1', baseline, None, response=out, now=AT) is baseline
    assert out.headers == {end_answer.ACCEPTED_HEADER: 'pending'}


def test_a_failed_lookup_falls_back_to_the_baseline_answer(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError('store down')

    monkeypatch.setattr(end_answer.conversations_v3_live, 'live_window', broken)
    baseline, out = recording(ConversationStatus.in_progress), response()
    assert end_answer.answer('u', 'cut-1', baseline, None, response=out) is baseline
    assert out.headers == {}


# --- The End route: the answer is replaced only for a stored cut and an unprocessed listening recording ---


@pytest.fixture
def route(monkeypatch, lookups):
    from routers import conversations

    calls = []
    state = {'cut': 'cut-1', 'finalized': recording(ConversationStatus.in_progress)}
    monkeypatch.setattr(conversations.v3_manual_cuts, 'record_end', lambda uid, ended_at=None: state['cut'])
    monkeypatch.setattr(conversations.v3_manual_cuts, 'wake', lambda uid, cut_id: calls.append(('wake', cut_id)))
    monkeypatch.setattr(conversations, 'retrieve_in_progress_conversation', lambda uid: {'id': 'socket-recording'})
    monkeypatch.setattr(conversations, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(conversations.byok, 'has_byok_keys', lambda: False)
    monkeypatch.setattr(conversations, 'finalize_conversation', lambda cid, request=None, uid=None: state['finalized'])
    return SimpleNamespace(conversations=conversations, state=state, calls=calls, lookups=lookups)


def test_route_answers_with_the_ended_conversation_when_the_cut_is_stored(route):
    route.lookups.state['active'] = window()
    out = response()
    request = SimpleNamespace(live_conversation_id=None, calendar_meeting_context=None, client_processing=None)
    answer = route.conversations.process_in_progress_conversation(request=request, uid='u', response=out)
    assert answer.conversation.id == 'open-conversation' and answer.conversation.tile_state == 'writing'
    assert out.headers == {end_answer.ACCEPTED_HEADER: 'conversation'}
    assert route.calls == [('wake', 'cut-1')], 'the builder is still woken once for the cut'


def test_route_asks_the_app_to_send_the_end_again_when_a_deletion_marker_cannot_be_read(route, monkeypatch):
    def unreadable(uid):
        raise ConversationMarkersUnavailable('synthetic')

    monkeypatch.setattr(route.conversations, 'retrieve_in_progress_conversation', unreadable)
    with pytest.raises(HTTPException) as raised:
        route.conversations.process_in_progress_conversation(request=None, uid='u', response=response())
    assert raised.value.status_code == 503 and raised.value.headers == {'Retry-After': '2'}
    # The phone sends End again only on this code.
    assert raised.value.detail['code'] == 'conversation_processing_retryable'


def test_route_marks_the_end_pending_when_nothing_has_landed(route):
    out = response()
    answer = route.conversations.process_in_progress_conversation(request=None, uid='u', response=out)
    assert answer is route.state['finalized']
    assert out.headers == {end_answer.ACCEPTED_HEADER: 'pending'}


def test_route_keeps_the_baseline_answer_when_no_cut_was_stored(route):
    # The experiment is off, the account is not on grouping, or storing the cut failed.
    route.state['cut'] = None
    route.lookups.state['active'] = window()
    out = response()
    answer = route.conversations.process_in_progress_conversation(request=None, uid='u', response=out)
    assert answer is route.state['finalized'] and out.headers == {}
    assert route.lookups.asked == []


def test_route_keeps_an_answer_the_listening_recording_did_produce(route):
    route.state['finalized'] = recording(ConversationStatus.processing)
    route.lookups.state['active'] = window()
    out = response()
    answer = route.conversations.process_in_progress_conversation(request=None, uid='u', response=out)
    assert answer is route.state['finalized'] and out.headers == {}


# --- The result of a pending End: the conversation it closes names the End on every conversation read ---


def test_the_conversation_reads_serve_the_end_that_closed_it_without_changing_the_published_schema():
    """A pending answer names no conversation; the app finds it by the End instant the builder stamps.

    The field is part of what the list read loads and serves (both take the model's field set), keeps
    the instant the app sent to the millisecond, and stays out of the published schema.
    """
    from models.conversation import Conversation
    from utils.conversations.v3 import planner

    assert planner.CUT_FIELD in Conversation.model_fields
    assert planner.CUT_FIELD not in Conversation.model_json_schema()['properties']

    sent = datetime(2026, 11, 26, 0, 36, 48, 954000, tzinfo=timezone.utc)
    row = {
        'id': 'closed-by-end',
        'created_at': AT,
        'started_at': AT,
        'finished_at': AT,
        'structured': {'title': 'Russian Microphone Test', 'overview': ''},
        'manual_end': True,
        planner.CUT_FIELD: sent,
    }
    served = Conversation(**row).model_dump(mode='json')
    assert datetime.fromisoformat(served[planner.CUT_FIELD].replace('Z', '+00:00')) == sent
    # A conversation no End closed (or stamped with the experiment off) serves nothing.
    assert Conversation(**{k: v for k, v in row.items() if k != planner.CUT_FIELD}).v3_manual_cut_at is None


@pytest.mark.parametrize('status,pending', [('missing', True), ('timeout', True), ('drained', False)])
def test_checkpoint_finalizes_pinned_owner_after_rollover(route, monkeypatch, status, pending):
    from unittest.mock import Mock

    mod = route.conversations
    monkeypatch.setattr(mod, '_get_valid_conversation_by_id', lambda uid, owner, **kw: {'id': owner})
    writes = Mock()
    monkeypatch.setattr(mod.conversations_db, 'update_conversation', writes)
    finalize = Mock(return_value=route.state['finalized'])
    monkeypatch.setattr(mod, 'finalize_conversation', finalize)
    mod.process_in_progress_conversation(
        request=None,
        uid='u',
        ended_at='0',
        response=response(),
        checkpoint={'status': status, 'conversation_id': 'ending', 'through_s': 4},
    )
    finalize.assert_called_once_with('ending', request=None, uid='u')
    uid, cid, row = writes.call_args.args
    assert (uid, cid) == ('u', 'ending')
    assert bool(row.get('end_tail_pending')) == pending
    assert row['end_checkpoint_at'] is not None


@pytest.mark.asyncio
async def test_pending_end_passes_tail_repair_receipt_without_waiting(route, monkeypatch):
    from unittest.mock import ANY, AsyncMock, Mock
    from uuid import uuid4

    mod = route.conversations
    monkeypatch.setenv('END_CHECKPOINT_ENABLED', 'true')
    monkeypatch.setattr(mod.end_checkpoint, 'wait', AsyncMock(side_effect=AssertionError('must not wait')))
    finalize = Mock(return_value='finished')
    monkeypatch.setattr(mod, 'process_in_progress_conversation', finalize)
    out = response()
    assert (
        await mod.end_conversation_with_checkpoint(None, 'u', '0', str(uuid4()), 'pending', 'estimate', out, '7.5')
        == 'finished'
    )
    # The last two arguments are when the request arrived and the tap header as sent (every account,
    # measurement only).
    finalize.assert_called_once_with(
        None, 'u', '0', out, mod.end_checkpoint.receipt('missing', None, None, 0), ANY, '7.5'
    )
    assert isinstance(finalize.call_args.args[5], datetime)
