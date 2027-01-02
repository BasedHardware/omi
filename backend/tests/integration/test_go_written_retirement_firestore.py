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
from unittest.mock import Mock
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import transcript_multipart as tm
from database import transcript_part_retirement as retirement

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
    # Both runs discover this marker. Let the dedicated run commit between the full
    # sweep's discovery and its marker transaction, then resume the stale run.
    now = datetime.now(timezone.utc)
    sweep_marker = retirement._sweep_marker
    removed = []

    def overlap(db, ref):
        monkeypatch.setattr(retirement, '_sweep_marker', sweep_marker)
        removed.append(retirement.sweep_due_parts(now, firestore_client=db, raise_on_error=True))
        return sweep_marker(db, ref)

    monkeypatch.setattr(retirement, '_sweep_marker', overlap)
    assert retirement.sweep_due_parts(now, firestore_client=client) == 0
    assert removed == [len(data['retired'])]

    remaining = {doc.id for doc in parts.list_documents() if doc.get().exists}
    assert remaining == live
    monkeypatch.setattr(tm, 'get_data_plane_firestore_client', lambda: client)
    parsed = tm.Manifest.parse(card.get().to_dict()['transcript_segments'])
    assert [segment for part in parsed.decode(owner) for segment in part] == data['segments']
    # Empty pass costs two document reads, one checkpoint and the minimum
    # charge for one empty query. Count both at the emulator RPC boundary.
    api = client._firestore_api
    get, query = Mock(wraps=api.batch_get_documents), Mock(wraps=api.run_query)
    monkeypatch.setattr(api, 'batch_get_documents', get)
    monkeypatch.setattr(api, 'run_query', query)
    assert retirement.sweep_due_parts(now, firestore_client=client, raise_on_error=True) == 0
    assert sum(len(call.kwargs['request']['documents']) for call in get.call_args_list) + query.call_count == 2
    query.assert_called_once()


@pytest.mark.parametrize('stage', ['discovery', 'marker'])
def test_only_dedicated_sweep_reports_unconfirmed_firestore_work(client, monkeypatch, stage):
    now = datetime.now(timezone.utc)
    if stage == 'discovery':
        monkeypatch.setattr(client._firestore_api, 'run_query', Mock(side_effect=ServiceUnavailable('discovery')))
    else:
        marker = client.document(f'users/test/conversations/card/{tm.COLLECTION}/{retirement.MARKER_ID}')
        marker.set({retirement.DUE_FIELD: now - retirement.GRACE})
        monkeypatch.setattr(retirement, '_sweep_marker', Mock(side_effect=ServiceUnavailable('marker')))
    assert retirement.sweep_due_parts(now, firestore_client=client) == 0
    with pytest.raises((ServiceUnavailable, RuntimeError)):
        retirement.sweep_due_parts(now, firestore_client=client, raise_on_error=True)


def test_resetting_an_invalid_cursor_does_not_count_as_a_clean_pass(client):
    checkpoint = client.collection(retirement.CHECKPOINT_COLLECTION).document(retirement.CHECKPOINT_ID)
    checkpoint.set({'due_at': 'invalid'})
    with pytest.raises(RuntimeError, match='checkpoint'):
        retirement.sweep_due_parts(datetime.now(timezone.utc), firestore_client=client, raise_on_error=True)
    assert checkpoint.get().to_dict() == {}


def test_a_full_go_written_queue_drains_with_the_write_switch_off(client, monkeypatch):
    """Go keeps saving a conversation already in parts while the write switch is off, and each late
    line queues the part it replaces. Reclamation does not wait for the write switch, so a queue Go
    filled to its 128-part limit drains and the next retirement fits again."""
    from config.conversations_v3 import multipart_transcript_reclamation_enabled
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
