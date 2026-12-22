"""Per-user rollout of cloud admission: env master, live flag-store rule, fail-off."""

from dataclasses import replace

import pytest

from config.policy import kill_switches
from config.policy.kill_switches import CLOUD_ADMISSION_ROLLOUT_KEY, cloud_admission_enabled
from utils import omi_flags


@pytest.fixture(autouse=True)
def real_enrollment(monkeypatch):
    # Undo the suite-wide default that enrolls everyone.
    monkeypatch.setattr(kill_switches, '_cloud_admission_enrolled', kill_switches._cloud_admission_enrolled_real)


def _rule(**kw):
    return omi_flags.FlagRule(key=CLOUD_ADMISSION_ROLLOUT_KEY, **kw)


def _store(monkeypatch, rule):
    rules = {} if rule is None else {rule.key: rule}
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(1, rules))


def test_env_off_is_off_for_everyone_even_at_100(monkeypatch):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'false')
    _store(monkeypatch, _rule(active=True, rollout_percentage=100))
    assert not cloud_admission_enabled('u1')


@pytest.mark.parametrize('rule', [None, _rule(active=False, rollout_percentage=100), _rule(active=True)])
def test_missing_inactive_or_zero_rule_is_off(monkeypatch, rule):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    _store(monkeypatch, rule)
    assert not cloud_admission_enabled('u1')


def test_unreadable_store_and_bad_uid_are_off(monkeypatch):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')

    def boom():
        raise RuntimeError('store down')

    monkeypatch.setattr(omi_flags, 'snapshot', boom)
    assert not cloud_admission_enabled('u1')
    _store(monkeypatch, _rule(active=True, rollout_percentage=100))
    assert not cloud_admission_enabled('')


def test_allow_list_percent_and_deny(monkeypatch):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    _store(monkeypatch, _rule(active=True, allow_uids=frozenset({'tester'})))
    assert cloud_admission_enabled('tester') and not cloud_admission_enabled('other')
    users = [f'user-{i}' for i in range(2000)]
    _store(monkeypatch, _rule(active=True, rollout_percentage=10))
    first = [cloud_admission_enabled(u) for u in users]
    assert first == [cloud_admission_enabled(u) for u in users]  # stable
    assert 100 < sum(first) < 300
    _store(monkeypatch, _rule(active=True, rollout_percentage=1))
    assert all(not on or f for on, f in zip([cloud_admission_enabled(u) for u in users], first))  # 1% subset of 10%
    _store(monkeypatch, _rule(active=True, rollout_percentage=100, deny_uids=frozenset({'u1'})))
    assert cloud_admission_enabled('u2') and not cloud_admission_enabled('u1')


def test_platform_limit_is_ignored_and_turning_off_restores_allowance(monkeypatch):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    rule = _rule(active=True, rollout_percentage=100, platforms=('ios',))
    _store(monkeypatch, rule)
    assert cloud_admission_enabled('u1')
    _store(monkeypatch, replace(rule, active=False))  # live off: next read is the legacy path, no state kept
    assert not cloud_admission_enabled('u1')
