"""Exercise parked settlement through the normal projection and recovery paths."""

from copy import deepcopy
from dataclasses import asdict, replace
from unittest.mock import Mock

import pytest

from config.policy import ProjectionPolicy
from database import batch_pipeline_store, llm_usage
from database.batch_pipeline_projection_hold import completion_cannot_progress, hold_fields
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument, StrictFirestoreTransaction
from tests.unit.test_batch_pipeline_quarantine_recovery import ledger_row, row, setup  # noqa: F401
from utils import fair_use
from utils.batch_pipeline import retention
from utils.batch_pipeline.intake import durable_status
from utils.batch_pipeline.projection import Projector
from utils.batch_pipeline.projection_followup import DiscoveryHint, ProjectionFollowups
from utils.batch_pipeline.scheduler import owner_key


@pytest.fixture
def parked(setup, monkeypatch):
    client, store, binding, artifacts, stt, recovery = setup
    monkeypatch.setattr(batch_pipeline_store, 'service_frontier', lambda *_: 0.0)
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *a, **kw: 'synthetic-plan')
    monkeypatch.setattr(fair_use, 'record_speech_ms', Mock())
    monkeypatch.setattr(retention, 'expire_completed_segment', Mock(return_value=True))
    # Capture the real usage transforms. StrictFirestore cannot apply merged increments.
    original = StrictFirestoreTransaction.set

    def capture(tx, ref, data, *, merge=False):
        if merge and ref.path[2:3] in [('hourly_usage',), ('monthly_usage_totals',)]:
            tx.has_written = True
            tx.sets.append((ref.path, data))
            return
        original(tx, ref, data, merge=merge)

    monkeypatch.setattr(StrictFirestoreTransaction, 'set', capture)
    row(client).update(
        audio_uri='gs://based-hardware-batch-pipeline-staging/synthetic.enc#1',
        enqueued_at=10,
        quarantined_at=20,
        worker_failure={'stage': 'validation', 'reason': 'empty_asr'},
    )
    assert recovery.protocol.park_quarantined('bad', 100, before=21)
    # Async ready hints have a stable finish clock, so discovery can skip a real no-op.
    row(client, sid='good')['policy_parts'] = {'projection': ProjectionPolicy(async_projection=True).to_dict()}
    row(client, 'results', 'good')['projection_state'] = 'persisted'
    return Projector(store, artifacts.load_result, publish=Mock(), clock=lambda: 101)


def increments(client):
    return [
        data['speech_seconds'].value
        for tx in client.transactions
        for key, data in tx.sets
        if key[2:3] == ('hourly_usage',)
    ]


def skipped(client, binding):
    rows = {
        sid: (row(client, sid=sid), client.rows.get(('batch_pipeline_prod_results', sid), {}))
        for sid in binding.segment_ids
    }
    return completion_cannot_progress(client, binding, rows, Mock(), 101)


def test_parked_settlement_replays_after_crash_then_bills_only_recovered_speech(setup, parked, monkeypatch):
    client, store, binding, artifacts, stt, recovery = setup
    before = deepcopy(row(client))
    # Stop after the ledger commits but before the ready hint can commit.
    with monkeypatch.context() as crash:
        crash.setattr(fair_use, 'record_speech_ms', Mock(side_effect=SystemExit))
        with pytest.raises(SystemExit):
            parked.complete_content('good', binding)
    partial = deepcopy(ledger_row(client, binding))
    assert partial['status'] == 'partial' and partial['result']['held_segments'] == 1
    assert row(client, 'results', 'good')['projection_state'] == 'persisted'
    assert not skipped(client, binding)

    restarted = Projector(store, artifacts.load_result, publish=Mock(), clock=lambda: 103)
    restarted.complete_content('good', binding)
    restarted.complete_content('good', binding)
    assert ledger_row(client, binding) == partial and increments(client) == [3]
    assert row(client, 'results', 'good')['projection_state'] == 'ready'
    assert skipped(client, binding)
    fair_use.record_speech_ms.assert_called_once()
    with monkeypatch.context() as stale:
        stale.setitem(ledger_row(client, binding)['result'], 'held_segments', 2)
        assert not skipped(client, binding)
    client.rows[('batch_pipeline_prod_intakes', binding.job_id)] = {
        'owner_id': binding.owner_id,
        'content_id': binding.content_id,
        'segment_ids': list(binding.segment_ids),
        'lane': 'backfill',
        'total_files': 1,
    }
    status = durable_status(store, binding.owner_id, binding.job_id)
    assert status['status'] == 'processing' and status['reason_code'] == 'batch_unit_held'
    assert status['successful_segments'] == status['failed_segments'] == 1
    assert row(client) == before and not any(tx.deletes for tx in client.transactions)
    stt.assert_not_called()
    artifacts.fetch_audio.assert_not_called()
    retention.expire_completed_segment.assert_not_called()
    restarted.publish.assert_not_called()

    recover_parked(client, binding, recovery, restarted)
    ledger = ledger_row(client, binding)
    assert ledger['status'] == 'completed' and ledger['usage_steps'] == [0.0, 3, 5]
    assert increments(client) == [3, 2]
    assert {(c.kwargs['idempotency_key'], c.args[1]) for c in fair_use.record_speech_ms.call_args_list} == {
        ('content', 3000),
        ('content:3000', 2000),
    }
    stt.assert_called_once()


