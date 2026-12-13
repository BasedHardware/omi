"""`free_minutes_warning` on GET /v1/users/me/subscription: who gets it, with which numbers, for which month.

The object is the only thing Home's free-minutes row is shown from, so every excluded billing state,
the admission figures and the month binding are pinned here.
"""

import json
import os
from datetime import datetime, timedelta, timezone

import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from database import play_subscriptions as play_db  # noqa: E402
from models.users import (  # noqa: E402
    FreeMinutesWarning,
    HeldAudioSummary,
    PaymentIssue,
    PlanType,
    ProcessingBacklog,
    Subscription,
    UserSubscriptionResponse,
)
from utils import free_minutes_warning as warning  # noqa: E402
from utils.transcription_allowance import TranscriptionAllowance  # noqa: E402

UID = 'fixture-free-owner'
LIMIT = 18000
DECEMBER = datetime(2026, 12, 10, 15, tzinfo=timezone.utc)
JANUARY_1 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp())
PERIOD = warning.UsagePeriod(end=JANUARY_1, as_of=int(DECEMBER.timestamp()))


def _response(**over) -> UserSubscriptionResponse:
    fields = dict(
        subscription=Subscription(plan=PlanType.basic),
        transcription_seconds_used=0,
        transcription_seconds_limit=LIMIT,
        words_transcribed_used=0,
        words_transcribed_limit=0,
        insights_gained_used=0,
        insights_gained_limit=0,
        show_subscription_ui=True,
        trial_eligible=True,
    )
    fields.update(over)
    return UserSubscriptionResponse(**fields)


def _plan(remaining: int, limit: int = LIMIT) -> TranscriptionAllowance:
    return TranscriptionAllowance('managed', remaining, 'plan_within_allowance', limit_seconds=limit)


def _resolve(used=9000, *, allowance=None, response=None, **over):
    kwargs = dict(
        subscription=Subscription(plan=PlanType.basic),
        usage={'transcription_seconds': used, 'speech_seconds': used},
        period=PERIOD,
        allowance=allowance if allowance is not None else _plan(LIMIT - used),
        platform='ios',
        no_play_history=lambda _uid: True,
    )
    kwargs.update(over)
    return warning.resolve(UID, response or _response(), **kwargs)


def test_half_and_most_of_the_allowance_publish_the_admission_figures_and_their_month():
    assert _resolve(9000) == FreeMinutesWarning(
        used_seconds=9000, limit_seconds=LIMIT, period_end=JANUARY_1, as_of=PERIOD.as_of
    )
    assert _resolve(12600).used_seconds == 12600
    assert _resolve(17999).used_seconds == 17999
    assert _resolve(9000, platform='android') is not None


def test_nothing_below_half_and_nothing_once_the_allowance_is_spent():
    assert _resolve(8999) is None
    assert _resolve(0) is None
    spent = TranscriptionAllowance('on_device', 0, 'plan_allowance_exhausted', limit_seconds=LIMIT)
    assert _resolve(LIMIT, allowance=spent) is None
    assert _resolve(LIMIT + 1200, allowance=spent) is None


def test_the_cap_is_the_plans_own_limit_not_a_constant():
    assert _resolve(15000, allowance=_plan(15000, limit=30000)).limit_seconds == 30000
    assert _resolve(14999, allowance=_plan(15001, limit=30000)) is None


@pytest.mark.parametrize(
    'transcribed, speech',
    [
        (9000, 12600),  # admission 50%, the response's speech budget 70%
        (9000, 17400),  # admission 150 of 300 min, the response 290 of 300
        (12600, 17400),  # both past 70%, still two different figures
        (4000, 9000),  # only the speech budget is past half
    ],
)
def test_a_response_that_carries_the_speech_budget_gets_no_warning(transcribed, speech):
    """Funded legacy accounts publish max(speech, transcription); admission counts transcription."""
    published = _plan(LIMIT - max(transcribed, speech))
    usage = {'transcription_seconds': transcribed, 'speech_seconds': speech}
    assert _resolve(transcribed, usage=usage, allowance=published) is None


def test_the_speech_budget_at_the_cap_gets_no_warning_while_admission_still_grants():
    spent = TranscriptionAllowance('on_device', 0, 'plan_allowance_exhausted', limit_seconds=LIMIT)
    usage = {'transcription_seconds': 9000, 'speech_seconds': LIMIT + 60}
    assert _resolve(9000, usage=usage, allowance=spent) is None


def test_matching_counters_in_the_funded_cohort_keep_the_warning():
    usage = {'transcription_seconds': 12600, 'speech_seconds': 11000}
    assert _resolve(12600, usage=usage, allowance=_plan(LIMIT - 12600)).used_seconds == 12600


