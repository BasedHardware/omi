"""Compatibility coverage for both account JSON formats, using the production account iterator."""

import json
from datetime import datetime, timezone

import pytest

from database import conversations
from services.users import data_export
from tests.unit.test_data_export_cursor_pagination import _Firestore
from tests.unit.test_pre_pairing_quarantine_export import _doc, export_env


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize(
    'patch,listed,complete',
    [
        ({}, True, True),
        ({'owner_uid': None}, True, True),
        ({'owner_uid': ''}, True, True),
        ({'owner_uid': 'owner-synth'}, True, True),
        ({'owner_uid': 'other'}, False, True),
        ({'uid': 'other'}, False, True),
        ({'owner_uid': ['malformed']}, True, True),
        ({'status': 'processing'}, True, True),
        ({'v3_pending': True}, False, False),
        ({'v3_pending': True, 'owner_uid': 'other'}, False, False),
        ({'sync_processing_hold': {'held': True}}, True, True),
        ({'sync_processing_hold': {'held': False}}, True, True),
        ({'sync_processing_hold': {}}, True, True),
        ({'sync_bridge_pending': {'expires_at': 4102444800}}, True, True),
        ({'sync_bridge_pending': {'expires_at': 1}}, True, True),
        ({'owner_check': 'pending'}, True, True),
        ({'claims': 'malformed'}, True, True),
        ({'claims': [{}]}, True, True),
        ({'claims': [{'conversation_id': 'other/path'}]}, True, True),
        ({'hidden': True}, False, True),
        ({'suppressed': True}, False, True),
        ({'pairing_pending': True}, True, True),
        ({'pre_pairing_quarantined': True, 'pre_pairing_quarantine_hold': True}, False, True),
        ({'deleted': True}, False, True),
        ({'v3_audio_erased': True}, False, True),
        ({'v3_audio_purge_pending': True}, True, True),
    ],
)
def test_account_export_preserves_existing_completion(export_env, monkeypatch, stream, patch, listed, complete):
    now = datetime(2026, 12, 23, tzinfo=timezone.utc)
    iterate = conversations.iter_all_conversations
    export_env(now, {}, [])
    db = _Firestore(2)
    for doc in db.query.docs:
        doc.fields.update(_doc(doc.id, started_at=now, quarantined=False))
    db.query.docs[1].fields.update(patch)
    monkeypatch.setattr(conversations, 'db', db)
    monkeypatch.setattr(conversations, 'iter_all_conversations', iterate)
    monkeypatch.setattr(conversations, 'export_deleted_ids', lambda uid, ids: set())
    reader = data_export.iter_user_data_export_streaming if stream else data_export.iter_user_data_export
    payload = json.loads(''.join(reader('owner-synth')))
    assert [row['id'] for row in payload['conversations']] == (['doc-0', 'doc-1'] if listed else ['doc-0'])
    if stream or not complete:
        assert payload['export_complete'] is complete
    else:
        assert 'export_complete' not in payload
