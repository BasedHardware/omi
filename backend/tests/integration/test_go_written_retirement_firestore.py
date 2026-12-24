"""Python's retirement sweep drains a marker the Go session writer staged.

The vector is backend-go/internal/platform/transcriptparts/testdata/go_written_retirement.json,
written by TestGoWrittenRetirementVector (TRANSCRIPTPARTS_WRITE_VECTORS=1): the parent after a
late line replaced a sealed part, every part blob Go wrote, and the marker exactly as Go stages
it, with SERVER_TIMESTAMP where Firestore fills in the commit time.
"""

import base64
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

VECTOR = (
    Path(__file__).resolve().parents[3]
    / 'backend-go/internal/platform/transcriptparts/testdata/go_written_retirement.json'
)


def _unwire(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {'bytes_b64'}:
            return base64.b64decode(value['bytes_b64'])
        return {key: _unwire(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_unwire(item) for item in value]
    return value


@pytest.fixture
def client():
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('requires a loopback Firestore emulator')
    client = firestore.Client(project=f'demo-go-retire-{uuid4().hex[:8]}', credentials=AnonymousCredentials())
    try:
        yield client
    finally:
        client.close()


def test_sweep_drains_a_go_written_marker_and_keeps_every_live_part(client, monkeypatch):
    from database import transcript_multipart as tm
    from database import transcript_part_retirement as retirement
    from utils import encryption

    data = json.loads(VECTOR.read_text())
    monkeypatch.setattr(encryption, 'ENCRYPTION_SECRET', data['secret'].encode())
    monkeypatch.setattr(encryption, '_DERIVED_KEY_CACHE', {})
    owner, cid = data['owner'], data['conversation_id']
    manifest = _unwire(data['manifest'])
    card = client.collection('users').document(owner).collection('conversations').document(cid)
    parts = card.collection(tm.COLLECTION)

    card.set(
        {
            'id': cid,
            'transcript_segments': manifest,
            'transcript_parts_present': True,
            retirement.TRACKED_FIELD: data['tracked'],
        }
    )
    blobs = [base64.b64decode(encoded) for encoded in data['parts_b64']]
    for blob in blobs:
        parts.document(tm.part_id(blob)).set({'blob': blob})
    # Go stages the marker with server timestamps. Write it as stored, then age it past the
    # grace period the way time would.
    marker = {
        key: firestore.SERVER_TIMESTAMP if value == 'SERVER_TIMESTAMP' else value
        for key, value in data['marker'].items()
    }
    marker['parts'] = dict.fromkeys(data['marker']['parts'], firestore.SERVER_TIMESTAMP)
    marker_ref = parts.document(retirement.MARKER_ID)
    marker_ref.set(marker)
    stored = marker_ref.get().to_dict()
    assert set(stored['parts']) == set(data['retired'])
    assert isinstance(stored[retirement.DUE_FIELD], datetime)
    aged = stored[retirement.DUE_FIELD] - retirement.GRACE - timedelta(minutes=1)
    marker_ref.set({'parts': dict.fromkeys(stored['parts'], aged), retirement.DUE_FIELD: aged})

    live = set(manifest['parts'])
    assert not live & set(data['retired'])
    assert retirement.sweep_due_parts(datetime.now(timezone.utc), firestore_client=client) == len(data['retired'])

    remaining = {doc.id for doc in parts.list_documents() if doc.get().exists}
    assert remaining == live
    monkeypatch.setattr(tm, 'get_data_plane_firestore_client', lambda: client)
    parsed = tm.Manifest.parse(card.get().to_dict()['transcript_segments'])
    assert [segment for part in parsed.decode(owner) for segment in part] == data['segments']
    # A second sweep has nothing left to delete.
    assert retirement.sweep_due_parts(datetime.now(timezone.utc), firestore_client=client) == 0
