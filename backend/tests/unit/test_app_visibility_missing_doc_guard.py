"""Visibility changes preserve the app's document identity and subcollections.

The old republish path read a snapshot, deleted it and recreated another id.
The current production helper updates in place, so a missing document must not
be resurrected. Import the real module and inject only its lazy database seam:
replacing Firestore/packages in sys.modules hid dependencies and broke collection
when MCP callback transactions added another SDK import.
"""

import pytest

from database import apps
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore


def test_missing_private_doc_is_not_recreated(monkeypatch):
    db = StrictFirestore()
    monkeypatch.setattr(apps, 'get_firestore_client', lambda: db)
    with pytest.raises(ValueError, match='Missing app'):
        apps.update_app_visibility_in_db('plug-private', private=False)
    assert not db.rows
