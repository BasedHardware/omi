"""An app or a webhook is sent what an app could read at that moment, however long the send waited."""

import asyncio
import json
import zlib
from datetime import timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import httpx
import pytest

from testing.bounded_http import mock_post
from google.api_core.exceptions import ServiceUnavailable

from database import conversations as conversations_db
from database.conversation_markers import ConversationMarkersUnavailable, InvalidConversationReference
from database.review_store import ReviewConflict
from database.transcript_pointer import MultipartPointerReadExpired
from models.conversation import AppResult
from models.structured import ActionItem
from tests.unit.test_integration_deleted_pieces import _claim
from tests.unit.test_recording_reader_visibility import UID, store  # noqa: F401
from tests.unit.test_share_email_reader_rule import CUT, UNCUT, _said, cards, unreadable  # noqa: F401
from utils import app_integrations, webhooks
from utils.agent_capabilities import transcripts
from utils.conversations.action_item_extraction import keep_only
from utils.conversations.factory import deserialize_conversation
from utils.conversations import outgoing
from utils.app_integrations import _delivery_payload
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


def _spoil(store):
    store._rows['whole']['structured'] = None


def _spoil_the_words(store):
    store._rows['whole'].update(transcript_segments=b'broken', transcript_segments_compressed=True)


def _spoil_the_sealed_words(store):
    _spoil_the_words(store)
    store._rows['whole'].update(transcript_segments='broken', data_protection_level='enhanced')


def _spoil_the_corrections(store):
    store._rows['whole'].update(user_corrections=b'broken', user_corrections_compressed=True)


def _spoil_the_notes(store):
    store._rows['whole']['structured'] = 'broken'


SPOILS = [_spoil, _spoil_the_words, _spoil_the_sealed_words, _spoil_the_corrections, _spoil_the_notes]
spoiled = pytest.mark.parametrize('spoil', SPOILS)


def _becomes(field, value):
    def change(store):
        store._rows['whole'][field] = value

    return pytest.param(change, id=field)


# Its owner, a repair or a failure took it back.
TAKEN_BACK = [
    _becomes('discarded', True),
    _becomes('recording', True),
    _becomes('home_hidden', True),
    _becomes('v3_quiet_repair', True),
    _becomes('status', 'failed'),
    _becomes('data_protection_level', 'private'),
    _becomes('processing_tier', 'historical'),
]
NOTHING = [
    _delete_whole,
    _delete_a_source_of_whole,
    _lock_whole,
    _lose_the_recording,
    _becomes('deleted', True),
    *TAKEN_BACK,
]


def test_a_conversation_nothing_was_taken_from_is_sent_whole(made):
    conversation = made()
    assert as_sent(UID, conversation) == conversation


def test_a_conversation_nothing_was_taken_from_keeps_the_form_of_its_sender(made, store):
    conversation = made().model_copy(update={'transcript_segments_compressed': False})
    at = conversation.started_at
    row = store._rows['whole']
    row.update(recorded_start=at, recorded_end=at, arrival_at=at)
    assert row['transcript_segments_compressed']
    assert made().arrival_at == at
    assert _delivery_payload(as_sent(UID, conversation)) == _delivery_payload(conversation)
    assert _delivery_payload(as_sent(UID, made())) == _delivery_payload(made())
    row.update(updated_at=at, data_protection_level='standard')
    assert _delivery_payload(as_sent(UID, conversation)) == _delivery_payload(conversation)


def test_the_old_copy_of_the_app_results_has_only_what_is_stored_and_its_sender_holds(made, store):
    results = [{'app_id': app, 'content': app} for app in ('kept', 'changed', 'later')]
    store._rows['whole']['apps_results'] = results[:2]
    conversation = made()
    conversation.apps_results.append(AppResult(**results[2]))
    store._rows['whole']['apps_results'] = [results[0], {**results[1], 'content': 'anew'}, results[2]]
    sent = as_sent(UID, conversation)
    assert [result.content for result in sent.apps_results] == ['kept', 'anew', 'later']
    assert [result.content for result in sent.plugins_results] == ['kept']


