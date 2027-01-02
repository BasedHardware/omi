"""Sync v2 dispatch receipt accounting."""

from unittest.mock import Mock

import pytest
from prometheus_client import REGISTRY

from utils.batch_pipeline import go_session as session

METRIC = 'omi_sync_dispatch_attempts_total'


def counts():
    return {
        mode: REGISTRY.get_sample_value(METRIC, {'mode': mode, 'app_build': 'unknown'})
        for mode in ('acknowledged', 'refused', 'enqueue_uncertain')
    }


@pytest.mark.parametrize(
    'error,mode',
    [
        (session.GoAdmissionUnavailable(reason=session.AdmissionFailure.TIMEOUT), 'enqueue_uncertain'),
        (session.GoAdmissionUnavailable(reason=session.AdmissionFailure.CONNECT), 'refused'),
        (session.GoAdmissionRefused(), 'refused'),
        (session.AdmissionEpochSealed(), 'refused'),
    ],
)
def test_dispatch_preserves_error_and_counts_once(monkeypatch, error, mode):
    monkeypatch.setattr(session, '_call', Mock(side_effect=error))
    expected = counts()
    expected[mode] += 1
    with pytest.raises(type(error)) as caught:
        session._submit('synthetic', b'', 'expected')
    assert caught.value is error
    assert counts() == expected


def test_dispatch_requires_matching_receipt(monkeypatch):
    receipt = {'version': 1, 'disposition': 'accepted', 'upload_id': 'expected'}
    monkeypatch.setattr(session, '_call', Mock(return_value=receipt))
    expected = counts()
    assert session._submit('synthetic', b'', 'expected') is True
    expected['acknowledged'] += 1
    with pytest.raises(session.GoAdmissionUnavailable):
        session._submit('synthetic', b'', 'different')
    expected['enqueue_uncertain'] += 1
    assert counts() == expected
