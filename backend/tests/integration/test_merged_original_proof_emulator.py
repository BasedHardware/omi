"""Merge and owner erasure through the admitted jobs, using local storage."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from database import recording_purge_proof as release_proof
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database import conversation_batch_purge_jobs as queue, conversation_tombstones, kept_originals
from database import session_audio_purge_jobs as jobs
from database._client import get_firestore_client
from routers.conversations import erase_accepted_conversation
from tests.integration.test_merge_own_audio_firestore import FIRST_ERASE_STEPS, world  # noqa: F401
from utils import cloud_tasks
from utils.batch_pipeline.go_session_audio import erase_saved_audio
from utils.conversations import merge_conversations
from utils.other import storage
from utils.other.local_storage import LocalBlob
from database import archive_links, audio_purge, conversation_merge_jobs, merge_cleanup
from utils.conversations import merge_conversations_job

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
        jobs.originals_ref(client, merged.uid, middle).delete()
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
    client = get_firestore_client()
    admitted = conversation_merge_jobs.admit(merged.uid, ['a', 'b'], False)
    assert (
        asyncio.run(merge_conversations_job.run(admitted['job_id'], admitted['dispatch_generation']))
        == 'recovery_pending'
    )
    assert client.document(f'users/{merged.uid}/conversations/a').get().exists
    assert blob.exists() and failed.get() == before + 1


def test_a_result_of_more_than_64_conversations_can_merge_again(merged):
    target = merged.merge('a', 'b')
    earlier = [f'old{i}' for i in range(70)]
    merged.documents.document(target).update({'external_data.merge_metadata.earlier_source_ids': earlier})
    merged.merge(target, 'c')  # Asserts that the job completes and the sources go.
    assert jobs.originals_ref(get_firestore_client(), merged.uid, 'a').get().get('original_steps')


def test_a_conversation_can_be_added_to_the_last_result_twelve_times(merged):
    row, target = merged.documents.document('d').get().to_dict(), 'a'
    for index in range(12):
        merged.documents.document(f'add{index}').set({**row, 'id': f'add{index}', 'audio_files': []})
        target = merged.merge(target, f'add{index}')


def test_a_late_copy_under_a_merged_source_goes_while_the_result_lists_it(merged, monkeypatch):
    monkeypatch.setattr(merge_conversations, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    merged.merge('a', 'b')
    ref = jobs._delete_ref(get_firestore_client(), merged.uid, 'a')
    for age in jobs.PASSES:
        late = merged.bucket.blob(f'chunks/{merged.uid}/a/1790000000.000.opus')
        late.upload_from_string(b'synthetic')
        ref.update({'due_at': jobs._now(), 'armed_at': jobs._now() - age})
        jobs.run(ref.id, queue.dispatch_generation(ref.get().to_dict()), erase=erase_saved_audio)
        assert not late.exists()
    assert not ref.get().exists


@pytest.mark.parametrize('legacy', [False, True])
def test_a_shared_upload_outlives_the_intermediate_record(merged, legacy):
    blob = put(merged, 'c', 'b')
    first = merged.merge('c', 'd')
    second = merged.merge(first, 'a')
    client = get_firestore_client()
    source = jobs.originals_ref(client, merged.uid, 'c')
    if legacy:
        source.update({'original_claimants': firestore.DELETE_FIELD})
    count = audio_purge.ORIGINAL_DECISIONS.labels('missing_claimants')._value
    before = count.get()
    delete(merged, second)
    assert blob.exists()
    intermediate = jobs.originals_ref(client, merged.uid, first)
    if intermediate.get().exists:
        assert intermediate.get().get('last_outcome') == 'open'
        intermediate.update({'dispatched_at': jobs._now()})
        token = queue.dispatch_generation(intermediate.get().to_dict())
        assert jobs.run(intermediate.id, token, erase=Mock(), sweep_originals=storage.sweep_originals) == 'erased'
    assert not intermediate.get().exists
    expire(merged)
    delete(merged, 'b')
    assert blob.exists() == legacy
    if legacy:
        assert count.get() > before


def test_count_distinct_ancestors_beyond_the_limit(merged):
    dropped = kept_originals.KEPT.labels('uncounted')._value
    before = dropped.get()
    kept_originals.forward(merged.uid, 's', 'm', lambda: [str(i) for i in range(66)] + ['65'])
    assert dropped.get() == before + 2


def test_owed_merge_blocks_controlled_proof(merged):
    client = get_firestore_client()
    job = client.collection(conversation_merge_jobs.COLLECTION).document()
    job.set(dict(uid=merged.uid, kind=conversation_merge_jobs.KIND, conversation_ids=['a'], status=merge_cleanup.OWED))
    assert release_proof.queries.dependencies(client, None, merged.uid, 'a')
    assert merged.documents.document('a').get().exists
