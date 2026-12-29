"""One transcription-allowance answer per uid (shard S16 of the local-models free tier).

Two functions used to answer "may this user use Omi's managed STT?" and could
disagree for a user whose subscription is not valid (an inactive basic account;
an absent document is provisioned as basic, and an expired paid one downgraded
to basic, before either is asked):
`has_transcription_credits` said no, `get_remaining_transcription_seconds`
fell back to the basic plan's minutes. Both are now thin wrappers over
`resolve_transcription_allowance`, and this matrix proves no caller can
observe them disagreeing on any row. The resolver never raises: anything it
cannot read resolves to the free local path, never to a billed socket.
"""

from __future__ import annotations

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401

import os
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from models.users import PlanType
from testing.import_isolation import load_module_fresh, stub_modules

_BACKEND = Path(__file__).resolve().parents[2]
BASIC_CAP = 18_000  # 300 min, the catalog value (and production's overlay value)
PLUS_CAP = 90_000  # 1,500 min


@pytest.fixture(scope='module')
def sub():
    """A fresh `utils.subscription` against stubbed circular-import deps (same pattern as test_subscription_plans)."""
    announcements_stub = ModuleType('database.announcements')
    announcements_stub.compare_versions = lambda a, b: 0
    client_stub = ModuleType('database._client')
    client_stub.get_customer_firestore_client = MagicMock()
    client_stub.get_data_plane_firestore_client = MagicMock()
    client_stub.get_firestore_client = MagicMock()
    client_stub.run_transactional = MagicMock()
    fakes = {
        'database.announcements': announcements_stub,
        'database._client': client_stub,
        'database.users': ModuleType('database.users'),
        'database.user_usage': ModuleType('database.user_usage'),
    }
    with stub_modules(fakes):
        yield load_module_fresh('utils.subscription', os.path.join(str(_BACKEND), 'utils', 'subscription.py'))


def _situate(
    monkeypatch,
    sub,
    *,
    plan: PlanType | None,
    used_seconds: int = 0,
    byok_enrolled: bool = False,
    byok_header: bool = False,
    reviewer: bool = False,
    usage_record: Any = None,
    deepgram_streaming: bool = True,
) -> None:
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    from tests.unit.cloud_admission_enrollment import enroll_everyone_named

    enroll_everyone_named(monkeypatch)
    monkeypatch.setattr(sub, 'deepgram_cloud_serves_streaming', lambda: deepgram_streaming)
    monkeypatch.setenv('MARKETPLACE_APP_REVIEWERS', 'uid' if reviewer else 'someone-else')

    monkeypatch.setattr(sub.users_db, 'is_byok_active', lambda uid: byok_enrolled, raising=False)
    monkeypatch.setattr(
        sub, 'get_byok_key', lambda provider: 'dg-user-key' if byok_header and provider == 'deepgram' else None
    )
    monkeypatch.setattr(
        sub.users_db,
        'get_user_valid_subscription',
        lambda uid, *, firestore_client=None, provision=True: None if plan is None else SimpleNamespace(plan=plan),
        raising=False,
    )
    monkeypatch.setattr(sub.users_db, 'get_existing_user_subscription', lambda uid: None, raising=False)
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', lambda *a, **k: (None, None, None))
    monkeypatch.setattr(sub.credits, 'read_credit', lambda *a, **k: None)
    record = usage_record if usage_record is not None else {'transcription_seconds': used_seconds}
    monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', lambda uid: record)


# --- the matrix ----------------------------------------------------------------------------