@pytest.mark.parametrize('target_deleted', [True, False])
def test_parked_followup_checks_the_live_merge_target(setup, parked, target_deleted):
    client, _, binding, *_ = setup
    good = row(client, 'results', 'good')
    good['projection'].update(conversation_id='donor', created=True)
    good.update(hold_fields(good, 100, async_projection=parked.store.policy('good').async_projection))
    conversations = ('users', binding.owner_id, 'conversations')
    client.rows[(*conversations, 'donor')] = {'deleted': True, 'sync_merged_into': 'target'}
    client.rows[(*conversations, 'target')] = {'deleted': target_deleted}
    assert not skipped(client, binding)
    parked.complete_content('good', binding)
    ledger = ledger_row(client, binding)
    if target_deleted:
        assert ledger['status'] == 'processing' and not increments(client)
        fair_use.record_speech_ms.assert_not_called()
    else:
        assert ledger['status'] == 'partial' and ledger['result']['updated_memories'] == ['target']
    assert row(client)['state'] == 'quarantine_parked'
    retention.expire_completed_segment.assert_not_called()


def recover_parked(client, binding, recovery, projector):
    assert recovery.protocol.unpark_empty_asr('bad', binding.owner_id, clock=lambda: 104) == 'unparked'
    recovery.clock = lambda: 105
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    # Resume at the persisted two-second assignment from the recovered result.
    row(client)['state'] = 'committed'
    client.rows[('batch_pipeline_prod_results', 'bad')] = {
        'protocol_version': 1,
        'segment_id': 'bad',
        'owner_key': owner_key(binding.owner_id),
        'capture_at': 1,
        'previous_segment_id': 'good',
        'result': row(client)['result'],
        'projection_state': 'persisted',
        'projection': {'state': 'persisted', 'conversation_id': None, 'created': False, 'speech_seconds': 2},
    }
    projector.clock = lambda: 106
    assert projector.project('bad') is not None
    assert projector.project('bad') is not None


@pytest.mark.asyncio
@pytest.mark.parametrize('case,expected', [('recovering', 4), ('deleted', 2), ('due', 15)])
async def test_repeat_visit_reads_and_recovery(setup, parked, monkeypatch, case, expected):
    client, _, binding, _, _, recovery = setup
    good = row(client, 'results', 'good')
    if case == 'recovering':
        binding = replace(binding, segment_ids=(*binding.segment_ids, 'pending'))
        pending = deepcopy(row(client))
        pending.update(segment_id='pending', state='quarantined', recovery_state='held')
        pending.pop('quarantine_parked_at')
        client.rows[('batch_pipeline_prod_jobs', 'pending')] = pending
        for sid in binding.segment_ids:
            row(client, sid=sid)['projection_binding'] = asdict(binding)
        ledger_row(client, binding)['batch_pipeline']['segment_ids'] = list(binding.segment_ids)
    elif case == 'deleted':
        good['projection'].update(conversation_id='donor', created=True)
        good.update(hold_fields(good, 100, async_projection=True))
        conversations = ('users', binding.owner_id, 'conversations')
        client.rows[(*conversations, 'donor')] = {'deleted': True, 'sync_merged_into': 'target'}
        client.rows[(*conversations, 'target')] = {'deleted': True}

    before = deepcopy(row(client))
    parked.complete_content('good', binding)
    policy = parked.store.policy('good')
    # One discovered ready row per page. Count the other siblings' point reads too.
    get = StrictFirestoreDocument.get
    reads = []

    def count(ref, *args, **kwargs):
        reads.append(ref.path)
        return get(ref, *args, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', count)
    for _ in range(2):
        runner = ProjectionFollowups(parked)
        runner.due_clock.active = case == 'due'
        hint = DiscoveryHint(row(client, sid='good'), row(client, 'results', 'good'), policy)
        reads.clear()
        if not await runner.sibling_precheck('good', 1, hint):
            parked.complete_content('good', binding)
        assert len(reads) == expected
    if case != 'due':
        reads.clear()
        assert skipped(client, binding)
        assert len(reads) == 0
    assert row(client) == before and not any(tx.deletes for tx in client.transactions)
    assert increments(client) == ([3] if case == 'due' else [])
    if case == 'recovering':
        assert row(client, 'results', 'good')['projection_state'] == 'ready'
    if case == 'deleted':
        assert ledger_row(client, binding)['status'] == 'processing'
        fair_use.record_speech_ms.assert_not_called()
    retention.expire_completed_segment.assert_not_called()

    if case == 'recovering':
        assert recovery.recover('pending', binding.owner_id) == 'recovered'
        pending = row(client, sid='pending')
        pending['state'] = 'committed'
        ready = deepcopy(row(client, 'results', 'good'))
        ready.update(
            segment_id='pending', capture_at=pending['capture_at'], previous_segment_id='good', result=pending['result']
        )
        ready['projection']['speech_seconds'] = 1
        client.rows[('batch_pipeline_prod_results', 'pending')] = ready
    elif case == 'deleted':
        # Targeted retries bypass discovery hints and recheck a restored destination.
        client.rows[(*conversations, 'target')]['deleted'] = False
    parked.complete_content('good', binding)
    initial = 4 if case == 'recovering' else 3
    assert increments(client) == [initial]
    recover_parked(client, binding, recovery, parked)
    assert ledger_row(client, binding)['status'] == 'completed'
    assert increments(client) == [initial, 2]
    assert ledger_row(client, binding)['usage_steps'] == [0.0, initial, initial + 2]


def test_missing_output_does_not_suppress_the_next_discovery(setup, parked):
    client, _, binding, *_ = setup
    good = row(client, 'results', 'good')
    good.update(hold_fields(good, 100, async_projection=True))
    good['projection'].update(conversation_id='missing', created=True)
    parked.complete_content('good', binding)
    assert not skipped(client, binding)
    assert not increments(client)
    client.rows[('users', binding.owner_id, 'conversations', 'missing')] = {'deleted': False}
    parked.complete_content('good', binding)
    assert increments(client) == [3]
