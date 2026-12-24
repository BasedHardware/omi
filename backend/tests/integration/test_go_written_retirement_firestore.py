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


def test_a_full_go_written_queue_drains_with_the_write_switch_off(client, monkeypatch):
    """Go keeps saving a conversation already in parts while the write switch is off, and each late
    line queues the part it replaces. Reclamation does not wait for the write switch, so a queue Go
    filled to its 128-part limit drains and the next retirement fits again."""
    from config.conversations_v3 import multipart_transcript_reclamation_enabled
    from database import transcript_multipart as tm
    from database import transcript_part_retirement as retirement
    from utils import encryption

    monkeypatch.delenv('CONVERSATIONS_V3_MULTIPART_WRITES', raising=False)
    monkeypatch.delenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', raising=False)
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_RECLAIM', 'on')
    assert multipart_transcript_reclamation_enabled()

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
    for encoded in data['parts_b64']:
        blob = base64.b64decode(encoded)
        parts.document(tm.part_id(blob)).set({'blob': blob})
    # The vector's retired part and the parts earlier late lines replaced: a full queue.
    retired = list(data['retired'])
    while len(retired) < retirement.MAX_QUEUED_PARTS:
        key = tm.part_id(f'replaced-{len(retired)}'.encode())
        parts.document(key).set({'blob': b'replaced'})
        retired.append(key)
    aged = datetime.now(timezone.utc) - retirement.GRACE - timedelta(minutes=1)
    marker_ref = parts.document(retirement.MARKER_ID)
    marker_ref.set({'parts': dict.fromkeys(retired, aged), retirement.DUE_FIELD: aged})

    removed = 0
    for _ in range(8):
        removed += retirement.sweep_due_parts(datetime.now(timezone.utc), firestore_client=client)
        if not marker_ref.get().exists:
            break
    assert removed == retirement.MAX_QUEUED_PARTS
    assert not marker_ref.get().exists
    live = set(manifest['parts'])
    assert {doc.id for doc in parts.list_documents() if doc.get().exists} == live

    @firestore.transactional
    def plan(tx):
        return retirement.plan_marker(tx, card, frozenset({tm.part_id(b'the next late line')}))

    assert plan(client.transaction()).new_parts == 1