MATRIX = [
    # (label, situation, expected mode, expected remaining, expected reason)
    (
        'inactive subscription (lookup returns None)',
        dict(plan=None, used_seconds=0),
        'on_device',
        0,
        'subscription_inactive',
    ),
    ('basic unused', dict(plan=PlanType.basic), 'on_device', 0, 'plan_allowance_exhausted'),
    (
        'basic over cap',
        dict(plan=PlanType.basic, used_seconds=BASIC_CAP + 1),
        'on_device',
        0,
        'plan_allowance_exhausted',
    ),
    (
        'plus under cap',
        dict(plan=PlanType.plus, used_seconds=PLUS_CAP - 10_000),
        'managed',
        10_000,
        'plan_within_allowance',
    ),
    (
        'plus over cap',
        dict(plan=PlanType.plus, used_seconds=PLUS_CAP + 5_000),
        'on_device',
        0,
        'plan_allowance_exhausted',
    ),
    ('unlimited', dict(plan=PlanType.unlimited, used_seconds=10_000_000), 'managed', None, 'plan_unlimited'),
    ('unlimited_v2', dict(plan=PlanType.unlimited_v2, used_seconds=10_000_000), 'managed', None, 'plan_unlimited'),
    ('operator', dict(plan=PlanType.operator, used_seconds=10_000_000), 'managed', None, 'plan_unlimited'),
    ('architect', dict(plan=PlanType.architect, used_seconds=10_000_000), 'managed', None, 'plan_unlimited'),
    (
        'BYOK enrolled with deepgram header',
        dict(plan=None, byok_enrolled=True, byok_header=True),
        'managed',
        None,
        'byok',
    ),
    (
        'BYOK enrolled, no header (rides Omi key)',
        dict(plan=PlanType.basic, used_seconds=BASIC_CAP + 1, byok_enrolled=True),
        'on_device',
        0,
        'plan_allowance_exhausted',
    ),
    (
        'header but not enrolled',
        dict(plan=PlanType.basic, used_seconds=BASIC_CAP + 1, byok_header=True),
        'on_device',
        0,
        'plan_allowance_exhausted',
    ),
    ('free ignores usage', dict(plan=PlanType.basic, used_seconds=-5), 'on_device', 0, 'plan_allowance_exhausted'),
    (
        'desktop Deepgram BYOK pays Deepgram',
        dict(plan=None, byok_enrolled=True, byok_header=True),
        'managed',
        None,
        'byok',
    ),
    (
        'marketplace reviewer',
        dict(plan=PlanType.basic, used_seconds=BASIC_CAP + 1, reviewer=True),
        'managed',
        None,
        'marketplace_reviewer',
    ),
    (
        'desktop marketplace reviewer',
        dict(plan=PlanType.basic, reviewer=True),
        'managed',
        None,
        'marketplace_reviewer',
    ),
    ('invalid paid usage', dict(plan=PlanType.plus, used_seconds=-5), 'on_device', 0, 'usage_invalid'),
]


@pytest.mark.parametrize('label, situation, mode, remaining, reason', MATRIX, ids=[row[0] for row in MATRIX])
def test_the_resolver_answers_every_row_once(monkeypatch, sub, label, situation, mode, remaining, reason) -> None:
    _situate(monkeypatch, sub, **situation)
    allowance = sub.resolve_transcription_allowance('uid', source='desktop')
    assert (allowance.mode, allowance.remaining_seconds, allowance.reason) == (mode, remaining, reason), label


@pytest.mark.parametrize('label, situation, mode, remaining, reason', MATRIX, ids=[row[0] for row in MATRIX])
def test_no_caller_can_observe_the_two_legacy_answers_disagreeing(
    monkeypatch, sub, label, situation, mode, remaining, reason
) -> None:
    """Both legacy questions are projections of the same resolver result, on every row."""
    _situate(monkeypatch, sub, **situation)
    allowance = sub.resolve_transcription_allowance('uid', source='desktop')
    has_credits = sub.has_transcription_credits('uid', source='desktop')
    remaining_seconds = sub.get_remaining_transcription_seconds('uid', source='desktop')
    assert has_credits == (allowance.mode == 'managed'), label
    assert remaining_seconds == allowance.remaining_seconds, label
    # The invariant the shard exists for: "has credits" and "some seconds remain" agree.
    assert has_credits == (remaining_seconds is None or remaining_seconds > 0), label


def test_an_inactive_subscription_has_no_managed_minutes_for_either_question(monkeypatch, sub) -> None:
    """The defect: `has_transcription_credits` said no, `get_remaining_transcription_seconds` said
    "the basic plan's minutes". A subscription the lookup calls invalid (an inactive basic account)
    now has no managed minutes for both — the free local path, never a billed socket."""
    _situate(monkeypatch, sub, plan=None, used_seconds=0)
    assert sub.has_transcription_credits('uid') is False
    assert sub.get_remaining_transcription_seconds('uid') == 0
    assert sub.resolve_transcription_allowance('uid').reason == 'subscription_inactive'


