"""Follow a listed source through the existing purge dispatcher and consumer."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from google.api_core.exceptions import ServiceUnavailable
import pytest

from database import batch_go_privacy, conversation_merge_jobs, go_conversation_purge, legal_holds, merged_sources
from database import conversation_batch_purge_jobs as batch
from database import owner_data_registry, session_audio_purge_jobs as jobs
from database._client import delete_collection_recursive
from routers import users
from testing.firestore_read_budget import delta_reads, snapshot_reads
from tests.integration.test_card_delete_atomic_firestore import _card, _claim, _delete
from tests.integration.test_source_listings_emulator import (  # noqa: F401
    _due,
    _listing,
    _mark,
    _pass,
    _row,
    _store,
    bucket,
    merge,
    plane,
    purge_tasks,
    remove,
    route,
    sent,
)
from tests.support.pre_coalescing_worker import load_worker
from utils.conversations import deletion_batch_purge

pytestmark = pytest.mark.integration
HISTORY = merged_sources.LISTS[-1]
METADATA = [field for field in merged_sources.LISTS if field not in merged_sources.NAMES]


def _debts(plane):
    return [
        snap.reference
        for snap in plane.client.collection(batch.COLLECTION).stream()
        if snap.to_dict().get('owed_source') == 'source'
    ]


def _dispatch(plane, sent, *, age=None):
    now = jobs._now()
    debts = _debts(plane)
    assert debts
    for debt in debts:
        patch = {'source_due': now - timedelta(seconds=1)}
        if age:
            patch['source_owed_at'] = now - age
        debt.update(patch)
    sent.clear()
    deletion_batch_purge.reconcile_conversation_batch_purges()
    tasks = [task for task in sent if task['job_id'] in {ref.id for ref in debts}]
    assert len(tasks) == len(debts)
    return tasks


def _run(task):
    async def body():
        return task

    return asyncio.run(users.run_conversation_batch_purge(SimpleNamespace(json=body), 0))


def _check(plane, sent, **options):
    for task in _dispatch(plane, sent, **options):
        assert _run(task).status_code == 200


def _keep(plane, remove, bucket):
    _row(plane, 'other').set({'id': 'other', 'status': 'completed', **_listing(HISTORY, 'source')})
    audio = _store(plane, bucket, 'source')
    assert remove('owner').is_success and audio.exists()
    return audio


@pytest.mark.parametrize('field', METADATA)
@pytest.mark.parametrize('card', [False, True])
def test_last_listing_releases_the_owed_source(plane, remove, route, bucket, sent, field, card, monkeypatch):
    source = _row(plane, 'source')
    source.update({'sync_batch_session_id': 'source'})
    child = source.collection('deepgram_streaming').document('part')
    child.set({'text': 'synthetic'})
    other = {'id': 'other', 'status': 'completed'}
    if card:
        recording = 'source' if field == 'v3_recording_ids' else 'recording'
        other = _card('other', 0, 60, recording)
        _row(plane, recording).set({'recording': True, 'claims': [_claim('other', 0, 60)]}, merge=True)
    untouched = _row(plane, 'history')
    untouched.set({'id': 'history', 'deleted': True})
    other = {**other, **_listing(field, 'source')}
    history = other.setdefault('external_data', {}).setdefault('merge_metadata', {})
    history.setdefault('earlier_source_ids', []).append('history')
    _row(plane, 'other').set(other)
    audio = _store(plane, bucket, 'source')
    assert remove('owner').is_success and child.get().exists and audio.exists()
    parent = jobs._delete_ref(plane.client, plane.uid, 'owner').get().to_dict()
    assert 'source_due' in parent and 'due_at' not in parent and 'generation' not in parent
    response = _delete(route, 'other', cascade=False) if card else remove('other')
    assert response.is_success and not _row(plane, 'other').get().exists
    if card:
        assert _row(plane, recording).get().to_dict()['claims'] == []
    _check(plane, sent)
    assert not source.get().exists and not child.get().exists and not audio.exists() and not _debts(plane)
    assert _mark(plane)[jobs.ERASED_WITH] == 'owner'
    assert untouched.get().exists
    assert not plane.client.document(f'users/{plane.uid}/deleted_conversations/history').get().exists
    closed = []
    monkeypatch.setattr(go_conversation_purge, 'workerd_url', lambda: 'local')
    monkeypatch.setattr(
        batch_go_privacy, 'push_conversation_deletion', lambda uid, cid, **kw: closed.append(cid) or True
    )
    go_conversation_purge.reconcile()
    assert 'source' in closed
    assert not any(
        row.to_dict().get('go_owner') == plane.uid for row in plane.client.collection(batch.COLLECTION).stream()
    )
    later = jobs._delete_ref(plane.client, plane.uid, 'source')
    for age in jobs.PASSES:
        late = _store(plane, bucket, 'source')
        now = jobs._now()
        assert 'due_at' not in later.get().to_dict()
        later.update({'source_due': now - timedelta(seconds=1), 'armed_at': now - age})
        assert _pass(sent) and not late.exists()
    assert not later.get().exists
    for job in plane.client.collection(jobs.SESSION_AUDIO_COLLECTION).stream():
        _due(plane, job.id, jobs.PASSES[-1])
    _pass(sent)
    assert not list(plane.client.collection(jobs.SESSION_AUDIO_COLLECTION).stream())


@pytest.mark.parametrize('block', ['hold', 'open', 'read', 'interrupted'])
def test_a_retry_preserves_the_source_until_decided(plane, remove, bucket, sent, merge, monkeypatch, block):
    audio = _keep(plane, remove, bucket)
    assert remove('other').is_success
    with monkeypatch.context() as patch:
        if block == 'hold':
            legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service')
        elif block == 'open':
            job = plane.client.collection(conversation_merge_jobs.COLLECTION).document()
            job.set(
                dict(uid=plane.uid, kind=conversation_merge_jobs.KIND, status='leased', conversation_ids=['source'])
            )
        elif block == 'read':
            patch.setattr(merged_sources, 'listed_by_a_living', MagicMock(side_effect=ServiceUnavailable('retry')))
        else:
            patch.setattr(merge, '_delete_conversation_and_related_data', MagicMock(side_effect=RuntimeError('stop')))
        (task,) = _dispatch(plane, sent)
        response = _run(task)
        assert response.status_code == (500 if block == 'interrupted' else 200)
        assert bool(_mark(plane)) == (block == 'interrupted')
        assert _debts(plane) and audio.exists() and _row(plane, 'source').get().exists
        if block == 'hold':
            legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service', active=False)
        if block == 'open':
            job.delete()
    _check(plane, sent)
    assert not _debts(plane) and not audio.exists() and not _row(plane, 'source').get().exists


@pytest.mark.parametrize('owner', ['source', 'merged'])
def test_a_new_owner_takes_responsibility(plane, remove, bucket, sent, owner):
    audio = _keep(plane, remove, bucket)
    source = _row(plane, 'source')
    if owner == 'source':
        source.set({'id': 'source', 'status': 'completed'})
    else:
        source.update({'sync_merged_into': owner})
        _row(plane, owner).set({'id': owner, 'status': 'completed'})
        _check(plane, sent)
        assert _debts(plane) and audio.exists()
        source.update({'sync_batch_session_id': 'source', 'sync_merged_into': 'owner'})
        go_conversation_purge.delete_document(plane.client, source, plane.uid, 'source', merged_into=owner)
        assert source.get().to_dict()['sync_merged_into'] == owner
        assert _row(plane, owner).get().to_dict()['sync_merged_from'] == ['source']
    assert remove('other').is_success
    _check(plane, sent)
    assert audio.exists() and source.get().exists and not _debts(plane) and _mark(plane) is None
    assert remove(owner).is_success and not source.get().exists and not audio.exists()


def test_converging_deletes_keep_their_own_obligations(plane, remove, bucket, sent):
    _row(plane, 'second').set({'id': 'second', 'sync_merged_from': ['source']})
    audio = _keep(plane, remove, bucket)
    assert remove('second').is_success and len(_debts(plane)) == 2 and audio.exists()
    assert remove('other').is_success
    _check(plane, sent)
    assert not _debts(plane) and not audio.exists() and not _row(plane, 'source').get().exists


def test_a_long_lived_listing_is_counted_and_the_account_wipe_retires_it(plane, remove, bucket, sent):
    audio = _keep(plane, remove, bucket)
    (debt,) = _debts(plane)
    for age, delay in [(timedelta(hours=2), timedelta(hours=1)), (timedelta(days=31), timedelta(days=1))]:
        before = jobs._now()
        (task,) = _dispatch(plane, sent, age=age)
        assert (
            load_worker().jobs.begin_run(debt.id, task['generation'], firestore_client=plane.client)[0] == 'superseded'
        )
        reads = snapshot_reads()
        assert _run(task).status_code == 200 and audio.exists()
        measured = delta_reads(reads)
        assert 0 < measured.reads <= 15, measured  # Includes the account deletion fence.
        row = debt.get().to_dict()
        assert row['last_outcome'] == 'listed' and before + delay <= row['source_due'] <= jobs._now() + delay
        assert batch.OLD_SOURCE_DEBTS._value.get() == int(age.days > 30)
        assert _run(task).status_code == 200 and debt.get().to_dict() == row
    (task,) = _dispatch(plane, sent)
    owner_data_registry.erase_owner_records(plane.uid, plane.client, delete_collection_recursive)
    assert not debt.get().exists and _run(task).status_code == 200 and _mark(plane) is None
    assert not _debts(plane)


@pytest.mark.parametrize('lister', [None, HISTORY, 'v3_recording_ids', 'sync_merged_from'])
def test_a_merge_hands_the_listing_to_its_target(plane, remove, bucket, sent, merge, lister):
    source = _row(plane, 'source')
    source.update({'sync_batch_session_id': 'source'})
    target = _row(plane, 'target')
    target.set({'id': 'target', **_listing(HISTORY, 'source')})
    audio = _store(plane, bucket, 'source')
    if lister:
        _row(plane, 'other').set({'id': 'other', **_listing(lister, 'source')})
    merge.delete_merged_source(plane.uid, 'owner', 'target')
    assert not _debts(plane)
    if lister:
        assert audio.exists()
        assert target.get().to_dict()['unresolved_source_ids'] == ['source']
        assert remove('target').is_success and audio.exists() and _debts(plane)
        assert remove('other').is_success
        _check(plane, sent)
    else:
        assert source.get().to_dict()['sync_merged_into'] == 'target'
        assert target.get().to_dict()['sync_merged_from'] == ['source']
        audio = _store(plane, bucket, 'source')
        assert remove('target').is_success
    assert not audio.exists() and not source.get().exists and not _debts(plane)


def test_two_listers_can_finish_their_own_merge(plane, remove, merge):
    job = plane.client.collection(conversation_merge_jobs.COLLECTION).document()
    ids = ['owner', 'other']
    job.set(
        dict(
            uid=plane.uid,
            kind=conversation_merge_jobs.KIND,
            status='leased',
            conversation_ids=ids,
            phase='source_cleanup',
            merge_target_id='target',
            lease_epoch=1,
            lease_expires_at=jobs._now() + timedelta(minutes=3),
        )
    )
    claim = conversation_merge_jobs.CleanupClaim(job.id, 1, 'target')
    _row(plane, 'target').set({'id': 'target'})
    for cid in ids:
        _row(plane, cid).set(
            dict(
                id=cid,
                status='merging',
                merge_job_id=job.id,
                transcript_corrections_moved_to='target',
                sync_merged_from=['source'],
            )
        )
    for cid in ids:
        merge.delete_merged_source(plane.uid, cid, 'target', merge_claim=claim)
        assert not _row(plane, cid).get().exists
    job.update({'status': 'completed'})
    assert remove('target').is_success and not _row(plane, 'source').get().exists


@pytest.mark.parametrize('field', ['claims', 'v3_pending', 'v3_backfill_run'])
def test_recording_in_use_stays_owed(plane, remove, bucket, sent, field):
    audio = _keep(plane, remove, bucket)
    assert remove('other').is_success
    source = _row(plane, 'source')
    source.update({'recording': True, field: [_claim('card', 0, 60)] if field == 'claims' else 'pending'})
    _check(plane, sent)
    assert audio.exists() and _debts(plane) and _mark(plane) is None
    source.update({field: None})
    _check(plane, sent)
    assert not audio.exists() and not _debts(plane)


@pytest.mark.parametrize('voices', [True, False])
def test_owed_files_and_voice_choice(plane, remove, bucket, sent, monkeypatch, voices):
    from utils import speech_profile_deletion
    from utils.other import audio_packs, lake_wipe, storage

    _keep(plane, remove, bucket)
    assert remove('other').is_success
    plane.client.document(f'users/{plane.uid}/deleted_conversations/owner').update({'erases_voice_samples': voices})
    lake, packs, samples = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(lake_wipe, 'purge_conversation_lake_objects', lake)
    monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'local')
    monkeypatch.setattr(storage, 'get_canonical_audio_bucket', lambda: bucket)
    monkeypatch.setattr(audio_packs, 'delete_conversation', packs)
    monkeypatch.setattr(speech_profile_deletion, 'delete_voice_samples_taught_from', samples)
    _check(plane, sent)
    lake.assert_any_call(plane.uid, 'source')
    packs.assert_any_call(bucket, plane.uid, 'source')
    if voices:
        samples.assert_called_once_with(plane.uid, ['source'])
    else:
        samples.assert_not_called()
    assert not _debts(plane)


@pytest.mark.parametrize('when', ['before', 'after'])
def test_replaced_debt_cannot_mark_or_erase(plane, remove, bucket, sent, monkeypatch, when):
    audio = _keep(plane, remove, bucket)
    assert remove('other').is_success
    (task,) = _dispatch(plane, sent)
    (debt,) = _debts(plane)
    recheck = merged_sources.recheck

    def replace(snapshot):
        if when == 'before':
            debt.update({'source_generation': 999})
        outcome = recheck(snapshot)
        if when == 'after':
            debt.update({'source_generation': 999})
        return outcome

    monkeypatch.setattr(merged_sources, 'recheck', replace)
    assert _run(task).status_code == 200
    assert audio.exists() and _row(plane, 'source').get().exists and debt.get().get('source_generation') == 999
    assert bool(_mark(plane)) == (when == 'after')


def test_a_debt_left_by_an_older_wipe_ends_without_recreating_data(plane, remove, bucket, sent):
    _keep(plane, remove, bucket)
    user = plane.client.document(f'users/{plane.uid}')
    for collection in user.collections():
        delete_collection_recursive(collection, client=plane.client)
    plane.client.document(f'account_deletions/{plane.uid}').set({'wipe_status': 'completed'})
    _check(plane, sent)
    assert not _debts(plane) and _mark(plane) is None and not list(user.collections())
    assert not jobs._delete_ref(plane.client, plane.uid, 'source').get().exists


def test_an_open_merge_can_still_lose_its_target(plane, remove, bucket, sent):
    audio = _keep(plane, remove, bucket)
    assert remove('other').is_success
    source = _row(plane, 'source')
    target = _row(plane, 'target')
    job = plane.client.collection(conversation_merge_jobs.COLLECTION).document()
    job.set(dict(uid=plane.uid, kind=conversation_merge_jobs.KIND, status='leased', conversation_ids=['source']))
    source.update({'sync_merged_into': 'target'})
    target.set({'id': 'target', 'sync_merged_from': ['source']})
    _check(plane, sent)
    assert audio.exists() and _debts(plane)
    target.delete()
    job.update({'status': 'dead_letter'})
    _check(plane, sent)
    assert not audio.exists() and not _debts(plane)


@pytest.mark.parametrize('linked', [True, False])
def test_only_the_undecided_listing_of_a_linked_source_can_be_deferred(plane, remove, bucket, sent, linked):
    job = plane.client.collection(conversation_merge_jobs.COLLECTION).document()
    job.set(dict(uid=plane.uid, kind=conversation_merge_jobs.KIND, phase='held', conversation_ids=['source']))
    if not linked:
        _row(plane, 'source').update({'sync_merged_into': 'missing'})
    _row(plane, 'owner').update({'sync_merged_from': ['source', 'ready']})
    _row(plane, 'ready').set({'id': 'ready', 'deleted': True, 'sync_merged_into': 'owner'})
    audio = _store(plane, bucket, 'source')
    ready = _store(plane, bucket, 'ready')
    response = remove('owner')
    assert audio.exists()
    if not linked:
        assert response.status_code == 503 and not _debts(plane)
        assert ready.exists() and _row(plane, 'owner').get().exists
        job.delete()
        assert remove('owner').is_success
        assert not audio.exists() and not ready.exists()
        return
    assert response.is_success and _debts(plane)
    assert not ready.exists() and not _row(plane, 'ready').get().exists and not _row(plane, 'owner').get().exists
    job.delete()
    _check(plane, sent)
    assert not audio.exists() and not _debts(plane)


def test_a_pointer_without_a_listing_cannot_inherit_the_delete(plane, remove, bucket, sent):
    _row(plane, 'source').update({'sync_merged_into': 'other'})
    _row(plane, 'other').set({'id': 'other', 'status': 'completed'})
    audio = _store(plane, bucket, 'source')
    assert remove('owner').is_success and audio.exists() and _debts(plane)
    assert remove('other').is_success
    _check(plane, sent)
    assert not audio.exists() and not _debts(plane)
