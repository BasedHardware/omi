"""The handback warning identifies the refusal without exposing owner or receipt data."""

import asyncio
import logging
from unittest.mock import MagicMock

import pytest

from database.batch_engine_pin import EnginePin, GoCustodyConflict
from utils.batch_pipeline import go_session_intake
from utils.observability import batch_rollout


@pytest.mark.parametrize(
    'message, cause',
    [
        ('Go Batch handback epoch changed', 'epoch_changed'),
        ('owner is outside external Go Batch custody', 'outside_external_custody'),
        ('upload already has conflicting durable custody', 'durable_receipt_conflict'),
        ('Go Batch handback epoch changed\nprivate-receipt', 'unknown'),
    ],
)
def test_handback_conflict_logs_only_fixed_cause(monkeypatch, caplog, message, cause):
    conflict = GoCustodyConflict(message)
    finish = MagicMock(side_effect=conflict)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: False)
    monkeypatch.setattr(go_session_intake, 'finish_external_go_handback', finish)
    before = batch_rollout.custody_conflict._value.get()
    with pytest.raises(go_session_intake.GoAdmissionUnavailable, match='^Go Batch custody conflict$') as caught:
        asyncio.run(go_session_intake.resume_external_handback('private-owner', None, EnginePin('to_python', 4)))

    finish.assert_called_once_with(None, 'private-owner', 4)
    assert caught.value.__cause__ is conflict
    assert batch_rollout.custody_conflict._value.get() == before + 1
    assert [
        (r.levelno, r.getMessage(), r.exc_info) for r in caplog.records if r.name == go_session_intake.__name__
    ] == [(logging.WARNING, f'event=go_custody_conflict cause={cause}', None)]
