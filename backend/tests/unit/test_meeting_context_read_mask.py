from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from database import conversations as db
from utils import ai_profile_refresh as profile
from utils.conversations import meeting_context_pack as meetings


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
        assert mask.isdisjoint({'photos', 'audio_files', 'apps_results', 'plugins_results', 'geolocation'})
    transcript = {'transcript_segments', 'transcript_segments_compressed'}
    assert transcript <= meeting
    assert refresh.isdisjoint(transcript)
    assert {'transcript_correction_overlay', 'manual_speaker_assignments', 'has_transcript_corrections'} <= meeting
    assert query.stream.call_count == 2