ALEX = {
    'description': 'Send agenda',
    'owner_name': 'Alex',
    'capture_owner': 'user',
    'context': 'For the board.',
    'source_segment_ids': ['one'],
}
ANOTHER = {
    'description': 'Send minutes',
    'owner_name': 'Sam',
    'capture_owner': 'other',
    'reminder_intent': {'kind': 'explicit_reminder'},
    'context': 'For the team.',
    'source_segment_ids': ['two'],
}
OTHERS = [{**ALEX, field: value} for field, value in ANOTHER.items()]
SAM = {**ALEX, 'owner_name': 'Sam'}
MOVED = {'context': 'Heard anew.', 'source_segment_ids': []}


@pytest.fixture
def tasks_sent(made, store):
    """The tasks that are sent when they are stored as ``now``, after ``kept`` of ``first`` stayed in the notes."""

    def tasks_sent(first, kept, now):
        structured = store._rows['whole']['structured']
        structured['action_items'] = first
        conversation = made()
        tasks = conversation.structured.action_items
        keep_only(conversation, [tasks[number] for number in kept])
        structured['action_items'] = now
        return as_sent(UID, conversation).structured.action_items

    return tasks_sent


def _tasks(*rows):
    return [ActionItem(**row) for row in rows]


@pytest.mark.parametrize('other', OTHERS)
def test_a_task_its_sender_left_out_stays_out(tasks_sent, other):
    assert tasks_sent([ALEX, other], [0], [ALEX, other]) == _tasks(ALEX)
    assert tasks_sent([ALEX, other], [1], [ALEX, other]) == _tasks(other)


@pytest.mark.parametrize('now', [{'completed': True}, {'source_segment_ids': []}, MOVED])
def test_a_task_is_sent_as_it_is_now_and_the_one_of_somebody_else_stays_out(tasks_sent, now):
    assert tasks_sent([ALEX, SAM], [0], [{**ALEX, **now}, {**SAM, **now}]) == _tasks({**ALEX, **now})


def test_a_task_that_can_be_the_one_that_was_left_out_is_sent_if_it_can_be_the_other(tasks_sent):
    """A correction of their line takes away what told the two apart. Both belong to the same person."""
    both = [{**ALEX, 'source_segment_ids': [], 'context': said} for said in ('First.', 'Second.')]
    said = [{**task, 'source_segment_ids': [number]} for number, task in zip(('one', 'two'), both)]
    assert tasks_sent(said, [0], said) == _tasks(said[0])
    assert tasks_sent(said, [0], [{**task, 'context': None} for task in both]) == _tasks(
        *({**task, 'context': None} for task in both)
    )


def test_notes_that_were_made_anew_are_sent_with_their_tasks(tasks_sent):
    anew = {**ALEX, **MOVED, 'description': 'Send the agenda to the board'}
    assert tasks_sent([ALEX, SAM], [0], [anew, {**SAM, **MOVED}]) == _tasks(anew)
    assert tasks_sent([ALEX], [0], [anew, ANOTHER, ALEX]) == _tasks(ALEX, anew, ANOTHER)
    assert tasks_sent([ALEX, SAM], [0], [SAM]) == []


def test_what_was_left_out_twice_stays_out(made, store):
    """A merge leaves out what a task says already, and then what is not the owner's."""
    store._rows['whole']['structured']['action_items'] = [ANOTHER, SAM, ALEX]
    conversation = made()
    for _ in range(2):
        keep_only(conversation, conversation.structured.action_items[1:])
    assert as_sent(UID, conversation).structured.action_items == _tasks(ALEX)


def test_a_reminder_that_its_sender_puts_first_stays_first(made, store):
    first, second = ({**ALEX, 'source_segment_ids': [number]} for number in ('three', 'four'))
    reminder = {**ALEX, 'reminder_intent': {'kind': 'explicit_reminder'}}
    store._rows['whole']['structured']['action_items'] = [first, SAM, second, reminder]
    conversation = made()
    tasks = conversation.structured.action_items
    keep_only(conversation, [tasks[3], *tasks[:3]])
    assert as_sent(UID, conversation) == conversation


