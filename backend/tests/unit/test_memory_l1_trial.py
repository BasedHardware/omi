"""No external Redis, account, or model access."""

from types import SimpleNamespace
from unittest.mock import Mock

import fakeredis
import pytest

from config.memory_l1_admission import MEMORY_L1_JUDGEMENTS_ENV
from utils.memory import l1_trial as trial

START = 1_800_000_000
TREATMENT = 'test1'
CONTROL = 'test2'


@pytest.fixture
def store(monkeypatch):
    db = fakeredis.FakeRedis()
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    monkeypatch.setenv(MEMORY_L1_JUDGEMENTS_ENV, 'true')
    monkeypatch.setattr(trial, 'create_bounded_redis_client', lambda timeout: db)
    clock = SimpleNamespace(now=START)
    monkeypatch.setattr(trial, 'time', lambda: clock.now)
    db.set(trial._permit(), START, ex=trial.LIFETIME)
    return db, clock


def test_master_switch_and_missing_identity_make_no_reads(store, monkeypatch):
    forbidden = Mock(side_effect=AssertionError)
    monkeypatch.setattr(trial, 'create_bounded_redis_client', forbidden)
    assert trial.assign('') is None
    monkeypatch.delenv(MEMORY_L1_JUDGEMENTS_ENV)
    assert trial.assign(TREATMENT) is None
    trial.record_changes(CONTROL, ['a'])
    forbidden.assert_not_called()


def test_stable_cohort_cannot_expand_via_env(store, monkeypatch):
    monkeypatch.setenv(MEMORY_L1_JUDGEMENTS_ENV + '_SERVE_PERCENT', '100')
    assert trial.assign(TREATMENT) == trial.assign(TREATMENT) == trial.Assignment(START, True)
    assert trial.assign(CONTROL) == trial.Assignment(START, False)
    monkeypatch.setattr(trial, 'cohort_bucket', lambda uid, salt: float(uid))
    assert trial.assign('4.999').judged
    assert trial.TREATMENT_PERCENT <= 5
    assert not trial.assign(str(trial.TREATMENT_PERCENT)).judged
    assert not trial.assign('5').judged
    assert not trial.assign('99').judged


@pytest.mark.parametrize('value', [None, 'bad', START + 1, START - trial.LIFETIME])
def test_permit_required_and_time_bounded(store, value):
    db, _ = store
    db.delete(trial._permit())
    if value is not None:
        db.set(trial._permit(), value)
    assert trial.assign(TREATMENT) is None


def test_redis_failure_preserves_ordinary_intake_and_edits(store, monkeypatch):
    monkeypatch.setattr(trial, 'create_bounded_redis_client', Mock(side_effect=TimeoutError))
    assert trial.assign(TREATMENT) is None
    trial.record_changes(TREATMENT, ['a'])
    trial.record_saves(TREATMENT, trial.Assignment(START, True), ['a'])


def test_follow_up_dedupes_retries_edits_and_batch_deletes_across_midnight(store):
    db, clock = store
    clock.now += trial.DAY - 1
    arm = trial.assign(TREATMENT)
    trial.record_saves(TREATMENT, arm, ['a', 'b', 'c'])
    trial.record_saves(CONTROL, trial.assign(CONTROL), [])
    clock.now += 2
    trial.record_saves(TREATMENT, arm, ['a'])
    trial.record_changes(CONTROL, ['a'])
    trial.record_changes(TREATMENT, ['a'])
    trial.record_changes(TREATMENT, ['a', 'b', 'unknown'])
    clock.now = START + 2 * trial.DAY - 1
    trial.record_changes(TREATMENT, ['c'])
    prefix = f'{trial._permit()}:{START}'
    assert db.scard(prefix + ':control:0:users') == 1
    assert db.scard(prefix + ':control:0:changed') == 1  # observation marker
    assert int(db.get(prefix + ':judged:0:saves')) == 3
    assert db.scard(prefix + ':judged:0:changed') == 3  # marker and two distinct IDs
    assert int(db.get(prefix + ':judged:1:saves')) == 0
    assert all(0 < db.ttl(key) <= trial.LIFETIME for key in db.scan_iter())


@pytest.mark.parametrize(
    ('first', 'second', 'revoke'),
    [
        ((100, 100, 3), (100, 100, 3), True),
        ((100, 80, 0), (100, 0, 0), True),
        ((100, 100, 3), (100, 100, 2), False),
        ((100, 100, 3), (100, 70, 0), False),
        ((100, 81, 0), (100, 81, 0), False),
        ((99, 100, 10), (100, 100, 10), False),
    ],
)
def test_rollback_needs_same_regression_in_two_mature_windows(store, first, second, revoke):
    db, clock = store
    for day, treatment in enumerate((first, second)):
        for arm, (users, saves, changed) in [('judged', treatment), ('control', (200, 200, 2))]:
            prefix = f'{trial._permit()}:{START}:{arm}:{day}'
            db.sadd(prefix + ':users', *range(users))
            db.set(prefix + ':saves', saves)
            db.sadd(prefix + ':changed', 'observed')
            if changed:
                db.sadd(prefix + ':changed', *range(changed))
    clock.now += 3 * trial.DAY - 1
    assert trial.assign(TREATMENT).judged
    clock.now += 1
    assert (trial.assign(TREATMENT) is None) == revoke
    assert (db.get(trial._permit()) is None) == revoke
    if revoke:
        assert trial.assign('test12') is None
        assert trial.assign(CONTROL) is None
        db.set(trial._permit(), clock.now)
        assert trial.assign(TREATMENT) == trial.Assignment(clock.now, True)


@pytest.mark.parametrize('arm', ['judged', 'control'])
@pytest.mark.parametrize('missing', ['users', 'saves', 'changed'])
def test_missing_telemetry_stops_treatment_but_observed_zero_does_not(store, arm, missing):
    db, clock = store
    for uid in (TREATMENT, CONTROL):
        trial.record_saves(uid, trial.assign(uid), [])
    clock.now += 2 * trial.DAY
    assert trial.assign(TREATMENT).judged
    db.delete(f'{trial._permit()}:{START}:{arm}:0:{missing}')
    assert trial.assign(TREATMENT) is None
    assert not db.exists(trial._permit())


def test_failed_measurement_revokes_only_its_own_permit(store, monkeypatch):
    db, clock = store
    assignment = trial.assign(TREATMENT)
    failed = Mock()
    failed.eval.side_effect = TimeoutError
    monkeypatch.setattr(trial, 'create_bounded_redis_client', Mock(side_effect=[failed, db, failed, db]))
    trial.record_saves(TREATMENT, assignment, ['a'])
    assert not db.exists(trial._permit())
    db.set(trial._permit(), clock.now + 1)
    trial.record_saves(TREATMENT, assignment, ['a'])
    assert int(db.get(trial._permit())) == START + 1
