"""Deletion retries, transfers and the clocks of retained sources."""

from datetime import timedelta
from unittest.mock import MagicMock

from google.cloud import firestore
import pytest

from database import conversation_batch_purge_jobs as batch
from database import conversation_merge_jobs, conversations_v3_backfill_runs as runs
from database import go_conversation_purge as go, legal_holds, merged_sources, session_audio_purge_jobs as jobs
from tests.integration.test_owed_sources_emulator import (  # noqa: F401
    HISTORY,
    _check,
    _debts,
    _dispatch,
    _keep,
    _listing,
    _mark,
    _pass,
    _row,
    _run,
    _store,
    bucket,
    merge,
    plane,
    purge_tasks,
    remove,
    route,
    sent,
)
from utils.conversations import delayed_purges
from utils.other import audio_packs, storage

pytestmark = pytest.mark.integration


def test_canonical_packs_repeat_the_claim_without_replacing_it(plane, remove, bucket, sent, monkeypatch):
    monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'local')
    monkeypatch.setattr(storage, 'get_canonical_audio_bucket', lambda: bucket)
    packs = MagicMock()
    monkeypatch.setattr(audio_packs, 'delete_conversation', packs)
    audio = _keep(plane, remove, bucket)
    (debt,) = _debts(plane)
    assert debt.get().get('listed_at') and audio.exists()
    assert all(call.args[-1] != 'source' for call in packs.call_args_list)
    assert remove('other').is_success
    _check(plane, sent)
    packs.assert_any_call(bucket, plane.uid, 'source')
    assert not debt.get().exists and not audio.exists()


def _merge_job(plane, **fields):
    ref = plane.client.collection(conversation_merge_jobs.COLLECTION).document()
    ref.set(dict(uid=plane.uid, kind=conversation_merge_jobs.KIND, conversation_ids=['source'], **fields))
    return ref


@pytest.mark.parametrize('block', ['held_merge', 'hop_limit', 'pending_deletion'])
def test_a_blocked_check_remains_due(plane, remove, bucket, sent, block):
    audio = _keep(plane, remove, bucket)
    assert remove('other').is_success
    (debt,) = _debts(plane)
    if block == 'held_merge':
        barrier = _merge_job(plane, phase='held')
    elif block == 'hop_limit':
        barrier = _row(plane, 'owner')
        for i in range(go.MAX_MERGE_HOPS):
            _row(plane, 'owner' if not i else str(i)).set({'deleted': True, 'sync_merged_into': str(i + 1)})
    else:
        barrier = plane.client.document(f'account_deletions/{plane.uid}')
        barrier.set({'wipe_status': block})
    _check(plane, sent)
    row = debt.get().to_dict()
    assert row['last_outcome'] == ('undecided' if block == 'pending_deletion' else block)
    assert row['source_due'] > jobs._now() and audio.exists() and _mark(plane) is None
    barrier.delete()
    _check(plane, sent)
    assert not debt.get().exists and not audio.exists()


def test_repeat_keeps_first_clock_and_invalidates_a_running_check(plane, remove, bucket, sent):
    _keep(plane, remove, bucket)
    _dispatch(plane, sent, age=timedelta(days=31))
    (ref,) = _debts(plane)
    before = ref.get()
    assert merged_sources.claim(plane.uid, 'owner', ['source']) == []
    after = ref.get()
    assert before.create_time == after.create_time and before.update_time != after.update_time
    for field in ('source_due', 'source_owed_at', 'source_generation', 'dispatched_at'):
        assert before.get(field) == after.get(field)
    assert merged_sources.recheck(before) == 'superseded'


@pytest.mark.parametrize('link', ['pointer', 'history', 'both'])
def test_a_living_owner_must_take_responsibility_to_end_the_debt(plane, remove, bucket, sent, link):
    audio = _keep(plane, remove, bucket)
    assert remove('other').is_success
    owner = _row(plane, 'owner')
    if link == 'history':
        _row(plane, 'source').update({'sync_merged_into': 'missing'})
    listing = {'pointer': {}, 'history': _listing(HISTORY, 'source'), 'both': {'sync_merged_from': ['source']}}
    owner.set({'id': 'owner', **listing[link]})
    _check(plane, sent)
    assert audio.exists() and _mark(plane) is None
    assert bool(_debts(plane)) == (link != 'both')


def test_a_second_merge_can_pass_on_an_undecided_source(plane, remove, merge):
    _row(plane, 'source').update({'sync_batch_session_id': 'source'})
    _merge_job(plane, status='leased')
    target = _row(plane, 'target')
    target.set({'id': 'target', 'status': 'completed'})
    merge.delete_merged_source(plane.uid, 'owner', 'target')
    assert not _row(plane, 'owner').get().exists
    assert 'source' in target.get().get(go.UNRESOLVED_SOURCES) and _mark(plane) is None


def test_a_repeat_can_finish_after_the_mark(plane, remove):
    _row(plane, 'source').delete()
    plane.client.document(f'users/{plane.uid}/deleted_conversations/source').set({go.ERASED_WITH: 'owner'})
    _merge_job(plane, phase='held')
    assert remove('owner').is_success and not _row(plane, 'owner').get().exists
    assert _debts(plane)