def test_photos_are_sent_in_the_order_of_their_sender_as_they_are_now(made, store):
    row, taken = store._rows['whole'], store._rows['whole']['started_at']
    first, second = ({'id': name, 'base64': name, 'created_at': taken} for name in ('z', 'a'))
    row['photos'] = [first, second]
    conversation = made()
    row['photos'] = [{**photo, 'data_protection_level': 'enhanced'} for photo in (second, first)]
    assert as_sent(UID, conversation) == conversation
    row['photos'] = [{**first, 'id': 'new'}, {**second, 'description': 'anew'}, first]
    assert [(photo.id, photo.description) for photo in as_sent(UID, conversation).photos] == [
        ('z', None),
        ('a', 'anew'),
        ('new', None),
    ]
    row['photos'] = [second]
    assert [photo.id for photo in as_sent(UID, conversation).photos] == ['a']


def test_a_time_is_sent_in_the_zone_of_its_sender_unless_it_has_changed(made, store):
    conversation = made()
    at = conversation.started_at.astimezone(timezone(timedelta(hours=5, minutes=30)))
    there = conversation.model_copy(update={'started_at': at})
    assert as_sent(UID, there).started_at.isoformat() == at.isoformat() != conversation.started_at.isoformat()
    moved = conversation.model_copy(update={'started_at': at - timedelta(minutes=1)})
    assert as_sent(UID, moved).started_at.isoformat() == conversation.started_at.isoformat()


def test_what_has_not_changed_is_sent_in_the_form_of_its_sender_beside_what_has(made, store):
    row = store._rows['whole']
    at = row['started_at']
    row['structured']['events'] = [{'title': 'first', 'start': at}]
    row['external_data'] = {'meeting': {'start': at}}
    conversation, naive = made(), at.replace(tzinfo=None)
    conversation.started_at = conversation.structured.events[0].start = naive
    conversation.external_data = {'meeting': {'start': naive}}
    row['structured']['overview'] = 'changed'
    row['external_data']['seen'] = True
    sent = as_sent(UID, conversation)
    assert (sent.structured.overview, sent.started_at, sent.structured.events[0].start) == ('changed', naive, naive)
    assert sent.external_data == {'meeting': {'start': naive}, 'seen': True}
    row['structured']['events'].append({'title': 'second', 'start': at})
    assert [event.title for event in as_sent(UID, conversation).structured.events] == ['first', 'second']


def test_words_that_were_taken_out_of_the_stored_card_itself_are_not_sent(made, store):
    conversation = made()
    left = [{'start': 1, 'end': 2, 'is_user': True, 'text': 'retained'}]
    store._rows['whole']['transcript_segments'] = zlib.compress(json.dumps(left).encode())
    assert _said(as_sent(UID, conversation))[-1] == ['retained']


def test_words_that_their_owner_corrected_are_not_sent_as_they_were(made, store, monkeypatch):
    first, *others = UNCUT[-1]
    line = {'segment_id': 'a', 'segment_index': 0, 'start': 0, 'kind': 'transcript', 'undone': False}
    entry = {**line, 'before': first, 'after': 'corrected'}
    store._rows['whole']['has_transcript_corrections'] = True
    load = Mock(return_value=[entry])
    monkeypatch.setattr(transcripts, 'load_entries', load)
    conversation = made()
    assert _said(as_sent(UID, conversation))[-1] == ['corrected', *others]
    for load.side_effect in (ServiceUnavailable('synthetic'), ReviewConflict('synthetic')):
        with pytest.raises(ConversationMarkersUnavailable):
            as_sent(UID, conversation)


def test_a_cut_conversation_is_sent_without_the_deleted_words(made):
    assert _said(as_sent(UID, made('card'))) == CUT


