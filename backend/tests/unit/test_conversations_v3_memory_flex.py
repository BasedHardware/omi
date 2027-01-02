"""The v3 memory stage lets memory L1 try background Flex (gateway lane omi:auto:memory-l1) only with time to wait."""

import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

from contextlib import nullcontext  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

from llm_gateway.gateway import executor  # noqa: E402
from utils.conversations.v3 import memory, metrics, pass_budget  # noqa: E402
from utils.llm import background_flex, flex_skip  # noqa: E402


@pytest.fixture
def budgets(monkeypatch):
    seen = []
    monkeypatch.setattr(memory.writers, 'require_memory_source_active', lambda uid, cid: None)
    monkeypatch.setattr(memory, 'Conversation', lambda **row: SimpleNamespace(**row))
    monkeypatch.setattr(memory, 'ConversationEffectSource', lambda *args: args)
    monkeypatch.setattr(memory.funded_processing, 'processing_usage_scope', lambda uid: nullcontext())
    monkeypatch.setattr(
        memory,
        'extract_memories',
        lambda *args, **kwargs: seen.append(
            (background_flex.budget_ms('memory_l1'), background_flex.budget_ms('conv_structure'))
        ),
    )
    return seen


def _row(finished_at):
    return {
        'finished_at': finished_at,
        'sync_content_revision': 1,
        'finalization_owner_epoch': 0,
    }


def test_recent_conversation_sends_a_memory_l1_budget_only(budgets, monkeypatch):
    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    memory._extract('u', 'c', _row(datetime.now(timezone.utc)))
    ((l1, structure),) = budgets
    assert 54_000 < l1 <= 57_000
    assert structure == 0


def test_short_pass_publishable_deadline_or_kill_switch_stays_standard(budgets, monkeypatch):
    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    with pass_budget.limit():
        monkeypatch.setattr(pass_budget, 'deadline', lambda: memory.monotonic() + 30)
        memory._extract('u', 'c', _row(datetime.now(timezone.utc)))
    # 10s before close + 2h Standard can still meet it; Flex cannot.
    memory._extract('u', 'c', _row(datetime.now(timezone.utc) - timedelta(hours=2) + timedelta(seconds=10)))
    memory._extract('u', 'c', _row(None))
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', 'off')
    memory._extract('u', 'c', _row(datetime.now(timezone.utc)))
    assert [l1 for l1, _ in budgets] == [0, 0, 0, 0]


def test_conversation_past_close_plus_two_hours_still_gets_the_worker_budget(budgets, monkeypatch):
    """Nothing is left to protect past close + 2h, so only the 57s worker window bounds Flex."""
    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    memory._extract('u', 'c', _row(datetime.now(timezone.utc) - timedelta(hours=3)))
    ((l1, structure),) = budgets
    assert 54_000 < l1 <= 57_000
    assert structure == 0


def test_past_deadline_needs_opt_in_so_conv_structure_keeps_its_rule(monkeypatch):
    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    old = datetime.now(timezone.utc) - timedelta(hours=3)
    with background_flex.background_flex(old, features=frozenset({'conv_structure'})):
        assert background_flex.budget_ms('conv_structure') == 0


def test_nested_scope_restores_the_outer_memory_budget(monkeypatch):
    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    now = datetime.now(timezone.utc)
    with memory.flex_scope(now):
        outer = background_flex.budget_ms('memory_l1')
        with background_flex.background_flex(now, features=frozenset({'conversation_v3_summary'})):
            assert background_flex.budget_ms('memory_l1') == 0
            assert background_flex.budget_ms('conversation_v3_summary') > 54_000
        assert outer - 1_000 < background_flex.budget_ms('memory_l1') <= outer
        assert background_flex.budget_ms('conversation_v3_summary') == 0
    assert background_flex.budget_ms('memory_l1') == 0


def test_full_pass_keeps_flex(budgets, monkeypatch):
    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    with pass_budget.limit():
        memory._extract('u', 'c', _row(datetime.now(timezone.utc)))
    assert budgets[0][0] > 54_000


