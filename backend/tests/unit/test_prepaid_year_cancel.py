"""A cancel of a Shopify prepaid year keeps Pro to the year's end, then stops; normal trials are unchanged.

Shapes mirror Stripe API 2024-04-10 / 2024-12-18 (webhook payloads and the SDK): ``discount`` is the expanded
object with its coupon, ``discounts`` only ids. Sandbox test clocks confirmed the Stripe side: ``cancel_at`` at the
discount's end keeps a trialing yearly or monthly subscription to that date with $0 invoices only, then ends it.
"""

import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import routers.payment as payment  # noqa: E402
from config import prepaid_year  # noqa: E402
from models.users import PlanType  # noqa: E402
from utils import stripe as stripe_utils  # noqa: E402
from utils.subscription_state_machine import project_subscription  # noqa: E402

DAY = 86400
NOW = int(time.time())
REDEEMED = NOW - 2 * DAY
TRIAL_END = REDEEMED + 7 * DAY
YEAR_END = REDEEMED + 365 * DAY
COUPON = 'omi_shopify_pro_year_20261102'


def _sub(coupon=COUPON, **fields):
    sub = {
        'id': 'sub_year',
        'object': 'subscription',
        'status': 'trialing',
        'customer': 'cus_1',
        'metadata': {'uid': 'uid_1'},
        'current_period_start': REDEEMED,
        'current_period_end': TRIAL_END,
        'trial_end': TRIAL_END,
        'cancel_at': None,
        'cancel_at_period_end': False,
        'discount': None,
        'discounts': [],
        'schedule': None,
        'items': {'data': [{'price': {'id': 'price_pro_year', 'recurring': {'interval': 'year'}}}]},
    }
    if coupon:
        sub['discount'] = {
            'id': 'di_1',
            'coupon': {'id': coupon, 'percent_off': 100.0, 'duration': 'repeating', 'duration_in_months': 12},
            'start': REDEEMED,
            'end': YEAR_END,
        }
        sub['discounts'] = ['di_1']
    sub.update(fields)
    return sub


def _portal_cancelled(**fields):
    return _sub(cancel_at=TRIAL_END, cancel_at_period_end=True, **fields)


def _kept(**fields):
    return _sub(cancel_at=YEAR_END, cancel_at_period_end=False, **fields)


# --- which subscriptions a cancel must keep, and until when -------------------------------------------------


def test_year_end_is_the_discount_end_of_a_prepaid_year_coupon():
    assert prepaid_year.year_end(_sub()) == YEAR_END
    # Newer API versions carry the coupon under source; expanded discounts are read too.
    newer = _sub(discount=None, discounts=[{'id': 'di_1', 'source': {'coupon': COUPON}, 'end': YEAR_END}])
    assert prepaid_year.year_end(newer) == YEAR_END
    assert prepaid_year.year_end(_sub(coupon='creator_three_months')) is None
    assert prepaid_year.year_end(_sub(coupon=None)) is None
    assert prepaid_year.year_end(_sub(discount=None)) is None  # ids only: never guessed


def test_cancel_end_keeps_the_year_only_while_a_period_end_cancel_would_cut_it():
    assert prepaid_year.cancel_end(_sub(), NOW) == YEAR_END
    assert prepaid_year.cancel_end(_portal_cancelled(), NOW) == YEAR_END
    # Monthly plan after the trial: each period is a $0 month, a period-end cancel would still cut the year.
    assert prepaid_year.cancel_end(_sub(status='active', current_period_end=NOW + 20 * DAY), NOW) == YEAR_END


@pytest.mark.parametrize(
    'sub',
    [
        _sub(coupon=None),  # a normal trial
        _kept(),  # already ends at the year's end
        _sub(status='active', current_period_end=TRIAL_END + 365 * DAY),  # yearly period already past the year
        _sub(current_period_end=YEAR_END - 111),  # Support restored the year by extending the trial
        _sub(status='canceled'),  # ended now: a refund is never moved
        _sub(cancel_at=NOW + DAY),  # a refund already set an earlier end
        _sub(cancel_at=TRIAL_END),
        _sub(status='past_due'),
    ],
)
def test_cancel_end_leaves_every_other_subscription_alone(sub):
    assert prepaid_year.cancel_end(sub, NOW) is None


