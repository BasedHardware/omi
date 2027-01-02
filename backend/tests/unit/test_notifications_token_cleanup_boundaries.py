"""Hermetic unit tests for notification token sanitization, bulk cleanup, and batch safety."""

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

sys.path.insert(0, str(BACKEND_DIR))
from tests.unit.memory_import_isolation import install_database_client_stub

install_database_client_stub()

import database.notifications as notifications_db


def test_remove_invalid_token_resilience():
    fake_client = MagicMock()
    doc = MagicMock()
    query = fake_client.collection_group.return_value.where.return_value.limit.return_value
    query.stream.return_value = [doc]

    with patch.object(notifications_db, "db", fake_client):
        # Valid token
        notifications_db.remove_invalid_token("  valid-token  ")
        fake_client.collection_group.assert_called_with("fcm_tokens")
        doc.reference.delete.assert_called_once()

        # Empty, whitespace, or invalid tokens return early
        fake_client.reset_mock()
        notifications_db.remove_invalid_token("")
        notifications_db.remove_invalid_token("   ")
        notifications_db.remove_invalid_token(None)
        fake_client.collection_group.assert_not_called()


def test_remove_bulk_tokens_deduplication_and_batch_commit():
    fake_client = MagicMock()
    batch = MagicMock()
    fake_client.batch.return_value = batch

    doc1 = MagicMock()
    doc1.id = "ios_1"
    doc1.to_dict.return_value = {"token": "token-1"}
    doc2 = MagicMock()
    doc2.id = "android_2"
    doc2.to_dict.return_value = {"token": "token-2"}
    query = fake_client.collection_group.return_value.where.return_value
    query.stream.return_value = [doc1, doc2]

    with patch.object(notifications_db, "db", fake_client):
        refused = {
            "token-1": "NOT_FOUND",
            " token-1 ": "NOT_FOUND",
            "token-2": "INVALID_REGISTRATION_TOKEN",
            "": "X",
            "   ": "X",
        }
        removed = notifications_db.remove_bulk_tokens(refused)

        assert removed == 2
        fake_client.collection_group.assert_called_with("fcm_tokens")
        assert batch.delete.call_count == 2
        batch.commit.assert_called_once()


def test_remove_bulk_tokens_empty_returns_zero_and_commit_failure_counts_zero():
    fake_client = MagicMock()
    batch = MagicMock()
    batch.commit.side_effect = RuntimeError("commit failed")
    fake_client.batch.return_value = batch

    doc1 = MagicMock()
    doc1.id = "ios_1"
    doc1.to_dict.return_value = {"token": "abc"}
    query = fake_client.collection_group.return_value.where.return_value
    query.stream.return_value = [doc1]

    with patch.object(notifications_db, "db", fake_client):
        assert notifications_db.remove_bulk_tokens({"": "X", "  ": "Y"}) == 0
        assert notifications_db.remove_bulk_tokens({" abc": "NOT_FOUND"}) == 0


def test_remove_invalid_token_already_absent_returns_true():
    fake_client = MagicMock()
    query = fake_client.collection_group.return_value.where.return_value.limit.return_value
    query.stream.return_value = []

    with patch.object(notifications_db, "db", fake_client):
        assert notifications_db.remove_invalid_token("raw-absent-token") is True


def test_remove_invalid_token_delete_failure_returns_false_and_redacts_token(caplog):
    import logging

    fake_client = MagicMock()
    doc = MagicMock()
    doc.reference.delete.side_effect = RuntimeError("Delete failed for secret-raw-token")
    query = fake_client.collection_group.return_value.where.return_value.limit.return_value
    query.stream.return_value = [doc]

    with patch.object(notifications_db, "db", fake_client):
        with caplog.at_level(logging.WARNING):
            assert notifications_db.remove_invalid_token("secret-raw-token") is False
        assert "secret-raw-token" not in caplog.text
        assert "Failed to delete token reference: RuntimeError" in caplog.text


def test_token_removal_exception_logging_safe(caplog):
    import logging

    fake_client = MagicMock()
    fake_client.collection_group.side_effect = Exception("Sensitive internal Firestore trace 10.0.0.1")

    with patch.object(notifications_db, "db", fake_client):
        with caplog.at_level(logging.WARNING):
            assert notifications_db.remove_invalid_token("secret-query-token") is False
        assert "Sensitive internal Firestore trace 10.0.0.1" not in caplog.text
        assert "secret-query-token" not in caplog.text
        assert "Failed to query invalid token: Exception" in caplog.text
