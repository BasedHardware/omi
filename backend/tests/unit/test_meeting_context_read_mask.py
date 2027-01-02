from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from database import conversations as db
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import ai_profile_refresh as profile
from utils.conversations import media_disclosure, meeting_context_pack as meetings


def test_generation_reads_project_before_stream_and_keep_disclosure_evidence(monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    client = MagicMock()
    query = client.collection().document().collection()
    query.where.return_value = query.order_by.return_value = query.limit.return_value = query
    query.select.return_value = query.offset.return_value = query
    query.stream.return_value = []
    monkeypatch.setattr(db.conversation_markers, 'deleted_ids', lambda *args, **kwargs: set())
    monkeypatch.setattr(db, 'db', client)
    monkeypatch.setattr(db, '_conversation_list_cursor_enabled', lambda uid: False)
    monkeypatch.setattr(meetings.calendar_db, 'list_meetings', lambda *args, **kwargs: [])
    roster = SimpleNamespace(entries=[SimpleNamespace(kind='human', display_name='Ada', email=None, person_id='p')])
    meetings._gather_prior_meetings('u', SimpleNamespace(id='current'), roster, now, 'UTC')
    profile._conversations('u', now)
    meeting, refresh = [set(call.args[0]) for call in query.select.call_args_list]
    for mask in (meeting, refresh):
        assert {
            'id',
            'structured',
            'external_data',
            'data_protection_level',
            'created_at',
            'started_at',
            'finished_at',
            'transcript_segments',
            'transcript_segments_compressed',
            'arrival_at',
            'updated_at',
            'user_title',
            'is_locked',
            'visibility',
            'discarded',
            'deleted',
            'status',
            'recording',
            'processing_deferred',
            'claims',
            'v3_recording_ids',
            'deleted_spans',
            'send_blocked_spans',
            'sync_content_revision',
            'sync_merged_into',
            'relevance_decision',
            *db.WITHDRAWAL_FIELDS,
            *db.PAIRING_FIELDS,
        } <= mask
        assert mask.isdisjoint(
            {'photos', 'audio_files', 'apps_results', 'plugins_results', 'geolocation', 'suggested_summarization_apps'}
        )
    assert {'transcript_correction_overlay', 'manual_speaker_assignments', 'has_transcript_corrections'} <= meeting
    assert query.stream.call_count == 2


def test_profile_refresh_keeps_certified_v3_title(monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    start = now - timedelta(seconds=10)
    row = dict(
        id='card',
        v3_recording_ids=['source'],
        started_at=start,
        finished_at=now,
        updated_at=now,
        structured={'title': 'Planning', 'overview': 'Review the itinerary'},
        transcript_segments=[dict(id='line', text='Review the itinerary', start=0, end=9, is_user=True)],
    )
    store = StrictFirestore()
    source = dict(
        id='source',
        recording=True,
        started_at=start,
        finished_at=now,
        claims=[dict(conversation_id='card', start=start, end=now)],
    )
    store.rows[('users', 'u', 'conversations', 'source')] = source
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(profile.conversation_tombstones_db, 'is_deleted', lambda *args: False)
    monkeypatch.setattr(
        db,
        'get_conversations_without_photos',
        lambda uid, *, fields, **kw: [{k: v for k, v in row.items() if k in fields}],
    )
    lines, inputs = profile._conversations('u', now)
    assert lines == ['Planning: Review the itinerary']
    assert inputs == (profile.ProfileConversationInput('card', None, now),)
    source['claims'] = []
    assert profile._conversations('u', now) == ([], ())
