"""Hermetic unit tests for announcements database resilience and client injection."""

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

from tests.unit.memory_import_isolation import install_database_client_stub

install_database_client_stub()

import database.announcements as announcements_db


def test_get_dismissed_announcement_ids():
    mock_client = MagicMock()
    doc1 = MagicMock()
    doc1.id = "ann-1"
    doc2 = MagicMock()
    doc2.id = "ann-2"
    mock_client.collection.return_value.document.return_value.collection.return_value.stream.return_value = [
        doc1,
        doc2,
    ]

    ids = announcements_db.get_dismissed_announcement_ids("uid-1", firestore_client=mock_client)
    assert ids == {"ann-1", "ann-2"}


def test_get_dismissed_announcement_ids_empty_uid():
    mock_client = MagicMock()
    ids = announcements_db.get_dismissed_announcement_ids("   ", firestore_client=mock_client)
    assert ids == set()


def test_get_pending_announcements_with_injected_client():
    mock_client = MagicMock()
    # Mock stream for active announcements
    mock_client.collection.return_value.where.return_value.where.return_value.stream.return_value = []
    # Mock stream for dismissed announcements
    mock_client.collection.return_value.document.return_value.collection.return_value.stream.return_value = []

    res = announcements_db.get_pending_announcements(
        "uid-1", "1.0.0", "ios", "app_launch", firestore_client=mock_client
    )
    assert res == []
