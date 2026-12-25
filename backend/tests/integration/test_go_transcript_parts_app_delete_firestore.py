"""The app's deletes leave nothing of a long Go transcript on the Firestore emulator (SCA-2520).

The real DELETE route, both erasers (one conversation and the whole account) run on a conversation seeded in the layout the Go session writer
stores: live transcript parts, a part replaced since and the retirement marker.
"""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from database import transcript_multipart
from tests.integration.test_conversation_batch_purge_emulator import plane, route  # noqa: F401

pytestmark = pytest.mark.integration
KEYS = ['a' * 64, 'b' * 64]


def below(ref):
    """Every document stored under ref, also when ref itself is gone."""
    return [doc for sub in ref.collections() for doc in sub.list_documents()]


def seed(plane, cid):
    ref = plane.client.document(f'users/{plane.uid}/conversations/{cid}')
    ref.set(
        {
            'id': cid,
            'status': 'completed',
            'sync_batch_session_id': 'session',
            'transcript_segments': {'format': transcript_multipart.FORMAT, 'parts': KEYS},
            'transcript_parts_present': True,
        }
    )
    parts = ref.collection(transcript_multipart.COLLECTION)
    for key in [*KEYS, 'f' * 64]:
        parts.document(key).set({'blob': b'words'})
    parts.document('_retirement').set({'parts': {'f' * 64: 1}})
    return ref


@pytest.mark.parametrize('cascade', [False, True])
def test_app_delete_leaves_no_go_transcript_part(plane, route, cascade):  # noqa: F811
    cid = 'long'
    ref = seed(plane, cid)
    other = seed(plane, 'other')
    before = [doc.id for doc in below(ref)]
    assert ref.get().exists and '_retirement' in before and len(before) == 4

    answer = TestClient(route.app).delete(f'/v1/conversations/{cid}', params={'cascade': cascade})

    assert answer.status_code == 204 and answer.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    assert not ref.get().exists and below(ref) == []
    assert plane.client.document(f'users/{plane.uid}/deleted_conversations/{cid}').get().exists
    assert other.get().exists and len(below(other)) > 2


def test_account_delete_leaves_no_go_transcript_part(plane, monkeypatch, tmp_path):  # noqa: F811
    import fakeredis

    from database import redis_db, users
    from utils.other import local_storage, storage

    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis())
    # The account eraser also clears the pendant journal, and a real storage client looks for a login on the network.
    bucket = local_storage.LocalStorageClient(tmp_path).bucket('demo-private')
    monkeypatch.setattr(storage, 'get_private_cloud_sync_bucket', lambda: bucket)
    kept, missing = seed(plane, 'kept'), seed(plane, 'missing')
    missing.delete()  # Firestore keeps the parts when only their conversation is deleted.
    stranger = SimpleNamespace(client=plane.client, uid='synthetic-other-account')
    other = seed(stranger, 'kept')
    assert len(below(kept)) == len(below(missing)) == 4

    assert users.delete_user_data(plane.uid)['status'] == 'ok'

    assert below(kept) == below(missing) == []
    assert list(plane.client.document(f'users/{plane.uid}').collections()) == []
    assert not [
        doc
        for doc in plane.client.collection_group(transcript_multipart.COLLECTION).stream()
        if plane.uid in doc.reference.path
    ]
    assert other.get().exists and len(below(other)) == 4
