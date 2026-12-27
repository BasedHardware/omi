"""Every reader beside the conversation's own page leaves out a deleted line that the stored row still names."""

import base64
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import conversations_v3_context, conversations_v3_live, processing_attention, summary_ready_push
from database.conversation_disclosure import UNMARKED
from routers import conversations as app_routes
from routers import folders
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
from utils import ai_profile_refresh, entity_pages, recording_speakers, review
from utils.agent_capabilities import reads
from utils.conversations import historical_summary, meeting_context_pack
from utils.conversations.meeting_participants import MeetingRoster, RosterEntry
from utils.conversations.v3 import end_answer, finish, summary
from utils.llm import goals
from utils.open_loops import daily
from utils.other import notifications, recap_window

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
    return reads.preview_record(UID, 'conversations/new')


def _agent_record(world):
    world.patch(
        reads.conversations, get_conversation_raw_snapshot=world.one, is_visible_conversation=lambda *_a, **_k: True
    )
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
    with pytest.raises(_Seen) as seen:
        notifications._generate_and_store_daily_summary(UID, 'x', now - timedelta(days=9), now)
    return seen.value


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


READERS = [
    _agent_preview, _agent_record, _summary_stream, _recap, _recap_again, _day_recap, _goal_advice,
    _goal_advice_from_recent, _speaker_picker, _profile, _open_loops,
    _prior_meeting, _outline_titles, _attention, _entity_page, _review_task, _summary_ready,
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
    return historical_summary.open_summary(UID, 'new')


def _asked_again_too_early(world):
    world.patch(app_routes, _get_valid_conversation_by_id=world.one)
    pending = {'retry_pending': lambda _row: True, 'retry_wire': lambda row: {**row, 'status': 'processing'}}
    world.patch(app_routes.transcribing_hold, **pending)
    return app_routes.reprocess_conversation('new', uid=UID, rate_limit_expiry=None)


ANSWERS = [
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


@pytest.mark.parametrize('named', [False, True])
def test_the_transcripts_of_the_providers_are_not_shown_beside_a_named_line(world, named):
    """Their lines have other ids."""
    lines = {'deepgram': [{'text': 'Fresh words'}], 'soniox': []}
    world.patch(app_routes.conversations_db, get_conversation_transcripts_by_model=lambda *_a: lines)
    world.patch(app_routes, _get_valid_conversation_by_id=world.one)
    world.rows['new'][UNMARKED] = NAMED if named else None
    shown = app_routes.get_conversation_transcripts_by_models('new', uid=UID)
    assert shown == ({'deepgram': [], 'soniox': []} if named else lines)