def test_cancel_end_is_none_once_the_year_is_over():
    assert prepaid_year.cancel_end(_sub(), YEAR_END) is None


def test_kept_cancel_counts_as_confirmed():
    assert stripe_utils.cancellation_confirmed(_kept())
    assert not stripe_utils.cancellation_confirmed(_sub())
    assert not stripe_utils.cancellation_confirmed(_sub(coupon=None, cancel_at=YEAR_END))


# --- entitlement --------------------------------------------------------------------------------------------


def test_kept_prepaid_year_projects_pro_until_the_year_end_without_renewal():
    projected = project_subscription(_kept(), PlanType.unlimited_v2, {})
    assert projected.plan == PlanType.unlimited_v2
    assert projected.current_period_end == YEAR_END
    assert projected.cancel_at_period_end is True
    assert projected.prepaid is None  # a card-backed plan, not a no-card prepaid one


def test_normal_trial_cancel_projection_is_unchanged():
    cancelled = _sub(coupon=None, cancel_at=TRIAL_END, cancel_at_period_end=True)
    projected = project_subscription(cancelled, PlanType.unlimited_v2, {})
    assert projected.current_period_end == TRIAL_END
    assert projected.cancel_at_period_end is True
    # An uncancelled prepaid year still shows Stripe's own period.
    assert project_subscription(_sub(), PlanType.unlimited_v2, {}).current_period_end == TRIAL_END


# --- DELETE /v1/payments/subscription -----------------------------------------------------------------------


@pytest.fixture
def cancellation(monkeypatch):
    app = FastAPI()
    app.include_router(payment.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: 'uid_1'
    mocks = SimpleNamespace(
        client=TestClient(app),
        retrieve=Mock(return_value=_sub()),
        modify=Mock(),
        update=Mock(return_value=True),
    )
    monkeypatch.setattr(
        payment.users_db,
        'get_user_subscription',
        Mock(return_value=payment.Subscription(stripe_subscription_id='sub_year')),
    )
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: None)
    monkeypatch.setattr(payment.stripe_utils, 'plan_cancellation_ids', lambda uid, customers: (set(), True))
    monkeypatch.setattr(payment.users_db, 'stripe_renewal_state', Mock(return_value={'revision': 'rev_1'}))
    monkeypatch.setattr(payment.users_db, 'set_stripe_renewal_state', mocks.update)
    monkeypatch.setattr(payment.users_db, 'clear_stripe_renewal_state', Mock(return_value=True))
    monkeypatch.setattr(payment.users_db, 'set_user_cancellation_feedback', Mock())
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', mocks.retrieve)
    monkeypatch.setattr(payment.stripe.Subscription, 'modify', mocks.modify)
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'release', Mock())
    return mocks


def _annual_switch(discount):
    return {
        'phases': [
            {'start_date': REDEEMED, 'end_date': TRIAL_END, 'items': [{'price': 'price_pro_month'}]},
            {
                'start_date': TRIAL_END,
                'end_date': PAID_YEAR_END,
                'items': [{'price': 'price_pro_year'}],
                'discounts': [discount],
            },
        ]
    }


@pytest.mark.parametrize(
    'discount',
    [{'coupon': {'id': 'SAVE20', 'percent_off': 20}}, {'promotion_code': 'promo_1'}],
)
def test_cancel_removes_future_discounted_phase_with_warning(monkeypatch, cancellation, discount):
    cancellation.retrieve.return_value = _sub(
        coupon=None, status='active', schedule='sched_1', items={'data': [{'price': {'id': 'price_pro_month'}}]}
    )
    current = _annual_switch(discount)['phases'][:1]
    update = Mock(return_value={'end_behavior': 'cancel', 'phases': current})
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'modify', update)
    schedule = Mock(return_value=_annual_switch(discount))
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'retrieve', schedule)

    response = cancellation.client.delete('/v1/payments/subscription')

    assert response.status_code == 200
    assert response.json() == {
        'status': 'ok',
        'message': 'Subscription scheduled for cancellation. Your upcoming scheduled discount was forfeited.',
    }
    assert response.headers.get('X-Omi-Cancel-Warning') == 'upcoming_discount_forfeited'
    schedule.assert_called_once_with(
        'sched_1',
        expand=payment.stripe_utils._SCHEDULE_EXPAND,
    )
    payment.stripe.SubscriptionSchedule.release.assert_not_called()
    update.assert_called_once_with('sched_1', end_behavior='cancel', phases=current, proration_behavior='none')
    cancellation.modify.assert_not_called()
    cancellation.update.assert_called_once_with(
        'uid_1', 'sub_year', cancel_at_period_end=True, expected_revision='rev_1'
    )


