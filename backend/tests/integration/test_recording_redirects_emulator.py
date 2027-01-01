"""Recording cleanup after an interruption, using local files and loopback Firestore."""

from unittest.mock import Mock

import pytest

from database import recording_purge_proof as release_proof

from database import session_audio_purge_jobs as jobs
from database._client import get_firestore_client
from tests.integration.test_merged_original_proof_emulator import merged, world  # noqa: F401
from utils.conversations.v3 import metrics, service
from utils.other import storage

pytestmark = pytest.mark.integration


def _source(w):
    root = w.documents.document('r')
    row = dict(status='completed', recording=True)
    root.set(dict(row, id='r', claims=[], v3_audio_purge_pending=True, sync_merged_from=['go', 'mid']))
    w.documents.document('go').set(dict(row, deleted=True, sync_merged_into='mid', sync_batch_session_id='go'))
    w.documents.document('mid').set(dict(row, deleted=True, sync_merged_into='r', sync_merged_from=['go']))
    blob = w.bucket.blob(f'chunks/{w.uid}/go/1790000000.000.opus')
    blob.upload_from_string(b'audio')
    return root, blob


def test_absent_intermediate_redirects_to_a_living_conversation(merged, monkeypatch):
    monkeypatch.setattr(service.batch_go_privacy, 'close_conversation', lambda *_: True)
    _, blob = _source(merged)
    with monkeypatch.context() as patch:
        patch.setattr(storage, 'delete_conversation_chunks', Mock(side_effect=InterruptedError))
        with pytest.raises(InterruptedError):
            service.purge_audio(merged.uid, 'r')
    client = get_firestore_client()
    merged.documents.document('mid').delete()
    client.document(f'users/{merged.uid}/deleted_conversations/mid').set(
        {'sync_merged_into': 'c', 'kept_by_merge': True}, merge=True
    )
    merged.documents.document('c').update({'sync_merged_from': ['mid']})
    service.purge_audio(merged.uid, 'r')
    assert blob.exists()
    assert not jobs._erasable(client, merged.uid, 'go', 'r')


@pytest.mark.parametrize('blocked', ['root', 'source'])
def test_counts_one_blocked_purge_per_attempt(merged, monkeypatch, blocked):
    monkeypatch.setattr(service.batch_go_privacy, 'close_conversation', lambda *_: True)
    root, blob = _source(merged)
    if blocked == 'root':
        root.update({'sync_merged_into': 'c'})
    else:
        merged.documents.document('c').update({'sync_merged_from': ['go']})
    counter = metrics.AUDIO_PURGES.labels('blocked')
    before = counter._value.get()
    service.purge_audio(merged.uid, 'r')
    assert blob.exists() and root.get().get('v3_audio_purge_retry_after') > jobs._now()
    assert counter._value.get() == before + 1


@pytest.mark.parametrize('row_target, mark_target', [('r', 'c'), ('c', 'r'), (None, 'r')])
def test_source_redirects_after_a_restart(merged, monkeypatch, row_target, mark_target):
    monkeypatch.setattr(service.batch_go_privacy, 'close_conversation', lambda *_: True)
    _, blob = _source(merged)
    with monkeypatch.context() as patch:
        patch.setattr(storage, 'delete_conversation_chunks', Mock(side_effect=InterruptedError))
        with pytest.raises(InterruptedError):
            service.purge_audio(merged.uid, 'r')
    client = get_firestore_client()
    marks = client.collection(f'users/{merged.uid}/deleted_conversations')
    if row_target is None:
        merged.documents.document('go').delete()
    else:
        merged.documents.document('mid').delete()
        marks.document('mid').set({'sync_merged_into': row_target, 'kept_by_merge': True}, merge=True)
    marks.document('go').set({'sync_merged_into': mark_target, 'kept_by_merge': True}, merge=True)
    service.purge_audio(merged.uid, 'r')
    assert blob.exists() == (row_target is not None)
    if row_target is not None:
        assert not jobs._erasable(client, merged.uid, 'go', 'r')


def test_controlled_proof_excludes_go_and_redirect_fanout(merged):
    get_firestore_client().collection('users').document(merged.uid).set({'deleted': False}, merge=True)
    root, blob = _source(merged)
    with pytest.raises(release_proof.Refused, match='fanout'):
        release_proof.precheck(get_firestore_client(), merged.uid, 'r')
    assert blob.exists() and root.get().get('v3_audio_purge_pending')
