"""The v3 memory stage lets memory L1 try background Flex (gateway lane omi:auto:memory-l1) only with time to wait."""

import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

from contextlib import nullcontext  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

from utils.conversations.v3 import memory, pass_budget  # noqa: E402
from utils.llm import background_flex  # noqa: E402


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