def test_prepaid_year_cancel_in_trial_keeps_pro_to_the_year_end(cancellation):
    cancellation.modify.return_value = _kept()

    response = cancellation.client.delete('/v1/payments/subscription')

    assert response.status_code == 200
    assert response.json() == {'status': 'ok', 'message': 'Subscription scheduled for cancellation.'}
    cancellation.modify.assert_called_once_with('sub_year', cancel_at=YEAR_END, proration_behavior='none')
    cancellation.update.assert_called_once_with(
        'uid_1', 'sub_year', cancel_at_period_end=True, expected_revision='rev_1'
    )


def test_normal_trial_cancel_still_ends_at_trial_end(cancellation):
    cancellation.retrieve.return_value = _sub(coupon=None)
    cancellation.modify.return_value = _sub(coupon=None, cancel_at=TRIAL_END, cancel_at_period_end=True)

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_called_once_with('sub_year', cancel_at_period_end=True, proration_behavior='none')


def test_cancel_moves_a_period_end_cancel_made_in_the_portal(cancellation):
    cancellation.retrieve.return_value = _portal_cancelled()
    cancellation.modify.return_value = _kept()

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_called_once_with('sub_year', cancel_at=YEAR_END, proration_behavior='none')


def test_cancel_never_extends_a_prepaid_year_that_was_given_an_earlier_end(cancellation):
    cancellation.retrieve.return_value = _sub(cancel_at=NOW + DAY, current_period_end=NOW + DAY)

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_not_called()
    cancellation.update.assert_called_once_with(
        'uid_1', 'sub_year', cancel_at_period_end=True, expected_revision='rev_1'
    )


@pytest.mark.parametrize('coupon_shape', ['discount', 'source'])
@pytest.mark.parametrize('fixed_end', [NOW + 120 * DAY, YEAR_END - 3600])
@pytest.mark.parametrize(
    'state',
    [{}, {'status': 'active', 'current_period_end': NOW + 20 * DAY}],
    ids=['in_trial', 'monthly_after_trial'],
)
def test_cancel_never_cuts_a_prepaid_year_with_a_fixed_end_after_the_period(
    cancellation, state, fixed_end, coupon_shape
):
    sub = _sub(cancel_at=fixed_end, **state)
    if coupon_shape == 'source':
        sub.update(discount=None, discounts=[{'id': 'di_1', 'source': {'coupon': COUPON}, 'end': YEAR_END}])
    cancellation.retrieve.return_value = sub

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_not_called()
    cancellation.update.assert_called_once_with(
        'uid_1', 'sub_year', cancel_at_period_end=True, expected_revision='rev_1'
    )


def test_cancel_brings_a_later_end_forward_once_the_prepaid_year_is_over(cancellation):
    over = _sub(status='active', current_period_end=NOW + 20 * DAY, cancel_at=NOW + 90 * DAY)
    over['discount']['end'] = NOW - DAY
    cancellation.retrieve.return_value = over
    cancellation.modify.return_value = {**over, 'cancel_at': NOW + 20 * DAY, 'cancel_at_period_end': True}

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_called_once_with('sub_year', cancel_at_period_end=True, proration_behavior='none')


def test_cancel_again_after_the_year_was_kept_writes_nothing_to_stripe(cancellation):
    cancellation.retrieve.return_value = _kept()

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_not_called()
    cancellation.update.assert_called_once_with(
        'uid_1', 'sub_year', cancel_at_period_end=True, expected_revision='rev_1'
    )


def test_stripe_not_confirming_the_kept_end_is_reported(cancellation):
    cancellation.modify.return_value = _sub()  # the cancel did not land

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 503
    cancellation.update.assert_not_called()


