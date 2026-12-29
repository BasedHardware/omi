"""Per-user cloud admission: env master, named and full scope A, percentage scope B (upload gate only)."""

import pytest

from config.policy.kill_switches import cloud_admission_enabled, cloud_admission_upload_scope
from tests.unit.cloud_admission_enrollment import KEY, enroll_full, enroll_named, enroll_percent, set_rule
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
        ('basic', PAIRED, 'full', WINDOW_END),
        ('basic', PAIRED, None, None),
        ('basic', None, 'percent', None),
        ('plus', PAIRED, 'percent', None),
        (None, PAIRED, 'percent', None),
    ],
)
def test_window_end_is_offered_only_to_covered_free_accounts(env_on, monkeypatch, plan, paired, scope, expected):
    from types import SimpleNamespace

    from utils import subscription as sub

    if scope == 'full':
        enroll_full(monkeypatch)
    elif scope == 'named':
        enroll_named(monkeypatch, 'u')
    else:
        enroll_percent(monkeypatch, 100 if scope else 0)
    subscription = None if plan is None else SimpleNamespace(plan=plan)
    assert sub.pairing_cloud_window_ends_at('u', subscription, paired) == expected


def test_full_uses_the_same_buckets_as_the_independent_phone_canary(monkeypatch):
    users = {f'user-{i}' for i in range(1000)}
    enroll_percent(monkeypatch, 10)
    canary = {u for u in users if cloud_admission_upload_scope(u, True) == 'percent'}
    previous = set()
    for pct in (0, 1, 10, 100):
        enroll_full(monkeypatch, pct, rollout_percentage=10, platforms=('ios',))
        full = {u for u in users if cloud_admission_enabled(u)}
        assert full == {u for u in users if cloud_admission_upload_scope(u, False) == 'full'}
        assert canary - full == {u for u in users if cloud_admission_upload_scope(u, True) == 'percent'}
        if pct == 0:
            assert not full
        else:
            assert previous < full
        if pct == 10:
            assert full == canary
        previous = full
    assert full == users


def test_full_precedence_and_master_controls(monkeypatch):
    enroll_full(monkeypatch, allow_uids={'named', 'denied'}, deny_uids={'denied'})
    for phone in (True, False):
        assert cloud_admission_upload_scope('named', phone) == 'named'
        assert cloud_admission_upload_scope('other', phone) == 'full'
        for uid in ('', 'denied'):
            assert not cloud_admission_enabled(uid)
            assert cloud_admission_upload_scope(uid, phone) is None
    monkeypatch.setattr(omi_flags, 'snapshot_age_seconds', lambda: 301)
    assert not cloud_admission_enabled('other')
    enroll_full(monkeypatch)
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'false')
    assert not cloud_admission_enabled('other')


@pytest.mark.parametrize(
    'payload',
    [None, '', '{', '[]', '{}', '{"full_rollout_percentage":1,"extra":0}']
    + ['{"full_rollout_percentage":%s}' % value for value in ('true', 'NaN', 'Infinity', '-1', '101', '"10"')],
)
def test_bad_payload_preserves_phone_only_canary(monkeypatch, payload):
    set_rule(monkeypatch, omi_flags.FlagRule(key=KEY, active=True, payload=payload, rollout_percentage=100))
    assert not cloud_admission_enabled('u')
    assert cloud_admission_upload_scope('u', True) == 'percent'


