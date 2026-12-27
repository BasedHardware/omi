"""Unit tests for calendar meetings TOCTOU NotFound guard and delete handling."""

import logging
from unittest.mock import MagicMock

from google.api_core.exceptions import NotFound
import pytest

import database.calendar_meetings as calendar_db


def _mock_doc_ref(monkeypatch):
    mock_client = MagicMock()
    mock_doc = MagicMock()
    mock_client.collection.return_value.document.return_value.collection.return_value.document.return_value = mock_doc
    monkeypatch.setattr(calendar_db, "db", mock_client)
    return mock_doc


def test_update_meeting_success(monkeypatch):
    mock_doc = _mock_doc_ref(monkeypatch)
    assert calendar_db.update_meeting("uid-1", "meet-1", {"title": "Updated Meeting"}) is True
    mock_doc.update.assert_called_once()
    mock_doc.get.assert_not_called()


def test_update_meeting_toctou_not_found(monkeypatch, caplog):
    mock_doc = _mock_doc_ref(monkeypatch)
    mock_doc.update.side_effect = NotFound("Meeting deleted concurrently with secret token")

    with caplog.at_level(logging.WARNING, logger=calendar_db.__name__):
        assert calendar_db.update_meeting("uid-1", "meet-raced", {"title": "Test"}) is False
    mock_doc.get.assert_not_called()
    assert "Meeting deleted concurrently with secret token" not in caplog.text
    assert any("meet-raced" in record.getMessage() for record in caplog.records)


def test_delete_meeting_no_extra_read(monkeypatch):
    mock_doc = _mock_doc_ref(monkeypatch)
    assert calendar_db.delete_meeting("uid-1", "meet-1") is True
    mock_doc.delete.assert_called_once()
    mock_doc.get.assert_not_called()


def test_store_falls_back_to_create_when_update_hits_not_found(monkeypatch):
    from datetime import datetime, timedelta, timezone

    import routers.calendar_meetings as calendar_router

    update_calls = []
    create_calls = []
    monkeypatch.setattr(calendar_router.calendar_db, "get_meeting_id_by_calendar_event", lambda *a: "m-1")

    def _fake_update(uid, mid, data):
        update_calls.append((uid, mid, dict(data)))
        return False

    def _fake_create(uid, data):
        create_calls.append((uid, dict(data)))
        return "m-created"

    monkeypatch.setattr(calendar_router.calendar_db, "update_meeting", _fake_update)
    monkeypatch.setattr(calendar_router.calendar_db, "create_meeting", _fake_create)

    start = datetime(2026, 10, 20, 10, 0, tzinfo=timezone.utc)
    end = start + timedelta(hours=1)
    req = calendar_router.StoreMeetingRequest(
        calendar_event_id="evt-1",
        calendar_source="ios_calendar",
        title="Sync",
        start_time=start,
        end_time=end,
    )
    resp = calendar_router.store_calendar_meeting(req, uid="owner-1")
    assert resp.meeting_id == "m-created"
    assert len(update_calls) == 1
    assert len(create_calls) == 1
    assert create_calls[0][0] == "owner-1"
    assert update_calls[0][0] == "owner-1"
    assert update_calls[0][1] == "m-1"
    assert create_calls[0][1] == update_calls[0][2]
    assert create_calls[0][1]["calendar_event_id"] == "evt-1"
    assert create_calls[0][1]["removed_at"] is None
    assert create_calls[0][1]["end_time"] == end


def test_store_update_success_does_not_create(monkeypatch):
    from datetime import datetime, timedelta, timezone

    import routers.calendar_meetings as calendar_router

    create_calls = []
    monkeypatch.setattr(calendar_router.calendar_db, "get_meeting_id_by_calendar_event", lambda *a: "m-1")
    monkeypatch.setattr(calendar_router.calendar_db, "update_meeting", lambda *a: True)
    monkeypatch.setattr(calendar_router.calendar_db, "create_meeting", lambda *a: create_calls.append(a) or "m-dup")

    start = datetime(2026, 10, 20, 10, 0, tzinfo=timezone.utc)
    end = start + timedelta(hours=1)
    req = calendar_router.StoreMeetingRequest(
        calendar_event_id="evt-1",
        calendar_source="ios_calendar",
        title="Sync",
        start_time=start,
        end_time=end,
    )
    resp = calendar_router.store_calendar_meeting(req, uid="owner-1")
    assert resp.meeting_id == "m-1"
    assert create_calls == []