@pytest.mark.parametrize('change', NOTHING)
def test_what_no_app_can_read_is_not_sent(made, store, change):
    conversation = made()
    change(store)
    assert as_sent(UID, conversation) is None


@pytest.mark.parametrize('change', TAKEN_BACK)
def test_what_a_conversation_was_before_does_not_stop_its_send(made, store, change):
    change(store)
    assert as_sent(UID, made()) is not None


def test_the_caller_can_refuse_the_stored_row(made, store):
    conversation = made()
    store._rows['whole']['v3_process_failed'] = True
    assert as_sent(UID, conversation, still_owed=lambda row: row['v3_process_failed']) == conversation
    assert as_sent(UID, conversation, still_owed=lambda row: not row['v3_process_failed']) is None


def test_a_missing_row_is_a_deletion_only_if_it_says_so(made, store, monkeypatch):
    conversation = made()
    monkeypatch.setattr('database.conversations.get_conversation', lambda *_, **__: None)
    with pytest.raises(ConversationMarkersUnavailable):
        as_sent(UID, conversation)
    _delete_whole(store)
    assert as_sent(UID, conversation) is None


def test_a_conversation_that_cannot_be_checked_now_is_neither_sent_nor_given_up(made, unreadable):
    with pytest.raises(ConversationMarkersUnavailable):
        as_sent(UID, made())


UNREAD = [ServiceUnavailable('synthetic'), MultipartPointerReadExpired('synthetic')]


@pytest.mark.parametrize('error', UNREAD)
def test_a_conversation_that_cannot_be_read_now_is_neither_sent_nor_given_up(made, monkeypatch, error):
    conversation = made()
    monkeypatch.setattr('database.conversations.get_conversation', MagicMock(side_effect=error))
    with pytest.raises(ConversationMarkersUnavailable):
        as_sent(UID, conversation)


@spoiled
def test_a_conversation_that_cannot_be_decoded_is_neither_sent_nor_given_up(made, store, spoil):
    """Without its lines it would look like one in which nothing was said."""
    conversation = made()
    spoil(store)
    with pytest.raises(ConversationMarkersUnavailable):
        as_sent(UID, conversation)


def test_a_conversation_that_needs_too_many_reads_is_neither_sent_nor_given_up(made, monkeypatch):
    monkeypatch.setattr(outgoing, 'MAX_DOCUMENTS', 1)
    with pytest.raises(ConversationMarkersUnavailable):
        as_sent(UID, made())


# Every send asks again.


