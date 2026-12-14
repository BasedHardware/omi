"""A historical-tier row (``processing_tier == 'historical'``) sends no export and no conversation-created delivery."""

import asyncio
from types import SimpleNamespace

from utils import app_integrations
from utils.conversations.v3.policy import created_eligible
from utils.conversations.v3.summary import summary_eligible


def v3_row(**fields):
    return {
        'v3_derived': True,
        'v3_notes_written': True,
        'status': 'completed',
        'data_protection_level': 'standard',
        **fields,
    }


def test_no_export_runs_for_a_historical_row(monkeypatch):
    reached = []
    monkeypatch.setattr(app_integrations, 'account_deletion_blocks_user_work', lambda uid: reached.append(uid) or True)
    for tier in ('historical', None):
        row = SimpleNamespace(discarded=False, is_locked=False, processing_tier=tier)
        assert asyncio.run(app_integrations.trigger_external_integrations('owner', row)) == []
        assert bool(reached) is (tier is None)  # an ordinary row goes past the tier check


def test_v3_created_delivery_and_automatic_summary_skip_a_historical_row():
    assert created_eligible(v3_row())
    assert not created_eligible(v3_row(processing_tier='historical'))
    assert not summary_eligible(v3_row(processing_tier='historical'))
