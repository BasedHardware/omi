"""Merge and owner erasure through the admitted jobs, using local storage."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from google.cloud.firestore_v1.base_query import FieldFilter

from database import conversation_batch_purge_jobs as queue, conversation_tombstones, kept_originals
from database import session_audio_purge_jobs as jobs
from database._client import get_firestore_client
from routers.conversations import erase_accepted_conversation
from tests.integration.test_merge_own_audio_firestore import FIRST_ERASE_STEPS, world  # noqa: F401
from utils import cloud_tasks
from utils.other import storage
from utils.other.local_storage import LocalBlob
from database import archive_links

pytestmark = pytest.mark.integration


@pytest.fixture
def merged(world, monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', 'true')
    monkeypatch.setattr(LocalBlob, 'time_created', archive_links.FIRST_CREATION, raising=False)
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', 'true')
    monkeypatch.setattr(cloud_tasks, 'enqueue_listen_finalization_job', lambda *a, **k: None)
    for step in FIRST_ERASE_STEPS:
        monkeypatch.setattr(step, lambda *a: None)
    for index, cid in enumerate('abcd'):
        world.ordinary(cid, (index * 300, 10, index + 1))
    world.seed()
    return world


def put(world, *names):
    blob = world.bucket.blob(f'raw-sync/{world.uid}/{names[0]}.opus')
    blob.metadata = {'final_conversation_ids': json.dumps(names)}
    blob.upload_from_string(b'synthetic')
    return blob


def delete(world, target):
    client = get_firestore_client()
    conversation_tombstones.accept_deletion(world.uid, target, expected_exists=True, voice_samples_too=True)
    job = queue.erasure_job_ref(client, world.uid, target)
    generation = int(job.get().to_dict().get('generation') or 0)
    assert queue.run_erasure_job(job.id, generation, erase=erase_accepted_conversation) == 'erased'


def expire(world):
    merges = get_firestore_client().collection('conversation_finalization_jobs')
    for snapshot in merges.where(filter=FieldFilter('uid', '==', world.uid)).stream():
        snapshot.reference.delete()


@pytest.mark.parametrize('later', ['', 'c', 'cd'])
@pytest.mark.parametrize('expired', [False, True])
def test_the_owner_deletes_the_merge_result(merged, later, expired):
    originals = [put(merged, 'a', 'b'), put(merged, 'b')]
    target = merged.merge('a', 'b')
    for cid in later:
        target = merged.merge(target, cid)
    if expired:
        expire(merged)
    storage.delete_privacy_conversation_audio(merged.uid, 'unrelated', owner_delete=True)
    assert all(blob.exists() for blob in originals)
    delete(merged, target)
    assert not any(blob.exists() for blob in originals)
    assert not jobs.shared_originals(merged.uid)


@pytest.mark.parametrize('case', ['missing', 'undone', 'loop', 'retry', 'concurrent'])
def test_an_intermediate_merge_without_its_own_upload(merged, case):
    blob = put(merged, 'a')
    middle = merged.merge('a', 'b')
    target = merged.merge(middle, 'c')
    client = get_firestore_client()
    ref = jobs.originals_ref(client, merged.uid, 'a')
    expire(merged)
    before = ref.get().to_dict()
    assert before['original_steps'] == {middle: target}
    if case == 'missing':
        ref.update({'original_steps': {}})
    elif case == 'undone':
        client.collection('conversation_finalization_jobs').document().set(
            dict(
                uid=merged.uid,
                kind='conversation_merge',
                status='completed',
                phase='rolled_back',
                conversation_ids=[middle],
                merge_target_id=target,
            )
        )
    elif case == 'loop':
        ref.update({'original_steps': {middle: 'a'}})
    elif case == 'retry':
        kept_originals.forward(merged.uid, middle, target, lambda: ['a', 'absent'])
        assert ref.get().to_dict() == before
        assert not jobs.originals_ref(client, merged.uid, 'absent').get().exists
    else:
        ref.update({'original_steps': {}})
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(
                pool.map(
                    lambda dest: kept_originals.forward(merged.uid, middle, dest, lambda: ['a']), [target, 'other']
                )
            )
        row = ref.get().to_dict()
        assert row['original_conflict'] and row['original_steps'][middle] in (target, 'other')
        assert {key: value for key, value in row.items() if key not in ('original_steps', 'original_conflict')} == {
            key: value for key, value in before.items() if key != 'original_steps'
        }
    delete(merged, target)
    assert blob.exists() == (case != 'retry')


def test_custody_write_failure_is_counted(merged, monkeypatch):
    def unavailable(*args):
        raise RuntimeError('unavailable')

    failed = kept_originals.KEPT.labels('failed')._value
    before = failed.get()
    blob = put(merged, 'a')
    monkeypatch.setattr(kept_originals, '_record_source', unavailable)
    merged.merge('a', 'b')
    assert blob.exists() and failed.get() == before + 1


def test_count_distinct_ancestors_beyond_the_limit(merged):
    dropped = kept_originals.KEPT.labels('uncounted')._value
    before = dropped.get()
    kept_originals.forward(merged.uid, 's', 'm', lambda: [str(i) for i in range(66)] + ['65'])
    assert dropped.get() == before + 2