@pytest.fixture
def receiver(made, monkeypatch):
    """One app and one webhook at the same address. ``waiting`` runs while the first send waits for its turn."""
    state = SimpleNamespace(
        bodies=[], queued=[], answers=[200], waiting=lambda: None, posted=lambda: None, breaker=MagicMock()
    )
    state.journey = MagicMock()

    class Turn:
        async def __aenter__(self):
            state.waiting()

        async def __aexit__(self, *_):
            return None

    async def post(url, json, **_):
        state.bodies.append(json)
        state.posted()
        return httpx.Response(state.answers.pop(0) if len(state.answers) > 1 else state.answers[0], json={})

    state.breaker.endpoint_failed.return_value = False
    app = MagicMock(id='app', uid=UID, enabled=True)
    app.external_integration.webhook_url = URL
    names = {
        'get_webhook_semaphore': Turn,
        'ClientJourneyAttempt': lambda *_: state.journey,
        'get_webhook_circuit_breaker': lambda _: state.breaker,
        'safe_request_target': lambda url: (url, {'headers': {}, 'extensions': {}}),
        'safe_request_targets': lambda url: [(url, {'headers': {}, 'extensions': {}})],
        'send_bounded': mock_post,
        'get_pinned_delivery_client': lambda: SimpleNamespace(post=post),
        'get_available_apps': lambda *_, **__: [app],
        'account_deletion_blocks_user_work': lambda _: False,
        'is_app_webhook_disabled': lambda _: False,
        'record_app_webhook_success': lambda *_: None,
        'record_app_usage': lambda *_, **__: None,
        'user_webhook_status_db': lambda *_: True,
        'get_user_webhook_db': lambda *_: URL,
        'record_dev_webhook_success': lambda *_: None,
        'record_dev_webhook_failure': state.breaker.endpoint_failed,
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


def _to_an_app(conversation, *, require_delivery=True, **options):
    send = app_integrations.trigger_external_integrations
    asyncio.run(send(UID, conversation, require_delivery=require_delivery, **options))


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


def test_the_rule_of_whoever_owes_the_delivery_is_asked_right_before_the_send(receiver, made):
    asked = []
    _to_an_app(made(), still_owed=lambda row: asked.append(row['id']))
    assert asked == ['whole'] and receiver.bodies == []


def test_whoever_owes_the_delivery_hears_that_nothing_may_be_sent(receiver, made, store):
    refused = MagicMock()
    _to_an_app(made(), on_refused=refused)
    refused.assert_not_called()
    receiver.waiting = lambda: _lose_the_recording(store)
    _to_an_app(made(), on_refused=refused)
    refused.assert_called_once_with()
    assert len(receiver.bodies) == 1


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


def test_nothing_is_kept_of_a_conversation_deleted_during_the_last_try(receiver, made, store):
    receiver.answers = [503]
    receiver.posted = lambda: len(receiver.bodies) == 2 and _delete_whole(store)
    _to_the_webhook(made())
    assert len(receiver.bodies) == 2 and receiver.queued == []


# A failed read is not an answer about the conversation, and says nothing about the receiver.


@pytest.fixture
def reads(monkeypatch):
    """How each read of the conversation goes. The last one repeats."""

    def reads(*answers):
        stored = conversations_db.get_conversation
        left = list(answers)

        def read(uid, cid, **options):
            answer = left.pop(0) if len(left) > 1 else left[0]
            if answer is not None:
                raise answer
            return stored(uid, cid, **options)

        monkeypatch.setattr(conversations_db, 'get_conversation', read)

    return reads


@pytest.mark.parametrize('error', UNREAD)
def test_the_webhook_is_sent_at_the_next_try(receiver, made, reads, error):
    conversation = made()
    reads(error, None)
    _to_the_webhook(conversation)
    assert [_said(body) for body in receiver.bodies] == [UNCUT] and receiver.queued == []


@pytest.mark.parametrize('error', UNREAD)
def test_a_conversation_the_webhook_could_not_be_sent_is_queued_by_its_id(receiver, made, reads, error):
    conversation = made()
    reads(error)
    _to_the_webhook(conversation)
    assert receiver.bodies == [] and receiver.queued == [{'id': 'whole'}]
    receiver.breaker.release_unused_probe.assert_called_once_with()
    receiver.breaker.record_failure.assert_not_called()
    receiver.breaker.endpoint_failed.assert_not_called()


def test_a_refused_body_is_not_queued_when_it_cannot_be_checked_again(receiver, made, reads):
    receiver.answers = [503]
    conversation = made()
    reads(None, None, UNREAD[0])
    _to_the_webhook(conversation)
    assert len(receiver.bodies) == 2 and receiver.queued == [{'id': 'whole'}]


def test_a_refused_body_is_not_queued_when_its_reference_can_never_be_read(receiver, made, reads):
    receiver.answers = [503]
    conversation = made()
    reads(None, None, InvalidConversationReference('synthetic'))
    _to_the_webhook(conversation)
    assert len(receiver.bodies) == 2 and receiver.queued == []


def test_a_recap_that_cannot_be_checked_does_not_count_against_the_receiver(receiver, monkeypatch):
    monkeypatch.setattr(webhooks, 'visible_records', MagicMock(side_effect=ConversationMarkersUnavailable()))
    asyncio.run(webhooks.day_summary_webhook(UID, 'synthetic', {'id': 'day'}))
    assert receiver.bodies == [] and webhooks.visible_records.call_count == 1  # Its job has no time for a second try.
    receiver.breaker.release_unused_probe.assert_called_once_with()
    receiver.breaker.record_failure.assert_not_called()
    receiver.breaker.endpoint_failed.assert_not_called()


def test_a_refused_recap_that_cannot_be_checked_again_does_not_count_against_the_receiver(receiver, monkeypatch):
    receiver.answers = [400]
    checks = MagicMock(side_effect=[[{'id': 'day'}], ConversationMarkersUnavailable()])
    monkeypatch.setattr(webhooks, 'visible_records', checks)
    asyncio.run(webhooks.day_summary_webhook(UID, 'synthetic', {'id': 'day'}))
    assert len(receiver.bodies) == 1 and receiver.queued == []
    receiver.breaker.release_unused_probe.assert_called_once_with()
    receiver.breaker.record_failure.assert_not_called()
    receiver.breaker.endpoint_failed.assert_not_called()


@pytest.mark.parametrize('error', [UNREAD[0], ValueError('synthetic')])
def test_what_a_closed_address_would_have_got_is_queued_by_its_id(receiver, made, reads, error):
    receiver.breaker.allow_request.return_value = False
    conversation = made()
    reads(error)
    _to_the_webhook(conversation)
    assert receiver.queued == [{'id': 'whole'}]


def test_a_reference_that_can_never_be_read_is_not_tried_again(receiver, made, reads):
    conversation = made()
    reads(InvalidConversationReference('synthetic'), None)
    _to_the_webhook(conversation)
    assert receiver.bodies == receiver.queued == []


@spoiled
def test_a_stored_conversation_that_is_broken_does_not_count_against_the_receiver(receiver, made, store, spoil):
    conversation = made()
    spoil(store)
    _to_the_webhook(conversation)
    assert receiver.bodies == [] and receiver.queued == [{'id': 'whole'}]
    with pytest.raises(RuntimeError):
        _to_an_app(conversation)
    receiver.breaker.record_failure.assert_not_called()
    receiver.breaker.endpoint_failed.assert_not_called()


def test_names_that_cannot_be_read_do_not_count_against_the_receiver(receiver, made, monkeypatch):
    monkeypatch.setattr(webhooks, 'populate_speaker_names', MagicMock(side_effect=UNREAD[0]))
    _to_the_webhook(made())
    assert receiver.queued == [{'id': 'whole'}]
    receiver.breaker.record_failure.assert_not_called()


@pytest.mark.parametrize('failed,sent', [(1, 1), (2, 1), (3, 0)])
def test_a_send_that_nobody_repeats_reads_the_conversation_again(receiver, made, reads, monkeypatch, failed, sent):
    monkeypatch.setattr(app_integrations, 'READ_AGAIN_SECONDS', 0)
    conversation = made()
    reads(*[UNREAD[0]] * failed, None)
    _to_an_app(conversation, require_delivery=False)
    assert [_said(body) for body in receiver.bodies] == [UNCUT] * sent
    assert receiver.breaker.release_unused_probe.call_count == failed
    assert receiver.journey.fail.call_count == 1 - sent
    receiver.breaker.record_failure.assert_not_called()


def test_a_delivery_that_could_not_be_put_together_stays_owed(receiver, made, monkeypatch):
    monkeypatch.setattr(app_integrations, '_delivery_payload', MagicMock(side_effect=ValueError('synthetic')))
    with pytest.raises(RuntimeError):
        _to_an_app(made())
    assert receiver.bodies == []
    receiver.breaker.release_unused_probe.assert_called_once_with()
    receiver.breaker.record_failure.assert_not_called()


@pytest.mark.parametrize('error', [*UNREAD, ValueError('synthetic')])
def test_an_app_delivery_that_could_not_be_read_stays_owed(receiver, made, reads, error):
    conversation = made()
    reads(error)
    with pytest.raises(RuntimeError):
        _to_an_app(conversation)
    assert receiver.bodies == []
    receiver.breaker.release_unused_probe.assert_called_once_with()
    receiver.breaker.record_failure.assert_not_called()
