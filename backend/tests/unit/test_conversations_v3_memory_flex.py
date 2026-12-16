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


def test_short_pass_old_conversation_or_kill_switch_stays_standard(budgets, monkeypatch):
    with pass_budget.limit():
        monkeypatch.setattr(pass_budget, 'deadline', lambda: memory.monotonic() + 30)
        memory._extract('u', 'c', _row(datetime.now(timezone.utc)))
    memory._extract('u', 'c', _row(datetime.now(timezone.utc) - timedelta(hours=3)))
    memory._extract('u', 'c', _row(None))
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', 'off')
    memory._extract('u', 'c', _row(datetime.now(timezone.utc)))
    assert [l1 for l1, _ in budgets] == [0, 0, 0, 0]


def test_full_pass_keeps_flex(budgets, monkeypatch):
    monkeypatch.delenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', raising=False)
    with pass_budget.limit():
        memory._extract('u', 'c', _row(datetime.now(timezone.utc)))
    assert budgets[0][0] > 54_000
