"""Every reader beside the conversation's own page leaves out a deleted line that the stored row still names."""

import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import HTTPException
from google.api_core.exceptions import ServiceUnavailable
import pytest

from database import chat, conversations_v3_context, conversations_v3_live, processing_attention, summary_ready_push
from database import vector_db
from database.conversation_disclosure import CLEANED_AT, UNMARKED
from routers import conversations as app_routes
from routers import folders, users
from tests.unit.test_history_gate_surfaces import (  # noqa: F401
    SURFACES,
    UID,
    app_detail,
    app_home,
    audio,
    chat_transcript_search,
    integration_search,
    mcp_detail,
    mcp_transcript_search,
    developer_detail,
    refused,
    world,
)
from utils import ai_profile_refresh, entity_pages, recording_speakers, review, review_projection, speaker_voice_matches
from utils.agent_capabilities import reads
from utils.conversations import historical_summary, meeting_context_pack
from utils.conversations.meeting_participants import MeetingRoster, RosterEntry
from utils.conversations.v3 import end_answer, finish, summary
from utils.llm import fair_use_classifier, goals
from utils.open_loops import daily
from utils.other import notifications, recap_window
from utils.speaker_tag_prompts import service as speaker_prompts
from utils.wrapped import generate_2025

pytestmark = pytest.mark.usefixtures('no_deletion_markers')  # These rows live in no store.
AT = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
NAMED = [dict(conversation_id='gone', ids=['s1'])]
NOTES = ('Fresh title', 'Fresh overview', 'Fresh words', 'Fresh app')
# The fixture stands in for what cuts the card before these see it, so it says nothing about them
# (test_card_deletion_marks, test_home_feed, test_direct_transcript_search).
CUT_BEFORE = {app_home, app_detail, audio, mcp_detail, developer_detail}
CUT_BEFORE |= {chat_transcript_search, mcp_transcript_search, integration_search}


@pytest.mark.parametrize('rule', [False, True])
@pytest.mark.parametrize('surface', [s for s in SURFACES if s not in CUT_BEFORE], ids=lambda surface: surface.__name__)
def test_no_surface_shows_the_named_line_or_a_note_from_it(world, surface, rule):
    world.rule = rule
    before = refused(lambda: surface(world))
    assert any(note in before for note in NOTES)
    world.rows['new'][UNMARKED] = NAMED
    after = refused(lambda: surface(world))
    assert 'refused' not in after and not [note for note in NOTES if note in after]


def _agent_preview(world):
    world.patch(
        reads.conversations, get_conversation_raw_snapshot=world.one, is_visible_conversation=lambda *_a, **_k: True
    )
    world.patch(reads.conversation_markers, deleted_ids=lambda *_a, **_k: set())
    return reads.preview_record(UID, 'conversations/new')


def _agent_record(world):
    world.patch(
        reads.conversations, get_conversation_raw_snapshot=world.one, is_visible_conversation=lambda *_a, **_k: True
    )
    world.patch(reads.conversation_markers, deleted_ids=lambda *_a, **_k: set())
    return reads.read_record(UID, 'conversations/new')


def _summary_stream(world):
    return base64.b64decode(summary.done(world.one(UID, 'new')).split()[1]).decode()


def _recap(world):
    start = datetime.now(timezone.utc) - timedelta(days=9)
    return recap_window.read_started_between(UID, start, start + timedelta(days=9))


def _recap_again(world):
    return recap_window.recorded_rows(UID, {'conversation_refs': [{'id': 'new'}], 'window_start': 'x'})


def _goal_advice(world):
    world.patch(goals, vector_search=lambda **_k: ['new'], MemoryService=MagicMock())
    return goals._get_goal_context(UID, 'x')


def _goal_advice_from_recent(world):
    world.patch(goals, vector_search=lambda **_k: [], MemoryService=MagicMock())
    return goals._get_goal_context(UID, 'x')