def test_probe_is_exempt_but_free_never_reads_usage(monkeypatch, sub):
    _situate(monkeypatch, sub, plan=PlanType.basic)
    monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', lambda uid: pytest.fail('read free usage'))
    assert sub.resolve_transcription_allowance('omi-release-probe').reason == 'release_probe'
    assert sub.resolve_transcription_allowance('uid').reason == 'plan_allowance_exhausted'


def test_transient_reasons_cover_only_unresolved_lookups_not_real_exhaustion(sub) -> None:
    assert sub.TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS == {'allowance_unavailable', 'usage_invalid'}
    assert 'plan_allowance_exhausted' not in sub.TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS
    assert 'subscription_inactive' not in sub.TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS


def test_both_wrappers_delegate_to_the_resolver_with_exact_arguments(monkeypatch, sub) -> None:
    """Not merely equivalent logic: the wrappers ARE the resolver's projections."""
    calls: list[tuple] = []
    sentinel = sub.TranscriptionAllowance('managed', 42, 'sentinel')
    monkeypatch.setattr(
        sub,
        'resolve_transcription_allowance',
        lambda uid, source=None, **kw: calls.append((uid, source, kw)) or sentinel,
    )
    assert sub.has_transcription_credits('u', source='omi') is True
    assert sub.get_remaining_transcription_seconds('u', source='desktop') == 42
    assert calls == [('u', 'omi', {}), ('u', 'desktop', {})]


@pytest.mark.parametrize(
    'broken',
    [
        'get_user_valid_subscription',
        'get_monthly_usage_for_subscription',
        'transcription_allowance_seconds',
    ],
)
def test_a_dependency_that_cannot_be_read_resolves_to_the_free_path_not_a_billed_socket(
    monkeypatch, sub, broken
) -> None:
    _situate(monkeypatch, sub, plan=PlanType.plus, used_seconds=0)

    def boom(*_a, **_k):
        raise RuntimeError('firestore unavailable')

    target = sub.users_db if broken == 'get_user_valid_subscription' else sub
    monkeypatch.setattr(target, broken, boom, raising=False)
    allowance = sub.resolve_transcription_allowance('uid', source='desktop')
    assert (allowance.mode, allowance.remaining_seconds, allowance.reason) == ('on_device', 0, 'allowance_unavailable')
    assert sub.has_transcription_credits('uid') is False
    assert sub.get_remaining_transcription_seconds('uid') == 0


def test_a_caller_may_pass_the_subscription_and_usage_it_already_read(monkeypatch, sub) -> None:
    _situate(monkeypatch, sub, plan=PlanType.basic, used_seconds=0)

    def never(*_a, **_k):
        raise AssertionError('should not be re-read')

    monkeypatch.setattr(sub.users_db, 'get_user_valid_subscription', never, raising=False)
    monkeypatch.setattr(sub.users_db, 'is_byok_active', never, raising=False)
    monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', never)
    allowance = sub.resolve_transcription_allowance(
        'uid',
        subscription=SimpleNamespace(plan=PlanType.plus),
        usage={'transcription_seconds': PLUS_CAP - 7},
        byok_active=False,
    )
    assert (allowance.mode, allowance.remaining_seconds) == ('managed', 7)
    # An explicitly passed None is a real answer (no valid subscription), not "unknown".
    assert (
        sub.resolve_transcription_allowance('uid', subscription=None, byok_active=False).reason
        == 'subscription_inactive'
    )


def test_the_allowance_comes_from_the_catalog_not_the_environment(monkeypatch, sub) -> None:
    """NOW.md item 4: no plan quota may be read from the environment. A divergent overlay must not win."""
    monkeypatch.setenv('BASIC_TIER_MINUTES_LIMIT_PER_MONTH', '1000000')
    monkeypatch.setenv('PLUS_TIER_MINUTES_LIMIT_PER_MONTH', '1000000')
    assert sub.transcription_allowance_seconds(PlanType.basic) == BASIC_CAP
    assert sub.transcription_allowance_seconds(PlanType.plus) == PLUS_CAP
    assert sub.transcription_allowance_seconds(PlanType.unlimited) is None
    _situate(monkeypatch, sub, plan=PlanType.basic, used_seconds=BASIC_CAP + 1)
    assert sub.has_transcription_credits('uid') is False  # the env's million minutes did not apply