# --- customer.subscription.updated (portal, Support, Dashboard) ---------------------------------------------


def _webhook(monkeypatch, retrieve, modify, fence=None):
    monkeypatch.setattr(payment, 'stripe_binding_guard_state', lambda uid: 'legacy')
    monkeypatch.setattr(payment.users_db, 'get_existing_user_subscription_and_fields', lambda uid, fields: (None, {}))
    monkeypatch.setattr(payment, 'record_subscription_event', Mock())
    monkeypatch.setattr(payment, '_deletion_webhook_blocks_entitlement', AsyncMock(return_value=False))
    monkeypatch.setattr(payment, '_cancel_grace_window_open', Mock(return_value=False))
    build = Mock(return_value=None)
    monkeypatch.setattr(payment, '_build_subscription_from_stripe_object', build)
    monkeypatch.setattr(payment.users_db, 'stripe_renewal_state', Mock(return_value=fence or {}))
    write = Mock(return_value=True)
    monkeypatch.setattr(payment.users_db, 'set_stripe_renewal_state', write)
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve)
    monkeypatch.setattr(payment.stripe.Subscription, 'modify', modify)
    return build, write


def _updated(obj, previous):
    return {'type': 'customer.subscription.updated', 'data': {'object': obj, 'previous_attributes': previous}}


@pytest.mark.asyncio
async def test_portal_cancel_of_a_prepaid_year_is_moved_to_the_year_end(monkeypatch):
    retrieve = Mock(side_effect=[_portal_cancelled(), _kept()])
    modify = Mock(return_value=_kept())
    build, write = _webhook(monkeypatch, retrieve, modify, fence={'subscription_id': 'sub_year', 'revision': 'rev_1'})

    event = _updated(_portal_cancelled(), {'cancel_at': None, 'cancel_at_period_end': False})
    assert (await payment._handle_stripe_event(event))['status'] == 'success'

    modify.assert_called_once_with('sub_year', cancel_at=YEAR_END, proration_behavior='none')
    # Entitlement is built from the kept subscription, and the renewal fence stays off.
    assert build.call_args.args[0]['cancel_at'] == YEAR_END
    write.assert_called_once_with('uid_1', 'sub_year', cancel_at_period_end=True, expected_revision='rev_1')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'discount',
    [
        {'coupon': {'id': COUPON}},
        {'promotion_code': {'id': 'promo_1', 'coupon': {'id': COUPON}}},
        {'discount': {'id': 'di_year', 'coupon': {'id': COUPON}}},
    ],
)
@pytest.mark.parametrize('already_started', [False, True])
async def test_portal_cancel_keeps_prepaid_year_schedule_until_its_end(monkeypatch, discount, already_started):
    cancelled = _portal_cancelled(coupon=None, schedule={'id': 'sched_1'})
    kept = _sub(coupon=None, schedule='sched_1')
    modify = Mock()
    build, _ = _webhook(monkeypatch, Mock(side_effect=[cancelled, kept]), modify)
    attached = _annual_switch(discount)
    if already_started:
        attached['phases'] = [{**attached['phases'][1], 'start_date': REDEEMED}]
    schedule = Mock(return_value=attached)
    update = Mock(return_value={**schedule.return_value, 'end_behavior': 'cancel'})
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'retrieve', schedule)
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'modify', update)

    await payment._handle_stripe_event(_updated(cancelled, {'cancel_at_period_end': False}))

    update.assert_called_once_with(
        'sched_1',
        end_behavior='cancel',
        expand=payment.stripe_utils._SCHEDULE_EXPAND,
    )
    modify.assert_not_called()
    assert build.call_args.args[0] == kept


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'discount',
    [{'coupon': {'id': 'SAVE20', 'percent_off': 20}}, {'promotion_code': 'promo_unexpanded'}],
)
async def test_portal_cancel_does_not_keep_non_prepaid_promo_schedule(monkeypatch, discount):
    cancelled = _portal_cancelled(coupon=None, schedule={'id': 'sched_1'})
    modify = Mock()
    build, _ = _webhook(monkeypatch, Mock(return_value=cancelled), modify)
    schedule = Mock(return_value=_annual_switch(discount))
    update = Mock()
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'retrieve', schedule)
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'modify', update)

    await payment._handle_stripe_event(_updated(cancelled, {'cancel_at_period_end': False}))

    update.assert_not_called()
    modify.assert_not_called()
    assert build.call_args.args[0] == cancelled