def _day_recap(world):
    """Of a past day, not the current one (``_recap``)."""
    world.patch(notifications, account_deletion_blocks_user_work=lambda _uid: False)
    world.patch(
        notifications,
        generated_compute_allowed=lambda *_a: True,
        try_acquire_daily_summary_lock=lambda *_a: True,
        release_daily_summary_lock=lambda *_a: None,
    )
    world.patch(notifications.daily_summaries_db, get_daily_summary_by_date=lambda *_a: None)
    world.patch(notifications, deserialize_conversations=lambda rows: _seen_rows(UID, rows))
    now = datetime.now(timezone.utc)
    try:
        return notifications._generate_and_store_daily_summary(UID, 'x', now - timedelta(days=9), now)
    except _Seen as seen:
        return seen


def _asked_recap(world, asked):
    """A recap the owner asks for reads its day from the list of conversations."""
    world.patch(
        users,
        require_generated_compute=lambda *_a: None,
        enforce_chat_quota=lambda *_a, **_k: None,
        deserialize_conversations=lambda rows: _seen_rows(UID, rows),
        get_generic_cache=lambda _key: None,
        set_generic_cache=lambda *_a, **_k: None,
    )
    world.patch(users.notification_db, get_user_time_zone=lambda _uid: None, get_all_tokens=lambda _uid: ['x'])
    world.patch(users.daily_summaries_db, get_daily_summary=lambda *_a: {'date': '2026-12-20'})
    try:
        return asked()
    except _Seen as seen:
        return seen
    except HTTPException as error:  # The conversation had no other line, so the day has nothing to tell.
        assert error.detail == 'No conversations found for 2026-12-20'
        return error.detail


def _recap_now(world):
    day = SimpleNamespace(date='2026-12-20')
    return _asked_recap(world, lambda: users.test_daily_summary(day, uid=UID, x_app_platform=None))


def _recap_of_a_day_again(world):
    return _asked_recap(world, lambda: users.regenerate_daily_summary('s', uid=UID, x_app_platform=None))


def _next_question(world):
    world.patch(users, get_conversation=world.one, followup_question_prompt=lambda _uid, lines: str(lines))
    return users.delete_followup_question_endpoint('new', uid=UID)


def _speaker_picker(world):
    world.patch(recording_speakers, members=lambda *_a: (world.list(), 'complete'))
    return recording_speakers.transcript(UID, 'new')


def _profile(world):
    world.patch(ai_profile_refresh, _strict_memory_gate_enabled=lambda: False)
    return ai_profile_refresh._conversations(UID, datetime.now(timezone.utc))


def _open_loops(world):
    world.patch(daily, open_loops_enabled=lambda: True, eligible_day_rows=_seen_rows)
    world.patch(daily.open_loops_db, get_cards_doc=lambda *_a, **_k: None)
    now = datetime.now(timezone.utc)
    with pytest.raises(_Seen) as seen:
        daily.run_daily_pass(UID, date_str=now.date().isoformat(), start_utc=now - timedelta(days=9), end_utc=now)
    return seen.value


class _Seen(Exception):
    """What a step was given. The rest of the step is not run."""


def _seen_rows(_uid, rows):
    raise _Seen(str(rows))


def _prior_meeting(world):
    world.patch(meeting_context_pack, _context_participants_overlap=lambda *_a: True)
    world.patch(meeting_context_pack.calendar_db, list_meetings=lambda *_a, **_k: [])
    world.patch(meeting_context_pack.action_items_db, get_action_items=lambda *_a, **_k: [])
    person = RosterEntry('Synthetic', 'person@example.com', None, 'human', 'calendar')
    roster = MeetingRoster(entries=(person,), display_title='x', title_is_window_title=False)
    now = datetime.now(timezone.utc)
    return meeting_context_pack._gather_prior_meetings(UID, SimpleNamespace(id='now'), roster, now, 'UTC')


