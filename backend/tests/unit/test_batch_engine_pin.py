"""The existing owner snapshot supplies split admission and ordered-log authority."""

import pytest

from config.policy import BatchUnitPolicy
from database.batch_engine_pin import (
    EnginePin,
    GoAdmissionRequired,
    GoCohortRefused,
    InvalidEnginePin,
    pin_fields,
    read_pin,
    require_go_cohort,
    require_python_admission,
)


@pytest.mark.parametrize(
    'owner,expected,admit_go,merge_python',
    [
        ({'revision': 5}, EnginePin(), False, True),
        ({'batch_engine': 'to_go', 'batch_engine_epoch': 4}, EnginePin('to_go', 4), True, True),
        ({'batch_engine': 'go', 'batch_engine_epoch': 4}, EnginePin('go', 4), True, False),
        ({'batch_engine': 'to_python', 'batch_engine_epoch': 5}, EnginePin('to_python', 5), False, False),
        ({'batch_engine': 'python', 'batch_engine_epoch': 5}, EnginePin('python', 5), False, True),
    ],
)
def test_admission_and_merge_fences_follow_the_two_key_seal(owner, expected, admit_go, merge_python):
    assert read_pin(owner) == expected
    assert expected.admits_go is admit_go
    assert expected.merges_python is merge_python
    if admit_go:
        with pytest.raises(GoAdmissionRequired) as refused:
            require_python_admission(owner)
        assert refused.value.pin == expected
    else:
        require_python_admission(owner)


@pytest.mark.parametrize(
    'pin',
    [
        {'batch_engine': 'go'},
        {'batch_engine_epoch': 42},
        {'batch_engine': 'go', 'batch_engine_epoch': True},
        {'batch_engine': 'go', 'batch_engine_epoch': 0},
        {'batch_engine': 'go', 'batch_engine_epoch': 2**63},
        {'batch_engine': 'unexpected', 'batch_engine_epoch': 42},
    ],
)
def test_corrupt_pin_fails_closed_and_survives_protection_cleanup(pin):
    row = {**pin, 'revision': 42}
    with pytest.raises(InvalidEnginePin):
        require_python_admission(row)
    assert pin_fields(row) == pin


@pytest.mark.parametrize('source_switch', [None, 'true'])
def test_coalescing_and_source_reuse_allow_go_cohort(monkeypatch, source_switch):
    monkeypatch.setattr('config.policy.resolve_batch_policy', lambda _uid: BatchUnitPolicy(live_record_enabled=False))
    monkeypatch.setenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', 'true')
    if source_switch is None:
        monkeypatch.delenv('BATCH_SOURCE_REUSE_ENABLED', raising=False)
    else:
        monkeypatch.setenv('BATCH_SOURCE_REUSE_ENABLED', source_switch)

    require_go_cohort('owner', {'byok': {'active': False}})


def test_native_record_requires_go_session_configuration(monkeypatch):
    monkeypatch.setattr('config.policy.resolve_batch_policy', lambda _uid: BatchUnitPolicy(live_record_enabled=True))
    monkeypatch.delenv('GO_BATCH_SESSION_EDGE_KEY', raising=False)
    user = {'byok': {'active': False}}

    with pytest.raises(GoCohortRefused, match='native record enabled'):
        require_go_cohort('owner', user)

    monkeypatch.setenv('GO_BATCH_SESSION_EDGE_KEY', 'synthetic-edge-key')
    require_go_cohort('owner', user)


@pytest.mark.parametrize(
    'native_record,byok,reason',
    [
        (True, {'active': False}, 'native record enabled'),
        (False, {'active': True}, 'BYOK active or unknown'),
        (False, {'active': None}, 'BYOK active or unknown'),
        (False, None, 'BYOK active or unknown'),
    ],
)
def test_native_record_and_byok_still_require_python(monkeypatch, native_record, byok, reason):
    monkeypatch.setattr(
        'config.policy.resolve_batch_policy', lambda _uid: BatchUnitPolicy(live_record_enabled=native_record)
    )
    with pytest.raises(GoCohortRefused, match=reason):
        require_go_cohort('owner', {'byok': byok})