def test_the_answer_serialises_for_the_plan_endpoint(monkeypatch, sub) -> None:
    _situate(monkeypatch, sub, plan=PlanType.plus, used_seconds=PLUS_CAP - 10_000)
    assert sub.resolve_transcription_allowance('uid').as_dict() == {
        'mode': 'managed',
        'remaining_seconds': 10_000,
        'reason': 'plan_within_allowance',
    }


@pytest.mark.parametrize('plan,cap', [(PlanType.plus, PLUS_CAP)])
@pytest.mark.parametrize('failure', ['invalid_usage', 'lookup_error'])
def test_closed_result_keeps_known_catalog_total(monkeypatch, sub, plan, cap, failure):
    _situate(monkeypatch, sub, plan=plan, usage_record={'transcription_seconds': -1})
    if failure == 'lookup_error':

        def failed_lookup(uid):
            raise RuntimeError('usage lookup unavailable')

        monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', failed_lookup)
    result = sub.resolve_transcription_allowance('uid')
    assert result.mode == 'on_device'
    assert result.remaining_seconds == 0
    assert result.limit_seconds == cap
    assert result.reason == ('usage_invalid' if failure == 'invalid_usage' else 'allowance_unavailable')


@pytest.mark.parametrize('launch', [None, 'not-a-date', '2026-99-99'])
@pytest.mark.parametrize('enforce', [False, True])
def test_launch_config_does_not_manufacture_zero_usage_when_enforcing(sub, monkeypatch, launch, enforce):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', str(enforce))
    if launch is None:
        monkeypatch.delenv('SUBSCRIPTION_LAUNCH_DATE', raising=False)
    else:
        monkeypatch.setenv('SUBSCRIPTION_LAUNCH_DATE', launch)
    if enforce:
        with pytest.raises(ValueError):
            sub.get_monthly_usage_for_subscription('synthetic')
    else:
        assert sub.get_monthly_usage_for_subscription('synthetic') == {}