def _outline_titles(world):
    rows = [SimpleNamespace(id=row['id'], to_dict=lambda row=row: row) for row in world.list()]
    world.patch(conversations_v3_context, budgeted_stream_list=lambda *_a: rows)
    now = datetime.now(timezone.utc)
    return conversations_v3_context.earlier_titles(UID, now, now, None, firestore_client=MagicMock())


def _attention(world):
    item = {'conversation_id': 'new', 'generation': 'g', 'failure_code': 'x'}
    world.patch(processing_attention, _scan_pages=lambda *_a, **_k: [SimpleNamespace(to_dict=lambda: dict(item))])
    world.patch(processing_attention, unresolved=lambda _row: True)
    client = MagicMock()
    ref = client.collection().document().collection().document()
    ref.get.return_value = SimpleNamespace(exists=True, to_dict=lambda: world.one(UID, 'new'))
    ref.collection().document().get.return_value = SimpleNamespace(exists=False)
    return processing_attention.list_items(UID, firestore_client=client)


def _entity_page(world):
    rows = [SimpleNamespace(id=row['id'], to_dict=lambda row=row: row) for row in world.list()]
    user = MagicMock()
    user.collection().where().order_by().select().limit().stream.return_value = rows
    world.patch(entity_pages.store, user=lambda _uid: user, client=lambda: None)
    world.patch(entity_pages.conversations, document_data_with_revision=lambda doc: doc.to_dict())
    world.patch(entity_pages.conversation_markers, deleted_ids=lambda *_a, **_k: set())
    return entity_pages._entity_page_conversation_page(UID)


def _review_task(world):
    ref = SimpleNamespace(kind=SimpleNamespace(value='conversation'), id='new', transcript_segment_ids=['s1'])
    change = SimpleNamespace(description='x', due_at=None, owner=None)
    candidate = MagicMock(workstream_id=None, evidence_refs=[ref], task_change=change, candidate_id='c')
    world.patch(review, ReviewItem=lambda **fields: fields, TaskItem=lambda **fields: fields)
    return review._task_item(UID, candidate)


def _summary_ready(world):
    return summary_ready_push._early_conversation('new', world.one(UID, 'new'))


def _cited_in_chat(world):
    docs = [SimpleNamespace(id='new', exists=True, to_dict=lambda: world.one(UID, 'new'))]
    world.patch(chat, db=SimpleNamespace(get_all=lambda _refs: docs))
    messages = [{'memories_id': ['new']}]
    chat._attach_conversations(MagicMock(), messages, ['new'])
    message = {'id': 'm', 'text': 'x', 'created_at': AT, 'sender': 'ai', 'type': 'text'}
    return chat.Message(**message, memories=messages[0]['memories']).memories  # What the app is given.


def _speaker_question(world):
    asked = {'save_other_voice_profiles': False, 'speaker_tag_prompts_enabled': True}
    world.patch(speaker_prompts.voice_profiles_db, get_tag_prompt_state=lambda _uid: {})
    world.patch(speaker_prompts.voice_profiles_db, get_voice_profile_context=lambda _uid: (asked, True))
    world.patch(speaker_prompts.users_db, get_people=lambda _uid: [])
    world.patch(speaker_prompts, named_speaker_prompts_allowed=lambda _uid: False, PROMPT_WINDOW=timedelta(days=9))
    world.patch(speaker_prompts, current_ids=_seen_rows)
    with pytest.raises(_Seen) as seen:
        speaker_prompts.get_prompts(UID, owner_excerpt=False)
    return seen.value


def _lines_beside_a_speaker_question(world):
    prompt = MagicMock(conversation_id='new', segment_ids=['s1'], candidates=[], excerpt='x', id='p')
    world.patch(review, ReviewItem=lambda **fields: fields, SpeakerItem=lambda **fields: fields['context'])
    return review._speaker_item(UID, prompt)


def _voice_matches(world):
    return speaker_voice_matches._recent_conversations(UID, datetime.now(timezone.utc))


def _analytics(world):
    world.patch(app_routes, _get_valid_conversation_by_id=world.one)
    world.patch(app_routes, build_conversation_analytics=lambda conversation, _names: str(conversation))
    return app_routes.get_conversation_analytics('new', uid=UID)