@pytest.mark.asyncio
async def test_portal_cancel_of_a_normal_trial_is_left_alone(monkeypatch):
    cancelled = _sub(coupon=None, cancel_at=TRIAL_END, cancel_at_period_end=True)
    retrieve = Mock(return_value=cancelled)
    modify = Mock()
    build, _ = _webhook(monkeypatch, retrieve, modify)

    assert (await payment._handle_stripe_event(_updated(cancelled, {'cancel_at_period_end': False})))[
        'status'
    ] == 'success'
    modify.assert_not_called()
    retrieve.assert_not_called()
    assert build.call_args.args[0]['cancel_at_period_end'] is True


@pytest.mark.asyncio
async def test_stale_event_never_reschedules_a_subscription_that_changed(monkeypatch):
    # The event still says period-end cancel, but Stripe now renews (the reader resumed in between).
    retrieve = Mock(return_value=_sub())
    modify = Mock()
    build, _ = _webhook(monkeypatch, retrieve, modify)

    await payment._handle_stripe_event(_updated(_portal_cancelled(), {'cancel_at_period_end': False}))
    retrieve.assert_called_once_with('sub_year')
    modify.assert_not_called()


# --- resubscribe after a kept cancel ------------------------------------------------------------------------


def _credit_consumed():
    end = prepaid_year.add_months(REDEEMED, 1)
    return _sub(
        coupon=None,
        status='active',
        trial_end=REDEEMED,
        cancel_at=end,
        current_period_end=end,
        items={'data': [{'price': {'id': 'price_pro_month', 'recurring': {'interval': 'month'}}}]},
    )


def test_used_coupon_keeps_final_month_cancellation_but_not_an_early_refund():
    live = _credit_consumed()
    assert project_subscription(live, PlanType.unlimited_v2, {}).cancel_at_period_end
    assert stripe_utils.cancellation_confirmed(live)
    assert not stripe_utils.cancellation_confirmed(live, normalize_period_end=True)
    assert stripe_utils.cancellation_confirmed(_kept(), normalize_period_end=True)
    live.update(cancel_at=NOW + DAY, current_period_end=NOW + DAY)
    assert not stripe_utils.cancellation_confirmed(live)


@pytest.mark.parametrize('snapshot', [_kept, _credit_consumed])
@pytest.mark.parametrize('cleared', [False, True])
def test_resubscribe_resumes_a_kept_prepaid_term(monkeypatch, snapshot, cleared):
    monkeypatch.setattr(
        payment.users_db,
        'get_user_subscription',
        Mock(return_value=payment.Subscription(stripe_subscription_id='sub_year')),
    )
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', Mock(return_value=SimpleNamespace(to_dict=snapshot)))
    modify = Mock(return_value=dict(snapshot(), cancel_at=None) if cleared else snapshot())
    monkeypatch.setattr(payment.stripe.Subscription, 'modify', modify)
    monkeypatch.setattr(payment, 'price_ids_match_plan_and_interval', Mock(return_value=True))
    monkeypatch.setattr(payment.users_db, 'set_stripe_renewal_state', Mock(return_value=True))
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', Mock())

    if not cleared:
        with pytest.raises(payment.HTTPException) as err:
            payment._try_reactivate_subscription('uid_1', 'price_pro_year')
        assert err.value.status_code == 503
        payment.users_db.set_stripe_renewal_state.assert_not_called()
        return
    result = payment._try_reactivate_subscription('uid_1', 'price_pro_year')

    assert result['status'] == 'reactivated'
    modify.assert_called_once_with('sub_year', cancel_at_period_end=False)


# --- immediate cancel: a paid year keeps Pro to its end; only the marker ends it now (Support, Dec 13) ----------

PAID_YEAR_END = TRIAL_END + 365 * DAY
ZERO_INVOICE = {'id': 'in_year', 'status': 'paid', 'total': 0, 'amount_paid': 0}


