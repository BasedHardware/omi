"""Transactional account-deletion fence on conversations_v3_leases acquisition and its callers.

Owns regression coverage proving that ``leases.acquire`` and ``leases.acquire_observed`` refuse to
create or update ``users/{uid}/conversation_v3_leases/{key}`` once ``account_deletions/{uid}`` blocks
access, and that every v3 caller handles ``Conflict('account_deletion')`` without retry storms or
post-deletion lease resurrection.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException
import pytest

from database import conversations_v3 as store
from database import conversations_v3_leases as leases
from database import conversations_v3_processing as writers
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION
from routers import conversations as conversations_router
from routers import conversations_v3_tasks as v3_tasks
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import processing_backlog_worker as backlog_worker
from utils.conversations import historical_summary, smart_merge
from utils.conversations.v3 import Conflict, backfill, end_priority, processing, service, summary
from utils.observability import delivery

UID = 'u-del-fence'
LEASE_PATH = ('users', UID, leases.LEASE_COLLECTION, 'builder')
AT = datetime(2026, 12, 14, 13, 0, tzinfo=timezone.utc)


@pytest.fixture
def strict(monkeypatch):
    client = StrictFirestore()
    monkeypatch.setattr(leases, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(store, 'get_firestore_client', lambda: client)

    def transactional(body):
        def run(tx, *args, **kwargs):
            with client.lock:
                return body(tx, *args, **kwargs)

        return run

    monkeypatch.setattr(leases.firestore, 'transactional', transactional)
    monkeypatch.setattr(writers.firestore, 'transactional', transactional)
    return client


@pytest.mark.parametrize(
    'marker',
    [
        {'wipe_status': 'pending_deletion'},
        {'wipe_status': 'pending'},
        {'wipe_status': 'running'},
        {'wipe_status': 'failed'},
        {'wipe_status': 'deleting_auth'},
        {'wipe_status': 'retrying'},
        {'wipe_status': 'completed'},
        {'wipe_status': 'blocked_operational_hold'},
        {},
        {'wipe_status': 'unexpected_status'},
        {'wipe_status': 123},
    ],
)
def test_acquire_refuses_and_never_creates_lease_when_deletion_blocks(strict, marker):
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = marker
    on_promote = Mock()

    with pytest.raises(Conflict, match='^account_deletion$'):
        leases.acquire(UID, 'builder', promote_llm=True, on_promote=on_promote, now=AT, firestore_client=strict)

    assert LEASE_PATH not in strict.rows
    on_promote.assert_not_called()


@pytest.mark.parametrize(
    'marker',
    [
        {'wipe_status': 'pending_deletion'},
        {'wipe_status': 'running'},
        {'wipe_status': 'completed'},
        {},
        {'wipe_status': 123},
    ],
)
def test_acquire_observed_refuses_and_never_creates_lease_when_deletion_blocks(strict, marker):
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = marker
    gate = Mock(return_value='backoff')

    with pytest.raises(Conflict, match='^account_deletion$'):
        leases.acquire_observed(UID, 'builder', gate=gate, now=AT, firestore_client=strict)

    assert LEASE_PATH not in strict.rows
    gate.assert_not_called()


def test_acquire_refuses_promotion_when_existing_lease_is_preemptible_and_deletion_blocks(strict):
    strict.rows[LEASE_PATH] = {
        'token': 'existing',
        'until': AT + timedelta(seconds=120),
        'llm_preemptible': True,
    }
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': 'pending'}
    on_promote = Mock()

    with pytest.raises(Conflict, match='^account_deletion$'):
        leases.acquire(UID, 'builder', promote_llm=True, on_promote=on_promote, now=AT, firestore_client=strict)

    assert strict.rows[LEASE_PATH]['token'] == 'existing'
    on_promote.assert_not_called()


@pytest.mark.parametrize('marker', [None, {'wipe_status': 'cancelled'}, {'wipe_status': 'billing_failed'}])
def test_acquire_and_acquire_observed_allow_active_or_restored_account(strict, marker):
    if marker is not None:
        strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = marker

    token = leases.acquire(UID, 'builder', now=AT, firestore_client=strict)
    assert token is not None
    assert strict.rows[LEASE_PATH]['token'] == token

    token2, row2, refused = leases.acquire_observed(
        UID, 'builder', now=AT + timedelta(seconds=300), firestore_client=strict
    )
    assert token2 is not None and token2 != token
    assert refused is None
    assert row2['token'] == token2


@pytest.mark.asyncio
@pytest.mark.parametrize('lean', [False, True])
async def test_reconcile_returns_blocked_without_resurrecting_lease_or_409_retry(strict, monkeypatch, lean):
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': 'completed'}
    monkeypatch.setattr(service.reliability_experiments, 'warm', AsyncMock())
    monkeypatch.setattr(
        service.reliability_experiments,
        'enabled',
        lambda key, _uid: lean if key == service.reliability_experiments.LEAN_BUILDER_PASS_FLAG_KEY else False,
    )
    monkeypatch.setattr(end_priority, 'roles', lambda *args, **kwargs: (None, None))
    monkeypatch.setattr(store, 'backoff_state', lambda _uid: (None, None))
    record_blocked = Mock()
    release = Mock()
    monkeypatch.setattr(store, 'record_blocked', record_blocked)
    monkeypatch.setattr(leases, 'release', release)

    report = {}
    outcome = await service.reconcile(UID, background=True, report=report)
    assert outcome == 'blocked'
    assert report['blocked_reason'] == 'account_deletion'
    assert LEASE_PATH not in strict.rows
    record_blocked.assert_not_called()
    release.assert_not_called()

    response = await v3_tasks._builder_task(v3_tasks.ReconcileRequest(uid=UID, trigger='native_manual_ready'))
    assert response == {'outcome': 'blocked'}
    assert LEASE_PATH not in strict.rows


@pytest.mark.asyncio
async def test_builder_task_returns_200_blocked_across_reconcile_branches(strict, monkeypatch):
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': 'completed'}
    monkeypatch.setattr(service.reliability_experiments, 'warm', AsyncMock())
    monkeypatch.setattr(service.reliability_experiments, 'enabled', lambda _key, _uid: False)
    monkeypatch.setattr(end_priority, 'roles', lambda *args, **kwargs: (None, None))
    monkeypatch.setattr(store, 'backoff_state', lambda _uid: (None, None))
    monkeypatch.setattr(service, 'background_outline_flex_enabled', lambda: True)
    monkeypatch.setattr(v3_tasks, 'settle_older_enabled', lambda _uid: True)

    for request in (
        v3_tasks.ReconcileRequest(uid=UID, lane='user'),
        v3_tasks.ReconcileRequest(uid=UID, stage='outline_open', cid='conv-1'),
        v3_tasks.ReconcileRequest(uid=UID, finish_landed_at=AT.isoformat()),
        v3_tasks.ReconcileRequest(uid=UID, trigger='settlement_deadline'),
    ):
        response = await v3_tasks._builder_task(request)
        assert response == {'outcome': 'blocked'}
        assert LEASE_PATH not in strict.rows


@pytest.mark.asyncio
async def test_summarise_and_run_summary_task_return_blocked_without_after_summaries(strict, monkeypatch):
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': 'completed'}
    monkeypatch.setattr(service.reliability_experiments, 'warm', AsyncMock())
    after = AsyncMock()
    monkeypatch.setattr(service, '_after_summaries', after)

    outcome = await service.run_summary_task(UID, 'conv-1')
    assert outcome == 'blocked'
    assert ('users', UID, leases.LEASE_COLLECTION, 'summary-conv-1') not in strict.rows
    after.assert_not_awaited()

    response = await v3_tasks._builder_task(v3_tasks.ReconcileRequest(uid=UID, stage='summary', cid='conv-1'))
    assert response == {'outcome': 'blocked'}
    after.assert_not_awaited()


@pytest.mark.asyncio
async def test_drain_processing_stops_immediately_on_blocked_summary_lease(strict, monkeypatch):
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': 'running'}
    monkeypatch.setattr(service, 'pending_processing', lambda _uid: [{'id': 'conv-1'}, {'id': 'conv-2'}])
    monkeypatch.setattr(service, 'python_owns_finalization', lambda _row: True)
    after = AsyncMock()
    monkeypatch.setattr(service, '_after_summaries', after)

    async def run_inline(_uid, _lane, _stage, *, enqueue, run):
        return await run()

    monkeypatch.setattr(service.handoff, 'hand_off', run_inline)

    await service.drain_processing(UID)
    assert ('users', UID, leases.LEASE_COLLECTION, 'summary-conv-1') not in strict.rows
    assert ('users', UID, leases.LEASE_COLLECTION, 'summary-conv-2') not in strict.rows
    after.assert_not_awaited()


@pytest.mark.asyncio
async def test_drain_backfill_records_account_deletion_when_summary_lease_refuses(strict, monkeypatch):
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': 'running'}
    monkeypatch.setattr(store, 'pending_backfill_processing', lambda _uid, **_kwargs: ([{'id': 'conv-1'}], None))
    monkeypatch.setattr(service, 'python_owns_finalization', lambda _row: True)
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda _uid, **_kwargs: False)

    counts = await service.drain_backfill(UID, deadline=10**9)
    assert counts['account_deletion'] == 1
    assert ('users', UID, leases.LEASE_COLLECTION, 'summary-conv-1') not in strict.rows


@pytest.mark.asyncio
async def test_summarise_midflight_account_deletion_releases_lease_and_returns_blocked(strict, monkeypatch):
    monkeypatch.setattr(service.reliability_experiments, 'warm', AsyncMock())
    monkeypatch.setattr(
        service, '_load_processing_row', lambda _uid, _cid: {'id': 'conv-1', 'v3_process_pending': True}
    )
    monkeypatch.setattr(
        service,
        '_process_leased',
        AsyncMock(side_effect=Conflict('account_deletion')),
    )
    after = AsyncMock()
    monkeypatch.setattr(service, '_after_summaries', after)

    outcome = await service.run_summary_task(UID, 'conv-1')
    assert outcome == 'blocked'
    summary_lease = ('users', UID, leases.LEASE_COLLECTION, 'summary-conv-1')
    assert strict.rows[summary_lease]['token'] is None
    after.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('promote_llm', [False, True])
async def test_summary_prepare_returns_403_when_lease_refuses_for_deletion(strict, monkeypatch, promote_llm):
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': 'pending_deletion'}
    conv_path = ('users', UID, 'conversations', 'conv-1')
    strict.rows[conv_path] = {
        'v3_process_pending': True,
        'v3_process_attempts': 2,
        'deleted': False,
        'is_locked': False,
    }
    if promote_llm:
        strict.rows[('users', UID, leases.LEASE_COLLECTION, 'summary-conv-1')] = {
            'token': 'bg-token',
            'until': datetime.now(timezone.utc) + timedelta(seconds=120),
            'llm_preemptible': True,
        }
    monkeypatch.setattr(summary, 'fresh', lambda _row: False)
    monkeypatch.setattr(summary, 'summary_eligible', lambda _row: True)
    monkeypatch.setattr(summary, 'paid_notes_refused', lambda _uid, _row: False)
    monkeypatch.setattr(summary, 'background_flex_retry_enabled', lambda: promote_llm)

    with pytest.raises(HTTPException) as exc_info:
        await summary.prepare(UID, {'id': 'conv-1'}, promote_llm=promote_llm)

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == 'account_deletion_in_progress'
    assert strict.rows[conv_path]['v3_process_attempts'] == 2
    if promote_llm:
        assert strict.rows[('users', UID, leases.LEASE_COLLECTION, 'summary-conv-1')]['token'] == 'bg-token'
    else:
        assert ('users', UID, leases.LEASE_COLLECTION, 'summary-conv-1') not in strict.rows


def test_backfill_undo_run_refuses_cleanly_when_lease_blocked_by_deletion(strict, monkeypatch):
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': 'pending'}
    monkeypatch.setattr(
        backfill.runs, 'get_run', lambda _uid, _rid, **_kwargs: {'status': 'completed', 'mode': 'backfill'}
    )
    monkeypatch.setattr(backfill.runs, 'update_run', Mock())

    result = backfill.undo_run(UID, 'run-1', firestore_client=strict)
    assert result == {'outcome': 'busy', 'reason': 'account_deletion'}
    assert LEASE_PATH not in strict.rows
    assert ('users', UID, leases.LEASE_COLLECTION, store.BACKFILL_LEASE) not in strict.rows


def test_backfill_undo_live_run_releases_first_lease_when_second_blocked_by_deletion(strict, monkeypatch):
    monkeypatch.setattr(backfill.runs, 'update_run', Mock())
    original_acquire = leases.acquire
    calls = []

    def acquire_with_midrace_deletion(uid, key, **kwargs):
        calls.append(key)
        if key == 'builder':
            strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': 'running'}
        return original_acquire(uid, key, **kwargs)

    monkeypatch.setattr(leases, 'acquire', acquire_with_midrace_deletion)

    result = backfill.undo_live_run(UID, 'run-live-1', firestore_client=strict)
    assert result == {'outcome': 'busy', 'reason': 'account_deletion'}
    assert calls == [store.BACKFILL_LEASE, 'builder']
    assert LEASE_PATH not in strict.rows
    assert strict.rows[('users', UID, leases.LEASE_COLLECTION, store.BACKFILL_LEASE)]['token'] is None


def test_processing_run_external_raises_account_deletion_without_creating_lease(strict, monkeypatch):
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': 'completed'}
    fn = Mock()
    release = Mock()
    enqueue = Mock()
    monkeypatch.setattr(leases, 'release', release)
    monkeypatch.setattr(processing, 'enqueue', enqueue)
    conv = SimpleNamespace(id='conv-ext', model_dump=lambda: {'id': 'conv-ext'})

    with pytest.raises(Conflict, match='^account_deletion$'):
        processing.run_external(fn, UID, 'en', conv)

    assert ('users', UID, leases.LEASE_COLLECTION, 'summary-conv-ext') not in strict.rows
    fn.assert_not_called()
    release.assert_not_called()
    enqueue.assert_not_called()


def test_run_external_boundaries_handle_account_deletion_cleanly(monkeypatch):
    from database import processing_attention as attention_db

    # 1. Interactive reprocess endpoint maps Conflict('account_deletion') to HTTP 403.
    attention_finish = Mock()
    monkeypatch.setattr(conversations_router, '_get_valid_conversation_by_id', lambda _uid, _cid: {'id': 'c1'})
    monkeypatch.setattr(conversations_router.conversations_db, 'is_soft_deleted', lambda _row: False)
    monkeypatch.setattr(conversations_router, 'python_owns_finalization', lambda _row: True)
    monkeypatch.setattr(conversations_router.transcribing_hold, 'retry_pending', lambda _row: False)
    monkeypatch.setattr(conversations_router.historical_projection, 'admit_reprocess', lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        conversations_router, 'deserialize_conversation', lambda _row: SimpleNamespace(id='c1', language='en')
    )
    monkeypatch.setattr(attention_db, 'generation', lambda _row: 1)
    monkeypatch.setattr(attention_db, 'claim', lambda *_args, **_kwargs: ({'id': 'op-1', 'token': 'tok'}, True))
    monkeypatch.setattr(attention_db, 'owns_live_claim', lambda _uid, _op: True)
    monkeypatch.setattr(attention_db, 'finish', attention_finish)
    monkeypatch.setattr(conversations_router, 'execute_reprocess', Mock(side_effect=Conflict('account_deletion')))
    with pytest.raises(HTTPException) as reprocess_exc:
        conversations_router.reprocess_conversation(
            'c1',
            language_code=None,
            app_id=None,
            uid=UID,
            response=Mock(),
            background_tasks=Mock(),
            rate_limit_expiry=None,
        )
    assert reprocess_exc.value.status_code == 403
    assert reprocess_exc.value.detail == 'account_deletion_in_progress'
    attention_finish.assert_called_once_with(UID, {'id': 'op-1', 'token': 'tok'}, 'failed')

    # 2. Historical summary open endpoint maps Conflict('account_deletion') to HTTP 403 and releases slots.
    hs_release = Mock()
    hs_finish = Mock()
    monkeypatch.setattr(
        historical_summary.conversations_db,
        'get_conversation',
        lambda _uid, _cid, **_kwargs: {'id': 'c2', 'status': 'completed'},
    )
    monkeypatch.setattr(historical_summary.conversations_db, 'is_soft_deleted', lambda _row: False)
    monkeypatch.setattr(historical_summary.historical_tier, 'is_historical', lambda _row: True)
    monkeypatch.setattr(historical_summary, 'present', lambda _s: False)
    monkeypatch.setattr(historical_summary, 'python_owns_finalization', lambda _row: True)
    monkeypatch.setattr(historical_summary, 'admit', lambda _uid, _cid: ['slot-1'])
    monkeypatch.setattr(historical_summary, '_claim', lambda _uid, _cid, _row, _slots: {'id': 'op-2'})
    monkeypatch.setattr(historical_summary, '_reread', lambda _uid, _cid, _op, _slots: {'id': 'c2'})
    monkeypatch.setattr(historical_summary, '_generate', Mock(side_effect=Conflict('account_deletion')))
    monkeypatch.setattr(historical_summary, 'release', hs_release)
    monkeypatch.setattr(historical_summary.attention_db, 'finish', hs_finish)
    with pytest.raises(HTTPException) as hs_exc:
        historical_summary.open_summary(UID, 'c2')
    assert hs_exc.value.status_code == 403
    assert hs_exc.value.detail == 'account_deletion_in_progress'
    hs_release.assert_called_once_with(['slot-1'])
    hs_finish.assert_called_once_with(UID, {'id': 'op-2'}, 'failed')

    # 3. Sync enrichment callback decorator turns Conflict('account_deletion') into terminal no_op.
    recorded = []
    monkeypatch.setattr(delivery, 'record_delivery', lambda kind, outcome, count=1: recorded.append((kind, outcome)))

    @delivery.observe_sync_failures
    def _callback():
        raise Conflict('account_deletion')

    assert _callback() is None
    assert recorded == [('sync', 'no_op')]

    # 4. Smart-merge survivor refresh stops cleanly without failure metric or lease writes when settled=False,
    #    and propagates Conflict('account_deletion') to @observe_sync_failures when settled=True (sync_hold).
    sm_failed = Mock()
    sm_checkpoint = Mock()
    sm_release = Mock()
    monkeypatch.setattr(smart_merge, 'record_conversation_smart_merge_refresh', sm_failed)
    monkeypatch.setattr(smart_merge.smart_merge_db, 'checkpoint_survivor_processing', sm_checkpoint)
    monkeypatch.setattr(smart_merge.smart_merge_db, 'release_survivor_refresh', sm_release)
    monkeypatch.setattr(smart_merge.smart_merge_db, 'claim_survivor_refresh', lambda *_args, **_kwargs: 2)
    monkeypatch.setattr(smart_merge, 'process_conversation', Mock(side_effect=Conflict('account_deletion')))
    monkeypatch.setattr(
        smart_merge.conversations_db,
        'get_conversation',
        lambda *_args, **_kwargs: {
            'id': 'surv-1',
            'smart_merge': {'revision': 2, 'processed_revision': 1},
            'sync_content_revision': 1,
        },
    )
    monkeypatch.setattr(smart_merge, 'python_owns_finalization', lambda _row: True)
    monkeypatch.setattr(smart_merge, 'deserialize_conversation', lambda _row: SimpleNamespace(language='en'))
    assert smart_merge.refresh_survivor(UID, 'surv-1', owner='o1', settled=False) is None
    with pytest.raises(Conflict, match='^account_deletion$'):
        smart_merge.refresh_survivor(UID, 'surv-1', owner='o1', settled=True)
    sm_failed.assert_not_called()
    sm_checkpoint.assert_not_called()
    sm_release.assert_not_called()

    # 5. Backlog worker returns RETRY cleanly (stops loop without clearing reserved) and releases its item lease.
    bw_release = Mock()
    monkeypatch.setattr(
        backlog_worker.conversations_db,
        'get_conversation',
        lambda _uid, _cid: {
            'id': 'c3',
            'processing_deferred': True,
            'created_at': AT,
            'started_at': AT,
            'finished_at': AT,
            'structured': {'title': '', 'overview': ''},
        },
    )
    monkeypatch.setattr(backlog_worker, 'python_owns_finalization', lambda _row: True)
    monkeypatch.setattr(backlog_worker.store, 'claim_item', lambda _uid, _cid: 'lease-1')
    monkeypatch.setattr(backlog_worker.store, 'release_item', bw_release)
    monkeypatch.setattr(backlog_worker, 'process_conversation', Mock(side_effect=Conflict('account_deletion')))
    assert backlog_worker._process_text(UID, 'c3') is backlog_worker.AttemptOutcome.RETRY
    bw_release.assert_called_once_with(UID, 'c3', 'lease-1')


def test_enrichment_consumer_retires_admitted_outbox_row_on_account_deletion(monkeypatch):
    from utils.enrichment.consumer import EnrichmentConsumer, Outcome

    monkeypatch.setenv('FIRST_SUMMARY_PRESERVE_ADMITTED_ENABLED', 'true')
    recorded = []
    monkeypatch.setattr(delivery, 'record_delivery', lambda kind, outcome, count=1: recorded.append((kind, outcome)))
    monkeypatch.setattr(smart_merge, 'record_conversation_smart_merge_refresh', Mock())
    monkeypatch.setattr(smart_merge.smart_merge_db, 'release_survivor_refresh', Mock())
    monkeypatch.setattr(smart_merge.smart_merge_db, 'claim_survivor_refresh', lambda *_args, **_kwargs: 2)
    monkeypatch.setattr(smart_merge, 'process_conversation', Mock(side_effect=Conflict('account_deletion')))
    monkeypatch.setattr(
        smart_merge.conversations_db,
        'get_conversation',
        lambda *_args, **_kwargs: {
            'id': 'surv-1',
            'smart_merge': {'revision': 2, 'processed_revision': 1},
            'sync_content_revision': 1,
        },
    )
    monkeypatch.setattr(smart_merge, 'python_owns_finalization', lambda _row: True)
    monkeypatch.setattr(smart_merge, 'deserialize_conversation', lambda _row: SimpleNamespace(language='en'))

    payload = {
        'conversation_id': 'surv-1',
        'language': 'en',
        'first_pending_at': 100.0,
        'summary_deadline_at': 1000.0,
        'summary_seen': False,
        'sync_hold': True,
    }
    claim = SimpleNamespace(
        payload=payload,
        owner_id=UID,
        row_id='row-1',
        lease_token='tok-1',
        lease_until=1000.0,
        held_source=None,
    )

    @delivery.observe_sync_failures
    def _direct_callback(_uid, _cid, _lang):
        raise Conflict('account_deletion')

    @delivery.observe_sync_failures
    def _survivor_callback(uid, cid, _lang):
        smart_merge.refresh_survivor(uid, cid, owner='tok-1', settled=True)
        raise AssertionError('must not fall through after settled survivor deletion conflict')

    for cb in (_direct_callback, _survivor_callback):
        consumer = EnrichmentConsumer(outbox=object(), process=cb)
        result = consumer._deliver(claim, lambda: True)
        assert result.outcome is Outcome.DONE
    assert recorded == [('sync', 'no_op'), ('sync', 'no_op')]
