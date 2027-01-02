"""Unit tests for feedback database input validation, client injection, and error propagation."""

import importlib
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from tests.unit.memory_import_isolation import (
    install_database_client_stub,
    restore_sys_modules,
    snapshot_sys_modules,
)


@pytest.fixture(scope="module")
def feedback_db():
    prev_secret = os.environ.get("ENCRYPTION_SECRET")
    os.environ.setdefault(
        "ENCRYPTION_SECRET",
        "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
    )
    saved = snapshot_sys_modules(("database._client", "database.feedback"))
    try:
        install_database_client_stub()
        sys.modules.pop("database.feedback", None)
        module = importlib.import_module("database.feedback")
        yield module
    finally:
        restore_sys_modules(saved)
        if prev_secret is None:
            os.environ.pop("ENCRYPTION_SECRET", None)
        else:
            os.environ["ENCRYPTION_SECRET"] = prev_secret


def test_get_feedback_event_empty_or_whitespace_returns_none(feedback_db):
    assert feedback_db.get_feedback_event("") is None
    assert feedback_db.get_feedback_event("   ") is None
    assert feedback_db.get_feedback_event(None) is None


def test_get_feedback_event_client_injection_propagates_errors(feedback_db):
    client_mock = MagicMock()
    doc_mock = MagicMock()
    doc_mock.get.side_effect = RuntimeError("Firestore unavailable")
    col_mock = MagicMock()
    col_mock.document.return_value = doc_mock
    client_mock.collection.return_value = col_mock

    with pytest.raises(RuntimeError, match="Firestore unavailable"):
        feedback_db.get_feedback_event("evt-123", firestore_client=client_mock)
    client_mock.collection.assert_called_once_with(feedback_db.FEEDBACK_EVENTS_COLLECTION)
    col_mock.document.assert_called_once_with("evt-123")


def test_get_report_empty_returns_none(feedback_db):
    assert feedback_db.get_report("") is None
    assert feedback_db.get_report("   ") is None
    assert feedback_db.get_report(None) is None


def test_get_report_client_injection_propagates_errors(feedback_db):
    client_mock = MagicMock()
    doc_mock = MagicMock()
    doc_mock.get.side_effect = RuntimeError("Connection timed out")
    col_mock = MagicMock()
    col_mock.document.return_value = doc_mock
    client_mock.collection.return_value = col_mock

    with pytest.raises(RuntimeError, match="Connection timed out"):
        feedback_db.get_report("2026-10-17", firestore_client=client_mock)
    client_mock.collection.assert_called_once_with(feedback_db.FEEDBACK_REPORTS_COLLECTION)
    col_mock.document.assert_called_once_with("2026-10-17")


def test_list_negative_events_propagates_stream_error(feedback_db, monkeypatch):
    client_mock = MagicMock()
    query_mock = MagicMock()
    query_mock.order_by.return_value = query_mock
    query_mock.limit.return_value = query_mock
    query_mock.stream.side_effect = RuntimeError("Missing Firestore index")

    monkeypatch.setattr(feedback_db, "get_firestore_client", lambda: client_mock)
    import types

    fake_spec = types.SimpleNamespace(build=lambda *args, **kwargs: query_mock)
    monkeypatch.setattr(feedback_db, "NEGATIVE_FEEDBACK_EVENTS_QUERY", fake_spec)

    start = datetime(2026, 10, 1, tzinfo=timezone.utc)
    end = datetime(2026, 10, 2, tzinfo=timezone.utc)
    with pytest.raises(RuntimeError, match="Missing Firestore index"):
        feedback_db.list_negative_events(start, end)
    query_mock.stream.assert_called_once()