def _canceled_now(coupon=COUPON, current_period_end=PAID_YEAR_END, marker=False):
    # Sandbox (API 2024-04-10): an immediately canceled subscription keeps its discount, its future period end and
    # its paid $0 latest invoice.
    sub = _sub(
        coupon=coupon,
        status='canceled',
        canceled_at=NOW,
        ended_at=NOW,
        current_period_start=TRIAL_END,
        current_period_end=current_period_end,
        latest_invoice='in_year',
    )
    if marker:
        sub['metadata'] = {'uid': 'uid_1', 'prepaid_code_redemption': '1'}
    return sub


@pytest.fixture
def pro_price(monkeypatch):
    monkeypatch.setattr(payment, 'get_plan_type_from_price_id', Mock(return_value=PlanType.unlimited_v2))


def _row(canceled):
    kept_until = payment.cancel_grace_reads.grace_end(canceled, NOW, ZERO_INVOICE)
    return payment._build_subscription_from_stripe_object(
        canceled, grant_cancel_grace=True, now=NOW, kept_until=kept_until
    )


@pytest.mark.parametrize('period_end', [TRIAL_END, PAID_YEAR_END], ids=['in_trial', 'after_trial'])
def test_immediate_cancel_of_a_prepaid_year_keeps_pro_to_the_year_end(pro_price, period_end):
    row = _row(_canceled_now(current_period_end=period_end))
    assert row.plan == PlanType.unlimited_v2
    assert row.current_period_end == YEAR_END  # the discount's end, never 12 months from the period start
    assert row.cancel_at_period_end is True


@pytest.mark.parametrize('period_end', [TRIAL_END, PAID_YEAR_END], ids=['in_trial', 'after_trial'])
def test_immediate_cancel_of_a_refunded_prepaid_year_with_the_marker_drops_to_free(pro_price, period_end):
    assert _row(_canceled_now(current_period_end=period_end, marker=True)).plan == PlanType.basic


def test_immediate_cancel_with_a_free_code_drops_to_free(pro_price):
    assert _row(_canceled_now(coupon='creator_three_months')).plan == PlanType.basic


@pytest.mark.parametrize('status', ['trialing', 'active'])
def test_period_end_cancel_of_a_prepaid_year_still_keeps_the_year(pro_price, status):
    row = payment._build_subscription_from_stripe_object(_kept(status=status), grant_cancel_grace=True, now=NOW)
    assert row.plan == PlanType.unlimited_v2
    assert row.current_period_end == YEAR_END
    assert row.cancel_at_period_end is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'coupon,marker,restored_to',
    [(COUPON, False, YEAR_END), (COUPON, True, None), ('creator_three_months', False, None)],
)
async def test_late_invoice_paid_follows_the_same_rule(monkeypatch, pro_price, coupon, marker, restored_to):
    stored = payment.Subscription(plan=PlanType.basic, stripe_subscription_id='sub_year')
    monkeypatch.setattr(payment, '_deletion_webhook_blocks_entitlement', AsyncMock(return_value=False))
    monkeypatch.setattr(payment.users_db, 'get_existing_user_subscription', Mock(return_value=stored))
    write = Mock()
    monkeypatch.setattr(payment.users_db, 'update_user_subscription', write)
    monkeypatch.setattr(payment.conversations_db, 'unlock_all_conversations', Mock())
    monkeypatch.setattr(payment.memories_db, 'unlock_all_memories', Mock())
    monkeypatch.setattr(payment.action_items_db, 'unlock_all_action_items', Mock())
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', Mock())
    monkeypatch.setattr(payment, 'find_active_paid_subscription_for_user', Mock(return_value=None))

    await payment._restore_paid_cancel_grace(ZERO_INVOICE, _canceled_now(coupon=coupon, marker=marker))

    assert write.called is (restored_to is not None)
    if restored_to:
        assert write.call_args.args[1]['current_period_end'] == restored_to


def test_the_later_of_two_year_codes_is_the_year_end():
    years = [{'coupon': {'id': COUPON}, 'end': end} for end in (YEAR_END, YEAR_END + 30 * 86400, None)]
    for discounts in (years, years[::-1]):
        assert prepaid_year.year_end({'discount': None, 'discounts': discounts}) == YEAR_END + 30 * 86400
        assert prepaid_year.year_end({'discount': discounts[0], 'discounts': discounts}) == YEAR_END + 30 * 86400


