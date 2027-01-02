"""Unit tests for calendar meetings UTC normalization, duration validation, and query filter ordering."""

import warnings
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

import database.calendar_meetings as calendar_db
import routers.calendar_meetings as calendar_router


def test_store_calendar_meeting_normalizes_mixed_naive_and_offset_times_to_utc(monkeypatch):
    captured = {}

    monkeypatch.setattr(calendar_db, 'get_meeting_id_by_calendar_event', lambda uid, eid, src: None)

    def fake_create_meeting(uid, data):
        captured.update(data)
        return 'meeting-doc-1'

    monkeypatch.setattr(calendar_db, 'create_meeting', fake_create_meeting)

    plus_two = timezone(timedelta(hours=2))
    req = calendar_router.StoreMeetingRequest(
        calendar_event_id='evt-1',
        calendar_source='google_calendar',
        title='Sync Call',
        start_time=datetime(2026, 9, 24, 14, 0, 0, tzinfo=plus_two),  # 12:00 UTC
        end_time=datetime(2026, 9, 24, 12, 45, 0),  # naive -> 12:45 UTC
    )
    res = calendar_router.store_calendar_meeting(req, uid='uid-1')
    assert res.meeting_id == 'meeting-doc-1'
    assert captured['start_time'] == datetime(2026, 9, 24, 12, 0, 0, tzinfo=timezone.utc)
    assert captured['end_time'] == datetime(2026, 9, 24, 12, 45, 0, tzinfo=timezone.utc)
    assert captured['duration_minutes'] == 45


def test_store_calendar_meeting_rejects_end_time_not_after_start_time():
    req = calendar_router.StoreMeetingRequest(
        calendar_event_id='evt-2',
        calendar_source='macos_calendar',
        title='Invalid Window',
        start_time=datetime(2026, 9, 24, 12, 0, 0, tzinfo=timezone.utc),
        end_time=datetime(2026, 9, 24, 12, 0, 0, tzinfo=timezone.utc),
    )
    with pytest.raises(HTTPException) as exc_info:
        calendar_router.store_calendar_meeting(req, uid='uid-1')
    assert exc_info.value.status_code == 422


@pytest.mark.parametrize('newest_first', [True, False])
def test_list_meetings_applies_where_filters_in_utc_before_limit(monkeypatch, newest_first):
    calls = []

    class FakeQuery:
        def where(self, field=None, op=None, value=None, *, filter=None):
            if filter is not None:
                field, op, value = filter.field_path, filter.op_string, filter.value
            calls.append(('where', field, op, value))
            return self

        def order_by(self, field, direction=None):
            calls.append(('order_by', field, direction))
            return self

        def limit(self, count):
            calls.append(('limit', count))
            return self

        def stream(self):
            doc = MagicMock()
            doc.id = 'm-1'
            doc.to_dict.return_value = {'title': 'Standup'}
            return [doc]

    monkeypatch.setattr(calendar_db, '_get_meetings_collection', lambda uid: FakeQuery())

    naive_start = datetime(2026, 9, 24, 9, 0, 0)
    naive_end = datetime(2026, 9, 24, 18, 0, 0)
    items = calendar_db.list_meetings(
        'uid-1', start_date=naive_start, end_date=naive_end, limit=10, newest_first=newest_first
    )
    assert len(items) == 1
    assert calls[0] == ('where', 'start_time', '>=', datetime(2026, 9, 24, 9, 0, 0, tzinfo=timezone.utc))
    assert calls[1] == ('where', 'start_time', '<=', datetime(2026, 9, 24, 18, 0, 0, tzinfo=timezone.utc))
    assert calls[2] == ('order_by', 'start_time', 'DESCENDING' if newest_first else 'ASCENDING')
    assert calls[3] == ('limit', 10)


