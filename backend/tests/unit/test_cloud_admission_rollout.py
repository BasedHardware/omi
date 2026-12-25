"""Per-user cloud admission: env master, named scope A, percentage scope B (upload gate only)."""

import pytest

from config.policy.kill_switches import cloud_admission_enabled, cloud_admission_upload_scope
from tests.unit.cloud_admission_enrollment import KEY, enroll_named, enroll_percent, set_rule
from utils import omi_flags


@pytest.fixture(autouse=True)
def env_on(monkeypatch):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')


def test_env_off_is_off_for_everyone_even_named_and_at_100(monkeypatch):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'false')
    set_rule(monkeypatch, omi_flags.FlagRule(key=KEY, active=True, rollout_percentage=100, allow_uids=frozenset({'t'})))
    assert not cloud_admission_enabled('t') and cloud_admission_upload_scope('t', True) is None


@pytest.mark.parametrize(
    'rule',
    [None, omi_flags.FlagRule(key=KEY, active=False, rollout_percentage=100, allow_uids=frozenset({'t'}))],
)
def test_missing_or_inactive_rule_is_off(monkeypatch, rule):
    set_rule(monkeypatch, rule)
    assert not cloud_admission_enabled('t') and cloud_admission_upload_scope('t', True) is None


def test_unreadable_store_and_empty_uid_are_off(monkeypatch):
    def boom():
        raise RuntimeError('store down')

    monkeypatch.setattr(omi_flags, 'snapshot', boom)
    assert not cloud_admission_enabled('t') and cloud_admission_upload_scope('t', True) is None
    enroll_percent(monkeypatch, 100)
    assert cloud_admission_upload_scope('', True) is None


def test_named_scope_ignores_percentage_and_honours_deny(monkeypatch):
    enroll_named(monkeypatch, 't')
    assert cloud_admission_enabled('t') and not cloud_admission_enabled('other')
    enroll_percent(monkeypatch, 100)
    assert not cloud_admission_enabled('anyone')  # percentage never reaches listen, intake or workers
    set_rule(
        monkeypatch,
        omi_flags.FlagRule(
            key=KEY, active=True, rollout_percentage=100, allow_uids=frozenset({'t'}), deny_uids=frozenset({'t'})
        ),
    )
    assert not cloud_admission_enabled('t') and cloud_admission_upload_scope('t', True) is None


def test_upload_scope_needs_header_for_percentage_but_not_for_named(monkeypatch):
    set_rule(monkeypatch, omi_flags.FlagRule(key=KEY, active=True, rollout_percentage=100, allow_uids=frozenset({'t'})))
    assert cloud_admission_upload_scope('t', False) == 'named'
    assert cloud_admission_upload_scope('p', True) == 'percent'
    assert cloud_admission_upload_scope('p', False) is None


def test_percentage_is_stable_and_nested(monkeypatch):
    users = [f'user-{i}' for i in range(2000)]
    enroll_percent(monkeypatch, 10)
    ten = [cloud_admission_upload_scope(u, True) == 'percent' for u in users]
    assert ten == [cloud_admission_upload_scope(u, True) == 'percent' for u in users]
    assert 100 < sum(ten) < 300
    enroll_percent(monkeypatch, 1)
    one = [cloud_admission_upload_scope(u, True) == 'percent' for u in users]
    assert all(t for o, t in zip(one, ten) if o)
    enroll_percent(monkeypatch, 0)
    assert not any(cloud_admission_upload_scope(u, True) for u in users)


def test_stale_snapshot_turns_both_scopes_off_at_the_bound(monkeypatch):
    set_rule(monkeypatch, omi_flags.FlagRule(key=KEY, active=True, rollout_percentage=100, allow_uids=frozenset({'t'})))
    for age, on in ((10.0, True), (299.0, True), (301.0, False)):
        monkeypatch.setattr(omi_flags, 'snapshot_age_seconds', lambda age=age: age)
        assert cloud_admission_enabled('t') is on
        assert (cloud_admission_upload_scope('p', True) == 'percent') is on


PAIRED = 1_800_000_000
WINDOW_END = PAIRED + 7 * 86400


@pytest.mark.parametrize(
    'plan,paired,scope,expected',
    [
        ('basic', PAIRED, 'percent', WINDOW_END),
        ('basic', PAIRED, 'named', WINDOW_END),
        ('basic', PAIRED, None, None),
        ('basic', None, 'percent', None),
        ('plus', PAIRED, 'percent', None),
        (None, PAIRED, 'percent', None),
    ],
)
def test_window_end_is_offered_only_to_covered_free_accounts(env_on, monkeypatch, plan, paired, scope, expected):
    from types import SimpleNamespace

    from utils import subscription as sub

    enroll_named(monkeypatch, 'u') if scope == 'named' else enroll_percent(monkeypatch, 100 if scope else 0)
    subscription = None if plan is None else SimpleNamespace(plan=plan)
    assert sub.pairing_cloud_window_ends_at('u', subscription, paired) == expected