@pytest.mark.parametrize('coupon,months', [('31HHBoYp', 1), ('J772qq1M', 1), ('B5XN4vco', 3), ('6Y0T3Rby', 3)])
def test_cancel_protects_short_monthly_terms_without_extending_annual_billing(cancellation, coupon, months):
    sub = _sub(coupon=coupon)
    sub['discount'].update(
        coupon={'id': coupon, 'amount_off': 2999, 'currency': 'usd'},
        end=prepaid_year.add_months(REDEEMED, 3) if months == 3 else None,
    )
    assert prepaid_year.cancel_end(sub, NOW) is None
    sub['items']['data'][0]['price'] = {'recurring': {'interval': 'month'}, 'currency': 'usd', 'unit_amount': 2999}
    end = prepaid_year.add_months(TRIAL_END, months)
    assert prepaid_year.cancel_end(dict(sub, status='canceled'), NOW) is None
    assert prepaid_year.cancel_end(dict(sub, cancel_at=NOW + DAY), NOW) is None
    assert prepaid_year.cancel_end(dict(sub, cancel_at_period_end=True, cancel_at=TRIAL_END), NOW) == end
    cancellation.retrieve.return_value = sub
    cancellation.modify.return_value = dict(sub, cancel_at=end)
    response = cancellation.client.delete('/v1/payments/subscription')
    assert response.status_code == 200, response.text
    cancellation.modify.assert_called_once_with('sub_year', cancel_at=end, proration_behavior='none')
    assert prepaid_year.kept_end(cancellation.modify.return_value) == end


def test_two_year_term_keeps_stripe_end_and_refund_wins():
    sub = _sub(coupon='omi_shopify_pro_2year_20261227')
    end = sub['discount']['end'] = prepaid_year.add_months(REDEEMED, 24)
    assert prepaid_year.cancel_end(sub, NOW) == end
    assert prepaid_year.cancel_end(dict(sub, status='canceled'), NOW) is None
    assert prepaid_year.cancel_end(dict(sub, cancel_at=NOW + DAY), NOW) is None


@pytest.mark.parametrize('coupon', ['31HHBoYp', 'J772qq1M'])
def test_waiting_once_credit_starts_after_current_paid_month(coupon):
    paid_end = NOW + 15 * DAY
    sub = _sub(coupon=coupon, status='active', trial_end=None, current_period_end=paid_end)
    sub['discount'].update(coupon={'id': coupon, 'amount_off': 2999, 'currency': 'usd'}, end=None)
    price = {'recurring': {'interval': 'month'}, 'currency': 'usd', 'unit_amount': 2999}
    sub['items']['data'][0]['price'] = price
    expected = prepaid_year.add_months(paid_end, 1)
    assert prepaid_year.cancel_end(sub, NOW) == expected
    assert prepaid_year.kept_end(dict(sub, cancel_at=expected)) == expected
    price['unit_amount'] += 1
    assert prepaid_year.cancel_end(sub, NOW) is None


def test_once_credit_keeps_original_billing_day_after_a_short_month():
    jan31, feb28, mar31 = [
        int(datetime(2027, m, d, tzinfo=timezone.utc).timestamp()) for m, d in [(1, 31), (2, 28), (3, 31)]
    ]
    sub = _sub(
        status='active',
        billing_cycle_anchor=jan31,
        current_period_start=jan31,
        current_period_end=feb28,
        trial_end=None,
    )
    sub['items']['data'][0]['price'] = {'recurring': {'interval': 'month'}, 'currency': 'usd', 'unit_amount': 2999}
    sub['discount'].update(coupon={'id': '31HHBoYp', 'amount_off': 2999, 'currency': 'usd'}, start=jan31, end=None)
    assert prepaid_year.cancel_end(sub, jan31) == mar31
    sub.update(discount=None, discounts=[], current_period_start=feb28, current_period_end=mar31, cancel_at=mar31)
    assert stripe_utils.cancellation_confirmed(sub)