def test_new_ids_join_a_waiting_audio_pass(plane, remove, bucket, sent):
    assert remove('owner').is_success
    assert _mark(plane)[go.UNLISTED] is True
    barrier = _merge_job(plane, phase='held')
    job = jobs._delete_ref(plane.client, plane.uid, 'owner')
    source = _store(plane, bucket, 'source')
    now = jobs._now()
    job.update({'due_at': now, 'armed_at': now - jobs.PASSES[-1]})
    assert _pass(sent) and source.exists()
    extra = _store(plane, bucket, 'extra')
    job.update({'source_due': now, 'conversation_ids': ['source', 'extra', 'owner']})
    assert _pass(sent) and not extra.exists() and source.exists()
    barrier.delete()
    job.update({'source_due': now})
    assert _pass(sent) and not source.exists() and not job.get().exists


def test_defer_uses_the_observed_source_schedule(plane, remove, bucket, sent):
    _keep(plane, remove, bucket)
    (task,) = _dispatch(plane, sent)
    (debt,) = _debts(plane)
    now = jobs._now()
    debt.update({'source_due': now})
    batch.defer(debt.id, 30, now=now, generation=task['generation'], observed=debt.get().to_dict())
    assert debt.get().get('source_due') == now + timedelta(seconds=30)


def test_the_source_erase_holds_the_account_gate(plane, remove, bucket, sent):
    _keep(plane, remove, bucket)
    assert remove('other').is_success
    (task,) = _dispatch(plane, sent)

    def erase(uid, parent, source):
        assert legal_holds.destructive_gate_active(uid, kind=batch.GATE_KIND)

    assert batch.run_source(task['job_id'], task['generation'], erase=erase) == 'erased'


def test_unbound_source_gets_a_notice_and_loses_its_prior(plane, remove, bucket, sent, monkeypatch):
    _keep(plane, remove, bucket)
    assert remove('other').is_success
    run = runs.run_ref(plane.client, plane.uid, 'run')
    run.set({'mode': runs.LIVE_MODE})
    prior = run.collection(runs.PRIORS).document('source')
    prior.set({'raw': {'text': 'synthetic'}})
    monkeypatch.setattr(go, 'workerd_url', lambda: 'http://127.0.0.1')
    (task,) = _dispatch(plane, sent)
    (debt,) = _debts(plane)
    # The claim must arm the notice even if the worker stops before the cascade.
    assert merged_sources.recheck(debt.get()) == 'erased'
    assert any(
        snap.to_dict().get('go_owner') == plane.uid and snap.get('conversation_id') == 'source'
        for snap in plane.client.collection(batch.COLLECTION).stream()
    )
    assert _run(task).status_code == 200
    assert prior.get().get('purged') == 'deleted' and 'raw' not in prior.get().to_dict()


def test_multiple_sources_share_one_delete_transaction(plane):
    client, uid = plane.client, plane.uid
    parent = jobs._delete_ref(client, uid, 'owner')
    parent.set({'conversation_ids': ['b', 'owner'], 'due_at': jobs._now(), 'generation': 1})
    mark = client.document(f'users/{uid}/deleted_conversations/owner')

    @firestore.transactional
    def owe(tx, ids):
        refs = batch.owe_source(tx, client, uid, 'owner', ids)
        tx.set(mark, {'conversation_id': 'owner'})
        return refs

    one = owe(client.transaction(), 'a')
    first, second = owe(client.transaction(), ['a', 'b', 'a'])
    assert first == one and first.get().get('owed_source') == 'a' and second.get().get('owed_source') == 'b'
    assert mark.get().exists and 'source_due' in parent.get().to_dict() and 'generation' not in parent.get().to_dict()


def test_source_checks_have_their_own_allowance(plane):
    now = jobs._now()
    queue = plane.client.collection(batch.COLLECTION)
    for i in range(50):
        queue.document().set({'source_due': now, 'source_owed_at': now - timedelta(days=i), 'last_outcome': 'listed'})
    ordinary = queue.document()
    ordinary.set({'due_at': now})
    due = batch.due_jobs(now=now, firestore_client=plane.client)
    assert ordinary.id in {row.id for row in due} and 1 < len(due) < 50
    assert not delayed_purges.deletes_are_waiting(due, [], page=2, now=now)
    assert batch.OLD_SOURCE_DEBTS._value.get() == 19
    assert batch.OLDEST_SOURCE_WAIT._value.get() == timedelta(days=49).total_seconds()


def test_a_living_listing_settles_a_broken_pointer_even_during_a_merge(plane, remove, bucket):
    _row(plane, 'source').update({'sync_merged_into': 'missing'})
    job = plane.client.collection(conversation_merge_jobs.COLLECTION).document()
    job.set(dict(uid=plane.uid, kind=conversation_merge_jobs.KIND, status='leased', conversation_ids=['other']))
    _row(plane, 'other').set({'id': 'other', 'merge_job_id': job.id, 'sync_merged_from': ['source']})
    audio = _store(plane, bucket, 'source')
    assert remove('owner').is_success and audio.exists() and _debts(plane) and _mark(plane) is None
