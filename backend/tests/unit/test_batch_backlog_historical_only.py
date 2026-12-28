"""Metered batch speech cannot fund an automatic summary, even through a live target or v3."""

from copy import deepcopy
from dataclasses import asdict, replace
from datetime import timedelta
from unittest.mock import Mock

import pytest

from config import historical_tier
from database import llm_usage
from database.batch_pipeline_projection_session import ProjectionSession
from tests.unit.test_cap_hold_batch_debit import projection as cap_hold_projection
from tests.unit.test_batch_pipeline_projection_donor_dedupe import batch_projection  # noqa: F401
from tests.unit.test_conversations_v3_review import builder, source  # noqa: F401
from tests.unit.test_historical_summary_open import Gates
from tests.unit.test_reliability_experiment_outline_keep_stored import passes  # noqa: F401
from utils.batch_pipeline import projection
from utils.batch_pipeline.projection_parts import projection_part_id
from utils.conversations import (
    historical_projection,
    historical_summary,
    home_step,
    lazy_enrichment,
    media_disclosure,
    process_conversation,
)
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.v3 import memory, policy, service, summary, triggers


@pytest.mark.parametrize('replacement', [False, True])
@pytest.mark.parametrize(
    'released,age,expected', [(True, 3600, True), (False, 72 * 3600 + 1, True), (False, 72 * 3600, False)]
)
def test_projection_into_existing_row(batch_projection, monkeypatch, replacement, released, age, expected):
    lane = batch_projection
    lane.projector.clock = lambda: lane.work.capture_at + age
    job = lane.client.rows[(f'{lane.namespace}_jobs', 'segment')]
    entry = lane.client.rows[(f'{lane.namespace}_results', 'segment')]
    entry['backlog_release'] = released
    live = lane.client.rows[('users', 'u', 'conversations', 'live')]
    if replacement:
        job['projection_binding'] = asdict(replace(lane.binding, record_origin=True, native_record=True))
        live.update(record_lane_owner='batch_live_v1', status='completed', private_cloud_sync_enabled=True)
        lane.client.rows[('users', 'u')]['private_cloud_sync_enabled'] = True
        for i, segment in enumerate(live['transcript_segments']):
            segment['id'] = f'live-{i}'
    dispatch = Mock()
    monkeypatch.setattr(projection, 'dispatch_batch_realtime_webhooks', dispatch)
    lane.projector.project('segment')
    receipt = lane.client.rows[(f'{lane.namespace}_results', 'segment')]['projection']
    assert receipt['conversation_id'] == 'live'
    stored = lane.client.rows[('users', 'u', 'conversations', 'live')]
    assert historical_tier.is_historical(stored) is expected
    assert receipt['enrichment_required'] is (not expected)
    if expected:
        assert stored['terminal_no_derived_effects'] and stored.get('summary_due_at') is None
        assert stored['structured']['title_provenance'] == 'historical_minimum'
        assert historical_projection.summary_on_open(stored)
        if replacement:
            assert stored.get('summary_title_provenance') is None
            assert home_step.classify(stored) == home_step.READY
        dispatch.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('outline_policy', ['key', 'off'])
async def test_reconcile_historical_recording_owes_only_owner_open(
    passes, monkeypatch, outline_policy, no_deletion_markers
):
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', outline_policy)
    run, calls, _ = passes
    recording = source(
        processing_tier='historical', transcript_segments=[{'text': 'test words ' * 150, 'start': 0, 'end': 10}]
    )
    monkeypatch.setattr(service.models, 'background_outline', Mock(side_effect=AssertionError('paid outline')))
    monkeypatch.setattr(service.models, 'live_title', Mock(side_effect=AssertionError('paid title')))
    commit = await run({'r': recording})
    assert not calls
    (row,) = commit[4]
    assert row['status'] == 'completed' and row['tile_state'] == 'done'
    assert row['transcript_segments'] and row['structured']['title_provenance'] == 'historical_minimum'
    assert not any(row.get(key) for key in ('v3_process_pending', 'v3_memory_pending', 'v3_created_pending'))
    assert not policy.live_title_candidate({**row, 'structured': {}, 'status': 'in_progress', 'tile_state': 'live'})
    assert not policy.created_eligible({**row, 'v3_notes_written': True})
    assert not summary.summary_eligible(row)
    extract = Mock()
    monkeypatch.setattr(memory, 'extract_memories', extract)
    memory._extract('u', row['id'], row)
    extract.assert_not_called()
    assert historical_projection.summary_on_open(row)
    gates = Gates(monkeypatch, row)
    # Nothing was deleted from its recording (test_historical_summary_open.py has the other cases).
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', Mock())
    monkeypatch.setattr(media_disclosure, '_load', lambda *_: {'r': ({**recording, 'updated_at': None}, False)})
    assert historical_summary.open_summary('u1', row['id'])[1] == 'generated'
    assert gates.process.call_args.kwargs['trigger'] == ProcessingTrigger.HISTORICAL_OPEN
    assert ('global', historical_summary.GLOBAL_POLICY) in gates.reserved