def _fair_use(world):
    return fair_use_classifier._prepare_conversation_summaries(UID)


def _year_in_review(world):
    world.patch(generate_2025, _update_progress=lambda *_a: None, YEAR_2025_START=AT - timedelta(days=900))
    world.patch(generate_2025, generated_compute_allowed=lambda *_a, **_k: True)
    seen = []
    world.patch(generate_2025, deserialize_conversations=lambda rows: seen.append(str(rows)) or _seen_rows(UID, rows))
    world.patch(generate_2025.wrapped_db, update_wrapped_status=lambda *_a, **_k: None)
    generate_2025.generate_wrapped_2025(UID)
    return seen[0]


READERS = [
    _agent_preview, _agent_record, _summary_stream, _recap, _recap_again, _day_recap, _recap_now,
    _recap_of_a_day_again, _next_question, _goal_advice,
    _goal_advice_from_recent, _speaker_picker, _profile, _open_loops,
    _prior_meeting, _outline_titles, _attention, _entity_page, _review_task, _summary_ready,
    _cited_in_chat, _speaker_question, _lines_beside_a_speaker_question, _voice_matches, _analytics, _fair_use,
    _year_in_review,
]  # fmt: skip


@pytest.mark.parametrize('reader', READERS, ids=lambda reader: reader.__name__)
def test_nothing_is_read_or_written_from_the_named_line(world, reader):
    before = str(reader(world))
    assert any(note in before for note in NOTES)
    world.rows['new'][UNMARKED] = NAMED
    after = str(reader(world))
    assert not [note for note in NOTES if note in after]


def _moved(world):
    world.patch(folders.folders_db, get_folder=lambda *_a: {'id': 'f'}, move_conversation_to_folder=lambda *_a: True)
    return folders.move_conversation_to_folder('new', SimpleNamespace(folder_id='f'), uid=UID)


def _assigned(world):
    world.patch(app_routes, commit_manual_assignment=lambda *_a, **_k: (world.one(UID, 'new'), [], [], []))
    world.patch(app_routes, retire_exclusion_markers=lambda *_a, **_k: None)
    return app_routes._assign_manual_speaker('new', 'is_user', 'true', UID, MagicMock(), segment_ids=[])


def _finalize(world, **finalization):
    world.patch(app_routes, _get_valid_conversation_by_id=world.one)
    world.patch(app_routes.lifecycle_service, request_finalization=lambda *_a, **_k: finalization)
    world.patch(app_routes.redis_db, get_in_progress_conversation_id=lambda _uid: None)
    answer = app_routes.finalize_conversation('new', uid=UID)
    assert answer.conversation.status == (
        'processing' if finalization['route'] == 'queued' else world.rows['new']['status']
    )
    return answer


def _finalized_before(world):
    return _finalize(world, route='none')


def _finalized_elsewhere(world):
    world.rows['new']['status'] = 'in_progress'
    return _finalize(world, route='noop')


def _finalized(world):
    world.rows['new']['status'] = 'in_progress'
    return _finalize(world, route='queued')


