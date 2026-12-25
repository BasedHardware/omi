"""Atomic durable admission and exact lease/generation rollback fences."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from database import conversation_merge_jobs as jobs
from tests.unit.fixtures.canonical_memory_fakes import _CollectionRef, _FakeDb
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

NOW = datetime(2026, 10, 22, tzinfo=timezone.utc)


@pytest.fixture
def store(monkeypatch):
    owner = uuid4().hex
    client = StrictFirestore({('users', owner, 'conversations', cid): {'status': 'completed'} for cid in ('a', 'b')})
    monkeypatch.setattr(jobs, '_now', lambda: NOW)
    return client, owner


def admit(store):
    client, owner = store
    return jobs.admit(owner, ['a', 'b'], True, firestore_client=client)


def row(store, cid):
    return store[0].rows[('users', store[1], 'conversations', cid)]


def jobrow(store, job):
    return store[0].rows[(jobs.COLLECTION, job['job_id'])]


def test_admission_is_one_transaction_and_second_claim_cannot_strand_half_the_sources(store):
    job = admit(store)
    assert job['kind'] == 'conversation_merge' and job['status'] == 'queued'
    assert all(row(store, cid)['merge_job_id'] == job['job_id'] for cid in ('a', 'b'))
    assert admit(store) is None
    assert len(store[0].rows) == 3
    tx = store[0].transactions[0]
    assert len(tx.creates) == 1 and len(tx.updates) == 2


@pytest.mark.parametrize('patch', [{'status': 'processing'}, {'deleted': True}, {'is_locked': True}])
def test_admission_rereads_compatibility_before_any_source_mutation(store, patch):
    row(store, 'b').update(patch)
    assert admit(store) is None
    assert row(store, 'a')['status'] == 'completed'
    assert not any(tx.creates or tx.updates for tx in store[0].transactions)


@pytest.mark.parametrize('account', [True, False])
def test_account_or_conversation_deletion_fences_admission(store, account):
    client, owner = store
    path = ('account_deletions', owner) if account else ('users', owner, 'deleted_conversations', 'a')
    client.rows[path] = {'deleted': True}
    assert admit(store) is None
    assert row(store, 'a')['status'] == 'completed'


@pytest.mark.parametrize(
    'left, admitted',
    [
        ({}, True),
        ({'x': {'status': 'merging', 'merge_job_id': 'earlier'}}, False),
        ({'x': {'status': 'merging', 'merge_job_id': 'earlier', 'deleted': True, 'sync_merged_into': 'a'}}, True),
        ({'x': {'deleted': True, 'merge_job_id': 'earlier', 'sync_merged_into': 'a'}}, True),
    ],
)
def test_a_merged_conversation_waits_until_its_own_merge_has_removed_every_source(store, left, admitted):
    client, owner = store
    row(store, 'a')['external_data'] = {'merge_metadata': {'source_conversation_ids': ['x', 'y']}}
    client.rows.update({('users', owner, 'conversations', cid): source for cid, source in left.items()})
    before = {path: dict(source) for path, source in client.rows.items()}
    assert (admit(store) is not None) == admitted
    if not admitted:
        assert client.rows == before


def test_restored_account_can_admit_and_claim_conversation_merge(store):
    client, owner = store
    client.rows[('account_deletions', owner)] = {'wipe_status': 'cancelled'}

    job = admit(store)

    assert job is not None
    assert jobs.claim(job['job_id'], firestore_client=client) is not None


def test_claim_renew_and_finish_require_current_unexpired_epoch(store, monkeypatch):
    job = admit(store)
    claimed = jobs.claim(job['job_id'], firestore_client=store[0])
    assert claimed['lease_epoch'] == 1
    assert jobs.claim(job['job_id'], firestore_client=store[0]) is None
    assert not jobs.renew(job['job_id'], 0, firestore_client=store[0])
    assert jobs.renew(job['job_id'], 1, firestore_client=store[0])
    monkeypatch.setattr(jobs, '_now', lambda: NOW + jobs.LEASE + timedelta(seconds=1))
    assert not jobs.renew(job['job_id'], 1, firestore_client=store[0])
    assert not jobs.finish(job['job_id'], 1, firestore_client=store[0])


def test_expiry_fences_old_worker_and_restores_only_exact_source_bindings(store, monkeypatch):
    job = admit(store)
    jobs.claim(job['job_id'], firestore_client=store[0])
    assert jobs.begin_recovery(job['job_id'], firestore_client=store[0]) is None
    monkeypatch.setattr(jobs, '_now', lambda: NOW + jobs.LEASE + timedelta(seconds=1))
    recovery = jobs.begin_recovery(job['job_id'], firestore_client=store[0])
    assert recovery['recovery'] == 'rollback'
    assert not jobs.renew(job['job_id'], 1, firestore_client=store[0])
    row(store, 'b')['merge_job_id'] = 'new-generation'
    assert jobs.finish_recovery(job['job_id'], recovery['lease_epoch'], firestore_client=store[0])
    assert row(store, 'a')['status'] == 'completed'
    assert row(store, 'b')['status'] == 'merging'
    assert row(store, 'b')['merge_job_id'] == 'new-generation'
    assert jobrow(store, job)['phase'] == 'rolled_back'


def test_the_owning_worker_can_hand_its_sources_back_before_the_lease_ends(store):
    job = admit(store)
    jobs.claim(job['job_id'], firestore_client=store[0])
    assert jobs.begin_recovery(job['job_id'], owner_epoch=2, firestore_client=store[0]) is None  # Another worker.
    recovery = jobs.begin_recovery(job['job_id'], owner_epoch=1, firestore_client=store[0])
    assert recovery['recovery'] == 'rollback'
    assert not jobs.renew(job['job_id'], 1, firestore_client=store[0])
    assert jobs.finish_recovery(job['job_id'], recovery['lease_epoch'], firestore_client=store[0])
    assert all(row(store, cid)['status'] == 'completed' for cid in ('a', 'b'))
    assert jobs.begin_recovery(job['job_id'], owner_epoch=1, firestore_client=store[0]) is None


def test_crash_before_worker_claim_also_rolls_back_durable_admission(store, monkeypatch):
    job = admit(store)
    monkeypatch.setattr(jobs, '_now', lambda: NOW + jobs.LEASE)
    recovery = jobs.begin_recovery(job['job_id'], firestore_client=store[0])
    assert jobs.finish_recovery(job['job_id'], recovery['lease_epoch'], firestore_client=store[0])
    assert all(row(store, cid)['status'] == 'completed' for cid in ('a', 'b'))
    assert all(row(store, cid)['relevance_decision']['verdict'] == 'keep' for cid in ('a', 'b'))


@pytest.fixture(scope='module')
def visible_conversation():
    # Load the production dependency in setup: the call-phase CPU guard measures
    # rollback/visibility work, not the first import of the serving helpers.
    from database.conversations import is_visible_conversation

    return is_visible_conversation


@pytest.mark.parametrize('reason', ['filler_only', 'empty_transcript'])
def test_crash_rollback_preserves_legacy_rule_discard_and_visibility(store, monkeypatch, reason, visible_conversation):
    prior = dict(verdict='discard', decided_by='rule', reason=reason, trigger='capture_end')
    row(store, 'a').update(discarded=False, relevance_decision=prior)
    job = admit(store)
    monkeypatch.setattr(jobs, '_now', lambda: NOW + jobs.LEASE)
    recovery = jobs.begin_recovery(job['job_id'], firestore_client=store[0])
    assert jobs.finish_recovery(job['job_id'], recovery['lease_epoch'], firestore_client=store[0])
    assert row(store, 'a')['relevance_decision'] == prior
    assert not visible_conversation(row(store, 'a'))


def test_pretransfer_crash_is_still_safe_to_roll_back(store, monkeypatch):
    job = admit(store)
    jobs.claim(job['job_id'], firestore_client=store[0])
    assert jobs.renew(job['job_id'], 1, phase='source_retraction', firestore_client=store[0])
    monkeypatch.setattr(jobs, '_now', lambda: NOW + jobs.LEASE + timedelta(seconds=1))
    recovery = jobs.begin_recovery(job['job_id'], firestore_client=store[0])
    assert recovery['recovery'] == 'rollback'
    assert jobs.finish_recovery(job['job_id'], recovery['lease_epoch'], firestore_client=store[0])
    assert all(row(store, cid)['status'] == 'completed' for cid in ('a', 'b'))


def test_sealed_cleanup_replays_with_new_generation_and_preserves_survivor(store, monkeypatch):
    job = admit(store)
    jobs.claim(job['job_id'], firestore_client=store[0])
    jobrow(store, job)['phase'] = 'source_cleanup'
    monkeypatch.setattr(jobs, '_now', lambda: NOW + jobs.LEASE + timedelta(seconds=1))
    recovery = jobs.begin_recovery(job['job_id'], firestore_client=store[0])
    assert recovery['recovery'] == 'resume_cleanup'
    assert recovery['dispatch_generation'] == 2
    assert all(row(store, cid)['status'] == 'merging' for cid in ('a', 'b'))
    assert jobs.claim(job['job_id'], generation=1, firestore_client=store[0]) is None
    assert jobs.claim(job['job_id'], generation=2, firestore_client=store[0])['phase'] == 'source_cleanup'


def test_cleanup_retries_are_bounded_and_keep_survivor_for_manual_recovery(store, monkeypatch):
    job = admit(store)
    jobrow(store, job).update(phase='source_cleanup', attempt_count=5)
    monkeypatch.setattr(jobs, '_now', lambda: NOW + jobs.LEASE + timedelta(seconds=1))
    recovery = jobs.begin_recovery(job['job_id'], firestore_client=store[0])
    assert recovery['recovery'] == 'manual'
    assert jobrow(store, job)['failure_code'] == 'merge_cleanup_exhausted'
    assert all(row(store, cid)['status'] == 'merging' for cid in ('a', 'b'))


def test_completion_and_phase_checkpoint_do_not_accept_stale_workers_or_deleted_sources(store):
    job = admit(store)
    jobs.claim(job['job_id'], firestore_client=store[0])
    row(store, 'b')['deleted'] = True
    assert not jobs.renew(job['job_id'], 1, phase='target_started', firestore_client=store[0])
    assert not jobs.finish(job['job_id'], 2, firestore_client=store[0])
    assert jobs.finish(job['job_id'], 1, firestore_client=store[0])
    assert jobrow(store, job)['status'] == 'completed'


def test_merge_admission_retires_legacy_quiet_debt(store):
    from database.quiet_check_retirement import quiet_check_id
    from google.cloud import firestore

    client, uid = store
    paths = [(jobs.COLLECTION, quiet_check_id(uid, cid)) for cid in ('a', 'b')]
    for path in paths:
        client.rows[path] = {
            'kind': 'listen_quiet_check',
            'status': 'waiting_quiet',
            'dispatch_generation': 3,
            'reconcile_after_at': NOW,
        }
    assert admit(store)
    for path in paths:
        assert client.rows[path]['status'] == 'quiet_done'
        assert client.rows[path]['reconcile_after_at'] is firestore.DELETE_FIELD


def test_merge_rollback_retires_old_debt_and_preserves_reopened_owner(store, monkeypatch):
    from database.quiet_check_retirement import quiet_check_id

    client, uid = store
    job = admit(store)
    paths = [(jobs.COLLECTION, quiet_check_id(uid, cid)) for cid in ('a', 'b')]
    for path in paths:
        client.rows[path] = {
            'kind': 'listen_quiet_check',
            'status': 'waiting_quiet',
            'dispatch_generation': 3,
            'reconcile_after_at': NOW,
        }
    row(store, 'b').update(status='in_progress', merge_job_id='new-owner')
    monkeypatch.setattr(jobs, '_now', lambda: NOW + jobs.LEASE)
    recovery = jobs.begin_recovery(job['job_id'], firestore_client=client)
    assert jobs.finish_recovery(job['job_id'], recovery['lease_epoch'], firestore_client=client)
    assert client.rows[paths[0]]['status'] == 'quiet_done'
    assert client.rows[paths[1]]['status'] == 'waiting_quiet'


def test_old_partial_merge_source_cannot_be_admitted_as_fresh_input(store):
    row(store, 'a')['transcript_corrections_moved_to'] = 'retained-previous-target'
    assert admit(store) is None
    assert all(row(store, cid)['status'] == 'completed' for cid in ('a', 'b'))
    assert not any(tx.creates or tx.updates for tx in store[0].transactions)


def test_semantic_duplicate_hint_without_transfer_receipt_remains_mergeable(store):
    row(store, 'a').update(dream_duplicate=True, dream_duplicate_of='similar-conversation')
    job = admit(store)
    assert job is not None
    assert all(row(store, cid)['merge_job_id'] == job['job_id'] for cid in ('a', 'b'))


@pytest.mark.parametrize('stamped', [False, True])
def test_rollback_stamps_the_settle_time_only_when_missing(store, monkeypatch, stamped):
    monkeypatch.delenv('CONVERSATION_TERMINAL_FAMILY_MODE', raising=False)
    earlier = NOW - timedelta(hours=1)
    if stamped:
        row(store, 'a')['terminal_family_at'] = earlier
    job = admit(store)
    jobs.claim(job['job_id'], firestore_client=store[0])
    monkeypatch.setattr(jobs, '_now', lambda: NOW + jobs.LEASE + timedelta(seconds=1))
    recovery = jobs.begin_recovery(job['job_id'], firestore_client=store[0])
    assert jobs.finish_recovery(job['job_id'], recovery['lease_epoch'], firestore_client=store[0])
    expected = earlier if stamped else NOW + jobs.LEASE + timedelta(seconds=1)
    assert row(store, 'a')['terminal_family_at'] == expected
    assert 'terminal_family' not in row(store, 'a')


def _merged(monkeypatch, source, job):
    """The row of source ``a``, if any, and the merge job that names it, if any."""
    stream = _CollectionRef.stream
    monkeypatch.setattr(_CollectionRef, 'stream', lambda self, timeout=None: stream(self))
    docs = {'users/owner/conversations/a': source} if source else {}
    if job is not None:
        docs[f'{jobs.COLLECTION}/merge-1'] = {
            'kind': jobs.KIND,
            'uid': 'owner',
            'conversation_ids': ['a', 'b'],
            'status': 'completed',
            'merge_target_id': 'merged',
            **job,
        }
    return docs


@pytest.mark.parametrize(
    'source, job, target',
    [
        ({'status': 'completed'}, {}, None),  # Not a source any more, or never one.
        ({'status': 'merging', 'merge_job_id': 'merge-1'}, {'status': 'leased', 'phase': 'source_retraction'}, None),
        ({'status': 'merging', 'merge_job_id': 'merge-1'}, {'status': 'leased', 'phase': 'source_cleanup'}, 'merged'),
        ({'deleted': True, 'sync_merged_into': 'c'}, {}, None),
        (None, {}, 'merged'),
        (None, {'status': 'dead_letter', 'phase': 'recovering'}, None),
        (None, {'uid': 'other'}, None),
        (None, None, None),
    ],
)
def test_a_source_leads_to_its_merged_conversation_once_the_merge_is_final(monkeypatch, source, job, target):
    client = _FakeDb(_merged(monkeypatch, source, job))
    assert jobs.merge_target('owner', 'a', firestore_client=client) == target


@pytest.mark.parametrize('row', [None, {'deleted': True, 'sync_merged_into': 'a-survivor'}], ids=['no row', 'row'])
@pytest.mark.parametrize('marked, target', [({'sync_merged_into': 'merged'}, 'merged'), ({}, None)])
def test_a_conversation_joined_to_a_source_leads_to_the_merged_conversation(monkeypatch, row, marked, target):
    client = _FakeDb({'users/owner/deleted_conversations/a': marked, **_merged(monkeypatch, row, None)})
    assert jobs.merge_target('owner', 'a', firestore_client=client) == target


@pytest.mark.parametrize(
    'source, job, gone',
    [
        ({'status': 'completed'}, {}, False),
        ({'status': 'merging', 'merge_job_id': 'merge-1'}, {}, False),  # Still there, and may be rolled back.
        ({'deleted': True, 'sync_merged_into': 'c'}, {}, False),  # A sync bridge keeps its audio.
        ({'deleted': True, 'sync_merged_into': 'c', 'merge_job_id': 'merge-1'}, {}, True),
        (None, {}, True),
        (None, {'status': 'leased', 'phase': 'source_cleanup'}, True),
        (None, {'status': 'leased', 'phase': 'source_retraction'}, False),
        (None, {'status': 'dead_letter', 'phase': 'recovering'}, False),  # Rolled back, then the user deleted it.
        (None, None, False),  # Gone for another reason: not proof of a merge.
        (None, {'uid': 'other'}, False),
        (None, {'kind': 'conversation'}, False),
        (None, {'conversation_ids': ['b', 'c']}, False),
    ],
)
def test_only_a_merge_that_deleted_the_source_counts_as_merged_away(monkeypatch, source, job, gone):
    docs = _merged(monkeypatch, source, job)
    assert jobs.merged_away('owner', 'a', firestore_client=_FakeDb(docs)) is gone
    docs['users/owner/deleted_conversations/a'] = {'conversation_id': 'a'}  # The owner's deletion explains it.
    assert jobs.merged_away('owner', 'a', firestore_client=_FakeDb(docs)) is False
