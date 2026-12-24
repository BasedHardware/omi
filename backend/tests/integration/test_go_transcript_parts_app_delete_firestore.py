"""The app's delete leaves nothing of a long Go transcript on the Firestore emulator (SCA-2520).

The real DELETE route and eraser run against bytes the Go session writer stored: live transcript
parts, parts replaced since and the retirement marker. With GO_PARTS=project,uid,cid,cid it runs on
two conversations that a Go test has just written to the same emulator.
"""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import _client, transcript_multipart
from tests.integration.test_conversation_batch_purge_emulator import plane, route  # noqa: F401

pytestmark = pytest.mark.integration
VECTORS = Path(__file__).resolve().parents[3] / 'backend-go/internal/platform/transcriptparts/testdata'


def below(ref):
    """Every document stored under ref, also when ref itself is gone."""
    return [doc for sub in ref.collections() for doc in sub.list_documents()]


def seed(plane, cid):
    vector = json.loads((VECTORS / 'go_written_vectors.json').read_text())
    ref = plane.client.document(f'users/{plane.uid}/conversations/{cid}')
    keys = vector['manifest']['parts']
    ref.set(
        {
            'id': cid,
            'status': 'completed',
            'sync_batch_session_id': 'session',
            'transcript_segments': {'format': transcript_multipart.FORMAT, 'parts': keys},
            'transcript_parts_present': True,
        }
    )
    parts = ref.collection(transcript_multipart.COLLECTION)
    for key in [*keys, 'f' * 64]:
        parts.document(key).set({'blob': b'words'})
    parts.document('_retirement').set({'parts': {'f' * 64: 1}})
    return ref


@pytest.mark.parametrize('cascade', [False, True])
def test_app_delete_leaves_no_go_transcript_part(plane, route, monkeypatch, cascade):  # noqa: F811
    if os.getenv('GO_PARTS'):
        project, plane.uid, *cids = os.environ['GO_PARTS'].split(',')
        plane.client = firestore.Client(project=project, credentials=AnonymousCredentials())
        monkeypatch.setattr(_client, '_firestore_client', plane.client)
        monkeypatch.setattr(_client, '_data_plane_firestore_client', plane.client)
        cid = cids[cascade]
        ref = plane.client.document(f'users/{plane.uid}/conversations/{cid}')
    else:
        cid = 'long'
        ref = seed(plane, cid)
    other = seed(plane, 'other')
    before = [doc.id for doc in below(ref)]
    assert ref.get().exists and '_retirement' in before and len(before) > 2
    print(f'GO_PARTS before cascade={cascade} parent=1 parts={len(before) - 1} marker=1')

    answer = TestClient(route.app).delete(f'/v1/conversations/{cid}', params={'cascade': cascade})

    assert answer.status_code == 204 and answer.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    assert not ref.get().exists and below(ref) == []
    assert plane.client.document(f'users/{plane.uid}/deleted_conversations/{cid}').get().exists
    assert other.get().exists and len(below(other)) > 2
    print(f'GO_PARTS after cascade={cascade} parent={int(ref.get().exists)} children={len(below(ref))}')