def _ended_here(world, during=lambda: None, after=lambda: True, taken=lambda: False, admitted=lambda: True):
    """Finish without the durable queue: the request itself writes the notes. ``after`` says if they were saved,
    ``taken`` if the conversation had changed when this request took it, and ``admitted`` if it could take it."""
    row = world.rows['new']
    row['status'] = 'in_progress'
    world.patch(app_routes, _get_valid_conversation_by_id=world.one, resolve_geolocation=lambda *_a: None)
    world.patch(app_routes, is_listen_finalization_dispatch_enabled=lambda: False)
    world.patch(app_routes, retrieve_in_progress_conversation=lambda _uid: world.one(UID, 'new'))
    report = {}

    def admit(*_a, **_k):
        if not admitted():
            return False
        row['status'] = 'processing'
        report['source_changed'] = taken()
        return True

    world.patch(app_routes, _carry_projection_bind_report=lambda _updates: report)
    world.patch(app_routes.lifecycle_service, admit_processing=admit)
    world.patch(app_routes.redis_db, get_in_progress_conversation_id=lambda _uid: None)
    world.patch(app_routes.redis_db, get_cached_user_geolocation=lambda _uid: None)
    world.patch(app_routes.v3_manual_cuts, record_end=lambda *_a, **_k: None, wake=lambda *_a: None)
    world.patch(app_routes.v3_end_requests, note=lambda *_a: None)
    world.told, world.made = [], []

    @contextmanager
    def guard(*_a, **_k):
        try:
            yield
        except BaseException:
            row['status'] = 'in_progress'
            raise

    def process(_uid, _language, conversation, *, before_persist, persistence_observer, **_k):
        world.made.append(conversation.id)
        during()
        before_persist(conversation)
        persistence_observer(after())
        return conversation

    async def tell(_uid, conversation):
        world.told.append(str(conversation))
        return []

    stored = SimpleNamespace(exists=True, to_dict=lambda: row)
    client = MagicMock(get_all=lambda *_a, **_k: [stored])
    world.patch(app_routes.media_disclosure, get_firestore_client=lambda: client)
    world.patch(app_routes.lifecycle_service, processing_admission_guard=guard)
    world.patch(app_routes, process_conversation=process, trigger_external_integrations=tell)
    return app_routes.process_in_progress_conversation(None, UID)


def _window(world):
    row = world.one(UID, 'new')
    return {key: row[key] for key in conversations_v3_live.LIVE_FIELDS if key in row}


def _ended(world):
    world.patch(conversations_v3_live, live_window=lambda *_a, **_k: _window(world))
    return end_answer.ended_conversation(UID, None)


def _finished(world):
    world.patch(finish.triggers, enqueue_pending=lambda *_a, **_k: None)
    return finish._acknowledge(UID, _window(world), 'cut', 'rec')


def _live_tile(world):
    world.patch(app_routes, conversations_v3_enabled=lambda _uid: True)
    world.patch(app_routes.v3_client_capability, note_capable=lambda _uid: None)
    world.patch(conversations_v3_live, live_window_lookup=lambda *_a, **_k: (_window(world), True))
    return app_routes.get_live_conversation(uid=UID, channel=None)


def _opened(world):
    world.rows['new']['processing_tier'] = 'historical'
    try:
        return historical_summary.open_summary(UID, 'new')
    except HTTPException as error:  # It had no other line, so its page is gone too.
        assert error.status_code == 404
        return error.detail


def _asked_again_too_early(world):
    world.patch(app_routes, _get_valid_conversation_by_id=world.one)
    pending = {'retry_pending': lambda _row: True, 'retry_wire': lambda row: {**row, 'status': 'processing'}}
    world.patch(app_routes.transcribing_hold, **pending)
    return app_routes.reprocess_conversation('new', uid=UID, rate_limit_expiry=None)


ANSWERS = [
    _ended_here,
    _moved,
    _assigned,
    _finalized_before,
    _finalized_elsewhere,
    _finalized,
    _ended,
    _finished,
    _live_tile,
    _opened,
    _asked_again_too_early,
]


@pytest.mark.parametrize('answer', ANSWERS, ids=lambda answer: answer.__name__)
def test_no_answer_to_a_change_shows_the_named_line(world, answer):
    """It holds the conversation as its own page does."""
    world.rule = False
    before = str(answer(world))
    assert 'Fresh title' in before
    world.rows['new'][UNMARKED] = NAMED
    after = str(answer(world))
    assert not [note for note in NOTES if note in after]


def test_finish_makes_nothing_of_a_line_that_is_deleted_and_tells_no_app(world):
    _ended_here(world)
    assert world.made == ['new'] and 'Fresh words' in world.told[0]
    world.rows['new'][UNMARKED] = NAMED
    answer = _ended_here(world)
    assert world.made == world.told == [] and answer.conversation.status == 'in_progress'


