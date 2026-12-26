"""Hermetic unit tests for support database client injection, sanitization, and audit resilience."""

import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock
import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
sys.path.insert(0, str(BACKEND_DIR))
from tests.unit.memory_import_isolation import install_database_client_stub

install_database_client_stub()

import database.support as support_db


def test_get_support_access_success_and_missing():
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = {"role": "support_admin", "level": 2}
    mock_client = MagicMock()
    mock_client.collection.return_value.document.return_value.get.return_value = mock_doc

    # Valid UID -> returns dict
    res = support_db.get_support_access("admin-1", firestore_client=mock_client)
    assert res == {"role": "support_admin", "level": 2}

    # Empty UID -> returns None immediately
    assert support_db.get_support_access("", firestore_client=mock_client) is None
    assert support_db.get_support_access("   ", firestore_client=mock_client) is None

    # Missing doc -> returns None
    mock_doc_missing = MagicMock()
    mock_doc_missing.exists = False
    mock_client.collection.return_value.document.return_value.get.return_value = mock_doc_missing
    assert support_db.get_support_access("user-non-support", firestore_client=mock_client) is None


def test_get_support_access_strips_uid_and_handles_none():
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = {"role": "support_admin"}
    mock_client = MagicMock()
    mock_client.collection.return_value.document.return_value.get.return_value = mock_doc

    res = support_db.get_support_access("  admin-1  ", firestore_client=mock_client)
    assert res == {"role": "support_admin"}
    mock_client.collection.assert_called_with("supportData")
    mock_client.collection.return_value.document.assert_called_with("admin-1")

    assert support_db.get_support_access(None, firestore_client=mock_client) is None
    assert support_db.get_support_activity(None, firestore_client=mock_client) == {}


def test_get_support_access_firestore_exception_propagates():
    mock_client = MagicMock()
    mock_client.collection.side_effect = RuntimeError("Firestore unavailable")

    with pytest.raises(RuntimeError, match="Firestore unavailable"):
        support_db.get_support_access("admin-1", firestore_client=mock_client)


@pytest.mark.parametrize(
    "actor_uid,email",
    [("", "test@example.com"), ("   ", "test@example.com"), (None, "test@example.com"), ("admin-1", ""), ("admin-1", None)],
)
def test_write_support_audit_rejects_empty_actor_or_email(actor_uid, email):
    mock_client = MagicMock()
    with pytest.raises(ValueError, match="actor_uid and email are required"):
        support_db.write_support_audit(
            actor_uid=actor_uid,
            action="lookup",
            target_uid="user-2",
            email=email,
            firestore_client=mock_client,
        )
    mock_client.collection.assert_not_called()


def test_get_support_activity(caplog):
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = {"last_active_at": 1700000000, "last_active_platform": "macos"}
    mock_client = MagicMock()
    mock_client.collection.return_value.document.return_value.get.return_value = mock_doc

    act = support_db.get_support_activity("target-123", firestore_client=mock_client)
    assert act["last_active_platform"] == "macos"

    # Empty UID -> returns {}
    assert support_db.get_support_activity("", firestore_client=mock_client) == {}

    # Exception fails safe without leaking exception message
    mock_client.collection.return_value.document.return_value.get.side_effect = RuntimeError("Secret token leak")
    with caplog.at_level(logging.WARNING):
        assert support_db.get_support_activity("target-123", firestore_client=mock_client) == {}
    assert "Secret token leak" not in caplog.text
    assert "Failed to fetch support activity for target-123: RuntimeError" in caplog.text


def test_write_support_audit_trace_and_lookup():
    mock_client = MagicMock()
    mock_doc = MagicMock()
    mock_client.collection.return_value.document.return_value = mock_doc

    # Action lookup
    support_db.write_support_audit(
        actor_uid="admin-1",
        action="lookup",
        target_uid="user-2",
        email="test@example.com",
        firestore_client=mock_client,
    )
    mock_doc.set.assert_called_once()
    payload = mock_doc.set.call_args[0][0]
    assert payload["actor_uid"] == "admin-1"
    assert payload["action"] == "lookup"
    assert payload["target_uid"] == "user-2"
    assert "email_sha256" in payload

    # Action trace
    t0 = datetime(2026, 10, 1, tzinfo=timezone.utc)
    t1 = datetime(2026, 10, 17, tzinfo=timezone.utc)
    mock_doc.reset_mock()
    support_db.write_support_audit(
        actor_uid="admin-1",
        action="trace",
        target_uid="user-2",
        email="test@example.com",
        window_from=t0,
        window_to=t1,
        firestore_client=mock_client,
    )
    payload_trace = mock_doc.set.call_args[0][0]
    assert payload_trace["action"] == "trace"
    assert payload_trace["window_from"] == t0
    assert payload_trace["window_to"] == t1


def test_write_support_audit_exception_raises(caplog):
    mock_client = MagicMock()
    mock_client.collection.side_effect = Exception("Sensitive Outage Details")
    with caplog.at_level(logging.WARNING):
        with pytest.raises(Exception, match="Sensitive Outage Details"):
            support_db.write_support_audit(
                actor_uid="admin-1",
                action="lookup",
                target_uid="user-2",
                email="test@example.com",
                firestore_client=mock_client,
            )
    assert "Sensitive Outage Details" not in caplog.text
    assert "Failed to persist support audit for actor admin-1 target user-2: Exception" in caplog.text
