"""Enrichment outbox contracts that every future backing store must keep.

Plan C (backend target architecture, workstream C) moves the sync enrichment
outbox (``utils/sync/reprocess.py``) into a neutral ``utils/enrichment``
package and onto a dedicated queue. These tests pin the behaviour the move must
preserve, against today's code and a real Firestore emulator:

1. first-summary dispatch: the wake is scheduled no later than
   ``first_pending_at`` + 120s, regardless of the trailing settle window;
2. coalescing: repeated marks fold into one obligation and one wake;
3. stale-token refusal: a delivery whose token was rotated never runs work;
4. lease expiry: a crashed worker's lease blocks redelivery until it expires,
   then the sweep re-wakes the obligation under a new token;
5. custody transfer: a merged donor's debt moves to the canonical conversation
   without extending its deadline, and the donor's token goes stale;
6. privacy fence: a deleted conversation or blocked owner discards the row
   without running work; invalid redirect topology keeps the debt.

Only the Cloud Tasks client leaf is replaced (captured in memory). Run under a
loopback Firestore emulator, for example::

    cd backend && firebase emulators:exec --only firestore --project demo-omi-isolated-tests \\
        'python -m pytest -m integration tests/integration/test_enrichment_outbox_contract_emulator.py'

No cloud credentials, accounts or production documents are used.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import uuid
from unittest.mock import Mock

import pytest

from database import batch_pipeline_privacy
from database.outbox import Outcome
from database.outbox_firestore import FirestoreEnrichmentOutbox
from database.enrichment_outbox_schema import RECEIPT_OWNER_FIELD, receipt_owner_key
from tests.integration.test_sync_reprocess_emulator import loopback_only_network, store  # noqa: F401
from utils import cloud_tasks
from utils.batch_pipeline import enrichment
from utils.sync import reprocess

pytestmark = pytest.mark.integration

REAL_ENQUEUE = reprocess._enqueue  # type: ignore[reportPrivateUsage]
HANDLER = 'https://fresh.invalid/v2/sync-jobs/run'
SUMMARY = {'structured': {'overview': 'Synthetic summary committed through the normal callback'}}

# Conversation ids this module creates obligations or synthetic conversation
# documents for. Completed first-summary deliveries leave dormant receipts with
# ``uid`` cleared, so the imported ``store`` fixture's ``where('uid', '==', uid)``
# teardown cannot see them; deleting by document key is the only exact handle.
# Deleting a Firestore parent (``users/{uid}``) does not remove subcollections
# either, so the synthetic ``conversations`` documents are deleted explicitly.
MODULE_CONVERSATIONS = ('a', 'b', 'c', 'canonical', 'cycle', 'donor')


def test_fresh_mark_uses_committed_scheduling_metadata(outbox, monkeypatch):
    client, uid, _ = outbox
    now = datetime.now(timezone.utc)
    stamp = {'window_end_at': now.timestamp() + 3600, 'interval': 'day_0_1'}
    metadata = {'created_at': now, 'finished_at': now, 'first_week_summary': stamp}
    client.document(f'users/{uid}/conversations/c').set(metadata)
    read = Mock(side_effect=AssertionError('fresh mark read scheduling metadata again'))
    monkeypatch.setattr(reprocess, '_conversation_scheduling_metadata', read)
    monkeypatch.setattr(reprocess, 'first_week_enabled', lambda: True)

    reprocess.mark(
        uid, 'c', 'en', now=now.timestamp(), fresh_assignment=True, scheduling_metadata=metadata, sync_hold=True
    )

    read.assert_not_called()
    obligation = client.collection(reprocess.COLLECTION).document(reprocess.key(uid, 'c')).get().to_dict()
    assert obligation['first_week_summary'] == stamp
    assert obligation['sync_hold'] is True


@pytest.fixture
def outbox(store, monkeypatch):  # noqa: F811
    """Real outbox IO and real ``_enqueue``; Cloud Tasks calls are captured."""
    client, uid, _ = store

    for name in (
        'DEMAND_PROCESSING_ENABLED',
        'REPEAT_WORK_REVISION_ENABLED',
        'FIRST_SUMMARY_DEADLINE_SECONDS',
        'FIRST_SUMMARY_PRESERVE_ADMITTED_ENABLED',
    ):
        monkeypatch.delenv(name, raising=False)
    tasks: list[dict] = []

    def enqueue_named_task(queue, url, task_id, payload, *, audience=None, invoker_sa=None, schedule_at=None):
        tasks.append(
            {
                'queue': queue,
                'url': url,
                'name': task_id,
                'payload': dict(payload),
                'audience': audience,
                'schedule_at': schedule_at,
            }
        )

    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', enqueue_named_task)
    monkeypatch.setattr(reprocess, '_enqueue', REAL_ENQUEUE)
    # The sweep probes Cloud Tasks for an existing first-summary wake; model an
    # exhausted/missing task so the repair path is exercised.
    monkeypatch.setattr(reprocess, '_wake_exists', lambda _row: False)
    yield client, uid, tasks
    outbox_collection = client.collection(reprocess.COLLECTION)
    for conversation_id in MODULE_CONVERSATIONS:
        outbox_collection.document(reprocess.key(uid, conversation_id)).delete()
        outbox_collection.document(reprocess.key(uid, conversation_id + '\0effects')).delete()
    user = client.collection('users').document(uid)
    for conversation_id in MODULE_CONVERSATIONS:
        user.collection('conversations').document(conversation_id).delete()


@pytest.fixture
def first_summary(monkeypatch):
    monkeypatch.setenv('FIRST_SUMMARY_PRESERVE_ADMITTED_ENABLED', 'true')


def owned(tasks, uid, conversation_id, *, effects_only=False):
    key = obligation_key(uid, conversation_id, effects_only)
    return [task for task in tasks if task['payload']['key'] == key]


def obligation_key(uid, conversation_id, effects_only):
    return reprocess.key(uid, conversation_id + '\0effects' if effects_only else conversation_id)


def row(client, uid, conversation_id, *, effects_only=False):
    return (
        client.collection(reprocess.COLLECTION)
        .document(obligation_key(uid, conversation_id, effects_only))
        .get()
        .to_dict()
    )


def settle_first_summary(client, uid, tasks):
    reprocess.mark(uid, 'c', 'en', now=0)
    pending = row(client, uid, 'c')
    assert reprocess.run(pending['document_id'], pending['task_token'], lambda *_: SUMMARY, now=120) == 'processed'
    settled = row(client, uid, 'c')
    assert settled['summary_seen'] and settled['dormant']
    tasks.clear()


# 1. First-summary dispatch within 120s ------------------------------------------------


@pytest.mark.parametrize('configured_deadline', [None, '600'])
def test_first_summary_wake_is_scheduled_within_120s_of_acceptance(
    outbox, first_summary, monkeypatch, configured_deadline
):
    client, uid, tasks = outbox
    if configured_deadline:
        monkeypatch.setenv('FIRST_SUMMARY_DEADLINE_SECONDS', configured_deadline)  # Clamped to 120.
    accepted = 1_000.0
    reprocess.mark(uid, 'c', 'en', now=accepted)

    stored = row(client, uid, 'c')
    assert stored['first_pending_at'] == accepted
    assert stored['summary_deadline_at'] <= accepted + 120
    assert stored['due_at'] <= accepted + 120  # Not the 600s settle window.
    (task,) = owned(tasks, uid, 'c')
    assert task['schedule_at'] <= math.ceil(accepted + 120)
    assert task['queue'] == 'sync-jobs' and task['url'] == HANDLER and task['audience'] == HANDLER
    assert task['name'] == f"sr-{reprocess.key(uid, 'c')}-{stored['task_token']}"
    assert task['payload'] == {
        'kind': 'sync_reprocess',
        'key': reprocess.key(uid, 'c'),
        'task_token': stored['task_token'],
    }

    process = Mock(return_value=SUMMARY)
    assert reprocess.run(task['payload']['key'], stored['task_token'], process, now=accepted + 120) == 'processed'
    process.assert_called_once_with(uid, 'c', 'en')
    receipt = row(client, uid, 'c')
    assert receipt['summary_seen'] and receipt['dormant'] and receipt['uid'] is None
    assert receipt[RECEIPT_OWNER_FIELD] == receipt_owner_key(uid)


def test_appends_never_extend_the_first_summary_deadline(outbox, first_summary):
    client, uid, tasks = outbox
    reprocess.mark(uid, 'c', 'en', now=1_000)
    reprocess.mark(uid, 'c', 'en', now=1_090)
    stored = row(client, uid, 'c')
    assert stored['first_pending_at'] == 1_000 and stored['summary_deadline_at'] == 1_120
    assert stored['due_at'] == 1_120
    assert [task['schedule_at'] for task in owned(tasks, uid, 'c')] == [1_120]


def test_effects_only_work_uses_the_trailing_settle_window(outbox):
    client, uid, tasks = outbox
    reprocess.mark(uid, 'c', 'en', now=1_000, effects_only=True)
    stored = row(client, uid, 'c', effects_only=True)
    assert 'summary_deadline_at' not in stored and stored['due_at'] == 1_600
    assert [task['schedule_at'] for task in owned(tasks, uid, 'c', effects_only=True)] == [1_600]


# 2. Coalescing -----------------------------------------------------------------------


@pytest.mark.parametrize('fresh_assignment', [False, True])
def test_repeated_marks_coalesce_into_one_obligation_and_one_wake(outbox, fresh_assignment):
    client, uid, tasks = outbox
    settle_first_summary(client, uid, tasks)
    for offset in range(5):
        reprocess.mark(uid, 'c', 'en', now=1_000 + offset, fresh_assignment=fresh_assignment)
    stored = row(client, uid, 'c')
    assert stored['version'] == 6  # The initial summary and five refresh marks.
    assert stored['due_at'] == 1_604  # Trailing edge of the latest update.
    (task,) = owned(tasks, uid, 'c')
    assert task['payload']['task_token'] == stored['task_token']
    docs = list(client.collection(reprocess.COLLECTION).where('uid', '==', uid).stream())
    assert [doc.id for doc in docs] == [reprocess.key(uid, 'c')]

    process = Mock(return_value=None)
    assert reprocess.run(stored['document_id'], stored['task_token'], process, now=1_604) == 'processed'
    process.assert_called_once_with(uid, 'c', 'en')
    assert row(client, uid, 'c') is None


def test_obligations_are_keyed_per_owner_and_conversation(outbox):
    client, uid, tasks = outbox
    reprocess.mark(uid, 'a', 'en', now=0)
    reprocess.mark(uid, 'b', 'en', now=0)
    assert reprocess.key(uid, 'a') != reprocess.key(uid, 'b')
    assert len(owned(tasks, uid, 'a')) == len(owned(tasks, uid, 'b')) == 1


# 3. Stale-token refusal --------------------------------------------------------------


def test_stale_or_unknown_tokens_never_run_work(outbox):
    client, uid, tasks = outbox
    reprocess.mark(uid, 'c', 'en', now=0)
    key = reprocess.key(uid, 'c')
    original = row(client, uid, 'c')['task_token']
    process = Mock(side_effect=AssertionError('stale delivery must not run'))

    assert reprocess.run(key, uuid.uuid4().hex, process, now=600) == 'stale'
    assert reprocess.run(reprocess.key(uid, 'missing'), original, process, now=600) == 'stale'

    # An early delivery defers and rotates the token; the old token is fenced.
    assert reprocess.run(key, original, process, now=10) == 'deferred'
    rotated = row(client, uid, 'c')['task_token']
    assert rotated != original and owned(tasks, uid, 'c')[-1]['payload']['task_token'] == rotated
    assert reprocess.run(key, original, process, now=600) == 'stale'

    work = Mock(return_value=SUMMARY)
    assert reprocess.run(key, rotated, work, now=600) == 'processed'
    work.assert_called_once()
    assert reprocess.run(key, rotated, process, now=601) == 'stale'  # Replay after completion.


def test_batch_task_adapter_rejects_malformed_bindings_before_any_io(outbox, monkeypatch):
    # The adapter's privacy fence and the outbox share this client accessor.
    fail_fast = Mock(side_effect=AssertionError('malformed bindings must not reach Firestore'))
    monkeypatch.setattr(reprocess, 'get_firestore_client', fail_fast)
    with pytest.raises(ValueError):
        enrichment.run_enrichment('not-a-key', uuid.uuid4().hex, process=Mock())
    with pytest.raises(ValueError):
        enrichment.run_enrichment('0' * 64, 'not-a-token', process=Mock())
    fail_fast.assert_not_called()


# 4. Lease expiry repaired by the sweep ------------------------------------------------


@pytest.mark.parametrize(
    ('summary_policy', 'lease_seconds'),
    [(False, reprocess.LEASE_SECONDS), (True, reprocess.FIRST_SUMMARY_LEASE_SECONDS)],
)
def test_crashed_worker_lease_blocks_until_expiry_then_sweep_rewakes(
    outbox, monkeypatch, summary_policy, lease_seconds
):
    client, uid, tasks = outbox
    if summary_policy:
        monkeypatch.setenv('FIRST_SUMMARY_PRESERVE_ADMITTED_ENABLED', 'true')
    else:
        settle_first_summary(client, uid, tasks)
    reprocess.mark(uid, 'c', 'en', now=600)
    key = reprocess.key(uid, 'c')
    original = row(client, uid, 'c')
    claimed_at, token = original['due_at'], original['task_token']

    with pytest.raises(RuntimeError):
        reprocess.run(key, token, Mock(side_effect=RuntimeError('worker dies')), now=claimed_at)
    leased = row(client, uid, 'c')
    assert leased['lease_until'] == claimed_at + lease_seconds and leased['owner']

    # Redelivery of the same task while leased is refused without running work.
    assert reprocess.run(key, token, Mock(side_effect=AssertionError()), now=claimed_at + 1) == 'busy'
    wakes = len(owned(tasks, uid, 'c'))
    assert reprocess.sweep(now=claimed_at + lease_seconds - 1)['error'] == 0
    assert len(owned(tasks, uid, 'c')) == wakes  # Active lease: no repair.

    expired = claimed_at + lease_seconds
    assert reprocess.sweep(now=expired)['error'] == 0
    repaired = row(client, uid, 'c')
    delivered = owned(tasks, uid, 'c')
    assert len(delivered) == wakes + 1
    assert repaired['task_token'] != token
    assert delivered[-1]['payload']['task_token'] == repaired['task_token']

    assert reprocess.run(key, token, Mock(side_effect=AssertionError()), now=expired + 1) == 'stale'
    process = Mock(return_value=SUMMARY)
    assert reprocess.run(key, repaired['task_token'], process, now=expired + 1) == 'processed'
    process.assert_called_once_with(uid, 'c', 'en')


def test_sweep_repairs_a_lost_enqueue_between_mark_and_dispatch(outbox, monkeypatch):
    client, uid, tasks = outbox

    capture = cloud_tasks.enqueue_named_task
    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', Mock(side_effect=RuntimeError('lost enqueue ack')))
    with pytest.raises(RuntimeError):
        reprocess.mark(uid, 'c', 'en', now=0)  # The caller sees the failure; the obligation stays durable.
    assert row(client, uid, 'c') is not None and not owned(tasks, uid, 'c')
    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', capture)
    assert reprocess.sweep(now=600)['error'] == 0
    (task,) = owned(tasks, uid, 'c')
    process = Mock(return_value=SUMMARY)
    assert reprocess.run(task['payload']['key'], task['payload']['task_token'], process, now=600) == 'processed'


# 5. Custody transfer on redirect ------------------------------------------------------


def test_redirect_transfers_custody_without_extending_the_deadline(outbox, first_summary):
    client, uid, tasks = outbox
    user = client.collection('users').document(uid)
    user.collection('conversations').document('canonical').set(
        {'id': 'canonical', 'owner_uid': uid, 'status': 'completed'}
    )
    user.collection('conversations').document('donor').set(
        {'id': 'donor', 'owner_uid': uid, 'deleted': True, 'sync_merged_into': 'canonical'}
    )
    reprocess.mark(uid, 'donor', 'en', now=0)
    reprocess.mark(uid, 'canonical', 'en', now=60)
    donor_key, donor_token = reprocess.key(uid, 'donor'), row(client, uid, 'donor')['task_token']

    def redirect(*_):
        reprocess.summary_delivery.PROCESS_CONTEXT.get()['redirect_to'] = 'canonical'

    assert reprocess.run(donor_key, donor_token, redirect, now=120) == 'redirected'
    assert row(client, uid, 'donor') is None
    canonical = row(client, uid, 'canonical')
    assert canonical['first_pending_at'] == 0  # Earliest acceptance wins.
    assert canonical['summary_deadline_at'] == canonical['due_at'] == 120
    assert canonical['version'] == 2 and not canonical.get('summary_seen')
    assert owned(tasks, uid, 'canonical')[-1]['payload']['task_token'] == canonical['task_token']

    assert reprocess.run(donor_key, donor_token, Mock(side_effect=AssertionError()), now=121) == 'stale'
    process = Mock(return_value=SUMMARY)
    assert reprocess.run(canonical['document_id'], canonical['task_token'], process, now=121) == 'processed'
    process.assert_called_once_with(uid, 'canonical', 'en')
    assert row(client, uid, 'canonical')['summary_seen']


# 6. Privacy fence ---------------------------------------------------------------------


@pytest.mark.parametrize('interrupt', [False, True], ids=['complete-wipe', 'rootless-retry'])
def test_account_erasure_removes_detached_receipts_and_active_obligations(
    outbox, first_summary, monkeypatch, interrupt
):
    from database import user_data_deletion
    from database._client import delete_collection_recursive

    client, uid, _ = outbox
    owner = client.collection('users').document(uid)
    collection = client.collection(reprocess.COLLECTION)
    # A current receipt whose source has already gone, produced by the real worker.
    current_id = reprocess.key(uid, 'a')
    reprocess.mark(uid, 'a', 'en', now=0)
    token = row(client, uid, 'a')['task_token']
    assert reprocess.run(current_id, token, Mock(return_value=SUMMARY), now=120) == 'processed'
    assert row(client, uid, 'a')[RECEIPT_OWNER_FIELD] == receipt_owner_key(uid)

    # Legacy receipts can be located through either a conversation or its deletion tombstone.
    owner.collection('conversations').document('b').set({'id': 'b'})
    owner.collection('deleted_conversations').document('c').set({'id': 'c'})
    legacy = {'uid': None, 'dormant': True, 'summary_seen': True}
    collection.document(reprocess.key(uid, 'b')).set(legacy)
    collection.document(reprocess.key(uid, 'c')).set(legacy)
    reprocess.mark(uid, 'active', 'en', now=0, effects_only=True)
    active_id = reprocess.key(uid, 'active\0effects')

    historical = collection.document(reprocess.key(uid, 'untraceable'))
    other_uid = 'other-' + uid
    other = collection.document(reprocess.key(other_uid, 'b'))
    historical.set(legacy)
    other.set({**legacy, RECEIPT_OWNER_FIELD: receipt_owner_key(other_uid)})

    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda _uid: None)
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(user_data_deletion, 'account_authority_writer_enabled', lambda: False)
    monkeypatch.setattr(user_data_deletion, 'search_apps_db', lambda *a, **kw: [])
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda *a: None)
    real_purge = user_data_deletion.purge_finalization_jobs

    def interrupt_after_subtree(*args):
        assert not owner.get().exists
        assert not list(owner.collection('conversations').list_documents())
        raise RuntimeError('interrupted after subtree deletion')

    try:
        if interrupt:
            monkeypatch.setattr(user_data_deletion, 'purge_finalization_jobs', interrupt_after_subtree)
            with pytest.raises(RuntimeError, match='interrupted after subtree deletion'):
                user_data_deletion.purge_user_subtree(uid, client, delete_collection_recursive)
            assert row(client, uid, 'b') is None and row(client, uid, 'c') is None
            assert collection.document(current_id).get().exists
            monkeypatch.setattr(user_data_deletion, 'purge_finalization_jobs', real_purge)

        for _ in range(2):
            assert user_data_deletion.purge_user_subtree(uid, client, delete_collection_recursive)['status'] == 'ok'
            for document_id in (current_id, active_id, reprocess.key(uid, 'b'), reprocess.key(uid, 'c')):
                assert not collection.document(document_id).get().exists
            assert other.get().exists and historical.get().exists
    finally:
        owner.collection('deleted_conversations').document('c').delete()
        collection.document(active_id).delete()
        historical.delete()
        other.delete()


def _blocked_by_user_deletion(client, uid):
    client.collection('users').document(uid).collection('deleted_conversations').document('c').set({'deleted': True})


def _blocked_by_privacy_generation(client, uid):
    batch_pipeline_privacy.advance_privacy_generation(client, uid, blocked=True)


def _blocked_by_account_deletion(client, uid):
    client.collection('account_deletions').document(uid).set({'wipe_status': 'pending'})


@pytest.mark.parametrize(
    'block', [_blocked_by_user_deletion, _blocked_by_privacy_generation, _blocked_by_account_deletion]
)
@pytest.mark.parametrize('before_delivery', [True, False], ids=['before-delivery', 'after-entry-check'])
def test_privacy_blocked_row_is_discarded_without_running_work(outbox, block, before_delivery, monkeypatch):
    # Each case gets a fresh synthetic owner. Its durable privacy markers stay
    # intact until the isolated emulator shuts down.
    client, uid, _ = outbox
    client.collection('users').document(uid).collection('conversations').document('c').set({'id': 'c'})
    reprocess.mark(uid, 'c', 'en', now=0)
    key, token = reprocess.key(uid, 'c'), row(client, uid, 'c')['task_token']
    process = Mock(side_effect=AssertionError('blocked work must not run'))
    if before_delivery:
        block(client, uid)
        assert enrichment.run_enrichment(key, token, now=600, process=process) == 'superseded'
    else:
        real_discard = enrichment.discard_blocked

        def fence_then_block(document_id: str) -> bool:
            result = real_discard(document_id)
            if not result:
                # Land the marker between the entry and claimed-callback fences.
                block(client, uid)
            return result

        with monkeypatch.context() as intercepted:
            intercepted.setattr(enrichment, 'discard_blocked', fence_then_block)
            assert enrichment.run_enrichment(key, token, now=600, process=process) == 'processed'

    assert row(client, uid, 'c') is None
    assert enrichment.run_enrichment(key, token, now=601, process=process) == 'stale'
    process.assert_not_called()


def test_invalid_redirect_topology_keeps_the_debt(outbox):
    client, uid, _ = outbox
    conversation = client.collection('users').document(uid).collection('conversations').document('cycle')
    conversation.set({'id': 'cycle', 'deleted': True, 'sync_merged_into': 'cycle'})
    try:
        reprocess.mark(uid, 'cycle', 'en', now=0)
        assert enrichment.discard_blocked(reprocess.key(uid, 'cycle')) is False
        assert row(client, uid, 'cycle') is not None
    finally:
        conversation.delete()


@pytest.mark.parametrize('fresh_assignment', [False, True])
def test_delayed_mark_cannot_recreate_a_purged_outbox_binding(outbox, monkeypatch, fresh_assignment):
    from utils.enrichment import row_cas

    client, uid, tasks = outbox
    key = reprocess.key(uid, 'c')
    write_live_binding = row_cas._write_live_binding

    def wipe_before_commit(*args):
        client.collection('account_deletions').document(uid).set({'wipe_status': 'completed'})
        return write_live_binding(*args)

    monkeypatch.setattr(row_cas, '_write_live_binding', wipe_before_commit)
    reprocess.mark(uid, 'c', 'en', now=600, fresh_assignment=fresh_assignment)
    assert not client.collection(reprocess.COLLECTION).document(key).get().exists
    assert not owned(tasks, uid, 'c')


@pytest.mark.parametrize('legacy', [True, False], ids=['legacy', 'enrichment'])
def test_defer_cannot_wake_after_account_deletion_starts(outbox, legacy):
    from database.outbox import Claim
    from utils.conversations.summary_delivery import PROCESS_CONTEXT

    client, uid, tasks = outbox
    client.collection('users').document(uid).collection('conversations').document('c').set({'id': 'c'})
    reprocess.mark(uid, 'c', 'en', now=0)
    key, token = reprocess.key(uid, 'c'), row(client, uid, 'c')['task_token']
    marker = client.collection('account_deletions').document(uid)
    if legacy:

        def defer_during_deletion(*_args):
            marker.set({'wipe_status': 'pending'})
            PROCESS_CONTEXT.get().update(defer_reason='conversation_missing', defer_until=1200)

        assert reprocess.run(key, token, defer_during_deletion, now=600) == 'superseded'
    else:
        store = FirestoreEnrichmentOutbox(client, create_wake=Mock(side_effect=AssertionError('stale wake enqueued')))
        claim = store.claim_key(key, token, 120, now=600)
        assert isinstance(claim, Claim)
        marker.set({'wipe_status': 'pending'})
        assert store.defer(claim, 1200, 'conversation_missing', now=601) is None
    assert row(client, uid, 'c')['task_token'] == token
    assert len(owned(tasks, uid, 'c')) == 1


def test_stale_wake_cannot_discard_the_current_obligation(outbox, monkeypatch):
    client, uid, _ = outbox
    client.collection('users').document(uid).collection('conversations').document('c').set({'id': 'c'})
    reprocess.mark(uid, 'c', 'en', now=0)
    key = reprocess.key(uid, 'c')
    current_token = row(client, uid, 'c')['task_token']
    _blocked_by_privacy_generation(client, uid)
    privacy_check = Mock(wraps=batch_pipeline_privacy.assert_batch_write_allowed)
    monkeypatch.setattr('utils.enrichment.custody.assert_batch_write_allowed', privacy_check)
    store = FirestoreEnrichmentOutbox(client)

    assert store.claim_key(key, uuid.uuid4().hex, 120, now=600) is Outcome.STALE
    privacy_check.assert_not_called()
    assert row(client, uid, 'c')['task_token'] == current_token

    assert store.claim_key(key, current_token, 120, now=601) is Outcome.DISCARDED
    privacy_check.assert_called_once()
    assert row(client, uid, 'c') is None


@pytest.mark.parametrize('change', ['none', 'rotated_wake', 'lost_lease', 'tombstone', 'purge', 'account_deletion'])
def test_owner_refusal_parks_under_live_privacy_authority(outbox, change):
    from database.outbox import Claim

    client, uid, _ = outbox
    user = client.collection('users').document(uid)
    source = user.collection('conversations').document('c')
    marker = client.collection('account_deletions').document(uid)
    tombstone = user.collection('deleted_conversations').document('c')
    source.set({'id': 'c', 'sync_content_revision': 1})
    reprocess.mark(uid, 'c', 'en', now=0, sync_hold=True)
    key = reprocess.key(uid, 'c')
    ref = client.collection(reprocess.COLLECTION).document(key)
    token = ref.get().get('task_token')
    wake = Mock()
    store = FirestoreEnrichmentOutbox(client, create_wake=wake)
    claim = store.claim_key(key, token, 120, now=600)
    assert isinstance(claim, Claim)
    source.update({'finalization_engine': 'go'})
    if change == 'rotated_wake':
        token = uuid.uuid4().hex
        ref.update({'task_token': token})
    elif change == 'lost_lease':
        ref.update({'owner': 'successor', 'lease_until': 800})
    elif change == 'tombstone':
        tombstone.set({'deleted': True})
    elif change == 'purge':
        batch_pipeline_privacy.advance_privacy_generation(client, uid, blocked=False)
    elif change == 'account_deletion':
        marker.set({'wipe_status': 'pending'})

    try:
        result = store.defer(claim, 1200, reprocess.FINALIZATION_OWNER_REFUSAL, now=601)
        saved = ref.get().to_dict()
        if change in ('none', 'rotated_wake'):
            assert result == token
            assert reprocess.ownership_parked(saved)
            assert saved['task_token'] == token
            assert saved['owner'] is None
        elif change == 'lost_lease':
            assert result is None
            assert saved['owner'] == 'successor'
            assert not reprocess.ownership_parked(saved)
        else:
            assert result is None
            assert saved is None
        wake.assert_not_called()
    finally:
        if change == 'account_deletion':
            marker.delete()
        elif change == 'tombstone':
            tombstone.delete()


@pytest.mark.parametrize(
    'created_at,exports_source,should_park',
    [(1, True, True), (400_000, True, False), (None, True, False), (1, False, True)],
)
def test_claim_reuses_its_privacy_transaction_reads(outbox, monkeypatch, created_at, exports_source, should_park):
    from database.outbox import Claim
    from google.cloud.firestore_v1.document import DocumentReference

    client, uid, _ = outbox
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    source = client.collection('users').document(uid).collection('conversations').document('c')
    source.set({'id': 'c', 'created_at': created_at} if created_at is not None else {'id': 'c'})
    reprocess.mark(uid, 'c', 'en', now=400_000)
    key = reprocess.key(uid, 'c')
    token = row(client, uid, 'c')['task_token']
    get = DocumentReference.get
    outbox_reads = []
    source_reads = []

    def count_get(ref, *args, **kwargs):
        if ref.path == f'{reprocess.COLLECTION}/{key}':
            outbox_reads.append(kwargs.get('transaction'))
        elif ref.path == source.path:
            source_reads.append((kwargs.get('transaction'), kwargs.get('field_paths')))
        return get(ref, *args, **kwargs)

    def check_privacy(*args, **kwargs):
        result = batch_pipeline_privacy.assert_batch_write_allowed(*args, **kwargs)
        if not exports_source:
            # A certified memo can allow without exporting a source row.
            kwargs['live_conversations_out'].clear()
        return result

    privacy_check = Mock(wraps=check_privacy)
    monkeypatch.setattr(DocumentReference, 'get', count_get)
    monkeypatch.setattr('utils.enrichment.custody.assert_batch_write_allowed', privacy_check)

    claim = FirestoreEnrichmentOutbox(client).claim_key(key, token, 120, now=400_600)

    assert len(outbox_reads) == 1 and outbox_reads[0] is not None
    transaction = outbox_reads[0]
    privacy_check.assert_called_once()
    assert privacy_check.call_args.args == (client, transaction, uid)
    assert privacy_check.call_args.kwargs['conversation_ids'] == ['c']
    assert source_reads == [(transaction, None)] + ([] if exports_source else [(transaction, ['created_at'])])
    saved = row(client, uid, 'c')
    if should_park:
        assert claim is Outcome.STALE
        assert saved['age_gate_parked']
        assert saved['task_token'] != token
    else:
        assert isinstance(claim, Claim)
        assert saved['owner'] == claim.lease_token


def test_held_delivery_reuses_the_authorized_source_version(outbox, monkeypatch):
    from google.cloud.firestore_v1.document import DocumentReference

    from utils.enrichment.consumer import EnrichmentConsumer
    from utils.sync import go_finalization, processing_hold
    from utils.workers.consumer import run_push

    client, uid, _ = outbox
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '0')
    source = client.collection('users').document(uid).collection('conversations').document('c')
    source.set(
        {
            'id': 'c',
            'source': 'omi',
            'status': 'completed',
            'data_protection_level': 'standard',
            'sync_content_revision': 1,
            'has_photos': False,
            processing_hold.FIELD: {'held': True, processing_hold.GO_CANDIDATE: True},
        }
    )
    reprocess.mark(uid, 'c', 'en', now=0, sync_hold=True)
    key = reprocess.key(uid, 'c')
    original = row(client, uid, 'c')
    get = DocumentReference.get
    version = get(source).update_time
    reads = []

    def count_get(ref, *args, **kwargs):
        if ref.path == source.path:
            reads.append(kwargs.get('transaction'))
        return get(ref, *args, **kwargs)

    def process(owner, conversation, _language):
        observed, completed = go_finalization.callback_source(owner, conversation, force=False)
        assert not completed
        assert observed['sync_content_revision'] == 1
        assert observed['updated_at'] == version
        return SUMMARY

    monkeypatch.setattr(DocumentReference, 'get', count_get)
    monkeypatch.setattr('utils.enrichment.callback.enrich_conversation', process)
    store = FirestoreEnrichmentOutbox(client)
    result = run_push(EnrichmentConsumer(store), store, key, original['task_token'], now=original['due_at'])

    assert result.outcome is Outcome.DONE
    assert len(reads) == 1 and reads[0] is not None


@pytest.mark.parametrize(
    'authority', ['active', 'byok', 'expired_byok', 'account_deletion', 'tombstone', 'expired_lease']
)
def test_ready_hold_pins_with_the_claim_before_posting(outbox, monkeypatch, authority):
    import httpx
    from google.cloud.firestore_v1.document import DocumentReference

    from database.outbox import Claim
    from utils.enrichment.consumer import EnrichmentConsumer
    from utils.sync import go_finalization, processing_hold

    client, uid, _ = outbox
    user = client.collection('users').document(uid)
    source = user.collection('conversations').document('c')
    marker = client.collection('account_deletions').document(uid)
    tombstone = user.collection('deleted_conversations').document('c')
    source.set(
        {
            'id': 'c',
            'owner_uid': uid,
            'source': 'omi',
            'status': 'completed',
            'data_protection_level': 'standard',
            'sync_content_revision': 1,
            processing_hold.FIELD: {
                'held': True,
                'pending_since': 1,
                'last_content_at': 1,
                processing_hold.GO_CANDIDATE: True,
            },
        }
    )
    reprocess.mark(uid, 'c', 'en', now=1, sync_hold=True)
    key = reprocess.key(uid, 'c')
    original = row(client, uid, 'c')
    if authority in ('byok', 'expired_byok'):
        last_seen = datetime.now(timezone.utc) - timedelta(days=8 if authority == 'expired_byok' else 0)
        user.update({'byok': {'active': True, 'last_seen_at': last_seen}})
    if authority == 'account_deletion':
        marker.set({'wipe_status': 'deletion_started'})
    if authority == 'tombstone':
        tombstone.set({'deleted': True})

    reads = []
    user_transactions = []
    get = DocumentReference.get

    def count_get(document, *args, **kwargs):
        if document == user:
            user_transactions.append(kwargs.get('transaction'))
        if document in (marker, tombstone):
            reads.append(document)
        return get(document, *args, **kwargs)

    def lost_response(*args):
        assert source.get().get('finalization_engine') == 'pending'
        observed = row(client, uid, 'c')
        assert observed['task_token'] == original['task_token']
        assert observed == original
        assert args[-1]['source_revision'] == 1
        wake = client.collection(reprocess.COLLECTION).document(key).get()
        assert args[-1]['outbox_snapshot'] == {
            'update_time': wake.update_time.isoformat(),
            'due_at': original['due_at'],
        }
        raise httpx.ReadTimeout('fixture lost the admission response')

    post = Mock(side_effect=lost_response)
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '0')
    monkeypatch.setattr(go_finalization, '_post', post)
    monkeypatch.setattr(go_finalization, '_control_endpoint', lambda: ('https://worker.invalid', 'fixture'))
    monkeypatch.setattr(go_finalization, 'select_new_source', lambda _uid: True)
    monkeypatch.setattr(DocumentReference, 'get', count_get)

    def process(owner, conversation, _language):
        observed, completed = go_finalization.callback_source(owner, conversation, force=False)
        assert not completed
        go_finalization.admit_ready_hold(owner, conversation, observed)
        return SUMMARY

    monkeypatch.setattr('utils.enrichment.callback.enrich_conversation', process)
    store = FirestoreEnrichmentOutbox(client)
    if authority == 'expired_lease':
        client.collection(reprocess.COLLECTION).document(key).update({'owner': 'previous', 'lease_until': 1})
        claim = store.claim_key(key, original['task_token'], 120, now=max(1000, original['due_at']), pin_ready_go=True)
        assert isinstance(claim, Claim) and claim.lease_token != 'previous'
        assert row(client, uid, 'c')['owner'] == claim.lease_token
        assert source.get().get(processing_hold.FIELD)['held'] is True
        return
    try:
        result = EnrichmentConsumer(store).run_push(key, original['task_token'], now=max(1000, original['due_at']))
    finally:
        if authority == 'account_deletion':
            marker.delete()
    pending = source.get().to_dict()
    if authority in ('active', 'expired_byok'):
        post.assert_called_once()
        assert result.outcome is Outcome.RETRY
        assert pending['finalization_engine'] == 'pending'
        assert pending[processing_hold.FIELD]['held'] is False
        assert row(client, uid, 'c').get('owner') is None
        assert reads == [marker, tombstone]
        assert len(user_transactions) == 1 and user_transactions[0] is not None
        assert row(client, uid, 'c') == original
        retry = EnrichmentConsumer(store).run_push(key, original['task_token'], now=max(1000, original['due_at']) + 1)
        assert retry.outcome is Outcome.RETRY
        assert post.call_count == 2
        assert post.call_args_list[0] == post.call_args_list[1]
        assert row(client, uid, 'c') == original
    else:
        post.assert_not_called()
        assert 'finalization_engine' not in pending
        if authority == 'byok':
            assert result.outcome is Outcome.DONE
        else:
            assert result.outcome is Outcome.DISCARDED


@pytest.mark.parametrize('privacy_change', ['account_deletion', 'purge', 'tombstone'])
@pytest.mark.parametrize('bound', [False, True])
def test_go_lost_response_redelivery_discards_when_privacy_changes(outbox, monkeypatch, privacy_change, bound):
    import httpx

    from utils.enrichment.consumer import EnrichmentConsumer
    from utils.sync import go_finalization, processing_hold

    client, uid, _ = outbox
    user = client.collection('users').document(uid)
    source = user.collection('conversations').document('c')
    marker = client.collection('account_deletions').document(uid)
    tombstone = user.collection('deleted_conversations').document('c')
    source.set(
        {
            'id': 'c',
            'owner_uid': uid,
            'source': 'omi',
            'status': 'completed',
            'data_protection_level': 'standard',
            'sync_content_revision': 1,
            processing_hold.FIELD: {
                'held': True,
                'pending_since': 1,
                'last_content_at': 1,
                processing_hold.GO_CANDIDATE: True,
            },
        }
    )
    reprocess.mark(uid, 'c', 'en', now=1, sync_hold=True)
    key = reprocess.key(uid, 'c')
    original = row(client, uid, 'c')
    assert original is not None
    now = max(1000, original['due_at'])

    def bind_and_drop(_origin, _audience, body):
        assert source.get().get('finalization_engine') == 'pending'
        if bound:
            source.update(
                {
                    'status': 'processing',
                    'finalization_engine': 'go',
                    'finalization_owner_epoch': body['pending_epoch'] + 1,
                    'go_finalization_custody': {'status': 'queued', 'source_revision': body['source_revision']},
                }
            )
        raise httpx.ReadTimeout('fixture lost the admission response')

    post = Mock(side_effect=bind_and_drop)
    process = Mock(side_effect=AssertionError('bound Go custody must avoid the Python callback'))
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '0')
    monkeypatch.setattr(go_finalization, '_post', post)
    monkeypatch.setattr(go_finalization, '_control_endpoint', lambda: ('https://worker.invalid', 'fixture'))
    monkeypatch.setattr(go_finalization, 'select_new_source', lambda _uid: True)
    monkeypatch.setattr('utils.enrichment.callback.enrich_conversation', process)
    consumer = EnrichmentConsumer(FirestoreEnrichmentOutbox(client))
    assert consumer.run_push(key, original['task_token'], now=now).outcome is Outcome.RETRY
    try:
        if privacy_change == 'account_deletion':
            marker.set({'wipe_status': 'deletion_started'})
        elif privacy_change == 'purge':
            batch_pipeline_privacy.advance_privacy_generation(client, uid, blocked=False)
        else:
            tombstone.set({'deleted': True})
        result = consumer.run_push(key, original['task_token'], now=now + 1)
    finally:
        if privacy_change == 'account_deletion':
            marker.delete()
        elif privacy_change == 'tombstone':
            tombstone.delete()
    post.assert_called_once()
    process.assert_not_called()
    assert result.outcome is Outcome.DISCARDED
    assert row(client, uid, 'c') is None


@pytest.mark.parametrize(
    'source_state', ['in_flight', 'discarded', 'summarized', 'deletion_started', 'purging', 'leased']
)
def test_verified_go_hold_settles_or_parks_without_callback(outbox, monkeypatch, source_state):
    from database.outbox import Claim
    from utils.enrichment.consumer import EnrichmentConsumer
    from utils.workers.consumer import run_push

    client, uid, _ = outbox
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '0')
    source = client.collection('users').document(uid).collection('conversations').document('c')
    metadata = {'finalization_engine': 'go', 'sync_content_revision': 1, 'id': 'c', 'owner_uid': uid}
    if source_state not in ('in_flight', 'leased'):
        metadata['go_finalization_custody'] = {
            'status': 'completed',
            'fanout_status': 'completed',
            'go_fanout_sync_revision': 1,
        }
    if source_state in ('discarded', 'deletion_started', 'purging'):
        metadata.update(
            discarded=True, go_sync_minimum_discarded=True, summary_discard_receipted=True, summary_output_present=False
        )
    if source_state == 'summarized':
        metadata.update(SUMMARY)
    source.set(metadata)
    reprocess.mark(uid, 'c', 'en', now=0, sync_hold=True)
    key = reprocess.key(uid, 'c')
    original = row(client, uid, 'c')
    due = original['due_at']
    token = original['task_token']
    store = FirestoreEnrichmentOutbox(client)
    assert store.claim_key(key, 'a' * 32, 120, now=due) is Outcome.STALE
    if source_state == 'summarized':
        assert isinstance(store.claim_key(key, token, 120, now=due), Claim)
        return
    marker = client.collection('account_deletions').document(uid)
    if source_state == 'deletion_started':
        marker.set({'wipe_status': 'deletion_started'})
    if source_state == 'purging':
        batch_pipeline_privacy.advance_privacy_generation(client, uid, blocked=False)
    if source_state == 'leased':
        client.collection(reprocess.COLLECTION).document(key).update({'owner': 'worker', 'lease_until': due + 60})
    callback = Mock(side_effect=AssertionError('verified Go ownership must avoid the Python callback'))
    try:
        result = run_push(EnrichmentConsumer(store, process=callback), store, key, token, now=due)
    finally:
        if source_state == 'deletion_started':
            marker.delete()
    callback.assert_not_called()
    latest = row(client, uid, 'c')
    if source_state == 'in_flight':
        assert result.outcome is Outcome.DEFERRED
        assert reprocess.ownership_parked(latest)
        assert latest['task_token'] == token and latest['owner'] is None
        assert latest.get('claim_attempts') == original.get('claim_attempts')
    elif source_state == 'leased':
        assert result.outcome is Outcome.BUSY
        assert latest['owner'] == 'worker' and latest['lease_until'] == due + 60
    else:
        assert result.outcome is (Outcome.DONE if source_state == 'discarded' else Outcome.DISCARDED)
        assert latest is None


@pytest.mark.parametrize('source_state', ['delivered', 'missing_summary', 'new_revision', 'deletion_started'])
def test_completed_go_summary_settles_under_claim_fence(outbox, monkeypatch, source_state):
    from utils.enrichment.consumer import EnrichmentConsumer

    client, uid, _ = outbox
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '0')
    source = client.collection('users').document(uid).collection('conversations').document('c')
    source.set(
        {
            'id': 'c',
            'owner_uid': uid,
            'status': 'completed',
            'data_protection_level': 'standard',
            'finalization_engine': 'go',
            'sync_content_revision': 2 if source_state == 'new_revision' else 1,
            'summary_output_present': True,
            'structured': {} if source_state == 'missing_summary' else SUMMARY['structured'],
            'go_finalization_custody': {
                'status': 'completed',
                'terminal_outcome': 'success',
                'fanout_status': 'completed',
                'go_fanout_sync_revision': 1,
            },
        }
    )
    reprocess.mark(uid, 'c', 'en', now=0, sync_hold=True)
    key = reprocess.key(uid, 'c')
    released_fields = {'deferred_reason': None, 'finalization_owner_parked': False, 'wake_check_after': 0}
    if source_state == 'delivered':
        client.collection(reprocess.COLLECTION).document(key).update(released_fields)
    elif source_state == 'missing_summary':
        client.collection(reprocess.COLLECTION).document(key).update({'wake_check_after': 1200})
    original = row(client, uid, 'c')
    callback = Mock(return_value=SUMMARY)
    monkeypatch.setattr('utils.enrichment.callback.enrich_conversation', callback)
    marker = client.collection('account_deletions').document(uid)
    if source_state == 'deletion_started':
        marker.set({'wipe_status': 'deletion_started'})
    try:
        result = EnrichmentConsumer(FirestoreEnrichmentOutbox(client)).run_push(
            key, original['task_token'], now=original['due_at']
        )
    finally:
        if source_state == 'deletion_started':
            marker.delete()
    latest = row(client, uid, 'c')
    if source_state == 'missing_summary':
        callback.assert_called_once()
    else:
        callback.assert_not_called()
    if source_state == 'deletion_started':
        assert result.outcome is Outcome.DISCARDED
        assert latest is None
    elif source_state == 'new_revision':
        assert result.outcome is Outcome.DEFERRED
        assert reprocess.ownership_parked(latest)
    else:
        assert result.outcome is Outcome.DONE
        assert latest['summary_seen'] and latest['dormant']
        assert latest['uid'] is None and latest['conversation_id'] is None
        assert latest['dispatch'] is None
        assert latest['task_token'] == original['task_token']
        assert latest['claim_attempts'] == 1
        assert released_fields.keys().isdisjoint(latest)


@pytest.mark.parametrize('change', [None, 'deletion', 'purge', 'tombstone', 'new_revision', 'rotated_wake'])
@pytest.mark.parametrize('settlement', ['summary', 'discard', 'short_keep'])
def test_sweep_settles_current_go_hold_without_rearming(outbox, monkeypatch, change, settlement):
    from google.cloud.firestore_v1.document import DocumentReference

    client, uid, tasks = outbox
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '0')
    user = client.collection('users').document(uid)
    source = user.collection('conversations').document('c')
    summary = settlement == 'summary'
    minimum_discard = settlement == 'discard'
    source.set(
        {
            'id': 'c',
            'owner_uid': uid,
            'status': 'completed',
            'data_protection_level': 'standard',
            'finalization_engine': 'go',
            'sync_content_revision': 1,
            'summary_output_present': summary,
            'structured': SUMMARY['structured'] if summary else {},
            'discarded': minimum_discard,
            'go_sync_minimum_discarded': minimum_discard,
            'summary_discard_receipted': minimum_discard,
            'go_finalization_custody': {
                'status': 'completed',
                'terminal_outcome': 'success',
                'fanout_status': 'completed',
                'go_fanout_sync_revision': 1,
            },
        }
    )
    if settlement == 'short_keep':
        source.update({'go_sync_minimum_revision': 1, 'summary_blocked_reason': 'content_below_floor'})
    reprocess.mark(uid, 'c', 'en', now=0, sync_hold=True)
    key = reprocess.key(uid, 'c')
    ref = client.collection(reprocess.COLLECTION).document(key)
    parked = reprocess.park_for_ownership(ref.get().to_dict(), now=0)
    ref.set(parked)
    tasks.clear()
    marker = None
    if change == 'deletion':
        marker = client.collection('account_deletions').document(uid)
        marker.set({'wipe_status': 'deletion_started'})
    elif change == 'purge':
        _blocked_by_privacy_generation(client, uid)
    elif change == 'tombstone':
        marker = user.collection('deleted_conversations').document('c')
        marker.set({'deleted': True})
    elif change == 'new_revision':
        source.update({'sync_content_revision': 2})

    privacy_path = f'{batch_pipeline_privacy.PRIVACY_COLLECTION}/{batch_pipeline_privacy.privacy_owner_key(uid)}'
    privacy_reads = []
    outbox_reads = []
    get = DocumentReference.get
    replacement = 'a' * 32

    def count_get(document, *args, **kwargs):
        if document.path == privacy_path:
            privacy_reads.append(kwargs.get('transaction'))
        if document.path == ref.path:
            outbox_reads.append(document.path)
        if change == 'rotated_wake' and document.path == source.path and kwargs.get('field_paths'):
            # The scan saw the old wake. The newer wake must survive both
            # the discard and receipt writes attempted by the sweep.
            ref.update({'task_token': replacement, 'version': 5})
        return get(document, *args, **kwargs)

    monkeypatch.setattr(DocumentReference, 'get', count_get)
    try:
        swept = FirestoreEnrichmentOutbox(client, create_wake=lambda *args: tasks.append(args)).sweep(
            now=parked['due_at']
        )
        assert swept.errors == 0 and swept.rewoken == 0 and not tasks
        saved = get(ref).to_dict()
        if change == 'new_revision':
            assert swept.discarded == 0 and reprocess.ownership_parked(saved)
            assert saved['due_at'] > parked['due_at'] and saved['task_token'] == parked['task_token']
        elif change == 'rotated_wake':
            assert swept.discarded == 0 and reprocess.ownership_parked(saved)
            assert saved['task_token'] == replacement and saved['version'] == 5
        elif change:
            assert swept.discarded == 1 and saved is None
            assert not outbox_reads
        else:
            assert len(privacy_reads) == 1 and privacy_reads[0] is not None
            assert swept.discarded == 0
            assert not outbox_reads
            if not summary:
                assert saved is None
                return
            assert saved['summary_seen'] and saved['dormant']
            assert saved['uid'] is None and saved['conversation_id'] is None and saved['dispatch'] is None
            assert saved['claim_attempts'] == 1
            assert saved['task_token'] != parked['task_token']
            assert not reprocess.ownership_parked(saved)
    finally:
        if marker is not None:
            marker.delete()


@pytest.mark.parametrize('result', ['timeout', 'refusal', 'bound_during_retry'])
def test_pending_go_retry_reuses_live_claim_source(outbox, monkeypatch, result):
    import httpx
    from google.cloud.firestore_v1.document import DocumentReference

    from database.outbox import Claim
    from utils.conversations.summary_delivery import PROCESS_CONTEXT
    from utils.enrichment.retry_reason import FirstSummaryCallbackPending
    from utils.sync import go_finalization

    client, uid, _ = outbox
    source = client.collection('users').document(uid).collection('conversations').document('c')
    source.set(
        {
            'id': 'c',
            'owner_uid': uid,
            'finalization_engine': 'pending',
            'finalization_owner_epoch': 1,
            'sync_content_revision': 2,
        }
    )
    reprocess.mark(uid, 'c', 'en', now=0, sync_hold=True)
    original = row(client, uid, 'c')
    store = FirestoreEnrichmentOutbox(client)
    claim = store.claim_key(reprocess.key(uid, 'c'), original['task_token'], 120, now=original['due_at'])
    assert isinstance(claim, Claim)
    assert claim.held_source is not None

    get = DocumentReference.get
    source_reads = []

    def count_get(ref, *args, **kwargs):
        if ref == source:
            source_reads.append(ref)
        return get(ref, *args, **kwargs)

    def respond(*_args):
        if result == 'timeout':
            raise httpx.ReadTimeout('request outcome unknown')
        if result == 'bound_during_retry':
            source.update({'finalization_engine': 'go', 'finalization_owner_epoch': 2})
        return 204

    post = Mock(side_effect=respond)
    monkeypatch.setattr(DocumentReference, 'get', count_get)
    monkeypatch.setattr(go_finalization, '_post', post)
    monkeypatch.setattr(go_finalization, '_control_endpoint', lambda: ('https://worker.invalid', 'fixture'))
    monkeypatch.setattr(go_finalization, 'get_data_plane_firestore_client', lambda: client)
    token = PROCESS_CONTEXT.set({'held_source_snapshot': claim.held_source})
    try:
        if result != 'refusal':
            with pytest.raises(FirstSummaryCallbackPending):
                go_finalization.callback_source(uid, 'c', force=False)
            assert len(source_reads) == (0 if result == 'timeout' else 1)
            assert get(source).get('finalization_engine') == ('pending' if result == 'timeout' else 'go')
        else:
            current, completed = go_finalization.callback_source(uid, 'c', force=False)
            assert not completed and current['finalization_engine'] == 'python'
            assert current['finalization_owner_epoch'] == 2
            assert len(source_reads) == 2  # Live pin CAS, then the new Python epoch.
    finally:
        PROCESS_CONTEXT.reset(token)
    post.assert_called_once_with(
        'https://worker.invalid',
        'fixture',
        {'owner': uid, 'conversation': 'c', 'pending_epoch': 1, 'source_revision': 2},
    )


@pytest.mark.parametrize('row_change', ['none', 'rotated', 'deleted'])
def test_retry_release_reuses_claim_write_version(outbox, monkeypatch, row_change):
    from google.cloud.firestore_v1.document import DocumentReference

    from database.outbox import Claim

    client, uid, tasks = outbox
    reprocess.mark(uid, 'c', 'en', now=0, sync_hold=True)
    key = reprocess.key(uid, 'c')
    ref = client.collection(reprocess.COLLECTION).document(key)
    original = ref.get().to_dict()
    store = FirestoreEnrichmentOutbox(client)
    due = original['due_at']
    claim = store.claim_key(key, original['task_token'], 120, now=due)
    assert isinstance(claim, Claim)
    tasks.clear()
    if row_change == 'rotated':
        ref.update({'task_token': 'a' * 32, 'version': 5})
    elif row_change == 'deleted':
        ref.delete()

    reads = []
    get = DocumentReference.get

    def count_get(document, *args, **kwargs):
        if document.path == ref.path:
            reads.append(document.path)
        return get(document, *args, **kwargs)

    monkeypatch.setattr(DocumentReference, 'get', count_get)
    assert store.release(claim, 'callback_pending', now=due) is (row_change != 'deleted')
    assert len(reads) == int(row_change != 'none')
    latest = get(ref).to_dict()
    if row_change == 'deleted':
        assert latest is None
    else:
        assert latest['owner'] is None and latest['lease_until'] == 0
        if row_change == 'rotated':
            assert latest['version'] == 5
            assert latest['task_token'] not in (claim.wake_token, 'a' * 32)
            assert tasks[0]['payload']['task_token'] == latest['task_token']
        else:
            assert latest['task_token'] == claim.wake_token
            assert not tasks


@pytest.mark.parametrize('change', ['none', 'clock', 'revision', 'account_deletion', 'tombstone'])
def test_go_hold_transfer_reuses_versioned_source(outbox, monkeypatch, change):
    from google.cloud.firestore_v1.document import DocumentReference

    from database import conversations
    from utils.sync import processing_hold

    client, uid, _ = outbox
    user = client.collection('users').document(uid)
    source = user.collection('conversations').document('c')
    hold = {'held': True, 'pending_since': 120, processing_hold.GO_CANDIDATE: True}
    source.set(
        {
            'id': 'c',
            'source': 'omi',
            'status': 'completed',
            'data_protection_level': 'standard',
            'sync_content_revision': 1,
            processing_hold.FIELD: hold,
        }
    )
    observed = conversations.document_data_with_revision(source.get())
    deletion = client.collection('account_deletions').document(uid)
    tombstone = user.collection('deleted_conversations').document('c')
    if change == 'clock':
        source.update({'summary_first_pending_at': 75})
    elif change == 'revision':
        source.update({'sync_content_revision': 2})
    elif change == 'account_deletion':
        deletion.set({'wipe_status': 'deletion_started'})
    elif change == 'tombstone':
        tombstone.set({'deleted': True})
    reads = []
    get = DocumentReference.get

    def count_get(ref, *args, **kwargs):
        if ref.path == source.path:
            reads.append(ref.path)
        return get(ref, *args, **kwargs)

    monkeypatch.setattr(DocumentReference, 'get', count_get)
    try:
        transferred = conversations.complete_sync_processing_hold(
            uid, 'c', 1, None, firestore_client=client, go_hold=hold, go_source=observed
        )
        assert transferred == (change in ('none', 'clock'))
        assert len(reads) == int(change in ('clock', 'revision'))
        saved = source.get().to_dict()
        assert saved.get('finalization_engine') == ('pending' if transferred else None)
        if change == 'clock':
            assert saved['summary_first_pending_at'] == 75
    finally:
        if change == 'account_deletion':
            deletion.delete()
        elif change == 'tombstone':
            tombstone.delete()


@pytest.mark.parametrize('delete_after_scan', [False, True])
def test_ownership_sweep_reuses_scan_and_fences_erasure(outbox, monkeypatch, delete_after_scan):
    from google.cloud.firestore_v1.document import DocumentReference

    client, uid, tasks = outbox
    reprocess.mark(uid, 'c', 'en', now=0)
    key = reprocess.key(uid, 'c')
    ref = client.collection(reprocess.COLLECTION).document(key)
    original = ref.get().to_dict()
    parked = reprocess.park_for_ownership(original, now=0)
    ref.set(parked)
    tasks.clear()
    reads = []
    get = DocumentReference.get

    def count_get(document, *args, **kwargs):
        if document.path == ref.path:
            reads.append(document.path)
        return get(document, *args, **kwargs)

    def ownership_released(row, client):
        if delete_after_scan:
            ref.delete()
        return True

    monkeypatch.setattr(DocumentReference, 'get', count_get)
    monkeypatch.setattr(reprocess, '_ownership_released', ownership_released)
    counts = reprocess.sweep(now=parked['due_at'], client=client, wake=tasks.append, cursor=False)

    assert counts == {'repaired': int(not delete_after_scan), 'error': 0}
    assert len(reads) == int(delete_after_scan)
    if delete_after_scan:
        assert not get(ref).exists
        assert not tasks
    else:
        assert len(tasks) == 1
        saved = get(ref).to_dict()
        assert not reprocess.ownership_parked(saved)
        assert saved['task_token'] == tasks[0]['task_token'] != parked['task_token']
