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