def test_query_helpers_emit_no_positional_filter_userwarning(monkeypatch):
    """Positional ``.where(field, op, value)`` makes google-cloud-firestore emit a
    UserWarning per call; on prod backend-listen those warnings surface as stderr
    ERROR lines (~78% of the listener-error gate volume) and swamp it. Every query
    helper here must build filters with the ``filter=FieldFilter(...)`` keyword.
    The shared fake mirrors the SDK warning, so error-on-UserWarning fails at the
    exact regression site."""
    from tests.unit.fixtures.generic_firestore_fake import FakeFirestore

    meeting = {
        'calendar_event_id': 'ev-1',
        'calendar_source': 'gcal',
        'title': 'Standup',
        'start_time': datetime(2026, 9, 24, 9, 0, 0, tzinfo=timezone.utc),
        'end_time': datetime(2026, 9, 24, 9, 30, 0, tzinfo=timezone.utc),
    }
    fake = FakeFirestore(docs={'users/uid-1/meetings/m-1': meeting})

    class BatchStub:
        def __init__(self):
            self.deleted = []

        def delete(self, ref):
            self.deleted.append(ref)

        def commit(self):
            pass

    class DbStub:
        def __init__(self):
            self.batches = []

        def batch(self):
            batch = BatchStub()
            self.batches.append(batch)
            return batch

    monkeypatch.setattr(calendar_db, 'db', DbStub())
    monkeypatch.setattr(
        calendar_db,
        '_get_meetings_collection',
        lambda uid: fake.collection('users').document(uid).collection('meetings'),
    )

    with warnings.catch_warnings():
        warnings.simplefilter('error', UserWarning)
        assert calendar_db.get_meeting_id_by_calendar_event('uid-1', 'ev-1', 'gcal') == 'm-1'
        listed = calendar_db.list_meetings(
            'uid-1',
            start_date=datetime(2026, 9, 24, 8, 0, 0),
            end_date=datetime(2026, 9, 24, 10, 0, 0),
            limit=10,
        )
        assert [item['id'] for item in listed] == ['m-1']
        assert calendar_db.delete_old_meetings('uid-1', datetime(2026, 9, 25, tzinfo=timezone.utc)) == 1
        overlapping = calendar_db.get_meetings_in_time_range(
            'uid-1',
            datetime(2026, 9, 24, 9, 15, 0, tzinfo=timezone.utc),
            datetime(2026, 9, 24, 9, 45, 0, tzinfo=timezone.utc),
        )
        assert [item['id'] for item in overlapping] == ['m-1']


def test_meeting_upload_strips_caller_supplied_provenance(monkeypatch):
    captured = {}
    monkeypatch.setattr(calendar_db, 'get_meeting_id_by_calendar_event', lambda *args: None)
    monkeypatch.setattr(calendar_db, 'create_meeting', lambda uid, data: captured.update(data) or 'meeting-1')
    request = calendar_router.StoreMeetingRequest(
        calendar_event_id='screen-call',
        calendar_source='screen_activity',
        title='Meet - abc-defg-hij',
        start_time=datetime(2026, 10, 28, 12, tzinfo=timezone.utc),
        end_time=datetime(2026, 10, 28, 12, 30, tzinfo=timezone.utc),
        participants=[{'name': 'Robert Ream'}],
        participant_sources={
            'observed_screen_listing': [{'name': 'Robert Ream'}],
            'observed_call_tiles': [{'name': 'Robert Ream'}],
        },
    )
    calendar_router.store_calendar_meeting(request, uid='synthetic-owner')
    context = calendar_router.CalendarMeetingContext(**captured)
    assert request.participant_sources is None
    assert context.participant_sources is None
    assert context.to_storage_dict()['participant_sources'] is None


def test_process_request_strips_client_provenance_before_processing():
    from models.conversation import ProcessConversationRequest

    context = {
        'calendar_event_id': 'fake',
        'title': 'Fake provenance',
        'start_time': datetime.now(timezone.utc),
        'duration_minutes': 30,
        'participant_sources': {'observed_call_tiles': [{'name': 'Forged Person', 'email': 'private@example.com'}]},
    }
    for value in (context, calendar_router.CalendarMeetingContext(**context)):
        request = ProcessConversationRequest(calendar_meeting_context=value)
        assert request.calendar_meeting_context.participant_sources is None
        assert 'Forged Person' not in str(request.model_dump())


@pytest.mark.parametrize('endpoint', ['get', 'list'])
def test_meeting_reads_omit_internal_tile_provenance(monkeypatch, endpoint):
    meeting = {
        'calendar_event_id': 'old',
        'title': 'Planning',
        'start_time': datetime.now(timezone.utc),
        'duration_minutes': 30,
        'participant_sources': {'observed_call_tiles': [{'name': 'Robert Ream', 'email': 'private@example.com'}]},
    }
    if endpoint == 'get':
        monkeypatch.setattr(calendar_db, 'get_meeting', lambda *args: meeting)
        result = calendar_router.get_calendar_meeting('meeting-1', uid='owner')
    else:
        monkeypatch.setattr(calendar_db, 'list_meetings', lambda *args, **kwargs: [meeting])
        result = calendar_router.list_calendar_meetings(uid='owner')[0]
    assert result.participant_sources.observed_call_tiles is None
    assert 'private@example.com' not in str(result.model_dump())


@pytest.mark.parametrize('nested', [False, True])
def test_create_request_strips_provenance_from_both_meeting_inputs(nested):
    from models.conversation import CreateConversation

    at = datetime.now(timezone.utc)
    context = {
        'calendar_event_id': 'fake',
        'title': 'Planning',
        'start_time': at,
        'duration_minutes': 30,
        'participant_sources': {'observed_call_tiles': [{'name': 'Forged Person'}]},
    }
    fields = (
        {'external_data': {'calendar_meeting_context': context}} if nested else {'calendar_meeting_context': context}
    )
    request = CreateConversation(started_at=at, finished_at=at, transcript_segments=[], **fields)
    assert 'Forged Person' not in str(request.model_dump())


