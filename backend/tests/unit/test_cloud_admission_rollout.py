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


def test_snapshot_age_tracks_last_successful_refresh(monkeypatch):
    cache = omi_flags._SnapshotCache()
    assert cache.age_seconds() == float('inf')  # never refreshed: off
    monkeypatch.setattr(omi_flags.store, 'store_target', lambda: ('p', 'd'))
    monkeypatch.setattr(omi_flags.store, 'read_redis_version', lambda: None)
    monkeypatch.setattr(omi_flags.store, 'flags_client', lambda: object())
    monkeypatch.setattr(omi_flags.store, 'read_all', lambda c: (1, {}))
    cache._refresh(100.0)
    monkeypatch.setattr(omi_flags.time, 'monotonic', lambda: 1000.0)
    assert cache.age_seconds() == 900.0

    def boom(client):
        raise RuntimeError('down')

    monkeypatch.setattr(omi_flags.store, 'read_all', boom)
    monkeypatch.setattr(omi_flags.store, 'read_version', boom)
    cache._refresh(500.0)
    assert cache.age_seconds() == float('inf')  # an unreadable store is off at once
    cache._refresh(500.0 + omi_flags.REDIS_CHECK_SECONDS)
    assert cache.age_seconds() == float('inf')  # a pass that read nothing confirms nothing
    monkeypatch.setattr(omi_flags.store, 'read_redis_version', lambda: 1)
    cache._refresh(500.0 + 2 * omi_flags.REDIS_CHECK_SECONDS)
    assert cache.age_seconds() < 500.0  # Redis confirmed the loaded version


def test_unchanged_version_read_restores_freshness_without_redis(monkeypatch):
    from unittest.mock import Mock

    cache = omi_flags._SnapshotCache()
    read_all = Mock(return_value=(1, {}))
    monkeypatch.setattr(omi_flags.store, 'store_target', lambda: ('p', 'd'))
    monkeypatch.setattr(omi_flags.store, 'read_redis_version', lambda: None)
    monkeypatch.setattr(omi_flags.store, 'flags_client', lambda: object())
    monkeypatch.setattr(omi_flags.store, 'read_all', read_all)
    monkeypatch.setattr(omi_flags.store, 'read_version', Mock(side_effect=[RuntimeError('down'), 1]))
    cache._refresh(100.0)
    cache._refresh(200.0)
    assert cache.age_seconds() == float('inf')
    cache._refresh(300.0)
    monkeypatch.setattr(omi_flags.time, 'monotonic', lambda: 310.0)
    assert cache.age_seconds() == 10.0
    read_all.assert_called_once()  # the version was unchanged: no documents were reloaded


def test_active_rule_goes_off_when_the_store_becomes_unreadable(monkeypatch):
    rule = {'active': True, 'rollout_percentage': 100, 'allow_uids': ['named']}
    clock = {'now': 1000.0}
    monkeypatch.setattr(omi_flags, '_cache', omi_flags._SnapshotCache())
    monkeypatch.setattr(omi_flags.time, 'monotonic', lambda: clock['now'])
    monkeypatch.setattr(omi_flags.store, 'store_target', lambda: ('p', 'd'))
    monkeypatch.setattr(omi_flags.store, 'read_redis_version', lambda: None)
    monkeypatch.setattr(omi_flags.store, 'flags_client', lambda: object())
    monkeypatch.setattr(omi_flags.store, 'read_all', lambda c: (1, {KEY: rule}))
    monkeypatch.setattr(omi_flags.store, 'read_version', lambda c: 1)
    assert cloud_admission_enabled('named') and cloud_admission_upload_scope('u', True) == 'percent'

    def down(client):
        raise RuntimeError('down')

    monkeypatch.setattr(omi_flags.store, 'read_version', down)
    clock['now'] += omi_flags.STORE_POLL_SECONDS
    assert not cloud_admission_enabled('named') and cloud_admission_upload_scope('u', True) is None
    assert omi_flags.snapshot().rules[KEY].active  # every other flag still serves the last good snapshot

    monkeypatch.setattr(omi_flags.store, 'read_version', lambda c: 1)
    clock['now'] += omi_flags.STORE_POLL_SECONDS
    assert cloud_admission_enabled('named')


# --- the 7-day first-pairing window (R-20261223-01), through the real resolver ---------------

PAIRED = 1_800_000_000
WINDOW_END = PAIRED + 7 * 86400


