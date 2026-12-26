"""A historical-tier row (``processing_tier == 'historical'``) sends no export and no conversation-created delivery."""

import asyncio
from types import MappingProxyType, SimpleNamespace

from utils import app_integrations
from utils.conversations.v3.policy import created_eligible
from utils.conversations.v3.summary import summary_eligible


def v3_row(**fields):
    return {
        'v3_derived': True,
        'v3_notes_written': True,
        'status': 'completed',
        'data_protection_level': 'standard',
        'manual_end': True,
        **fields,
    }


def test_no_export_runs_for_a_historical_row(monkeypatch):
    reached = []
    monkeypatch.setattr(app_integrations, 'account_deletion_blocks_user_work', lambda uid: reached.append(uid) or True)
    cases = [
        (SimpleNamespace(discarded=False, is_locked=False, processing_tier='historical'), False),
        (SimpleNamespace(discarded=False, is_locked=False, processing_tier=None), True),
        (SimpleNamespace(discarded=False, is_locked=False), True),  # legacy object without processing_tier attr
    ]
    for row, should_reach in cases:
        reached.clear()
        assert asyncio.run(app_integrations.trigger_external_integrations('owner', row)) == []
        assert bool(reached) is should_reach


def test_v3_created_delivery_and_automatic_summary_skip_a_historical_row():
    assert created_eligible(v3_row())
    assert summary_eligible(v3_row())
    assert not created_eligible(v3_row(processing_tier='historical'))
    assert not created_eligible(MappingProxyType(v3_row(processing_tier='historical')))
    assert not summary_eligible(v3_row(processing_tier='historical'))