def test_full_changes_listen_and_free_monthly_minutes(monkeypatch):
    from utils import subscription as sub
    from types import SimpleNamespace

    monkeypatch.setattr(
        sub.users_db, 'get_user_valid_subscription', lambda uid: SimpleNamespace(plan=sub.PlanType.basic)
    )
    monkeypatch.setattr(sub.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.setattr(sub.users_db, 'get_existing_user_subscription', lambda uid: None)
    monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', lambda uid: {'transcription_seconds': 0})
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', lambda *a, **kw: (None, None, None))
    for pct, monthly in ((100, False), (0, True)):
        enroll_full(monkeypatch, pct)
        assert sub.free_plan_has_monthly_minutes('u', sub.PlanType.basic) is monthly
        assert sub.resolve_transcription_allowance('u').managed is monthly
        assert sub.has_transcription_credits('u') is monthly


@pytest.mark.parametrize('funding', ['paid', 'trial', 'grace', 'credit', 'byok', 'pairing'])
def test_full_preserves_funded_listen(monkeypatch, funding):
    from types import SimpleNamespace
    from utils import subscription as sub

    enroll_full(monkeypatch)
    plan = sub.PlanType.unlimited if funding in ('paid', 'trial') else sub.PlanType.basic
    subscription = SimpleNamespace(plan=plan, status='trialing' if funding == 'trial' else 'active')
    monkeypatch.setattr(sub.users_db, 'get_user_valid_subscription', lambda uid: subscription)
    monkeypatch.setattr(sub.users_db, 'is_byok_active', lambda uid: funding == 'byok')
    monkeypatch.setattr(sub, 'deepgram_cloud_serves_streaming', lambda: True)
    monkeypatch.setattr(sub, 'get_byok_key', lambda provider: 'test-key')
    monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', lambda uid: {'transcription_seconds': 0})
    monkeypatch.setattr(sub.credits, 'enabled', lambda: True)
    monkeypatch.setattr(sub.time, 'time', lambda: PAIRED)
    grace = dict(invoice_id='invoice', started_at=PAIRED, expires_at=PAIRED + 172800, consumed_at=None)
    credit = {'grant': dict(seconds=600, granted_at=PAIRED, expires_at=PAIRED + 86400)}
    facts = (
        grace if funding == 'grace' else None,
        credit if funding == 'credit' else None,
        PAIRED if funding == 'pairing' else None,
    )
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', lambda *a, **kw: facts)
    assert sub.has_transcription_credits('u')
    if funding == 'pairing':
        monkeypatch.setattr(sub.time, 'time', lambda: WINDOW_END)
        assert not sub.has_transcription_credits('u')


@pytest.mark.parametrize(
    'plan,ended_ago,kept',
    [
        ('unlimited', 60, True),
        ('unlimited', None, True),
        ('unlimited', 86400, False),
        ('basic', 60, False),
        (None, None, False),
    ],
)
def test_full_leaves_unrecorded_renewals_on_monthly_minutes(monkeypatch, plan, ended_ago, kept):
    """The valid-subscription read answers Basic for a lapsed paid period, so only the stored row shows the payer."""
    from types import SimpleNamespace
    from utils import subscription as sub

    enroll_full(monkeypatch)
    end = None if ended_ago is None else PAIRED - ended_ago
    stored = None if plan is None else SimpleNamespace(plan=plan, current_period_end=end)
    basic = SimpleNamespace(plan=sub.PlanType.basic)
    monkeypatch.setattr(sub.time, 'time', lambda: PAIRED)
    monkeypatch.setattr(sub.users_db, 'get_user_valid_subscription', lambda uid: basic)
    monkeypatch.setattr(sub.users_db, 'get_existing_user_subscription', lambda uid: stored)
    monkeypatch.setattr(sub.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', lambda uid: {'transcription_seconds': 0})
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', lambda *a, **kw: (None, None, None))

    answer = sub.resolve_transcription_allowance('u')

    assert answer.managed is kept
    assert answer.reason == ('plan_within_allowance' if kept else 'plan_allowance_exhausted')


def test_full_answers_unavailable_when_the_stored_plan_cannot_be_read(monkeypatch):
    from types import SimpleNamespace
    from utils import subscription as sub

    enroll_full(monkeypatch)
    basic = SimpleNamespace(plan=sub.PlanType.basic)
    monkeypatch.setattr(sub.users_db, 'get_user_valid_subscription', lambda uid: basic)
    monkeypatch.setattr(sub.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', lambda *a, **kw: (None, None, None))

    def unreadable(uid):
        raise RuntimeError('store down')

    monkeypatch.setattr(sub.users_db, 'get_existing_user_subscription', unreadable)
    assert sub.resolve_transcription_allowance('u').reason == 'allowance_unavailable'