@pytest.fixture
def pairing(monkeypatch):
    """A Free account past its monthly credits, first paired at PAIRED. Returns (resolve_at, reads)."""
    from types import SimpleNamespace

    from utils import subscription as sub

    monkeypatch.setenv('MARKETPLACE_APP_REVIEWERS', 'someone-else')
    monkeypatch.setattr(sub.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.setattr(sub, 'get_byok_key', lambda provider: None)
    monkeypatch.setattr(sub.users_db, 'get_user_valid_subscription', lambda uid, **_: SimpleNamespace(plan='basic'))
    monkeypatch.setattr(sub.credits, 'read_credit', lambda *a, **k: None)
    monkeypatch.setattr(
        sub, 'get_monthly_usage_for_subscription', lambda uid, **_: {'transcription_seconds': pairing_state['used']}
    )
    pairing_state = {'used': 10**6}
    reads = []

    def read(uid, **kwargs):
        reads.append(uid)
        return None, None, PAIRED

    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', read)

    def resolve_at(now, used=10**6, **kwargs):
        pairing_state['used'] = used
        monkeypatch.setattr(sub.time, 'time', lambda: now)
        return sub.resolve_transcription_allowance('u', **kwargs)

    return resolve_at, reads


@pytest.mark.parametrize('enforce', [None, True, False])
@pytest.mark.parametrize('scope', ['named', 'percent'])
def test_window_funds_every_enrolled_free_user_and_ends_on_time(env_on, monkeypatch, pairing, scope, enforce):
    resolve_at, _ = pairing
    enroll_named(monkeypatch, 'u') if scope == 'named' else enroll_percent(monkeypatch, 100)
    for now in (PAIRED, WINDOW_END - 1):
        answer = resolve_at(now, enforce=enforce)
        assert (answer.mode, answer.remaining_seconds, answer.reason) == ('managed', None, 'first_pairing_window')
    for now in (WINDOW_END, WINDOW_END + 365 * 86400):
        answer = resolve_at(now, enforce=enforce)
        assert (answer.mode, answer.reason) == ('on_device', 'plan_allowance_exhausted')


@pytest.mark.parametrize('enforce', [None, False])
def test_window_answers_before_support_credit_for_percentage_users(env_on, monkeypatch, pairing, enforce):
    from utils import subscription as sub
    from utils.transcription_allowance import TranscriptionAllowance

    resolve_at, reads = pairing
    enroll_percent(monkeypatch, 100)
    credit = TranscriptionAllowance('managed', 600, sub.credits.REASON, limit_seconds=18000)
    monkeypatch.setattr(sub.credits, 'after_plan', lambda *a, **k: credit)
    for now in (PAIRED, WINDOW_END - 1):
        answer = resolve_at(now, enforce=enforce)
        assert (answer.remaining_seconds, answer.reason) == (None, 'first_pairing_window')
    answer = resolve_at(WINDOW_END, enforce=enforce)
    assert (answer.remaining_seconds, answer.reason) == (600, sub.credits.REASON)
    enroll_percent(monkeypatch, 0)
    reads.clear()
    assert resolve_at(PAIRED, enforce=enforce).reason == sub.credits.REASON
    assert reads == []


@pytest.mark.parametrize('credit_left,reason', [(600, 'support_credit'), (0, 'allowance_unavailable')])
def test_failed_window_read_keeps_credit_and_is_never_a_denial(env_on, monkeypatch, pairing, credit_left, reason):
    from unittest.mock import Mock

    from utils import subscription as sub
    from utils.transcription_allowance import TranscriptionAllowance

    resolve_at, _ = pairing
    enroll_percent(monkeypatch, 100)
    credit = TranscriptionAllowance('managed', credit_left, sub.credits.REASON, limit_seconds=18000)
    monkeypatch.setattr(sub.credits, 'after_plan', lambda *a, **k: credit if credit_left else None)
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', Mock(side_effect=RuntimeError('blip')))
    assert resolve_at(PAIRED).reason == reason


@pytest.mark.parametrize('off', ['env', 'rule', 'denied', 'zero percent'])
def test_window_changes_nothing_and_reads_nothing_while_the_policy_is_off(monkeypatch, pairing, off):
    resolve_at, reads = pairing
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'false' if off == 'env' else 'true')
    if off == 'rule':
        set_rule(monkeypatch, None)
    elif off == 'denied':
        set_rule(
            monkeypatch,
            omi_flags.FlagRule(key=KEY, active=True, rollout_percentage=100, deny_uids=frozenset({'u'})),
        )
    else:
        enroll_percent(monkeypatch, 0 if off == 'zero percent' else 100)
    assert resolve_at(PAIRED).reason == 'plan_allowance_exhausted'
    assert reads == []


def test_percentage_user_with_monthly_credits_left_costs_no_window_read(env_on, monkeypatch, pairing):
    resolve_at, reads = pairing
    enroll_percent(monkeypatch, 100)
    assert resolve_at(PAIRED, used=0).reason == 'plan_within_allowance'
    assert reads == []
    resolve_at(PAIRED)
    assert reads == ['u']