@pytest.mark.parametrize(
    'allowance',
    [
        TranscriptionAllowance('managed', None, 'usage_budget_available', limit_seconds=None, remaining_units=5),
        TranscriptionAllowance('managed', None, 'plan_unlimited', limit_seconds=None),
        TranscriptionAllowance('managed', None, 'byok', limit_seconds=None),
        TranscriptionAllowance('managed', 9000, 'support_credit', limit_seconds=LIMIT),
        TranscriptionAllowance('on_device', 0, 'allowance_unavailable', limit_seconds=LIMIT),
        TranscriptionAllowance('on_device', 0, 'usage_invalid', limit_seconds=LIMIT),
        TranscriptionAllowance('on_device', 0, 'subscription_inactive', limit_seconds=0),
        TranscriptionAllowance('managed', 9000, 'plan_within_allowance', limit_seconds=0),
        TranscriptionAllowance('managed', LIMIT + 1, 'plan_within_allowance', limit_seconds=LIMIT),
    ],
)
def test_an_allowance_that_is_not_the_plans_own_finite_one_gets_no_warning(allowance):
    assert _resolve(9000, allowance=allowance) is None


@pytest.mark.parametrize('usage', [None, {}, {'transcription_seconds': '9000'}, {'transcription_seconds': -1}])
def test_usage_that_cannot_be_trusted_gets_no_warning(usage):
    assert _resolve(9000, usage=usage) is None


def test_only_a_free_plan_nobody_ever_paid_for():
    assert _resolve(12600, subscription=Subscription(plan=PlanType.unlimited_v2)) is None
    assert _resolve(12600, subscription=Subscription(plan=PlanType.basic, prepaid=True)) is None
    assert _resolve(12600, subscription=None) is None
    # Stripe history of any kind (past_due, unpaid, incomplete, ended) arrives as trial_eligible False.
    assert _resolve(12600, response=_response(trial_eligible=False)) is None
    assert _resolve(12600, response=_response(show_subscription_ui=False)) is None
    issue = PaymentIssue(status='past_due', plan=PlanType.unlimited_v2)
    assert _resolve(12600, response=_response(payment_issue=issue)) is None


def test_only_the_mobile_app_that_asks_for_billing_state():
    for platform in (None, 'macos', 'web', 'windows'):
        assert _resolve(12600, platform=platform) is None


def test_nothing_while_recordings_are_held():
    held = HeldAudioSummary(seconds=600, reset_at=JANUARY_1, retain_live=False, count=1)
    assert _resolve(12600, response=_response(held_audio=held)) is None
    backlog = ProcessingBacklog(state='waiting_choice', held_audio_count=2, held_audio_seconds=900)
    assert _resolve(12600, response=_response(processing_backlog=backlog)) is None
    assert _resolve(12600, response=_response(processing_backlog=ProcessingBacklog(state='none'))) is not None


@pytest.mark.parametrize(
    'fields',
    [
        {play_db.PENDING_FIELD: 'purchase-key'},  # first purchase, Google has not cleared the payment
        {play_db.BOUND_FIELD: True},  # token first bound on hold or paused: never granted
        {play_db.CUSTOMER_FIELD: True},  # held a Play subscription before
        {play_db.USER_POINTER_FIELD: 'purchase-key'},  # a live Play purchase
    ],
)
def test_any_google_play_history_on_the_account_gets_no_warning(monkeypatch, fields):
    """The stored Play fields, through the real history rule: the customer flag alone is not enough."""
    monkeypatch.setattr(play_db, 'get_user_fields', lambda _uid: fields)
    assert _resolve(12600, no_play_history=warning._no_play_history) is None
    monkeypatch.setattr(play_db, 'get_user_fields', lambda _uid: {})
    assert _resolve(12600, no_play_history=warning._no_play_history) is not None


def test_an_unreadable_play_history_fails_closed_and_never_raises(monkeypatch):
    def unavailable(_uid):
        raise RuntimeError('firestore unavailable')

    monkeypatch.setattr(play_db, 'get_user_fields', unavailable)
    assert _resolve(12600, no_play_history=warning._no_play_history) is None


def test_the_play_history_is_read_only_for_a_reader_the_warning_would_reach():
    reads = []

    def history(uid):
        reads.append(uid)
        return True

    assert _resolve(8999, no_play_history=history) is None
    assert _resolve(12600, response=_response(trial_eligible=False), no_play_history=history) is None
    assert _resolve(12600, platform='macos', no_play_history=history) is None
    assert _resolve(12600, period=None, no_play_history=history) is None
    assert reads == []
    assert _resolve(12600, no_play_history=history) is not None
    assert reads == [UID]


