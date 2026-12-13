"""One quiet mark: every derived consumer refuses a historical-tier row (``processing_tier == 'historical'``).

Missing-target placement stamps its recovered rows with that tier, so recovered speech sends no task, memory,
push, daily-summary mail, recap, export, app or webhook event, on the legacy path and on v3. The daily recap,
summary-ready push and batch realtime webhook checks have their own cases beside their suites
(test_wave2_daily_recap, test_summary_ready_push, test_batch_realtime_webhooks).
"""

import asyncio
from types import SimpleNamespace

import pytest

from utils import app_integrations, webhooks
from utils.conversations import relevance_content
from utils.conversations.v3.policy import created_eligible
from utils.conversations.v3.summary import summary_eligible

HISTORICAL = {'processing_tier': 'historical'}


def conversation(**fields):
    base = dict(
        id='conversation-1',
        discarded=False,
        is_locked=False,
        source=None,
        client_platform='ios',
        content_kind=None,
        processing_tier=None,
    )
    return SimpleNamespace(**{**base, **fields})


@pytest.fixture
def ordinary_gates(monkeypatch):
    """The other exclusions answer no, so only the tier decides."""
    monkeypatch.setattr(relevance_content, 'blocks_personal_extraction', lambda *_: False)
    monkeypatch.setattr(relevance_content, '_media_noise_excluded', lambda *_, **__: False)


# Tasks, memories (legacy and v3 extraction), the daily summary mail and its recap inputs.
@pytest.mark.parametrize('consumer', ['action_items', 'memories', 'daily_summary', 'recap'])
def test_no_derived_consumer_takes_a_historical_row(ordinary_gates, consumer):
    assert relevance_content.exclude_from_derived('owner', conversation(**HISTORICAL), consumer=consumer)
    assert not relevance_content.exclude_from_derived('owner', conversation(), consumer=consumer)


def test_its_summary_still_comes_on_open(ordinary_gates):
    assert not relevance_content.exclude_from_derived('owner', conversation(**HISTORICAL), consumer='notes')


def test_memory_extraction_stops_at_the_mark(ordinary_gates, monkeypatch):
    from utils.conversations import process_conversation

    monkeypatch.setattr(process_conversation, 'no_side_calls', lambda _: False)
    # Anything past the gate would need the capability fence; reaching it fails the test.
    monkeypatch.setattr(process_conversation, 'exclude_from_derived', relevance_content.exclude_from_derived)
    assert process_conversation.extract_memories('owner', conversation(**HISTORICAL)) is None


def test_no_export_runs_for_a_historical_row(monkeypatch):
    def reached(*_):
        raise AssertionError('export ran')

    monkeypatch.setattr(app_integrations, 'account_deletion_blocks_user_work', reached)
    assert asyncio.run(app_integrations.trigger_external_integrations('owner', conversation(**HISTORICAL))) == []


def test_no_conversation_created_webhook_for_a_historical_row(monkeypatch):
    async def reached(*_):
        raise AssertionError('webhook looked up')

    monkeypatch.setattr(webhooks, 'run_blocking', reached)
    assert asyncio.run(webhooks.conversation_created_webhook('owner', conversation(**HISTORICAL))) is None


# v3 path
def v3_row(**fields):
    return {
        'v3_derived': True,
        'v3_notes_written': True,
        'status': 'completed',
        'data_protection_level': 'standard',
        **fields,
    }


def test_v3_conversation_created_delivery_skips_a_historical_row():
    assert created_eligible(v3_row())
    assert not created_eligible(v3_row(**HISTORICAL))


def test_v3_automatic_summary_skips_a_historical_row():
    assert not summary_eligible(v3_row(**HISTORICAL))
