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
        assert 0 < measured.reads <= 14, measured
        row = debt.get().to_dict()
        assert row['last_outcome'] == 'listed' and before + delay <= row['source_due'] <= jobs._now() + delay
        assert batch.OLD_SOURCE_DEBTS._value.get() == int(age.days > 30)
        assert _run(task).status_code == 200 and debt.get().to_dict() == row
    (task,) = _dispatch(plane, sent)
    owner_data_registry.erase_owner_records(plane.uid, plane.client, delete_collection_recursive)
    assert not debt.get().exists and _run(task).status_code == 200 and _mark(plane) is None
    assert not _debts(plane)
