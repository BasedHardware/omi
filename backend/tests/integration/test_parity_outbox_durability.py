"""PL-042 and PL-896: a committed obligation must survive a failed delivery.

Run the same contract over the reference simulator, legacy Firestore emulator
and new Postgres outbox. Require the backends when claiming qualification:
``OMI_REQUIRE_STORE_BACKENDS=all``. All owners and payloads are synthetic.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from database.legal_holds import DestructiveOperationInProgress
from database.outbox import Claim, EnqueueResult, Outcome
from tests.unit import test_conversation_smart_merge as merge_fixture
from tests.unit.test_conversation_smart_merge import world  # noqa: F401
from testing.store_fixtures import outbox_backend  # noqa: F401
from utils.conversations import smart_merge
from utils.enrichment.consumer import EnrichmentConsumer
from utils.enrichment.outbox import LIVE_DEFER_SECONDS
from utils.workers.consumer import http_response, run_push

pytestmark = pytest.mark.integration

T0 = 1000.0
LEASE = 120.0


class CommittedEnqueueReportedAsFailed(AssertionError):
    """Only the known post-commit task-create exception, after durability checks."""


@pytest.mark.parametrize('transactional', [False, True], ids=['own-transaction', 'caller-transaction'])
@pytest.mark.parametrize('delivery', ['push', 'pull'])
def test_pl042_committed_work_survives_task_create_failure(
    outbox_backend, transactional, delivery, request
):  # noqa: F811
    ob = outbox_backend
    ob.store_harness.seed_user('o')
    owner = ob.store_harness.uid('o')
    payload = ob.payload('retained')
    leaked_wake_error = False
    queued = None

    # Strict xfail matches only the known no-raise defect, not an assertion,
    # import/setup failure, or a regression in the recovery path below.
    if ob.name == 'emulator' and not transactional:
        request.node.add_marker(
            pytest.mark.xfail(
                strict=True,
                raises=CommittedEnqueueReportedAsFailed,
                reason='PL-042: https://github.com/BasedHardware/omi/issues/23559',
            )
        )

    def enqueue(tx=None):
        return ob.outbox.enqueue(
            ob.key(owner, 'retained'),
            owner,
            payload,
            T0,
            policy_id='admitted-policy',
            tx=tx,
            now=T0,
        )

    ob.fail_wakes[0] = True
    if transactional:
        queued = ob.run_tx(enqueue)
        assert ob.wakes == []  # caller owns the post-commit wake
        with pytest.raises(RuntimeError, match='^task create failed$'):
            ob.outbox.wake(queued.row_id, queued.wake_token)
    else:
        try:
            queued = enqueue()
        except RuntimeError as exc:
            if str(exc) != 'task create failed':
                raise
            leaked_wake_error = True
    if not leaked_wake_error:
        assert isinstance(queued, EnqueueResult)
        assert not queued.coalesced and queued.wake_token
    assert ob.wakes == []

    # Repair attempts during the outage remain errors, never false progress.
    for now in (T0 + 1, T0 + 2):
        counts = ob.outbox.sweep(now=now)
        assert (counts.rewoken, counts.errors, counts.discarded, counts.expired_leases) == (0, 1, 0, 0)
        assert ob.wakes == []

    ob.fail_wakes[0] = False
    if delivery == 'push':
        repaired = ob.outbox.sweep(now=T0 + 3)
        assert (repaired.rewoken, repaired.errors) == (1, 0)
        ((row_id, token, available_at),) = ob.wakes
        assert available_at == T0
        if queued is not None:
            assert (row_id, token) == (queued.row_id, queued.wake_token)
        settled = ob.outbox.sweep(now=T0 + 4)
        assert (settled.rewoken, settled.errors) == (0, 0)
        claim = ob.outbox.claim_key(row_id, token, LEASE, now=T0 + 5)
        assert isinstance(claim, Claim)
        assert ob.outbox.claim_key(row_id, token, LEASE, now=T0 + 6) is Outcome.BUSY
    else:
        # The queue is a wake mechanism: a pull worker can recover the durable
        # obligation even before any task create succeeds.
        (claim,) = ob.outbox.claim(2, LEASE, now=T0 + 3)
        assert ob.wakes == []

    assert (claim.owner_id, claim.policy_id, claim.attempt) == (owner, 'admitted-policy', 1)
    if queued is not None:
        assert claim.row_id == queued.row_id
    assert {key: claim.payload[key] for key in payload} == payload
    assert ob.outbox.claim(2, LEASE, now=T0 + 6) == []
    assert ob.outbox.ack(claim, 'done', now=T0 + 7)
    assert not ob.outbox.ack(claim, 'done', now=T0 + 8)
    assert ob.outbox.claim(2, LEASE, now=T0 + 9) == []
    settled = ob.outbox.sweep(now=T0 + 9)
    assert (settled.rewoken, settled.errors) == (0, 0)
    if delivery == 'push':
        assert ob.outbox.claim_key(row_id, token, LEASE, now=T0 + 10) is Outcome.STALE

    if leaked_wake_error:
        raise CommittedEnqueueReportedAsFailed('committed enqueue leaked the task-create failure')


def test_pl896_fenced_survivor_refresh_replays_under_a_new_wake(outbox_backend, world, monkeypatch):  # noqa: F811
    ob = outbox_backend
    owner = ob.store_harness.seed_user('o')
    monkeypatch.setattr(merge_fixture, 'UID', owner)
    monkeypatch.setenv('DEMAND_PROCESSING_ENABLED', 'false')
    monkeypatch.setattr(smart_merge, 'time', SimpleNamespace(time=lambda: T0))
    survivor_id = 'survivor'
    world.add(
        survivor_id,
        0,
        10,
        smart_merge={'role': 'survivor', 'revision': 1, 'refreshed_revision': 0},
        sync_content_revision=1,
    )
    queued = ob.outbox.enqueue(
        ob.key(owner, survivor_id),
        owner,
        ob.payload(survivor_id, language='en', sync_hold=True, first_pending_at=T0),
        T0,
        policy_id='pl896-admitted-policy',
        now=T0,
    )
    ob.wakes.clear()

    def refresh(uid, conversation_id, language):
        assert (uid, conversation_id, language) == (owner, survivor_id, 'en')
        smart_merge.refresh_survivor(uid, conversation_id, owner='test-delivery', settled=True)

    claims = []

    class ObservingConsumer(EnrichmentConsumer):
        def process(self, claim, heartbeat):
            claims.append(claim)
            return super().process(claim, heartbeat)

    consumer = ObservingConsumer(ob.outbox, process=refresh)
    world.vector_error = DestructiveOperationInProgress('synthetic write fence')
    deferred = http_response(run_push(consumer, ob.outbox, queued.row_id, queued.wake_token, now=T0))
    assert deferred.status_code == 200
    assert json.loads(deferred.body) == {'status': 'deferred', 'reason': 'not_due'}

    checkpoint = world.raw(survivor_id)['smart_merge']
    assert (checkpoint['processed_revision'], checkpoint['processed_sync_revision']) == (1, 1)
    assert checkpoint['refreshed_revision'] == 0
    assert 'refresh_lease' not in checkpoint
    assert world.vectors == []
    ((row_id, wake_token, due),) = ob.wakes
    assert row_id == queued.row_id and wake_token != queued.wake_token
    assert due == T0 + LIVE_DEFER_SECONDS
    assert not ob.outbox.ack(claims[0], 'processed', now=T0 + 1)
    assert ob.outbox.claim(1, LEASE, now=due - 1) == []

    world.vector_error = None
    stale = run_push(consumer, ob.outbox, row_id, queued.wake_token, now=due)
    assert stale.outcome is Outcome.STALE
    assert len(claims) == 1 and world.vectors == []
    assert ob.wakes == [(row_id, wake_token, due)]

    assert run_push(consumer, ob.outbox, row_id, wake_token, now=due).outcome is Outcome.DONE
    first, second = claims
    assert first.lease_token != second.lease_token
    assert (first.attempt, second.attempt) == (1, 2)
    assert (second.row_id, second.owner_id, second.policy_id) == (row_id, owner, 'pl896-admitted-policy')
    assert second.payload['first_pending_at'] == T0
    assert world.raw(survivor_id)['smart_merge']['refreshed_revision'] == 1
    assert [cid for cid, _ in world.processed] == [survivor_id]
    assert world.vectors == [survivor_id]
    assert run_push(consumer, ob.outbox, row_id, wake_token, now=due + 1).outcome is Outcome.STALE