def test_get_calendar_meeting_malformed_id_returns_404_not_500():
    # 'a/b' fails inside clean_id's real path (no stub): the router's
    # ValueError branch turns it into a 404, not a 500.
    with pytest.raises(HTTPException) as excinfo:
        calendar_router.get_calendar_meeting('a/b', uid='owner')
    assert excinfo.value.status_code == 404


def test_get_calendar_meeting_dotdot_id_returns_404_not_500(monkeypatch):
    # '%2E%2E' arrives decoded as '..'; with the '..' check removed from
    # clean_id this is a valid lookup that simply finds no meeting.
    mock_doc = MagicMock()
    mock_doc.exists = False
    mock_client = MagicMock()
    mock_client.collection.return_value.document.return_value.collection.return_value.document.return_value.get.return_value = (
        mock_doc
    )
    monkeypatch.setattr(calendar_db, 'db', mock_client)
    with pytest.raises(HTTPException) as excinfo:
        calendar_router.get_calendar_meeting('..', uid='owner')
    assert excinfo.value.status_code == 404


def _store_request(**overrides):
    fields = {
        'calendar_event_id': 'evt-1',
        'calendar_source': 'google_calendar',
        'title': 'Sync Call',
        'start_time': datetime(2026, 9, 24, 12, 0, 0, tzinfo=timezone.utc),
        'end_time': datetime(2026, 9, 24, 12, 45, 0, tzinfo=timezone.utc),
    }
    fields.update(overrides)
    return calendar_router.StoreMeetingRequest(**fields)


def test_store_meeting_request_rejects_blank_ids():
    # Whitespace-only ids are stripped to '' and fail min_length=1, so the
    # request never reaches create_meeting (FastAPI turns this into a 422).
    with pytest.raises(ValidationError):
        _store_request(calendar_event_id='   ')
    with pytest.raises(ValidationError):
        _store_request(calendar_source='  ')
    # Padded ids are accepted, stored stripped.
    assert _store_request(calendar_event_id='  evt-1  ').calendar_event_id == 'evt-1'


def test_store_calendar_meeting_translates_value_error_to_422(monkeypatch):
    monkeypatch.setattr(calendar_db, 'get_meeting_id_by_calendar_event', lambda uid, eid, src: None)

    def boom(uid, data):
        raise ValueError('calendar_event_id must be a non-empty string')

    monkeypatch.setattr(calendar_db, 'create_meeting', boom)
    with pytest.raises(HTTPException) as excinfo:
        calendar_router.store_calendar_meeting(_store_request(), uid='uid-1')
    assert excinfo.value.status_code == 422


def test_store_calendar_meeting_restore_with_padded_id_hits_update(monkeypatch):
    # A re-store of the same padded event id must hit update_meeting (the
    # lookup queries the stripped value), not create a second document.
    calls = {}

    def fake_lookup(uid, eid, src):
        calls['lookup'] = (eid, src)
        return 'doc-1'

    def fake_update(uid, meeting_id, data):
        calls['update'] = (uid, meeting_id, data)

    def boom_create(uid, data):
        raise AssertionError('create_meeting must not run on a re-store')

    monkeypatch.setattr(calendar_db, 'get_meeting_id_by_calendar_event', fake_lookup)
    monkeypatch.setattr(calendar_db, 'update_meeting', fake_update)
    monkeypatch.setattr(calendar_db, 'create_meeting', boom_create)
    res = calendar_router.store_calendar_meeting(
        _store_request(calendar_event_id='  evt-1  ', calendar_source=' google_calendar '),
        uid='uid-1',
    )
    assert res.meeting_id == 'doc-1'
    assert calls['lookup'] == ('evt-1', 'google_calendar')
    assert calls['update'][0] == 'uid-1'
    assert calls['update'][1] == 'doc-1'
    assert calls['update'][2]['calendar_event_id'] == 'evt-1'
    assert calls['update'][2]['calendar_source'] == 'google_calendar'


def test_list_meetings_limit_zero_returns_empty(monkeypatch):
    # limit=0 used to return [] on main; the max(1, limit) clamp silently
    # changed that to one row. No clamp, no silent behaviour change.
    calls = []

    class FakeQuery:
        def where(self, field=None, op=None, value=None, *, filter=None):
            return self

        def order_by(self, field, direction=None):
            return self

        def limit(self, count):
            calls.append(('limit', count))
            return self

        def stream(self):
            return []

    monkeypatch.setattr(calendar_db, '_get_meetings_collection', lambda uid: FakeQuery())
    items = calendar_db.list_meetings('uid-1', limit=0)
    assert items == []
    assert calls == [('limit', 0)]


def test_reconcile_request_strips_padded_live_event_ids_and_source():
    now = datetime.now(timezone.utc)
    req = calendar_router.ReconcileDeviceMeetingsRequest(
        calendar_source='  ios_calendar  ',
        window_start=now,
        window_end=now + timedelta(days=1),
        live_event_ids=['  keep  ', 'also-keep'],
    )
    assert req.calendar_source == 'ios_calendar'
    assert req.live_event_ids == ['keep', 'also-keep']
