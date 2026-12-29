"""A handback that raises is counted under a closed reason, never an id or message (SCA-10339)."""

import asyncio
from unittest.mock import MagicMock

import pytest

from database.batch_engine_pin import EnginePin
from utils.batch_pipeline import go_session, go_session_intake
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
        (GoAdmissionUnavailable('x', reason=AdmissionFailure.RECEIPT_MISMATCH), 'receipt_mismatch'),
        (GoAdmissionUnavailable('x', reason=AdmissionFailure.RECEIPT_BODY), 'malformed_reply'),
        (GoAdmissionUnavailable('x', reason=AdmissionFailure.MISSING), 'missing_receipt'),
        (GoAdmissionUnavailable('x', reason=AdmissionFailure.GONE), 'missing_receipt'),
        (GoAdmissionUnavailable('x', reason=AdmissionFailure.HTTP), 'http_status'),
        (GoAdmissionUnavailable('x'), 'other_workerd'),
        (RuntimeError('uid=secret'), 'other_local'),
    ],
)
def test_a_failed_handback_counts_one_bounded_reason(monkeypatch, error, reason):
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: False)
    monkeypatch.setattr(go_session_intake, 'external_intake_open', lambda: False)
    monkeypatch.setattr(go_session_intake, 'finish_external_go_handback', MagicMock(side_effect=error))
    before = count(reason)
    with pytest.raises(type(error)):
        asyncio.run(go_session_intake.resume_external_handback('owner', object(), EnginePin('to_python', 4)))
    assert count(reason) == before + 1


def test_every_reason_is_present_before_the_first_failure():
    seen = {
        sample.labels['reason']
        for family in batch_rollout.HANDBACK_FAILURES.collect()
        for sample in family.samples
        if sample.name.endswith('_total')
    }
    assert seen == set(batch_rollout.HANDBACK_FAILURE_REASONS)
    assert set(go_session_intake._HANDBACK_REASONS.values()) <= seen


@pytest.mark.parametrize(
    'row',
    [
        'not a dict',
        {'content_id': 1, 'handle': 'h', 'cancelled': False},
        {'content_id': 'z' * 64, 'handle': 'bp_go_' + 'a' * 64, 'cancelled': False},
        {'content_id': 'a' * 64, 'handle': 'bp_go_' + 'a' * 64, 'cancelled': 'no'},
    ],
)
def test_a_malformed_seal_row_is_a_receipt_mismatch(monkeypatch, row):
    reply = {'version': 1, 'epoch': 4, 'drained': True, 'receipts': [row]}
    monkeypatch.setattr(go_session, '_call', lambda *a, **k: reply)
    with pytest.raises(GoAdmissionUnavailable) as error:
        go_session.sealed_receipts('owner', 4, '')
    assert go_session_intake.handback_failure_reason(error.value) == 'receipt_mismatch'
