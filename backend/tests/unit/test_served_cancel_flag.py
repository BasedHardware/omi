"""A stale scheduled cancellation must not block checkout once nothing is pending (#27543)."""

import os

import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from models.users import PlanType, Subscription  # noqa: E402
from utils.served_cancel_flag import with_served_cancel_flag  # noqa: E402

NOW = 1_800_000_000


def _expired_basic():
    """Basic row left behind by a plan-only correction: old sub id, past period, cancel flag set."""
    return Subscription(
        plan=PlanType.basic,
        cancel_at_period_end=True,
        stripe_subscription_id='sub_old',
        current_price_id=None,
        current_period_end=NOW - 86400,
    )


def _pending_paid(period_end=NOW + 86400):
    return Subscription(
        plan=PlanType.unlimited_v2,
        cancel_at_period_end=True,
        stripe_subscription_id='sub_live',
        current_price_id='price_pro_month',
        current_period_end=period_end,
    )


@pytest.fixture
def fix_on(monkeypatch):
    monkeypatch.delenv('BILLING_SERVED_CANCEL_FLAG_FIX', raising=False)  # on by default


def test_kill_switch_serves_the_stored_flag_unchanged(monkeypatch):
    monkeypatch.setenv('BILLING_SERVED_CANCEL_FLAG_FIX', 'false')
    stale = _expired_basic()
    assert with_served_cancel_flag(stale, NOW) is stale
    assert stale.cancel_at_period_end is True


def test_expired_basic_cancellation_is_not_served(fix_on):
    stale = _expired_basic()
    served = with_served_cancel_flag(stale, NOW)
    assert served.cancel_at_period_end is False
    assert stale.cancel_at_period_end is True  # the stored row is never mutated
    assert (served.plan, served.stripe_subscription_id) == (PlanType.basic, 'sub_old')


@pytest.mark.parametrize('period_end', [None, NOW + 86400])
def test_basic_never_serves_a_pending_cancellation(fix_on, period_end):
    row = _expired_basic().model_copy(update={'current_period_end': period_end})
    assert with_served_cancel_flag(row, NOW).cancel_at_period_end is False


@pytest.mark.parametrize('period_end', [NOW + 86400, None])
def test_genuinely_pending_paid_cancellation_is_kept(fix_on, period_end):
    pending = _pending_paid(period_end)
    assert with_served_cancel_flag(pending, NOW) is pending


def test_paid_cancellation_whose_period_ended_is_not_served(fix_on):
    assert with_served_cancel_flag(_pending_paid(NOW - 1), NOW).cancel_at_period_end is False


def test_unflagged_rows_are_returned_as_is(fix_on):
    row = Subscription(plan=PlanType.unlimited_v2, cancel_at_period_end=False)
    assert with_served_cancel_flag(row, NOW) is row
