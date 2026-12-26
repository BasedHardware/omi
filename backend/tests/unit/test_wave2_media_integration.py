"""Applied V2 consumer seams: real processing, durable replay, recap and restore."""

from contextlib import nullcontext
from unittest.mock import MagicMock, AsyncMock

import pytest

from tests.unit.test_process_conversation_free_tier_branch import (
    pc,
    _existing_desktop,
    _spy_managed_effects,
    _capture_all_persists,
    _load_finalizer,
    _inline_run_blocking,
)


@pytest.mark.parametrize('post_persist_failure', [False, True])
def test_restore_persists_the_keep_choice_and_clears_the_terminal_marker(monkeypatch, pc, post_persist_failure):
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: False)
    actual_structured = pc._get_structured
    _spy_managed_effects(monkeypatch, pc)
    monkeypatch.setattr(pc, 'should_defer_desktop_processing', lambda _: False)
    pc.get_conversation_notes.reset_mock()
    monkeypatch.setattr(pc, '_get_structured', actual_structured)
    monkeypatch.setattr(pc, 'is_release_probe_uid', lambda _: False)
    conversation = _existing_desktop('media-fixture')
    conversation.transcript_segments[0].is_user = False
    conversation.transcript_segments[0].text = ' '.join(f'w{i}' for i in range(3))
    payloads = _capture_all_persists(monkeypatch, pc)
    bundles = []
    # A restore is an explicit keep choice. Reprocessing must clear
    # the durable terminal marker before derived fanout resumes.
    from utils.conversations import llm_input_dedupe

    monkeypatch.setattr(pc, 'quiet_minimum', lambda *a, **k: None)
    monkeypatch.setattr(pc, 'rich_notes_inputs', lambda *a, **k: (None, None, False, [], 0))
    monkeypatch.setattr(pc, 'conversation_transcripts_for_llm', lambda *a, **k: ('w0 w1 w2', 'w0 w1 w2', {}))
    monkeypatch.setattr(pc, 'has_structural_wake_word_marker', lambda *_: False)
    monkeypatch.setattr(pc, '_fetch_dedup_candidates_for_query', lambda *a: [])
    monkeypatch.setattr(pc, 'notes_agent_inputs', lambda *a: {})
    monkeypatch.setattr(llm_input_dedupe, 'notes', lambda *a, **k: pc.Structured(title='Restored', overview='w0 w1 w2'))
    conversation.sync_relevance = 'review'
    if post_persist_failure:
        monkeypatch.setattr(pc, 'record_final', MagicMock(side_effect=RuntimeError('controlled post-persist failure')))
    outcome = (
        pytest.raises(RuntimeError, match='controlled post-persist failure') if post_persist_failure else nullcontext()
    )
    with outcome:
        pc.process_conversation(
            'synthetic',
            'en',
            conversation,
            trigger=pc.ProcessingTrigger.USER_REPROCESS,
            user_kept=True,
            defer_derived_effects=True,
            derived_effects_observer=bundles.append,
        )
    assert payloads[-1][pc.TERMINAL_NO_DERIVED_EFFECTS_FIELD] is None
    # A failure after the canonical write must not expose a row whose explicit
    # keep choice can be lost on retry or relevance reassessment.
    assert payloads[-1]['sync_relevance_user_kept'] is True
    assert payloads[-1]['sync_relevance'] == 'keep'
    assert conversation.sync_relevance == 'keep'
    assert bool(bundles) is not post_persist_failure


@pytest.mark.anyio
@pytest.mark.parametrize('anyio_backend', ['asyncio'])
async def test_completed_media_replay_does_not_run_derived_effects(monkeypatch, pc, anyio_backend):
    finalizer = _load_finalizer()
    conversation = _existing_desktop('media-fixture')
    conversation.content_kind = 'media'

    async def load(*_):
        return None, {pc.TERMINAL_NO_DERIVED_EFFECTS_FIELD: True}, conversation

    monkeypatch.setattr(finalizer, '_load_admitted_conversation', load)
    monkeypatch.setattr(finalizer, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalizer, 'warm_rollout_cohorts', AsyncMock())
    monkeypatch.setattr(finalizer, 'get_cached_user_geolocation', lambda _: None)
    monkeypatch.setattr(finalizer, 'finalization_pending', lambda *_: False)
    monkeypatch.setattr(finalizer, 'is_donor', lambda _: False)
    monkeypatch.setattr(
        finalizer.lifecycle_service, 'claim_finalization_fanout', lambda *_: {'status': 'claimed', 'fanout_key': 'key'}
    )
    monkeypatch.setattr(finalizer.lifecycle_service, 'complete_finalization_fanout', MagicMock(return_value=True))
    monkeypatch.setattr(finalizer, 'schedule_person_voice_learning_retry', lambda *_: None)
    monkeypatch.setattr(finalizer, 'smart_merge_step', AsyncMock(return_value=False))
    for name in ['process_conversation', 'extract_memories']:
        monkeypatch.setattr(finalizer, name, MagicMock(side_effect=AssertionError('media effects escaped')))
    for name in ['trigger_external_integrations']:
        monkeypatch.setattr(finalizer, name, AsyncMock(side_effect=AssertionError('media effects escaped')))
    monkeypatch.setattr(finalizer, 'record_finalized_meeting_receipt', MagicMock())
    monkeypatch.setattr(finalizer, 'link_duplicate_captures', MagicMock())
    monkeypatch.setattr(finalizer, '_save_summary_vector_fail_soft', MagicMock())
    monkeypatch.setattr(
        finalizer,
        'resolve_frame_request_authority',
        AsyncMock(return_value=type('Disabled', (), dict(enabled=False, account_generation=None))()),
    )
    result = await finalizer.finalize_persisted_conversation(
        'synthetic', 'media-fixture', finalization_job_id='fixture-job', dispatch_generation=1, lease_epoch=2
    )
    assert result.value == 'completed'


@pytest.mark.parametrize('kind', ['media', 'noise'])
def test_memory_and_action_item_public_boundaries_skip_excluded(monkeypatch, pc, kind):
    from types import SimpleNamespace

    monkeypatch.setattr(pc, '_extract_memories', MagicMock(side_effect=AssertionError('memory formation escaped')))
    conversation = SimpleNamespace(content_kind=kind, structured=None)
    assert pc.extract_memories('synthetic', conversation) is None
    assert pc._save_action_items('synthetic', conversation) is None
    pc._extract_memories.assert_not_called()
