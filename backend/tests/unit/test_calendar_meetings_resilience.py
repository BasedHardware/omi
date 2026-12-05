import pytest
from unittest.mock import MagicMock, patch

from database.calendar_meetings import (
    create_meeting,
    update_meeting,
    get_meeting,
    delete_meeting,
)
from database.document_ids import calendar_meeting_doc_id


def test_clean_id_in_calendar_meetings():
    with pytest.raises(ValueError, match="uid cannot be empty"):
        create_meeting("", {"calendar_source": "google", "calendar_event_id": "evt123"})

    with pytest.raises(ValueError, match="uid contains prohibited path-traversal"):
        get_meeting("../bad_uid", "meeting123")

    with pytest.raises(ValueError, match="meeting_id cannot be empty"):
        delete_meeting("valid_uid", "")


def test_create_meeting_input_validation():
    with pytest.raises(ValueError, match="calendar_source must be a non-empty string"):
        create_meeting("user_123", {"calendar_source": "", "calendar_event_id": "evt123"})

    with pytest.raises(ValueError, match="calendar_event_id must be a non-empty string"):
        create_meeting("user_123", {"calendar_source": "google", "calendar_event_id": ""})


def test_update_meeting_preserves_exceptions():
    mock_client = MagicMock()
    mock_doc = MagicMock()
    mock_doc.update.side_effect = RuntimeError("Firestore unavailable")
    mock_client.collection.return_value.document.return_value.collection.return_value.document.return_value = mock_doc

    with patch("database.calendar_meetings.db", mock_client):
        with pytest.raises(RuntimeError, match="Firestore unavailable"):
            update_meeting("user_123", "meeting_123", {"title": "Team Sync"})


def test_create_meeting_rejects_non_string_calendar_source():
    with pytest.raises(ValueError, match="calendar_source must be a string"):
        create_meeting("user_123", {"calendar_source": None, "calendar_event_id": "evt123"})
    with pytest.raises(ValueError, match="calendar_source must be a string"):
        create_meeting("user_123", {"calendar_source": 123, "calendar_event_id": "evt123"})
    with pytest.raises(ValueError, match="calendar_event_id must be a string"):
        create_meeting("user_123", {"calendar_source": "google", "calendar_event_id": None})


def test_create_meeting_stores_stripped_source_and_event_id(monkeypatch):
    # The upsert payload must carry the stripped ids, so the stored fields
    # equal the natural-key values the lookup queries.
    captured = {}

    def fake_upsert(transaction, doc_ref, meeting_data, now, deadline):
        captured.update(meeting_data)

    def fake_retry(factory, fn, **kwargs):
        return fn(MagicMock())

    monkeypatch.setattr('database.calendar_meetings.db', MagicMock())
    monkeypatch.setattr('database.calendar_meetings._upsert_meeting_transaction', fake_upsert)
    monkeypatch.setattr('database.calendar_meetings.run_with_transaction_contention_retry', fake_retry)
    meeting_id = create_meeting(
        'user_123',
        {'calendar_source': ' google_calendar ', 'calendar_event_id': '  evt-1 ', 'title': 'Standup'},
    )
    assert captured['calendar_source'] == 'google_calendar'
    assert captured['calendar_event_id'] == 'evt-1'
    assert meeting_id == calendar_meeting_doc_id('user_123', 'google_calendar', 'evt-1')