def _recorded(world, readable=True):
    """The conversation with a second line, as one recording has both. The returned call deletes the time of the first,
    or of both: only the recording says so."""
    row = world.rows['new']
    start = row['created_at']
    first = dict(id='s1', text='Fresh words', start=0.0, end=1.0, is_user=True)
    row.update(
        started_at=start,
        finished_at=start + timedelta(seconds=10),
        v3_recording_ids=['rec'],
        transcript_segments=[first, dict(first, id='s2', text='Other words', start=5.0, end=6.0)],
    )
    span = dict(start=start, end=start + timedelta(seconds=10))
    source = dict(id='rec', recording=True, claims=[dict(span, conversation_id='new')], updated_at=None)
    source.update(started_at=span['start'], finished_at=span['end'])

    def load(*_a, **_k):
        if not readable:
            raise ServiceUnavailable('synthetic')
        return {'rec': (source, False)}

    world.patch(app_routes.media_disclosure, _load=load)
    world.source = source
    return lambda seconds=2: source.update(
        deleted_spans=[dict(conversation_id='gone', start=start, end=start + timedelta(seconds=seconds))]
    )


@pytest.mark.parametrize('when', ['before', 'when taken', 'while it writes', 'after it wrote'])
def test_finish_makes_nothing_of_a_time_that_only_the_recording_says_is_deleted(world, when):
    delete = _recorded(world)
    calls = {'when taken': 'taken', 'while it writes': 'during', 'after it wrote': 'after'}

    def deleted():
        delete()
        world.rows['new']['sync_content_revision'] = 1
        return when == 'when taken'

    if when == 'before':
        delete()
    answer = _ended_here(world, **({calls[when]: deleted} if when in calls else {}))
    assert world.made == (['new'] if when in ('while it writes', 'after it wrote') else []) and world.told == []
    assert answer.conversation.status == 'in_progress' and 'Other words' in str(answer)
    assert not [note for note in NOTES if note in str(answer)]


def test_finish_shows_no_word_when_the_whole_time_is_deleted(world):
    _recorded(world)(seconds=10)
    answer = _ended_here(world)
    assert world.made == world.told == [] and answer.conversation.status == 'in_progress'
    assert not [note for note in (*NOTES, 'Other words') if note in str(answer)]


def test_finish_writes_the_notes_beside_a_recording_that_the_plan_locks(world):
    """Its lines are withheld on the page, and nobody deleted them."""
    _recorded(world)
    world.source['is_locked'] = True
    _ended_here(world)
    assert world.made == ['new'] and len(world.told) == 1


def test_finish_can_be_asked_again_while_the_deletions_cannot_be_read(world):
    _recorded(world, readable=False)
    with pytest.raises(HTTPException) as refusal:
        _ended_here(world)
    assert refusal.value.status_code == 503 and world.made == world.told == []
    assert world.rows['new']['status'] == 'in_progress'


@pytest.mark.parametrize('how', ['named', 'only the recording says so'])
def test_no_search_vector_is_made_from_a_deleted_line(world, how):
    delete, made = _recorded(world), []
    world.patch(vector_db, index=object(), delete_transcript_chunk_vectors=lambda *_a: None)
    world.patch(vector_db, upsert_transcript_chunk_vectors=lambda _uid, _cid, chunks: made.append(str(chunks)))
    world.patch(review_projection, pinecone_enabled=lambda: True)
    store = MagicMock()
    ref = store.collection.return_value.document.return_value.collection.return_value.document.return_value
    ref.get.return_value.to_dict = lambda: world.one(UID, 'new')
    review_projection.sync_transcript_chunks(UID, 'new', firestore_client=store)
    assert 'Fresh words' in made[0] and 'Other words' in made[0]
    delete() if how != 'named' else world.rows['new'].update({UNMARKED: NAMED})
    review_projection.sync_transcript_chunks(UID, 'new', firestore_client=store)
    assert 'Fresh words' not in made[1] and 'Other words' in made[1]


