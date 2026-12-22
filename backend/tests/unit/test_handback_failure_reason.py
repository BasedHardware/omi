"""A handback that raises is counted under a closed reason, never an id or message (SCA-10339)."""

import asyncio
from unittest.mock import MagicMock

import pytest

from database.batch_engine_pin import EnginePin
from utils.batch_pipeline import go_session_intake
from utils.batch_pipeline.go_transport import AdmissionFailure, GoAdmissionUnavailable
from utils.observability import batch_rollout


def count(reason):
    return sum(
        sample.value
        for family in batch_rollout.HANDBACK_FAILURES.collect()
        for sample in family.samples
        if sample.name.endswith('_total') and sample.labels['reason'] == reason
    )


@pytest.mark.parametrize(
    'error,reason',
    [
        (GoAdmissionUnavailable('x', reason=AdmissionFailure.TIMEOUT), 'timeout'),
        (GoAdmissionUnavailable('x', reason=AdmissionFailure.CONNECT), 'connection'),
        (GoAdmissionUnavailable('x', reason=AdmissionFailure.UNAUTHORIZED), 'auth'),
        (GoAdmissionUnavailable('x', reason=AdmissionFailure.RECEIPT_MISMATCH), 'malformed_reply'),
        (GoAdmissionUnavailable('x', reason=AdmissionFailure.HTTP), 'http_status'),
        (GoAdmissionUnavailable('x'), 'other_workerd'),
        (RuntimeError('uid=secret'), 'other_local'),
    ],
)
def test_a_failed_handback_counts_one_bounded_reason(monkeypatch, error, reason):
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: False)
    monkeypatch.setattr(go_session_intake, 'finish_external_go_handback', MagicMock(side_effect=error))
    before = count(reason)
    with pytest.raises(type(error)):
        asyncio.run(go_session_intake.resume_external_handback('owner', object(), EnginePin('to_python', 4)))
    assert count(reason) == before + 1
