"""SCA-9622: a ready FIFO head whose conversation was deleted is retired, so the units behind it drain.

Regression (2026-12-17): every batch ring head failed the privacy fence. The scheduler rotated past
each one and never removed it, so 8 cloud-sync-on owners had about 11k units waiting up to 16.7 days
behind one deleted conversation's head. Other refusals (sync off, pending account deletion, privacy
hold, recording policy) stay parked.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from prometheus_client import CollectorRegistry

from database import batch_pipeline_purge, batch_pipeline_recovery as recovery
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from testing.pipeline_sim.store import CustomerData, SimStore
from utils.batch_pipeline import deleted_head
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.metrics import QueueMetrics
from utils.batch_pipeline.scheduler import Scheduler, owner_key

OWNER = 'sim-owner-a'
QUEUE = f'{int(Priority.FRESH)}_{owner_key(OWNER)}'


def _item(segment, capture, conversation=None):
    return WorkItem(
        segment,
        OWNER,
        capture,
        f'sim://audio/{segment}',
        30.0,
        Priority.FRESH,
        conversation_id=conversation,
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


def _purged(registry):
    labels = {'priority': 'fresh', 'reason': 'conversation_deleted', 'worker_release': 'unscoped'}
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


def _sync_off(customer):
    customer.delete_conversation(OWNER, 'gone')
    customer.client.rows[('users', OWNER)]['private_cloud_sync_enabled'] = False


def _pending_deletion(customer):
    customer.delete_conversation(OWNER, 'gone')
    customer.delete_account(OWNER)


def _held(customer):
    customer.delete_conversation(OWNER, 'gone')
    customer.block_privacy(OWNER)


def _recording_policy(customer):
    customer.client.rows[('users', OWNER, 'conversations', 'gone')] = {
        'status': 'completed',
        'record_lane_owner': 'batch_live_v1',
        'private_cloud_sync_enabled': False,
    }


@pytest.mark.parametrize('block', [_sync_off, _pending_deletion, _held, _recording_policy])
def test_other_privacy_refusals_keep_the_head_parked(block):
    customer, store, queue, registry = _world()
    block(customer)
    before = {key: value for key, value in store.rows.items() if key[0] == 'jobs'}
    for now in (11.0, 50.0):
        assert queue.pull(now, 2) == []
    assert {key: value for key, value in store.rows.items() if key[0] == 'jobs'} == before
    assert store.rows['queues', QUEUE]['head'] == 'dead'
    assert store.retire_deleted_head('dead', 13.0) is False
    assert _purged(registry) is None


def test_concurrent_retirement_is_idempotent():
    customer, store, _, _ = _world()
    customer.delete_conversation(OWNER, 'gone')
    assert store.retire_deleted_head('dead', 11.0) is True
    rows = dict(store.rows)
    # A second worker that noted the same head finds it retired and the queue moved: no write.
    assert store.retire_deleted_head('dead', 12.0) is False
    assert store.retire_deleted_head('behind-span', 12.0) is False  # not the head
    assert store.rows == rows
    assert store.rows['queues', QUEUE]['head'] == 'behind-live'


def test_kill_switch_keeps_the_head_parked(monkeypatch):
    monkeypatch.setenv(deleted_head.ENABLED_ENV, 'false')
    customer, store, queue, _ = _world()
    customer.delete_conversation(OWNER, 'gone')
    assert queue.pull(11.0, 2) == []
    assert store.rows['jobs', 'dead']['state'] == 'ready'
    assert store.rows['queues', QUEUE]['head'] == 'dead'


def test_a_failed_retirement_never_fails_the_pull():
    store = SimpleNamespace(retire_deleted_head=Mock(side_effect=RuntimeError('contention')))
    observations = [('parked_privacy', None), (deleted_head.EVENT, 'dead'), (deleted_head.EVENT, 'dead')]
    assert deleted_head.retire(store, observations, 1.0, Priority.RECENT) == [('parked_privacy', None)]
    store.retire_deleted_head.assert_called_once_with('dead', 1.0)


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
    monkeypatch.setattr(batch_pipeline_purge, 'detach_job', detach)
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
    assert recovery.retire_deleted_conversation_head(client, 'batch_pipeline_dev', 'dead', 5.0) is True
    detach.assert_called_once_with(client, 'batch_pipeline_dev', 'dead', job, client.tx)
    (_, update), _ = client.tx.update.call_args
    assert update == recovery.deleted_head_update(5.0)


@pytest.mark.parametrize(
    'job_patch, queue, user, refusal',
    [
        ({'state': 'leased'}, {'head': 'dead'}, {}, 'conversation_deleted'),
        ({'token': 'lease'}, {'head': 'dead'}, {}, 'conversation_deleted'),
        ({}, {'head': 'later'}, {}, 'conversation_deleted'),  # another worker already retired it
        ({}, {'head': 'dead'}, {'private_cloud_sync_enabled': False}, 'conversation_deleted'),
        ({}, {'head': 'dead'}, None, 'conversation_deleted'),
        ({}, {'head': 'dead'}, {}, 'account_deleted'),
        ({}, {'head': 'dead'}, {}, 'privacy_generation_changed'),
        ({}, {'head': 'dead'}, {}, 'recording_privacy_changed'),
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
    assert recovery.retire_deleted_conversation_head(client, 'batch_pipeline_dev', 'dead', 5.0) is False
    detach.assert_not_called()
    client.tx.update.assert_not_called()