@pytest.mark.parametrize(('left', 'expected_ms'), [(41.9, None), (42.5, (38_500, 39_500)), (50, (46_000, 47_000))])
def test_pass_window_is_42s_and_the_budget_never_outlives_the_pass(budgets, monkeypatch, left, expected_ms):
    """memory-l1 needs a 24s Standard reserve + a 12s Flex attempt (+ transport): 42s of pass is enough."""
    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    with pass_budget.limit():
        monkeypatch.setattr(pass_budget, 'deadline', lambda: memory.monotonic() + left)
        memory._extract('u', 'c', _row(datetime.now(timezone.utc)))
    ((l1, _),) = budgets
    if expected_ms is None:
        assert l1 == 0
    else:
        low, high = expected_ms
        assert low < l1 <= high  # remaining pass - 3s, below the 57s worker cap


def test_one_memory_scope_covers_l1_external_text_and_observation_intake(monkeypatch):
    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    with memory.flex_scope(datetime.now(timezone.utc)):
        for feature in ('memory_l1', 'memories', 'memory_l2'):
            assert background_flex.budget_ms(feature) > 54_000
        assert background_flex.budget_ms('conv_structure') == 0
        assert background_flex.budget_ms('conversation_v3_summary') == 0


def test_a_later_call_below_its_standard_reserve_goes_out_without_a_budget(monkeypatch):
    """An observation-intake call late in a shared scope keeps its own Standard timeout, not the scope's tail."""
    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    now = datetime.now(timezone.utc)
    with background_flex.background_flex(now, features=background_flex.MEMORY_FEATURES, max_seconds=19):
        assert background_flex.budget_ms('memory_l1') == 0  # below its 24s reserve
        assert background_flex.budget_ms('memories') == 0
        assert background_flex.budget_ms('memory_l2') == 0
    with background_flex.background_flex(now, features=background_flex.MEMORY_FEATURES, max_seconds=21):
        assert background_flex.budget_ms('memory_l2') > 20_000


def test_demand_enrichment_extracts_memories_inside_a_memory_flex_scope(monkeypatch):
    from utils.conversations import lazy_enrichment
    from utils.conversations import process_conversation as processor

    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    finished = datetime.now(timezone.utc)
    row = {'id': 'c', 'status': 'completed', 'finished_at': finished}
    seen = []
    monkeypatch.setattr(lazy_enrichment, 'read_product_conversation', lambda *a: row)
    monkeypatch.setattr(lazy_enrichment, 'python_owns_finalization', lambda row: True)
    monkeypatch.setattr(lazy_enrichment, 'deleted_ids', lambda uid, ids: set())
    monkeypatch.setattr(lazy_enrichment, 'is_silent_redrive', lambda row: False)
    monkeypatch.setattr(lazy_enrichment.historical_tier, 'is_historical', lambda row: False)
    monkeypatch.setattr(
        lazy_enrichment,
        'deserialize_conversation',
        lambda row: SimpleNamespace(finished_at=finished, model_dump=lambda **_: {}),
    )
    monkeypatch.setattr(lazy_enrichment, 'fingerprint', lambda conversation: 'digest')
    monkeypatch.setattr(lazy_enrichment.conversations_db, 'record_demand_enrichment_checkpoint', lambda *a: None)
    monkeypatch.setattr(
        processor,
        'apply_settled_enrichment',
        lambda uid, conversation, **_: seen.append(
            {f: background_flex.budget_ms(f) for f in ('memory_l1', 'memories')}
        ),
    )
    lazy_enrichment.enrich_settled('u', 'c', 'en')
    ((budget,),) = [tuple(seen)]
    assert budget['memory_l1'] > 54_000 and budget['memories'] > 54_000
    assert background_flex.budget_ms('memory_l1') == 0


def test_demand_enrichment_of_a_conversation_marked_deleted_is_over(monkeypatch):
    """A delete can stop after its marker, so the row still looks live. The work item must end, not retry."""
    from utils.conversations import lazy_enrichment
    from utils.conversations import process_conversation as processor

    monkeypatch.setattr(
        lazy_enrichment, 'read_product_conversation', lambda *a: {'status': 'completed', 'structured': {}}
    )
    monkeypatch.setattr(lazy_enrichment, 'deleted_ids', lambda uid, ids: set(ids))
    monkeypatch.setattr(lazy_enrichment, 'deserialize_conversation', lambda row: pytest.fail('went on'))
    monkeypatch.setattr(processor, 'apply_settled_enrichment', lambda *a: pytest.fail('enriched'))
    assert lazy_enrichment.enrich_settled('u', 'c', 'en') is None