def test_explicit_future_launch_is_intentionally_unlaunched(sub, monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setenv('SUBSCRIPTION_LAUNCH_DATE', '2099-01-01')
    assert sub.get_monthly_usage_for_subscription('synthetic') == {}


def test_funded_request_cannot_use_deepgram_key_for_another_provider(sub, monkeypatch):
    _situate(monkeypatch, sub, plan=PlanType.plus, used_seconds=PLUS_CAP, byok_enrolled=True, byok_header=True)
    assert sub.resolve_transcription_allowance('uid').reason == 'byok'
    assert sub.resolve_transcription_allowance('uid', omi_funded=True).reason == 'plan_allowance_exhausted'


def test_noncohort_owner_keeps_legacy_launch_parity(sub, monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setenv('STT_CAP_DISPATCH_COHORT', 'uid:other')
    monkeypatch.delenv('SUBSCRIPTION_LAUNCH_DATE', raising=False)
    assert sub.get_monthly_usage_for_subscription('synthetic') == {}


def test_decline_grace_reaches_adapter_and_stops_exactly_at_expiry(sub, monkeypatch):
    _situate(monkeypatch, sub, plan=PlanType.basic)
    grace = dict(invoice_id='invoice', started_at=10, expires_at=172810, consumed_at=None)
    read = MagicMock(return_value=(grace, None, None))
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', read)
    monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', lambda uid: pytest.fail('read free usage'))
    monkeypatch.setattr(sub.time, 'time', lambda: 172809)
    assert sub.resolve_transcription_allowance('uid').reason == 'trial_charge_declined'
    read.assert_called_once()
    monkeypatch.setattr(sub.time, 'time', lambda: 172810)
    assert sub.resolve_transcription_allowance('uid').reason == 'plan_allowance_exhausted'
    grace['expires_at'] += 86400
    assert sub.resolve_transcription_allowance('uid').reason == 'allowance_unavailable'


def test_supplied_unlimited_projection_is_paid(sub, monkeypatch):
    _situate(monkeypatch, sub, plan=PlanType.basic)
    projected = SimpleNamespace(plan='unlimited_v2', status='active', cancel_at_period_end=True)
    allowance = sub.resolve_transcription_allowance('uid', subscription=projected)
    assert allowance.reason == 'plan_unlimited'


@pytest.mark.parametrize(
    'plan,used,expected',
    [
        (None, 0, ('on_device', 0, 'subscription_inactive')),
        (PlanType.basic, BASIC_CAP - 600, ('managed', 600, 'plan_within_allowance')),
        (PlanType.plus, PLUS_CAP, ('on_device', 0, 'plan_allowance_exhausted')),
        (PlanType.unlimited, 10_000_000, ('managed', None, 'plan_unlimited')),
    ],
)
@pytest.mark.parametrize('gate', ['true', 'false'])
def test_deepgram_byok_falls_through_when_deepgram_cloud_does_not_serve_streaming(
    sub, monkeypatch, plan, used, expected, gate
):
    _situate(
        monkeypatch, sub, plan=plan, used_seconds=used, byok_enrolled=True, byok_header=True, deepgram_streaming=False
    )
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', gate)
    from tests.unit.cloud_admission_enrollment import enroll_everyone_named

    enroll_everyone_named(monkeypatch)
    if gate == 'true' and plan == PlanType.basic:
        # The enabled gate retires free monthly admission: an unfunded basic plan stays on device.
        expected = ('on_device', 0, 'plan_allowance_exhausted')
    allowance = sub.resolve_transcription_allowance('uid')
    assert (allowance.mode, allowance.remaining_seconds, allowance.reason) == expected
    assert sub.has_transcription_credits('uid') is (expected[0] == 'managed')


def test_deepgram_byok_is_unlimited_when_deepgram_cloud_serves_streaming(sub, monkeypatch):
    _situate(monkeypatch, sub, plan=PlanType.basic, used_seconds=BASIC_CAP + 1, byok_enrolled=True, byok_header=True)
    allowance = sub.resolve_transcription_allowance('uid')
    assert (allowance.mode, allowance.remaining_seconds, allowance.reason) == ('managed', None, 'byok')


def test_deepgram_streaming_guard_reads_the_provider_policy(sub, monkeypatch):
    # The policy module `sub` was loaded against (the fixture may load it fresh).
    policy = SimpleNamespace(**sub.deepgram_cloud_serves_streaming.__globals__)

    monkeypatch.setitem(
        policy.PROVIDER_SERVING_SURFACES,
        policy.DEEPGRAM_CLOUD_PROVIDER,
        frozenset({policy.STTServingSurface.STREAMING}),
    )
    assert sub.deepgram_cloud_serves_streaming() is True
    monkeypatch.setitem(
        policy.PROVIDER_SERVING_SURFACES,
        policy.DEEPGRAM_CLOUD_PROVIDER,
        frozenset({policy.STTServingSurface.PRERECORDED}),
    )
    assert sub.deepgram_cloud_serves_streaming() is False
    monkeypatch.delitem(policy.PROVIDER_SERVING_SURFACES, policy.DEEPGRAM_CLOUD_PROVIDER)
    assert sub.deepgram_cloud_serves_streaming() is False


# --- the 7-day first-pairing window (R-20261223-01) ------------------------------------------

PAIRED = 1_800_000_000
WINDOW_END = PAIRED + 7 * 86400


@pytest.fixture
def pairing(sub, monkeypatch):
    """A Free account first paired at PAIRED. Returns (resolve_at, the pairing-time read)."""
    read = MagicMock(return_value=(None, None, PAIRED))

    def resolve_at(now, used=BASIC_CAP, **kwargs):
        monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', lambda uid: {'transcription_seconds': used})
        monkeypatch.setattr(sub.time, 'time', lambda: now)
        return sub.resolve_transcription_allowance('uid', **kwargs)

    _situate(monkeypatch, sub, plan=PlanType.basic)
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', read)
    return resolve_at, read


def _enroll(monkeypatch, scope):
    from tests.unit.cloud_admission_enrollment import enroll_named, enroll_percent

    enroll_named(monkeypatch, 'uid') if scope == 'named' else enroll_percent(monkeypatch, 100 if scope else 0)


@pytest.mark.parametrize('enforce', [None, True, False])
@pytest.mark.parametrize('scope', ['named', 'percent'])
def test_window_funds_every_enrolled_free_user_and_ends_on_time(sub, monkeypatch, pairing, scope, enforce):
    resolve_at, _ = pairing
    _enroll(monkeypatch, scope)
    for now in (PAIRED, WINDOW_END - 1):
        answer = resolve_at(now, enforce=enforce)
        if scope == 'percent' and enforce is True:
            assert answer.reason in sub.TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS
            continue
        assert (answer.mode, answer.remaining_seconds, answer.reason) == ('managed', None, 'first_pairing_window')
    for now in (WINDOW_END, WINDOW_END + 365 * 86400):
        answer = resolve_at(now, enforce=enforce)
        assert (answer.mode, answer.reason) == ('on_device', 'plan_allowance_exhausted')


@pytest.mark.parametrize('off', ['env', 'no rule', 'denied', 'zero percent'])
def test_window_changes_nothing_and_reads_nothing_while_the_policy_is_off(monkeypatch, pairing, off):
    from tests.unit.cloud_admission_enrollment import KEY, set_rule
    from utils.omi_flags import FlagRule

    resolve_at, read = pairing
    if off == 'env':
        monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'false')
    elif off == 'no rule':
        set_rule(monkeypatch, None)
    elif off == 'denied':
        set_rule(monkeypatch, FlagRule(key=KEY, active=True, rollout_percentage=100, deny_uids=frozenset({'uid'})))
    else:
        _enroll(monkeypatch, None)
    assert resolve_at(PAIRED).reason == 'plan_allowance_exhausted'
    read.assert_not_called()


def test_percentage_user_with_monthly_credits_left_costs_no_window_read(monkeypatch, pairing):
    resolve_at, read = pairing
    _enroll(monkeypatch, 'percent')
    assert resolve_at(PAIRED, used=0).reason == 'plan_within_allowance'
    read.assert_not_called()
    resolve_at(PAIRED)
    read.assert_called_once()


@pytest.mark.parametrize('enforce', [None, False])
def test_window_answers_before_support_credit_for_percentage_users(sub, monkeypatch, pairing, enforce):
    resolve_at, read = pairing
    credit = sub.TranscriptionAllowance('managed', 600, sub.credits.REASON, limit_seconds=BASIC_CAP)
    monkeypatch.setattr(sub.credits, 'after_plan', lambda *a, **k: credit)
    _enroll(monkeypatch, 'percent')
    for now in (PAIRED, WINDOW_END - 1):
        answer = resolve_at(now, enforce=enforce)
        assert (answer.remaining_seconds, answer.reason) == (None, 'first_pairing_window')
    answer = resolve_at(WINDOW_END, enforce=enforce)
    assert (answer.remaining_seconds, answer.reason) == (600, sub.credits.REASON)
    _enroll(monkeypatch, None)
    read.reset_mock()
    assert resolve_at(PAIRED, enforce=enforce).reason == sub.credits.REASON
    read.assert_not_called()


@pytest.mark.parametrize('credit_left,reason', [(600, 'support_credit'), (0, 'allowance_unavailable')])
def test_failed_window_read_keeps_credit_and_is_never_a_denial(sub, monkeypatch, pairing, credit_left, reason):
    resolve_at, read = pairing
    credit = sub.TranscriptionAllowance('managed', credit_left, sub.credits.REASON, limit_seconds=BASIC_CAP)
    monkeypatch.setattr(sub.credits, 'after_plan', lambda *a, **k: credit if credit_left else None)
    _enroll(monkeypatch, 'percent')
    read.side_effect = RuntimeError('blip')
    assert resolve_at(PAIRED).reason == reason


def test_percentage_gate_checks_grace_after_window_expiry(monkeypatch, pairing):
    resolve_at, read = pairing
    started = WINDOW_END - 86400  # live across the end of the window
    grace = dict(invoice_id='invoice', started_at=started, expires_at=started + 172800, consumed_at=None)
    read.return_value = (grace, None, PAIRED)
    _enroll(monkeypatch, 'percent')
    assert resolve_at(started, used=0, enforce=True).reason == 'allowance_unavailable'
    assert resolve_at(WINDOW_END, used=0, enforce=True).reason == 'trial_charge_declined'
    assert resolve_at(WINDOW_END, used=0, enforce=False).reason == 'plan_within_allowance'


@pytest.mark.parametrize(
    'stamp,history,reason,reads',
    [
        (None, [PAIRED + 1], 'first_pairing_window', 2),
        (None, [PAIRED + 2, PAIRED + 1], 'first_pairing_window', 2),
        (None, [PAIRED, PAIRED - 1], 'plan_allowance_exhausted', 1),
        (None, [PAIRED - 1, WINDOW_END], 'plan_allowance_exhausted', 1),
        (WINDOW_END - 1, [PAIRED], 'plan_allowance_exhausted', 1),
        (PAIRED, [WINDOW_END], 'plan_allowance_exhausted', 0),
        (PAIRED + 1, [], 'first_pairing_window', 1),
        (None, [], 'plan_allowance_exhausted', 2),
        (None, None, 'allowance_unavailable', 1),
    ],
)
def test_percent_upload_defers_pendant_history_until_monthly_exhaustion(
    sub, monkeypatch, stamp, history, reason, reads
):
    from datetime import datetime, timezone

    funding = sub.cloud_admission_grace.read_funding
    _situate(monkeypatch, sub, plan=PlanType.basic, used_seconds=BASIC_CAP)
    _enroll(monkeypatch, 'percent')
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', funding)
    monkeypatch.setattr(sub.time, 'time', lambda: WINDOW_END)
    client = MagicMock()
    user = client.collection.return_value.document.return_value
    user.get.return_value.to_dict.return_value = {'first_device_paired_at': stamp}
    query = user.collection.return_value
    for method in (query.where, query.order_by, query.limit, query.select):
        method.return_value = query

    def get():
        source, cutoff = [call.kwargs['filter'] for call in query.where.call_args_list[-2:]]
        assert (source.field_path, source.op_string, source.value) == ('source', 'in', ['omi', 'friend'])
        assert (cutoff.field_path, cutoff.op_string) == ('created_at', '<=')
        if history is None:
            raise RuntimeError('history unavailable')
        matching = [ts for ts in history if ts <= cutoff.value.timestamp()]
        if not matching:
            return []
        rows = []
        for ts in sorted(matching, reverse=True):
            row = MagicMock()
            row.to_dict.return_value = {
                'created_at': datetime.fromtimestamp(ts, timezone.utc),
                'pre_pairing_quarantined': len(matching) > 1 and not rows,
            }
            rows.append(row)
        return rows

    query.get.side_effect = get
    gate = sub.resolve_transcription_allowance('uid', enforce=True, firestore_client=client)
    if stamp == PAIRED:
        assert gate.reason == 'plan_allowance_exhausted'
    else:
        assert gate.reason in sub.TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS
    user.get.assert_called_once()
    query.get.assert_not_called()
    monthly = sub.resolve_transcription_allowance(
        'uid', enforce=False, usage={'transcription_seconds': 0}, firestore_client=client
    )
    assert monthly.reason == 'plan_within_allowance'
    query.get.assert_not_called()
    exhausted = sub.resolve_transcription_allowance('uid', enforce=False, firestore_client=client)
    assert exhausted.reason == reason
    assert query.get.call_count == reads
    if reads:
        user.collection.assert_called_with('conversations')
        query.limit.assert_called_with(5)
        query.select.assert_called_with(['created_at', 'pre_pairing_quarantined', 'home_hidden_reason'])


@pytest.mark.parametrize('paid,byok', [(True, False), (False, True)])
def test_percent_paid_and_byok_skip_history(sub, monkeypatch, paid, byok):
    _situate(
        monkeypatch, sub, plan=PlanType.unlimited if paid else PlanType.basic, byok_enrolled=byok, byok_header=byok
    )
    _enroll(monkeypatch, 'percent')
    read = MagicMock()
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', read)
    assert sub.resolve_transcription_allowance('uid', enforce=True).managed
    read.assert_not_called()


@pytest.mark.parametrize(
    'funding,reason',
    [
        ('stamp', 'first_pairing_window'),
        ('grace', 'trial_charge_declined'),
        ('credit', 'support_credit'),
        ('spent', 'plan_allowance_exhausted'),
        ('none', 'plan_allowance_exhausted'),
        ('malformed', 'plan_allowance_exhausted'),
    ],
)
def test_unusable_pendant_row_preserves_other_funding(sub, monkeypatch, funding, reason):
    from datetime import datetime, timezone

    read = sub.cloud_admission_grace.read_funding
    _situate(monkeypatch, sub, plan=PlanType.basic, used_seconds=BASIC_CAP)
    _enroll(monkeypatch, 'named')
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', read)
    monkeypatch.setattr(sub.time, 'time', lambda: WINDOW_END)
    monkeypatch.setattr(sub.credits, 'enabled', lambda: True)
    data = {}
    if funding == 'stamp':
        data['first_device_paired_at'] = WINDOW_END - 1
    elif funding == 'grace':
        data['cloud_admission_grace'] = dict(
            invoice_id='invoice', started_at=WINDOW_END, expires_at=WINDOW_END + 172800, consumed_at=None
        )
    elif funding in ('credit', 'spent'):
        data[sub.credits.FIELD] = {
            'grant': dict(
                seconds=BASIC_CAP + 60 if funding == 'credit' else 60,
                granted_at=WINDOW_END - 1,
                expires_at=WINDOW_END + 86400,
            )
        }
    client = MagicMock()
    user = client.collection.return_value.document.return_value
    user.get.return_value.to_dict.return_value = data
    query = user.collection.return_value
    for method in (query.where, query.order_by, query.limit, query.select):
        method.return_value = query
    row = MagicMock()
    row.to_dict.return_value = (
        {'created_at': 'invalid'}
        if funding == 'malformed'
        else {'created_at': datetime.fromtimestamp(PAIRED - 1, timezone.utc), 'pre_pairing_quarantined': True}
    )
    query.get.return_value = [row]
    answer = sub.resolve_transcription_allowance('uid', enforce=True, firestore_client=client)
    assert answer.reason == reason
    assert query.get.call_count == (1 if funding == 'stamp' else 2)


@pytest.mark.parametrize(
    'stamp,created,markers,refused',
    [
        (None, PAIRED - 1, {}, True),
        (WINDOW_END - 1, PAIRED, {}, True),
        (None, PAIRED + 0.5, {}, False),
        (None, None, {}, False),
        (None, 'failed', {}, False),
        (None, 'bad date', {}, False),
        (None, PAIRED, {'pre_pairing_quarantined': True}, False),
        (None, PAIRED, {'home_hidden_reason': 'pre_account_untrusted_capture'}, False),
        (None, PAIRED, {'pre_pairing_quarantined': 'true'}, False),
    ],
)
def test_backfilled_percentage_admission(sub, monkeypatch, stamp, created, markers, refused):
    from datetime import datetime, timezone

    from scripts.admin import backfill_pendant_use as fill

    funding = sub.cloud_admission_grace.read_funding
    _situate(monkeypatch, sub, plan=PlanType.basic)
    _enroll(monkeypatch, 'percent')
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', funding)
    monkeypatch.setattr(sub.time, 'time', lambda: WINDOW_END)
    client = MagicMock()
    user = client.collection.return_value.document.return_value
    snapshot = user.get.return_value
    snapshot.reference = user
    snapshot.id = 'uid'
    data = {'first_device_paired_at': stamp, 'subscription': {'plan': 'basic'}}
    snapshot.to_dict.return_value = data
    user.update.side_effect = lambda patch, **kwargs: data.update(patch)
    query = user.collection.return_value
    for method in (query.where, query.order_by, query.limit, query.select):
        method.return_value = query
    row = MagicMock()
    if isinstance(created, (int, float)):
        created = datetime.fromtimestamp(created, timezone.utc)
    row.to_dict.return_value = dict(markers, created_at=created)
    query.get.return_value = [row] if created else []
    if created == 'failed':
        query.get.side_effect = RuntimeError('read failed')
        with pytest.raises(RuntimeError):
            fill.process(client, snapshot, WINDOW_END, apply=True, undo=False)
    else:
        fill.process(client, snapshot, WINDOW_END, apply=True, undo=False)
    assert data['first_device_paired_at'] == stamp
    user.collection.reset_mock()
    gate = sub.resolve_transcription_allowance('uid', enforce=True, firestore_client=client)
    assert fill.PENDANT_USE_BY in user.get.call_args.kwargs['field_paths']
    if refused:
        assert gate.reason == 'plan_allowance_exhausted'
    else:
        assert gate.reason in sub.TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS
    if created == datetime.fromtimestamp(PAIRED + 0.5, timezone.utc):
        monkeypatch.setattr(sub.time, 'time', lambda: WINDOW_END + 1)
        assert (
            sub.resolve_transcription_allowance('uid', enforce=True, firestore_client=client).reason
            == 'plan_allowance_exhausted'
        )
    user.collection.assert_not_called()
