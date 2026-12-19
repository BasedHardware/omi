"""SCA-9622: a dead ready FIFO head is retired, so the units behind it drain.

Regression (2026-12-17): every batch ring head failed the privacy fence. The scheduler rotated past
each one and never removed it, so about 21k units waited up to 30.8 days behind 38 dead heads: a
deleted conversation (24) or a batch_live_v1 recording of an owner whose cloud sync is off (14).
David (2026-12-17) approved erasing both kinds and transcribing the units behind them. Pending
account deletion, a privacy hold and a recording-policy refusal of a sync-on owner stay parked.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from prometheus_client import CollectorRegistry

from config.batch_pipeline import scheduler_control_key
from database import batch_pipeline_detach, batch_pipeline_recovery as recovery
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from testing.pipeline_sim.store import CustomerData, SimStore
from utils.batch_pipeline import deleted_head
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.metrics import QueueMetrics
from utils.batch_pipeline.scheduler import Scheduler, owner_key

OWNER = 'sim-owner-a'
QUEUE = f'{int(Priority.FRESH)}_{owner_key(OWNER)}'


def _item(segment, capture, conversation=None, *, owner=OWNER, duration=30.0, capture_source=None):
    return WorkItem(
        segment,
        owner,
        capture,
        f'sim://audio/{segment}',
        duration,
        Priority.FRESH,
        conversation_id=conversation,
        capture_source_conversation_id=capture_source,
        privacy_generation=0,
    )


def _world():
    customer = CustomerData()
    customer.add_user(OWNER)
    customer.add_conversation(OWNER, 'live')
    store = SimStore(customer)
    registry = CollectorRegistry()
    queue = Scheduler(store, metrics=QueueMetrics(registry))
    queue.enqueue(_item('dead', 1.0, 'gone'), 10.0)
    queue.enqueue(_item('behind-live', 2.0, 'live'), 10.0)
    queue.enqueue(_item('behind-span', 3.0), 10.0)  # a capture span with no conversation yet
    return customer, store, queue, registry


def _purged(registry, reason='conversation_deleted'):
    labels = {'priority': 'fresh', 'reason': reason, 'worker_release': 'unscoped'}
    return registry.get_sample_value('omi_batch_pipeline_head_purged_total', {**labels, 'namespace': 'unscoped'})


def test_deleted_conversation_head_is_retired_and_units_behind_become_claimable(caplog):
    customer, store, queue, registry = _world()
    customer.delete_conversation(OWNER, 'gone')
    with caplog.at_level('INFO', logger=deleted_head.__name__):
        assert queue.pull(11.0, 2) == []  # this pull parks the head, then retires it after commit
    assert 'event=batch_ring_head_purged reason=conversation_deleted priority=fresh' in caplog.text
    assert _purged(registry) == 1
    dead = store.rows['jobs', 'dead']
    assert dead['state'] == 'privacy_blocked' and dead['privacy_blocked_reason'] == 'conversation_deleted'
    assert dead['merge_pending'] is False and dead['next'] == '' and dead['token'] == ''
    assert store.rows['queues', QUEUE]['head'] == 'behind-live'
    # An empty pull backs its shard off for 30 s (unchanged); then the units behind lease.
    leased = [lease.item.segment_id for lease in queue.pull(50.0, 2)]
    assert leased == ['behind-live', 'behind-span']
    assert store.rows['jobs', 'dead']['state'] == 'privacy_blocked'  # never leased


def test_units_behind_a_retired_head_still_pass_their_own_privacy_check():
    customer, store, queue, _ = _world()
    customer.delete_conversation(OWNER, 'gone')
    customer.delete_conversation(OWNER, 'live')
    assert queue.pull(11.0, 2) == []
    assert queue.pull(50.0, 2) == []  # the next deleted head is retired, never leased
    assert store.rows['jobs', 'behind-live']['state'] == 'privacy_blocked'
    assert [lease.item.segment_id for lease in queue.pull(90.0, 2)] == ['behind-span']


def _pending_deletion(customer):
    customer.delete_conversation(OWNER, 'gone')
    customer.delete_account(OWNER)


def _held(customer):
    customer.delete_conversation(OWNER, 'gone')
    customer.block_privacy(OWNER)


def _live_recording(customer, *, conversation_sync=True):
    customer.client.rows[('users', OWNER, 'conversations', 'gone')] = {
        'status': 'completed',
        'record_lane_owner': 'batch_live_v1',
        'private_cloud_sync_enabled': conversation_sync,
    }


def _sync_off(customer):
    customer.client.rows[('users', OWNER)]['private_cloud_sync_enabled'] = False


def _recording_policy_sync_on(customer):
    # The conversation's own sync is off, but the owner's is on: not the approved erasure.
    _live_recording(customer, conversation_sync=False)


def _recording_policy_pending_deletion(customer):
    _live_recording(customer)
    _sync_off(customer)
    customer.delete_account(OWNER)


def _recording_policy_held(customer):
    _live_recording(customer)
    _sync_off(customer)
    customer.block_privacy(OWNER)


@pytest.mark.parametrize(
    'block',
    [
        _pending_deletion,
        _held,
        _recording_policy_sync_on,
        _recording_policy_pending_deletion,
        _recording_policy_held,
    ],
)
def test_other_privacy_refusals_keep_the_head_parked(block):
    customer, store, queue, registry = _world()
    block(customer)
    before = {key: value for key, value in store.rows.items() if key[0] == 'jobs'}
    for now in (11.0, 50.0):
        assert queue.pull(now, 2) == []
    assert {key: value for key, value in store.rows.items() if key[0] == 'jobs'} == before
    assert store.rows['queues', QUEUE]['head'] == 'dead'
    assert store.retire_deleted_head('dead', 13.0) is None
    assert _purged(registry) is None
    assert _purged(registry, 'recording_privacy_changed') is None


def test_concurrent_retirement_is_idempotent():
    customer, store, _, _ = _world()
    customer.delete_conversation(OWNER, 'gone')
    assert store.retire_deleted_head('dead', 11.0) == 'conversation_deleted'
    rows = dict(store.rows)
    # A second worker that noted the same head finds it retired and the queue moved: no write.
    assert store.retire_deleted_head('dead', 12.0) is None
    assert store.retire_deleted_head('behind-span', 12.0) is None  # not the head
    assert store.rows == rows
    assert store.rows['queues', QUEUE]['head'] == 'behind-live'


def test_a_failed_retirement_never_fails_the_pull():
    store = SimpleNamespace(retire_deleted_head=Mock(side_effect=RuntimeError('contention')))
    observations = [('parked_privacy', None), (deleted_head.EVENT, 'dead'), (deleted_head.EVENT, 'dead')]
    assert deleted_head.retire(store, observations, 1.0, Priority.RECENT) == [('parked_privacy', None)]
    store.retire_deleted_head.assert_called_once_with('dead', 1.0)


def test_sync_off_owner_deleted_head_is_retired_and_capture_spans_lease():
    # #29045 left these 3 owners parked pending the sync-off decision; David decided 2026-12-17.
    customer, store, queue, registry = _world()
    customer.delete_conversation(OWNER, 'gone')
    _sync_off(customer)
    assert queue.pull(11.0, 2) == []
    assert store.rows['jobs', 'dead']['privacy_blocked_reason'] == 'conversation_deleted'
    assert _purged(registry) == 1
    assert [lease.item.segment_id for lease in queue.pull(50.0, 2)] == ['behind-live', 'behind-span']


def test_sync_off_recording_head_is_retired_and_units_behind_become_claimable(caplog):
    customer, store, queue, registry = _world()
    _live_recording(customer)
    _sync_off(customer)
    with caplog.at_level('INFO', logger=deleted_head.__name__):
        assert queue.pull(11.0, 2) == []
    assert 'event=batch_ring_head_purged reason=recording_privacy_changed priority=fresh' in caplog.text
    assert _purged(registry, 'recording_privacy_changed') == 1 and _purged(registry) is None
    dead = store.rows['jobs', 'dead']
    assert dead['state'] == 'privacy_blocked' and dead['privacy_blocked_reason'] == 'recording_privacy_changed'
    assert dead['merge_pending'] is False and dead['next'] == '' and dead['token'] == ''
    assert store.rows['queues', QUEUE]['head'] == 'behind-live'
    # The capture span and the ordinary conversation behind it pass their own checks and lease.
    assert [lease.item.segment_id for lease in queue.pull(50.0, 2)] == ['behind-live', 'behind-span']
    assert store.rows['jobs', 'dead']['state'] == 'privacy_blocked'  # never leased


def test_a_sync_off_recording_unit_behind_is_retired_in_turn_never_leased():
    customer, store, queue, _ = _world()
    _live_recording(customer)
    customer.client.rows[('users', OWNER, 'conversations', 'live')] = {
        'status': 'completed',
        'record_lane_owner': 'batch_live_v1',
        'private_cloud_sync_enabled': True,
    }
    _sync_off(customer)
    assert queue.pull(11.0, 2) == []
    assert queue.pull(50.0, 2) == []  # behind-live is now a dead head too: retired, never leased
    assert store.rows['jobs', 'behind-live']['privacy_blocked_reason'] == 'recording_privacy_changed'
    assert [lease.item.segment_id for lease in queue.pull(90.0, 2)] == ['behind-span']


def test_concurrent_recording_head_retirement_is_idempotent():
    customer, store, _, _ = _world()
    _live_recording(customer)
    _sync_off(customer)
    assert store.retire_deleted_head('dead', 11.0) == 'recording_privacy_changed'
    rows = dict(store.rows)
    assert store.retire_deleted_head('dead', 12.0) is None
    assert store.retire_deleted_head('behind-live', 12.0) is None  # now the head, but it passes the fence
    assert store.rows == rows
    assert store.rows['queues', QUEUE]['head'] == 'behind-live'


# --- Firestore transaction: preconditions are re-read before any write ---------------------------


class _Snap:
    def __init__(self, doc):
        self._doc = doc
        self.exists = doc is not None

    def to_dict(self):
        return self._doc


class _Client:
    def __init__(self, job, queue, user):
        self.docs = {'jobs': job, 'queues': queue, 'users': user}
        self.tx = SimpleNamespace(update=Mock())
        self.refs = {}

    def collection(self, name):
        table = name.rsplit('_', 1)[-1] if name.startswith('batch_pipeline') else name

        def document(key):
            return self.refs.setdefault(
                (table, key), SimpleNamespace(get=lambda transaction=None: _Snap(self.docs[table]))
            )

        return SimpleNamespace(document=document)

    def transaction(self, **options):
        return self.tx


@pytest.fixture
def firestore_world(monkeypatch):
    from google.cloud import firestore

    monkeypatch.setattr(firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(recovery, 'mirror_refresh', lambda ns, keys: None)
    detach = Mock(return_value=[('queues', 'q')])
    monkeypatch.setattr(batch_pipeline_detach, 'detach_job', detach)
    monkeypatch.setattr(
        recovery, 'assert_batch_write_allowed', Mock(side_effect=BatchPrivacyBlocked('conversation_deleted'))
    )
    job = {
        'segment_id': 'dead',
        'state': 'ready',
        'owner_id': 'u',
        'owner_key': 'k',
        'priority': 1,
        'conversation_id': 'c',
        'next': 'later',
    }
    return job, detach


def test_firestore_retirement_writes_the_terminal_fields_and_unlinks(firestore_world):
    job, detach = firestore_world
    client = _Client(job, {'head': 'dead'}, {'private_cloud_sync_enabled': True})
    assert (
        recovery.retire_deleted_conversation_head(client, 'batch_pipeline_dev', 'dead', 5.0) == 'conversation_deleted'
    )
    detach.assert_called_once_with(client, 'batch_pipeline_dev', 'dead', job, client.tx)
    (_, update), _ = client.tx.update.call_args
    assert update == recovery.deleted_head_update(5.0)


@pytest.mark.parametrize(
    'refusal, user',
    [
        ('conversation_deleted', {'private_cloud_sync_enabled': False}),  # #29045 skipped these owners
        ('recording_privacy_changed', {'private_cloud_sync_enabled': False}),
    ],
)
def test_firestore_retirement_covers_sync_off_owners(firestore_world, monkeypatch, refusal, user):
    job, detach = firestore_world
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', Mock(side_effect=BatchPrivacyBlocked(refusal)))
    client = _Client(job, {'head': 'dead'}, user)
    assert recovery.retire_deleted_conversation_head(client, 'batch_pipeline_dev', 'dead', 5.0) == refusal
    detach.assert_called_once_with(client, 'batch_pipeline_dev', 'dead', job, client.tx)
    (_, update), _ = client.tx.update.call_args
    assert update['state'] == 'privacy_blocked' and update['privacy_blocked_reason'] == refusal


@pytest.mark.parametrize(
    'job_patch, queue, user, refusal',
    [
        ({'state': 'leased'}, {'head': 'dead'}, {}, 'conversation_deleted'),
        ({'token': 'lease'}, {'head': 'dead'}, {}, 'conversation_deleted'),
        ({}, {'head': 'later'}, {}, 'conversation_deleted'),  # another worker already retired it
        ({}, {'head': 'dead'}, {}, 'account_deleted'),
        ({}, {'head': 'dead'}, {'private_cloud_sync_enabled': False}, 'account_deleted'),
        ({}, {'head': 'dead'}, {}, 'privacy_generation_changed'),
        ({}, {'head': 'dead'}, {'private_cloud_sync_enabled': False}, 'privacy_generation_changed'),
        ({}, {'head': 'dead'}, {}, 'recording_privacy_changed'),  # owner's sync is on
        ({}, {'head': 'dead'}, {'private_cloud_sync_enabled': True}, 'recording_privacy_changed'),
        ({}, {'head': 'dead'}, None, 'recording_privacy_changed'),
        ({'state': 'leased'}, {'head': 'dead'}, {'private_cloud_sync_enabled': False}, 'recording_privacy_changed'),
        ({}, {'head': 'later'}, {'private_cloud_sync_enabled': False}, 'recording_privacy_changed'),
        ({}, {'head': 'dead'}, {}, None),  # allowed now: the normal pull leases it
    ],
)
def test_firestore_retirement_writes_nothing_unless_every_precondition_holds(
    firestore_world, monkeypatch, job_patch, queue, user, refusal
):
    job, detach = firestore_world
    check = Mock(side_effect=BatchPrivacyBlocked(refusal)) if refusal else Mock(return_value=0)
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', check)
    client = _Client({**job, **job_patch}, queue, user)
    assert recovery.retire_deleted_conversation_head(client, 'batch_pipeline_dev', 'dead', 5.0) is None
    detach.assert_not_called()
    client.tx.update.assert_not_called()


def _same_shard_owner(target_owner: str) -> str:
    shard = scheduler_control_key(owner_key(target_owner))
    for index in range(10_000):
        candidate = f'sim-owner-sibling-{index}'
        if candidate != target_owner and scheduler_control_key(owner_key(candidate)) == shard:
            return candidate
    raise AssertionError('no sibling owner found for shard')


def test_capture_source_deleted_receipt_unit_never_aborts_multi_lease_shard_pull(monkeypatch):
    """Regression (2026-12-18): a deleted capture_source_conversation_id on a receipt-backed follower
    bypassed probe_queue_head and tripped authorize_buffered_writes at commit flush, rolling back
    every owner in the same shard on every 30 s pull-claim cycle.
    """
    monkeypatch.setenv('BATCH_PIPELINE_PULL_MULTI_LEASE', 'on')
    sibling = _same_shard_owner(OWNER)
    customer = CustomerData()
    customer.add_user(OWNER)
    customer.add_user(sibling)
    customer.add_conversation(OWNER, 'live-a')
    customer.add_conversation(OWNER, 'source-gone')
    customer.add_conversation(sibling, 'live-b')
    store = SimStore(customer)
    registry = CollectorRegistry()
    queue = Scheduler(store, metrics=QueueMetrics(registry))

    queue.enqueue(_item('a-clean', 1.0, 'live-a', duration=10.0), 10.0)
    queue.enqueue(_item('a-receipt-dead', 2.0, 'receipt-abc', duration=10.0, capture_source='source-gone'), 10.0)
    queue.enqueue(_item('a-after', 3.0, 'live-a', duration=10.0), 10.0)
    queue.enqueue(_item('b-live', 1.0, 'live-b', owner=sibling, duration=10.0), 10.0)

    customer.delete_conversation(OWNER, 'source-gone')

    # Multi-lease pull takes a-clean, lands on a-receipt-dead in the same commit, parks & notes it
    # instead of raising BatchPrivacyBlocked at flush, leases sibling owner B, retires a-receipt-dead
    # after commit, and drains a-after on the next round of pull(limit=4).
    leased = [lease.item.segment_id for lease in queue.pull(11.0, 4)]
    assert leased == ['a-clean', 'b-live', 'a-after']
    assert _purged(registry) == 1
    dead = store.rows['jobs', 'a-receipt-dead']
    assert dead['state'] == 'privacy_blocked' and dead['privacy_blocked_reason'] == 'conversation_deleted'
    assert dead['merge_pending'] is False and dead['next'] == ''
    assert store.rows['queues', QUEUE]['head'] == ''


@pytest.mark.parametrize('poison_role', ['previous', 'head'])
def test_prefer_merge_head_skips_deleted_capture_source_predecessor_and_head(monkeypatch, poison_role):
    """_prefer_merge_head must not stage a write to a predecessor or promoted head whose
    capture_source_conversation_id is deleted (authorize_buffered_writes would abort the shard pull).
    """
    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY', 'on')
    customer = CustomerData()
    customer.add_user(OWNER)
    customer.add_conversation(OWNER, 'live')
    customer.add_conversation(OWNER, 'source-gone')
    store = SimStore(customer)
    queue = Scheduler(store)

    queue.enqueue(_item('fifo-head', 30.0, 'live', duration=10.0), 10.0)
    queue.enqueue(
        _item(
            'middle',
            20.0,
            'receipt-mid' if poison_role == 'previous' else 'live',
            duration=10.0,
            capture_source='source-gone' if poison_role == 'previous' else None,
        ),
        10.0,
    )
    queue.enqueue(
        _item(
            'oldest',
            10.0,
            'receipt-old' if poison_role == 'head' else 'live',
            duration=10.0,
            capture_source='source-gone' if poison_role == 'head' else None,
        ),
        10.0,
    )

    customer.delete_conversation(OWNER, 'source-gone')

    # Must skip promotion cleanly and lease the valid FIFO head without tripping commit flush.
    assert [lease.item.segment_id for lease in queue.pull(11.0, 1)] == ['fifo-head']


def test_quarantine_fenced_and_privacy_defers_check_capture_source_conversation_id():
    customer = CustomerData()
    customer.add_user(OWNER)
    customer.add_conversation(OWNER, 'source-gone')
    store = SimStore(customer)
    queue = Scheduler(store)

    queue.enqueue(_item('leased-receipt', 1.0, 'receipt-1', duration=10.0, capture_source='source-gone'), 10.0)
    assert [lease.item.segment_id for lease in queue.pull(11.0, 1)] == ['leased-receipt']

    queue.enqueue(_item('overflow-receipt', 2.0, 'receipt-2', duration=10.0, capture_source='source-gone'), 10.0)
    store.rows['jobs', 'overflow-receipt']['overflow_due_at'] = 10.0

    store.rows['jobs', 'record-receipt'] = {
        'segment_id': 'record-receipt',
        'owner_id': OWNER,
        'owner_key': owner_key(OWNER),
        'state': 'record_pending',
        'available_at': 10.0,
        'conversation_id': 'receipt-3',
        'capture_source_conversation_id': 'source-gone',
        'privacy_generation': 0,
    }

    customer.delete_conversation(OWNER, 'source-gone')

    assert store.quarantine_fenced('leased-receipt', 20.0) is True
    assert store.rows['jobs', 'leased-receipt']['state'] == 'privacy_blocked'
    assert store.defer_privacy_blocked_overflow('overflow-receipt', 120.0, 20.0) is True
    assert store.rows['jobs', 'overflow-receipt']['overflow_due_at'] == 120.0
    assert store.defer_privacy_blocked_record('record-receipt', 120.0, 20.0) is True
    assert store.rows['jobs', 'record-receipt']['available_at'] == 120.0


def test_firestore_retirement_passes_capture_source_conversation_id(firestore_world, monkeypatch):
    job, detach = firestore_world
    check = Mock(side_effect=BatchPrivacyBlocked('conversation_deleted'))
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', check)
    receipt_job = {**job, 'conversation_id': 'receipt-1', 'capture_source_conversation_id': 'source-gone'}
    client = _Client(receipt_job, {'head': 'dead'}, {'private_cloud_sync_enabled': True})
    assert (
        recovery.retire_deleted_conversation_head(client, 'batch_pipeline_dev', 'dead', 5.0) == 'conversation_deleted'
    )
    assert check.call_args.kwargs['conversation_ids'] == ('receipt-1', 'source-gone')
    detach.assert_called_once_with(client, 'batch_pipeline_dev', 'dead', receipt_job, client.tx)