def test_ai_profile_refresh_queued_from_a_memory_scope_gets_no_flex_budget(monkeypatch):
    from utils import ai_profile_refresh

    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    seen = []
    monkeypatch.setattr(ai_profile_refresh, 'automatic_refresh_enabled', lambda: True)
    monkeypatch.setattr(ai_profile_refresh, 'is_stale', lambda profile: True)
    monkeypatch.setattr(
        ai_profile_refresh, 'submit_with_context', lambda *a: seen.append(background_flex.budget_ms('memories'))
    )
    with memory.flex_scope(datetime.now(timezone.utc)):
        assert ai_profile_refresh.schedule_refresh('u', None, known=True)
        assert background_flex.budget_ms('memories') > 54_000
    ai_profile_refresh._automatic_slots.release()
    assert seen == [0]


def test_external_text_extraction_waits_out_the_flex_budget_only_inside_a_scope(monkeypatch):
    from utils.llm import memories as memories_llm

    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    assert memories_llm._flex_deadline() is None
    with memory.flex_scope(datetime.now(timezone.utc)):
        assert memories_llm._flex_deadline() == 60.0
    assert memories_llm._flex_deadline() is None


def test_pass_windows_are_the_smallest_that_fit_flex_and_the_standard_reserve():
    """A larger floor would drop eligible background passes to Standard; a smaller one could not fit both."""
    attempt = executor.BACKGROUND_FLEX_MIN_ATTEMPT_MS
    reserve = executor.BACKGROUND_FLEX_STANDARD_RESERVE_MS
    memory_floor = (memory._FLEX_PASS_SECONDS - memory._PASS_RESERVE_SECONDS) * 1000
    assert 0 <= memory_floor - (reserve['omi:auto:memory-l1'] + attempt) <= 3_000
    assert reserve[executor.V3_SUMMARY_LANE] + attempt == 54_000  # v3.models summary admission


def _counted(lane, call):
    def read(reason):
        return flex_skip.SKIPS.labels(lane_id=lane, reason=reason)._value.get()

    reasons = ('single_dispatch', 'waited', 'request_deadline', 'pass_budget_low', 'admission_gate')
    before = [read(reason) for reason in reasons]
    call()
    return [reason for reason, old in zip(reasons, before) if read(reason) != old]


def test_memory_calls_count_why_they_have_no_budget(monkeypatch):
    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    now = datetime.now(timezone.utc)

    def call(closed_at=now):
        with memory.flex_scope(closed_at):
            background_flex.request_budget_ms('memory_l1')

    lane = 'omi:auto:memory-l1'
    assert _counted(lane, call) == []
    assert _counted(lane, lambda: call(None)) == ['waited']
    assert _counted(lane, lambda: background_flex.request_budget_ms('memory_l1')) == ['waited']
    with pass_budget.limit():
        monkeypatch.setattr(pass_budget, 'deadline', lambda: memory.monotonic() + 30)
        assert _counted(lane, call) == ['pass_budget_low']
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', 'off')
    assert _counted(lane, call) == []


def test_builder_outlines_count_their_route_once():
    lane = 'omi:auto:conversation-v3-outline'
    expected = {
        'flex': [],
        'claim_refused': ['single_dispatch'],
        'not_background': ['waited'],
        'unfinished': ['waited'],
        'manual_end': ['waited'],
        'publication_deadline': ['pass_budget_low'],
        'pass_window': ['pass_budget_low'],
    }
    assert set(expected) == set(metrics.OUTLINE_ROUTES)
    for route, reasons in expected.items():
        assert _counted(lane, lambda: metrics.outline_routed(route)) == reasons
    assert _counted(lane, lambda: background_flex.request_budget_ms('conversation_v3_outline')) == []