@pytest.mark.parametrize('released,enabled,expected', [(False, True, False), (True, True, True), (True, False, False)])
def test_new_untrusted_batch_row(batch_projection, monkeypatch, released, enabled, expected):
    lane = batch_projection
    monkeypatch.setenv(historical_tier.BATCH_ONLY_ENV, str(enabled))
    lane.projector.clock = lambda: lane.work.capture_at + 90 * 3600
    binding = replace(lane.binding, target_conversation_id=None)
    lane.context['conversation_id'] = None
    work = replace(lane.work, capture_time_trust='untrusted', requires_compute_admission=False)
    lane.client.rows[(f'{lane.namespace}_jobs', 'segment')].update(work.to_dict(), projection_binding=asdict(binding))
    lane.client.rows[(f'{lane.namespace}_results', 'segment')]['backlog_release'] = released
    monkeypatch.setattr(lane.projector, 'fetch_audio', Mock(side_effect=AssertionError('no provider manifest')))
    lane.projector.project('segment')
    receipt = lane.client.rows[(f'{lane.namespace}_results', 'segment')]['projection']
    stored = lane.client.rows[('users', 'u', 'conversations', receipt['conversation_id'])]
    assert receipt['created']
    assert historical_tier.is_historical(stored) is expected
    assert '_batch_historical_only' not in stored
    assert receipt['enrichment_required'] is (not expected)
    assert bool(receipt.get('silent_redrive')) is expected


@pytest.mark.parametrize('released', [True, False])
def test_released_speech_stays_out_of_the_live_fair_use_windows(monkeypatch, released):
    """Old speech is not speech spoken now; it must not throttle or classify the owner's next session."""
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')
    store, binding = cap_hold_projection(None)
    store.client.rows['batch_pipeline_dev_results', 'seg']['backlog_release'] = released
    accounting = store.prepare_accounting(binding, 1_796_860_800.0)  # 2026-12-10
    assert accounting['seconds'] > 0
    assert accounting['fair_use_seconds'] == (0 if released else accounting['seconds'])


def test_already_summarized_row_keeps_its_notes_and_suppresses_stale_work(batch_projection, monkeypatch):
    lane = batch_projection
    notes = {'title': 'A saved title', 'overview': 'A saved summary'}
    live = lane.client.rows[('users', 'u', 'conversations', 'live')]
    live.update(structured=notes.copy(), summary_completed_at=1100, sync_processing_hold={'held': True})
    lane.client.rows[(f'{lane.namespace}_results', 'segment')]['backlog_release'] = True
    lane.projector.project('segment')
    row = lane.client.rows[('users', 'u', 'conversations', 'live')]
    assert historical_tier.is_historical(row)
    assert row['structured'] == notes and not row['sync_processing_hold']['held']
    assert not historical_projection.summary_on_open(row)
    monkeypatch.setattr(lazy_enrichment, 'read_product_conversation', lambda *a: row)
    apply = Mock()
    monkeypatch.setattr(process_conversation, 'apply_settled_enrichment', apply)
    lazy_enrichment.enrich_settled('u', 'live', 'en')
    apply.assert_not_called()


@pytest.mark.parametrize('released', [False, True])
def test_exact_live_retry_keeps_target_policy_across_crash(batch_projection, monkeypatch, released):
    lane = batch_projection
    # Absorbing the fixture's donor would require a write even on an exact retry.
    del lane.client.rows[('users', 'u', 'conversations', 'donor')]
    result_key = (f'{lane.namespace}_results', 'segment')
    lane.client.rows[result_key]['backlog_release'] = released
    target = ('users', 'u', 'conversations', 'live')
    live = lane.client.rows[target]
    live['finished_at'] = live['started_at'] + timedelta(seconds=24)
    live['transcript_segments'] = [
        dict(
            start=20,
            end=24,
            text=lane.payload['words'][0]['word'],
            speaker_id=0,
            speaker_id_scope=f"sync:{projection_part_id('segment', 0)}",
        )
    ]
    before = deepcopy(live)
    persist = ProjectionSession.persist
    planned = []

    def observe(session, transaction, assignment, **kwargs):
        planned.append(deepcopy(assignment))
        return persist(session, transaction, assignment, **kwargs)

    monkeypatch.setattr(ProjectionSession, 'persist', observe)
    reconcile = Mock()
    monkeypatch.setattr(triggers, 'committed_sync_assignment', reconcile)
    dispatch = Mock()
    monkeypatch.setattr(projection, 'dispatch_batch_realtime_webhooks', dispatch)
    lane.projector.project('segment')
    ((row, created, survivors),) = planned
    assert not created and not survivors
    assert row['_sync_lineage_repeat_only'] and row['_sync_lineage_completion_pending']
    # Stop after assignment, materialize the fixture's ArrayUnion and resume from Firestore.
    for collection in ('jobs', 'results'):
        lane.client.rows[(f'{lane.namespace}_{collection}', 'segment')]['conversation_ids'] = ['live']
    lane.projector.project('segment')
    assert len(planned) == 1
    assert lane.client.rows[target] == before
    entry = lane.client.rows[result_key]
    assert entry['backlog_release'] is released
    if released:
        dispatch.assert_not_called()
        reconcile.assert_not_called()
        assert entry['projection_parts']['0']['backlog_release'] is True
    receipt = entry['projection']
    assert receipt['enrichment_required'] is (not released)
    assert bool(receipt.get('silent_redrive')) is released
