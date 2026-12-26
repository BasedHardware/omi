"""GET /v1/users/me/subscription reports a payable declined renewal additively.

Real route, response model and billing_recovery decision; storage and Stripe are fakes.
The entitlement stays Basic (past_due→Basic is unchanged): only payment_issue is added.
"""

import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database.firestore_read_scope import request_read_budget
from routers import users as users_router
from tests.support.billing_stripe import stub_billing_stripe
from utils import billing_recovery, hidden_paywall_signups, subscription as subscription_module

NOW = int(datetime.now(timezone.utc).timestamp())
OMI_PRO_MONTHLY = 'price_1TuIa81F8wnoWYvw0iX0j5M8'


class _Obj:
    def __init__(self, data):
        self._data = data

    def to_dict(self):
        return dict(self._data)


@contextmanager
def _subscription_response(
    monkeypatch,
    stripe_status='past_due',
    hide_subscription_ui=False,
    period_end=NOW + 29 * 86400,
    platform='ios',
    billing_reason='subscription_cycle',
    price_id=OMI_PRO_MONTHLY,
    plan=users_router.PlanType.basic,
    trial_end=None,
    next_payment_attempt=None,
    schedule=None,
):
    stub_billing_stripe(monkeypatch)
    monkeypatch.setattr(users_router.screen_vector_entitlements, '_stripe_api_key', lambda: None)
    stored = users_router.Subscription(
        plan=plan,
        status=users_router.SubscriptionStatus.active,
        stripe_subscription_id='sub_1',
        current_period_end=period_end,
    )
    stripe_calls = []

    def retrieve_sub(sub_id):
        stripe_calls.append(sub_id)
        return _Obj(
            {
                'id': sub_id,
                'status': stripe_status,
                'metadata': {'uid': 'fixture-user'},
                'current_period_start': NOW - 86400,
                'trial_end': trial_end,
                'trial_start': NOW - 8 * 86400,
                'start_date': NOW - 8 * 86400,
                'latest_invoice': 'in_1',
                'schedule': schedule,
                'currency': 'usd',
                'collection_method': 'charge_automatically',
                'items': {'data': [{'id': 'si_1', 'quantity': 1, 'price': {'id': price_id, 'currency': 'usd'}}]},
            }
        )

    def retrieve_invoice(invoice_id):
        stripe_calls.append(invoice_id)
        return _Obj(
            {
                'id': invoice_id,
                'status': 'open',
                'attempted': True,
                'amount_remaining': 2999,
                'billing_reason': billing_reason,
                'next_payment_attempt': next_payment_attempt,
                'currency': 'usd',
            }
        )

    monkeypatch.setattr(billing_recovery.stripe.Subscription, 'retrieve', retrieve_sub)
    monkeypatch.setattr(billing_recovery.stripe.Invoice, 'retrieve', retrieve_invoice)
    monkeypatch.setattr(users_router.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.setattr(users_router.users_db, 'get_stripe_customer_id', lambda uid: 'cus_1')
    monkeypatch.setattr(users_router, 'get_user_subscription', lambda uid: stored.model_copy())
    monkeypatch.setattr(users_router, 'get_user_valid_subscription', lambda uid: stored.model_copy())
    monkeypatch.setattr(
        users_router, 'reconcile_basic_plan_with_stripe', subscription_module.reconcile_basic_plan_with_stripe
    )
    monkeypatch.setattr(
        subscription_module, '_find_active_paid_subscription_for_customer', lambda uid, customer_id: None
    )
    monkeypatch.setattr(users_router, 'get_monthly_usage_for_subscription', lambda uid: {'transcription_seconds': 10})
    monkeypatch.setattr(users_router, 'get_paid_plan_definitions', lambda *args, **kwargs: [])
    monkeypatch.setattr(users_router, 'should_hide_subscription_ui', lambda *args: hide_subscription_ui)
    monkeypatch.setattr(
        users_router,
        'get_phone_call_quota_snapshot',
        lambda *args, **kwargs: MagicMock(to_client_dict=lambda: {'has_access': False, 'is_paid': False}),
    )
    monkeypatch.setattr(
        users_router,
        'get_chat_quota_snapshot',
        lambda *args, **kwargs: {'used': 0.0, 'limit': None, 'unit': 'questions', 'allowed': True, 'reset_at': None},
    )
    monkeypatch.setattr(
        users_router, 'resolve_transcription_allowance', subscription_module.resolve_transcription_allowance
    )
    monkeypatch.setattr(subscription_module, 'get_byok_key', lambda provider: None)
    monkeypatch.setenv('MARKETPLACE_APP_REVIEWERS', '')
    app = FastAPI()
    app.add_api_route(
        '/v1/users/me/subscription',
        users_router.get_user_subscription_endpoint,
        response_model=users_router.UserSubscriptionResponse,
    )
    app.dependency_overrides[users_router.auth.get_current_user_uid_no_byok_validation] = lambda: 'fixture-user'
    headers = {'X-App-Version': '1.0.600', 'X-Omi-Plan-Identity': '1'}
    if platform is not None:
        headers['X-App-Platform'] = platform
    with TestClient(app) as client:
        response = client.get('/v1/users/me/subscription', headers=headers)
        assert response.status_code == 200
        yield response.json(), stripe_calls


def _client(*args, **kwargs):
    with _subscription_response(*args, **kwargs) as result:
        return result


def test_past_due_payer_gets_payment_issue_and_stays_basic(monkeypatch):
    body, stripe_calls = _client(monkeypatch)

    assert body['payment_issue'] == {'status': 'past_due', 'plan': 'unlimited_v2'}
    assert body['subscription']['plan'] == 'basic'
    assert stripe_calls == ['sub_1', 'in_1']


def test_declined_first_trial_charge_is_reported_as_its_own_kind_and_stays_basic(monkeypatch):
    body, stripe_calls = _client(monkeypatch, trial_end=NOW - 86400, next_payment_attempt=NOW + 3 * 86400)

    assert body['payment_issue'] == {'status': 'past_due', 'plan': 'unlimited_v2', 'kind': 'trial_charge_declined'}
    assert body['subscription']['plan'] == 'basic'
    assert stripe_calls == ['sub_1', 'in_1']


def test_renewal_body_carries_no_kind_on_the_wire(monkeypatch):
    body, _ = _client(monkeypatch)

    assert 'kind' not in body['payment_issue']


@pytest.mark.parametrize('stripe_status', ['past_due', 'unpaid'])
def test_declined_first_trial_charge_is_reported_after_stripe_stops_retrying(monkeypatch, stripe_status):
    body, stripe_calls = _client(monkeypatch, stripe_status=stripe_status, trial_end=NOW - 86400)

    assert body['payment_issue'] == {'status': stripe_status, 'plan': 'unlimited_v2', 'kind': 'trial_charge_declined'}
    assert body['subscription']['plan'] == 'basic'
    assert stripe_calls == ['sub_1', 'in_1']


@pytest.mark.parametrize('stripe_status', ['past_due', 'unpaid'])
def test_open_failed_renewal_is_reported_after_the_stored_period_ended(monkeypatch, stripe_status):
    body, _ = _client(monkeypatch, stripe_status=stripe_status, period_end=NOW - 86400)

    assert body['payment_issue'] == {'status': stripe_status, 'plan': 'unlimited_v2'}
    assert body['subscription']['plan'] == 'basic'


@pytest.mark.parametrize('stripe_status', ['active', 'canceled'])
def test_no_payment_issue_unless_stripe_says_past_due_or_unpaid(monkeypatch, stripe_status):
    body, _ = _client(monkeypatch, stripe_status=stripe_status)

    assert 'payment_issue' not in body


@pytest.mark.parametrize('hidden', [True, False])
def test_only_a_hidden_answer_is_checked_for_a_new_signup(monkeypatch, hidden):
    recorded = []
    monkeypatch.setattr(users_router, 'start_hidden_signup_check', lambda *args: recorded.append(args))

    body, _ = _client(monkeypatch, hide_subscription_ui=hidden)

    assert body['show_subscription_ui'] is not hidden
    assert recorded == ([('fixture-user', 'ios', '1.0.600')] if hidden else [])


def test_a_stalled_signup_check_neither_delays_nor_shares_the_response_budget(monkeypatch):
    release, finished, budgets = threading.Event(), threading.Event(), []

    def stalled(*args):
        budgets.append(request_read_budget.get())
        if release.wait(10):
            finished.set()

    monkeypatch.setattr(hidden_paywall_signups, 'record_hidden_signup', stalled)
    # Closing TestClient cancels pending tasks. Keep its loop alive until the detached check runs.
    with _subscription_response(monkeypatch, hide_subscription_ui=True) as (body, _):
        try:
            assert body['show_subscription_ui'] is False
            assert not finished.is_set()
        finally:
            release.set()
        assert finished.wait(10)
        assert budgets == [None]


def test_hidden_subscription_ui_never_reports_or_reads_an_invoice(monkeypatch):
    monkeypatch.setattr(users_router, 'start_hidden_signup_check', lambda *args: None)
    body, stripe_calls = _client(monkeypatch, hide_subscription_ui=True)

    assert 'payment_issue' not in body
    assert stripe_calls == ['sub_1']


@pytest.mark.parametrize('platform', ['ios', 'android', 'macos', 'windows', 'web', None])
def test_canceled_former_subscriber_reuses_the_real_reconcile_lookup(monkeypatch, platform):
    body, stripe_calls = _client(monkeypatch, stripe_status='canceled', platform=platform)

    assert 'payment_issue' not in body
    assert stripe_calls == ['sub_1']


@pytest.mark.parametrize('platform', ['ios', 'android', 'macos', 'windows', 'web', None])
def test_only_mobile_reads_a_recovery_invoice_without_a_second_subscription_lookup(monkeypatch, platform):
    body, stripe_calls = _client(monkeypatch, platform=platform)

    if platform in ('ios', 'android'):
        assert body['payment_issue']['status'] == 'past_due'
        assert stripe_calls == ['sub_1', 'in_1']
    else:
        assert 'payment_issue' not in body
        assert stripe_calls == ['sub_1']


def test_declined_scheduled_switch_answers_exactly_like_a_declined_renewal(monkeypatch):
    renewal, _ = _client(monkeypatch)
    switch, _ = _client(monkeypatch, billing_reason='subscription_update', schedule='sub_sched_1')

    assert switch['payment_issue'] == renewal['payment_issue']
    assert switch['subscription']['plan'] == 'basic'


def test_failed_upgrade_does_not_show_a_renewal_recovery_row(monkeypatch):
    body, _ = _client(monkeypatch, billing_reason='subscription_update')

    assert 'payment_issue' not in body


NEO_YEARLY = 'price_1RtJQ71F8wnoWYvwKMPaGlGY'
NEO_MONTHLY = 'price_1RtJPm1F8wnoWYvwhVJ38kLb'


def _neo_catalog(monkeypatch):
    monkeypatch.setattr(
        billing_recovery.monthly_switch,
        '_plan_definitions',
        lambda: [
            {
                'plan_type': users_router.PlanType.unlimited,
                'monthly_price_id': NEO_MONTHLY,
                'annual_price_id': NEO_YEARLY,
            }
        ],
    )
    monkeypatch.setattr(
        billing_recovery.monthly_switch.stripe.Price,
        'retrieve',
        lambda price_id: {
            'id': price_id,
            'active': True,
            'currency': 'usd',
            'unit_amount': 1999,
            'recurring': {'interval': 'month', 'interval_count': 1},
        },
    )


def test_declined_yearly_renewal_offers_the_plans_monthly_price(monkeypatch):
    _neo_catalog(monkeypatch)
    body, _ = _client(monkeypatch, price_id=NEO_YEARLY)

    assert body['payment_issue'] == {
        'status': 'past_due',
        'plan': 'unlimited',
        'monthly_switch': {'price_id': NEO_MONTHLY, 'amount': 1999, 'currency': 'usd', 'yearly_amount': 2999},
    }
    assert body['subscription']['plan'] == 'basic'


def test_unpaid_yearly_renewal_keeps_the_row_without_the_monthly_offer(monkeypatch):
    _neo_catalog(monkeypatch)
    body, _ = _client(monkeypatch, stripe_status='unpaid', price_id=NEO_YEARLY)

    assert body['payment_issue'] == {'status': 'unpaid', 'plan': 'unlimited'}


@pytest.mark.parametrize(
    'status,start,end,metadata,expect_trial',
    [
        ('trialing', NOW, NOW + 7 * 86400, {}, True),
        ('active', NOW, NOW + 7 * 86400, {}, False),
        ('canceled', NOW, NOW + 7 * 86400, {}, False),
        ('trialing', None, NOW + 86400, {}, False),
        ('trialing', NOW, NOW - 86400, {}, False),
        ('trialing', NOW, NOW + 86400, {'prepaid_code_redemption': '1'}, False),
        ('trialing', NOW, NOW + 86400, {'uid': 'wrong-owner'}, False),
    ],
)
@pytest.mark.parametrize('platform', ['ios', 'android', 'web', None])
def test_subscription_trial_dates_require_verified_mobile_billing_evidence(
    monkeypatch, status, start, end, metadata, expect_trial, platform
):
    reads = []

    def read(subscription_id):
        reads.append(subscription_id)
        return {
            'id': subscription_id,
            'items': {'data': [{'price': {'id': OMI_PRO_MONTHLY}}]},
            'metadata': {'uid': 'fixture-user', **metadata},
            'status': status,
            'trial_start': start,
            'trial_end': end,
        }

    monkeypatch.setattr(users_router.screen_vector_entitlements, 'read_stripe_subscription', read)
    body, _ = _client(monkeypatch, plan=users_router.PlanType.unlimited_v2, platform=platform)
    row = body['subscription']
    assert row['plan'] == ('unlimited_v2' if platform else 'unlimited')
    assert row['status'] == 'active'
    if expect_trial and platform in ('ios', 'android'):
        assert (row['trial_start'], row['trial_end']) == (start, end)
    else:
        assert 'trial_start' not in row and 'trial_end' not in row
    # Every platform refreshes the billed price. Trial metadata reuses that same read.
    assert reads == ['sub_1']


PERIOD_START, PERIOD_END = 1_798_622_400, 1_830_158_400  # Dec 30 2026 and Dec 30 2027, 08:00 UTC
YEAR_COUPON = {'coupon': {'id': 'omi_shopify_pro_year_20261102'}, 'end': PERIOD_END}


@pytest.mark.parametrize(
    'fields,ends',
    [
        ({}, None),
        # Stripe reports an earlier fixed end as the period's end too.
        ({'cancel_at': PERIOD_START + 86400, 'current_period_end': PERIOD_START + 86400}, PERIOD_START + 86400),
        ({'cancel_at': PERIOD_END}, PERIOD_END),
        ({'cancel_at': PERIOD_END, 'status': 'trialing', 'trial_end': PERIOD_END}, PERIOD_END),
        ({'cancel_at': PERIOD_END + 86400}, None),  # it renews once more before it ends
        ({'cancel_at': PERIOD_END, 'cancel_at_period_end': True}, None),  # an ordinary cancel, which can be undone
        ({'cancel_at': PERIOD_END, 'discount': YEAR_COUPON}, None),  # a cancelled prepaid year, the same
        ({'cancel_at': PERIOD_END, 'status': 'past_due'}, None),
    ],
)
@pytest.mark.parametrize('platform', ['ios', 'android', 'web', None])
def test_a_plan_with_a_fixed_end_is_served_as_ending_not_renewing(monkeypatch, fields, ends, platform):
    reads = []

    def read(subscription_id):
        reads.append(subscription_id)
        return {
            'id': subscription_id,
            'items': {'data': [{'price': {'id': OMI_PRO_MONTHLY}}]},
            'metadata': {'uid': 'fixture-user'},
            'status': 'active',
            'current_period_end': PERIOD_END,
            'trial_start': PERIOD_START,
            'cancel_at_period_end': False,
            **fields,
        }

    monkeypatch.setattr(users_router.screen_vector_entitlements, 'read_stripe_subscription', read)
    body, _ = _client(
        monkeypatch, plan=users_router.PlanType.unlimited_v2, platform=platform, period_end=PERIOD_END + 60
    )
    row = body['subscription']
    assert row['cancel_at_period_end'] is False
    assert reads == ['sub_1']  # no extra Stripe read
    if ends is None:
        assert 'prepaid' not in row and row['current_period_end'] == PERIOD_END + 60
    else:
        assert row['prepaid'] is True and row['current_period_end'] == ends
        assert 'trial_end' not in row  # no charge follows this trial


# --- test yearly-decline-step-down (utils/auto_monthly.py) --------------------------------------


def _enrolled(monkeypatch, arm):
    """The rule enrolls the account; its arm is already stored. Returns the fake Redis."""
    import json

    import fakeredis

    from utils import auto_monthly

    redis = fakeredis.FakeRedis()
    monkeypatch.setattr(auto_monthly.store.redis_db, 'r', redis)
    monkeypatch.setattr(
        auto_monthly.omi_flags,
        'resolve',
        lambda key, uid: auto_monthly.omi_flags.Resolved(True, None, json.dumps({'after_attempt': 5})),
    )
    monkeypatch.setattr(
        auto_monthly.users_db, 'get_onboarding_paywall_test_arms', lambda uid: {'yearly_decline': {'arm': arm}}
    )
    return redis


TRIAL_DECLINE = {'status': 'past_due', 'plan': 'unlimited', 'kind': 'trial_charge_declined'}
NEO_OFFER = {'price_id': NEO_MONTHLY, 'amount': 1999, 'currency': 'usd', 'yearly_amount': 2999}


def test_control_arm_keeps_todays_row_and_names_its_arm(monkeypatch):
    _neo_catalog(monkeypatch)
    _enrolled(monkeypatch, 'control')
    body, _ = _client(monkeypatch, price_id=NEO_YEARLY, trial_end=NOW - 86400)

    assert body['payment_issue'] == {**TRIAL_DECLINE, 'auto_monthly': {'arm': 'control'}}
    assert 'monthly_move' not in body


def test_auto_monthly_arm_offers_the_switch_for_a_declined_first_charge_too(monkeypatch):
    _neo_catalog(monkeypatch)
    _enrolled(monkeypatch, 'auto_monthly')
    body, _ = _client(monkeypatch, price_id=NEO_YEARLY, trial_end=NOW - 86400)

    assert body['payment_issue'] == {
        **TRIAL_DECLINE,
        'monthly_switch': NEO_OFFER,
        'auto_monthly': {'arm': 'auto_monthly'},
    }


def test_auto_monthly_arm_announces_the_move_once_a_notice_was_accepted(monkeypatch):
    from database import auto_monthly as store

    _neo_catalog(monkeypatch)
    _enrolled(monkeypatch, 'auto_monthly')
    store.plan_notice(
        'fixture-user',
        'in_1',
        {'created': str(NOW), 'price_id': NEO_MONTHLY, 'monthly_amount': '1999', 'yearly_amount': '19999'}
        | {'currency': 'usd', 'plan': 'Neo', 'payment_method': 'pm_1'},
    )
    store.accept_notice('fixture-user', 'in_1', NOW, 1, NOW + 2 * 86400)
    body, _ = _client(monkeypatch, price_id=NEO_YEARLY)

    assert body['payment_issue'] == {
        'status': 'past_due',
        'plan': 'unlimited',
        'monthly_switch': NEO_OFFER,
        'auto_monthly': {
            'arm': 'auto_monthly',
            'move_not_before': NOW + 2 * 86400,
            'monthly_amount': 1999,
            'yearly_amount': 19999,
            'currency': 'usd',
        },
    }


def test_an_ineligible_decline_carries_no_arm_even_when_the_rule_enrolls_the_account(monkeypatch):
    _enrolled(monkeypatch, 'auto_monthly')
    body, _ = _client(monkeypatch)  # a monthly plan: outside the test

    assert body['payment_issue'] == {'status': 'past_due', 'plan': 'unlimited_v2'}


@pytest.mark.parametrize('active', [True, False])
def test_the_confirmation_of_an_automatic_move_rides_the_subscription_body(monkeypatch, active):
    """Served while the store holds the rule, switched off or not: the account was charged."""
    from database import auto_monthly as store
    from utils import auto_monthly, omi_flags

    _enrolled(monkeypatch, 'auto_monthly')
    # The rule no longer enrolls this account (0%, or inactive after a kill switch or the safety stop).
    monkeypatch.setattr(omi_flags, 'resolve', lambda key, uid: omi_flags.Resolved(False))
    rule = omi_flags.FlagRule(key=auto_monthly.KEY, active=active)
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(version=1, rules={auto_monthly.KEY: rule}))
    store.record_moved(
        'fixture-user', 'sub_1', 'in_m', NOW, {'amount': '2999', 'currency': 'usd', 'at': str(NOW), 'invoice': 'in_1'}
    )
    body, _ = _client(monkeypatch, stripe_status='active')

    assert body['monthly_move'] == {'amount': 2999, 'currency': 'usd', 'moved_at': NOW}


def test_no_rule_means_no_confirmation_and_no_redis_read(monkeypatch):
    from utils import auto_monthly

    monkeypatch.setattr(auto_monthly.store, 'moved', lambda uid: pytest.fail('no read'))
    body, _ = _client(monkeypatch, stripe_status='active')

    assert 'monthly_move' not in body
