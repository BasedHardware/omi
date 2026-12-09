"""The existing owner snapshot supplies split admission and ordered-log authority."""

import pytest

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
    if expected.engine != 'python':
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


def test_new_go_pin_requires_a_cohort_and_usable_config(monkeypatch):
    user = {'byok': {'active': False}}
    monkeypatch.delenv('GO_BATCH_SESSION_UID_ALLOWLIST', raising=False)
    monkeypatch.setenv('GO_BATCH_SESSION_EDGE_KEY', 'x' * 32)
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://fixture.invalid')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'fixture')
    with pytest.raises(GoCohortRefused, match='transport'):
        require_go_cohort('owner', user)

    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', 'owner')
    require_go_cohort('owner', user)
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'http://fixture.invalid')
    with pytest.raises(GoCohortRefused, match='transport'):
        require_go_cohort('owner', user)


@pytest.mark.parametrize('byok', [{'active': True}, {'active': None}, None])
def test_byok_still_requires_python(byok):
    with pytest.raises(GoCohortRefused, match='BYOK'):
        require_go_cohort('owner', {'byok': byok})