# --- the month the numbers belong to -------------------------------------------------------------


def _clock(monkeypatch, *moments):
    ticks = iter(moments)
    monkeypatch.setattr(warning, '_now', lambda: next(ticks))


def test_a_usage_read_inside_one_month_is_dated_with_that_months_end(monkeypatch):
    _clock(monkeypatch, DECEMBER, DECEMBER + timedelta(seconds=2))
    usage, period = warning.read_in_one_month(lambda: {'transcription_seconds': 12600})
    assert usage == {'transcription_seconds': 12600}
    assert period == warning.UsagePeriod(end=JANUARY_1, as_of=int(DECEMBER.timestamp()) + 2)
    november = datetime(2026, 11, 30, 23, 59, 57, tzinfo=timezone.utc)
    _clock(monkeypatch, november, november + timedelta(seconds=2))
    assert warning.read_in_one_month(dict)[1].end == int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())


def test_a_usage_read_that_crosses_midnight_into_a_new_month_has_no_period_and_no_warning(monkeypatch):
    before = datetime(2026, 12, 31, 23, 59, 59, 800000, tzinfo=timezone.utc)
    _clock(monkeypatch, before, before + timedelta(seconds=1))
    usage, period = warning.read_in_one_month(lambda: {'transcription_seconds': 12600})
    assert period is None
    # December's 70% is never published with a January or February reset.
    assert _resolve(12600, usage=usage, period=period) is None


def test_a_clock_that_steps_back_during_the_read_has_no_period(monkeypatch):
    _clock(monkeypatch, DECEMBER, DECEMBER - timedelta(seconds=5))
    assert warning.read_in_one_month(dict)[1] is None


def test_the_subscription_route_dates_its_one_usage_read(monkeypatch):
    from routers import users

    before = datetime(2026, 12, 31, 23, 59, 59, 900000, tzinfo=timezone.utc)
    monkeypatch.setattr(users, 'funded_processing_enabled', lambda _uid: False)
    monkeypatch.setattr(users, 'get_monthly_usage_for_subscription', lambda _uid: {'transcription_seconds': 12600})

    _clock(monkeypatch, before, before + timedelta(seconds=1))
    crossed: dict = {}
    assert users._read_usage_with_period(UID, crossed) == {'transcription_seconds': 12600}
    assert crossed['usage'] == {'transcription_seconds': 12600}
    assert crossed['usage_period'] is None

    _clock(monkeypatch, DECEMBER, DECEMBER)
    same_month: dict = {}
    users._read_usage_with_period(UID, same_month)
    assert same_month['usage_period'].end == JANUARY_1
    # The published object comes from that read and that period, whatever the chat quota says later.
    published = warning.resolve(
        UID,
        _response(chat_quota_reset_at=JANUARY_1 + 31 * 86400),
        subscription=Subscription(plan=PlanType.basic),
        usage=same_month['usage'],
        period=same_month['usage_period'],
        allowance=_plan(LIMIT - 12600),
        platform='ios',
        no_play_history=lambda _uid: True,
    )
    assert published.period_end == JANUARY_1


def test_the_handler_attaches_the_object_from_what_it_read(monkeypatch):
    monkeypatch.setattr(warning, '_no_play_history', lambda _uid: True)
    read = {
        'subscription': Subscription(plan=PlanType.basic),
        'usage': {'transcription_seconds': 12600},
        'usage_period': PERIOD,
    }
    response = _response()
    warning.attach(response, UID, read, _plan(LIMIT - 12600), 'ios')
    assert response.free_minutes_warning.used_seconds == 12600
    assert response.free_minutes_warning.period_end == JANUARY_1

    # Nothing read (the BYOK and early-return paths), or a read that crossed midnight: nothing attached.
    for partial in ({}, {**read, 'usage_period': None}):
        response = _response()
        warning.attach(response, UID, partial, _plan(LIMIT - 12600), 'ios')
        assert response.free_minutes_warning is None


# --- the wire ---------------------------------------------------------------------------------------


def test_the_field_is_omitted_unless_set_so_older_clients_see_the_same_response():
    response = _response()
    assert 'free_minutes_warning' not in json.loads(response.model_dump_json())
    response.free_minutes_warning = _resolve(12600)
    assert json.loads(response.model_dump_json())['free_minutes_warning'] == {
        'used_seconds': 12600,
        'limit_seconds': LIMIT,
        'period_end': JANUARY_1,
        'as_of': PERIOD.as_of,
    }