@pytest.mark.parametrize('mark', [{UNMARKED: NAMED}, {CLEANED_AT: datetime.now(timezone.utc)}])
def test_a_line_deleted_while_finish_writes_the_notes_is_neither_saved_nor_answered(world, mark):
    """It is still stored and named, or it was taken out by now and the save would put it back."""

    def delete():
        world.rows['new'].update(mark)
        if CLEANED_AT in mark:
            world.rows['new'].update(transcript_segments=[], structured={}, apps_results=[])

    answer = _ended_here(world, during=delete)
    assert world.made == ['new'] and world.told == [] and answer.conversation.status == 'in_progress'
    assert not [note for note in NOTES if note in str(answer)]


@pytest.mark.parametrize('taken_out', [False, True])
def test_words_that_came_while_finish_wrote_are_read_again_without_the_deleted_line(world, taken_out):
    """A line is deleted at that moment too. The next try waits while it is named, and takes the rest once it is out."""

    def more():
        row = world.rows['new']
        if row.get('sync_content_revision'):
            return True
        row['sync_content_revision'] = 1
        row.update({CLEANED_AT: datetime.now(timezone.utc), 'structured': {}} if taken_out else {UNMARKED: NAMED})
        return False

    answer = _ended_here(world, after=more)
    assert world.made == ['new', 'new'][: 1 + taken_out] and len(world.told) == taken_out
    assert answer.conversation.status == ('processing' if taken_out else 'in_progress')
    assert taken_out or not [note for note in NOTES if note in str(answer)]


@pytest.mark.parametrize('how', ['named', 'only the recording says so'])
@pytest.mark.parametrize('when', ['admitted', 'taken', 'after'])
def test_finish_answers_what_another_request_made_of_it_less_the_deleted_line(world, when, how):
    delete = _recorded(world)

    def finished_elsewhere():
        delete() if how != 'named' else world.rows['new'].update({UNMARKED: NAMED})
        world.rows['new']['status'] = 'completed'
        return when == 'taken'

    answer = _ended_here(world, **{when: finished_elsewhere})
    assert answer.conversation.status == 'completed' and world.told == []
    assert 'Other words' in str(answer) and not [note for note in NOTES if note in str(answer)]


@pytest.mark.parametrize('named', [False, True])
def test_the_transcripts_of_the_providers_are_not_shown_beside_a_named_line(world, named):
    """Their lines have other ids."""
    lines = {'deepgram': [{'text': 'Fresh words'}], 'soniox': []}
    world.patch(app_routes.conversations_db, get_conversation_transcripts_by_model=lambda *_a: lines)
    world.patch(app_routes, _get_valid_conversation_by_id=world.one)
    world.rows['new'][UNMARKED] = NAMED if named else None
    shown = app_routes.get_conversation_transcripts_by_models('new', uid=UID)
    assert shown == ({'deepgram': [], 'soniox': []} if named else lines)


def test_a_list_hides_the_title_when_the_named_line_is_already_hidden_as_a_repeat():
    """A second copy of what was heard is left out first. The mark names it, and the title can still say it."""
    said = 'the lilac review is on friday and we need to finish the agenda'
    live = dict(id='live', text=said, start=0, end=12, is_user=True)
    copy = dict(id='s1', text=said + ' violet', start=0, end=12, is_user=True, speaker_id_scope='sync:foo')
    row = dict(id='new', started_at=AT, finished_at=AT + timedelta(seconds=12), transcript_segments=[live, copy])
    row['structured'] = dict(title='Violet', overview='')
    shown = app_routes._as_listed(row)
    assert [line['id'] for line in shown['transcript_segments']] == ['live'] and shown['structured'] == row[
        'structured'
    ]
    marked = app_routes._as_listed({**row, UNMARKED: NAMED})
    assert marked['transcript_segments'] == shown['transcript_segments'] and 'Violet' not in str(marked)
