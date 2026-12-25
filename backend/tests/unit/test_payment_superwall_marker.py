"""The Superwall marker at checkout and the revenue report after the Stripe webhook.

Checkout: a checkout a Superwall paywall sold (the rule enrolls the account on the phone platform
that asked, and the app did not say otherwise) gets one extra subscription metadata key and
nothing about the checkout platform or the offer changes.
Webhook: the report is scheduled after the handler, only for a marked subscription, and nothing
it does can change the webhook's answer.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import BackgroundTasks, HTTPException

import routers.payment as payment
from routers.payment import CreateCheckoutRequest
from utils import stripe as stripe_utils
from utils import superwall_revenue

CTID = '9f2c1d3e-4b5a-4c6d-8e7f-0a1b2c3d4e5f'


# --- checkout -------------------------------------------------------------------------------


FLAG_KEY = superwall_revenue.omi_flags.SUPERWALL_PAYWALL_FLAG_KEY
# The planned rule: half of the accounts, iPhone only. 'uid_1' is enrolled, 'uid_out' is not.
IOS_RULE = superwall_revenue.omi_flags.FlagRule.from_doc(
    FLAG_KEY, {'active': True, 'rollout_percentage': 100, 'platforms': ['ios'], 'deny_uids': ['uid_out']}
)


def _checkout(platform='ios', uid='uid_1', rule=IOS_RULE, **request_fields):
    calls = []

    def create_session(uid, price_id, idempotency_key, **options):
        calls.append(options)
        return SimpleNamespace(url='https://checkout.stripe.com/c/pay/cs_test', id='cs_test')

    def snapshot():
        return superwall_revenue.omi_flags.Snapshot(1, {FLAG_KEY: rule} if rule else {})

    with (
        patch.object(payment, 'is_purchasable_price_id', return_value=True),
        patch.object(payment.subscription_utils, 'can_user_make_payment', return_value=(True, '')),
        patch.object(payment.subscription_utils, 'new_buyer_single_plan_violation', return_value=None),
        patch.object(payment, '_try_reactivate_subscription', return_value=None),
        patch.object(payment.users_db, 'get_stripe_customer_id', return_value=None),
        patch.object(payment.prepaid_trial, 'buyer', return_value={}),
        patch.object(payment.play_subscriptions_db, 'is_play_customer', return_value=False),
        patch.object(payment.stripe_utils, 'create_subscription_checkout_session', side_effect=create_session),
        patch.object(payment, '_new_buyer_checkout_currency', return_value=None),
        patch.object(superwall_revenue.omi_flags, 'snapshot', side_effect=snapshot),
    ):
        result = payment.create_checkout_session_endpoint(
            CreateCheckoutRequest(price_id='price_1', trial_days=7, **request_fields),
            uid=uid,
            x_app_platform=platform,
            x_storefront_region=None,
        )
    assert result == {'url': 'https://checkout.stripe.com/c/pay/cs_test', 'session_id': 'cs_test'}
    (options,) = calls
    return options


BASELINE = {'customer_id': None, 'promotion_code_id': None, 'trial_period_days': 7}


MARKED = BASELINE | {'superwall_metadata': {'superwall': '1'}}


@pytest.mark.parametrize(
    'platform,uid,request_fields,expected',
    [
        ('ios', 'uid_1', {'superwall_paywall': True}, MARKED),
        ('ios', 'uid_1', {}, MARKED),  # a build from before the field
        ('ios', 'uid_1', {'superwall_paywall': False}, BASELINE),  # the app's own paywall
        ('android', 'uid_1', {'superwall_paywall': True}, BASELINE),
        ('android', 'uid_1', {}, BASELINE),
        (None, 'uid_1', {'superwall_paywall': True}, BASELINE),  # web checkout, no header
        (None, 'uid_1', {}, BASELINE),
        ('web', 'uid_1', {}, BASELINE),
        ('ios', 'uid_out', {'superwall_paywall': True}, BASELINE),  # a client cannot mark itself
        ('ios', 'uid_out', {}, BASELINE),
    ],
)
def test_only_a_checkout_a_superwall_paywall_sold_is_marked(platform, uid, request_fields, expected):
    platform_options = {'checkout_platform': platform} if platform else {}
    assert _checkout(platform, uid, **request_fields) == expected | platform_options


def test_no_rule_is_todays_call():
    assert _checkout(rule=None, superwall_paywall=True) == BASELINE | {'checkout_platform': 'ios'}


def test_unreadable_flag_store_is_todays_call():
    with patch.object(
        superwall_revenue.omi_flags, 'shows_superwall_paywall', side_effect=RuntimeError('flag store down')
    ):
        assert _checkout(superwall_paywall=True) == BASELINE | {'checkout_platform': 'ios'}


def test_superwall_paywall_must_be_a_boolean_when_sent():
    assert CreateCheckoutRequest(price_id='price_1').superwall_paywall is None
    assert CreateCheckoutRequest(price_id='price_1', superwall_paywall=False).superwall_paywall is False
    with pytest.raises(ValueError):
        CreateCheckoutRequest(price_id='price_1', superwall_paywall='paywall')


def _session_params(**options):
    captured = {}

    def create(**params):
        captured.update(params)
        return SimpleNamespace(url='https://checkout.stripe.com/c/pay/cs_test', id='cs_test')

    price = SimpleNamespace(currency='usd', unit_amount=2999, recurring={'interval': 'month'})
    with (
        patch.object(stripe_utils.stripe.checkout.Session, 'create', side_effect=create),
        patch.object(stripe_utils.stripe.Price, 'retrieve', return_value=price),
    ):
        stripe_utils.create_subscription_checkout_session('uid_1', 'price_1', 'idem_1', trial_period_days=7, **options)
    return captured


@pytest.mark.parametrize(
    'platform', ['ios', 'android', 'web', 'windows', 'macos', 'linux', None, 'web,ios', 'user-data']
)
def test_checkout_platform_is_bounded_on_session_and_trial_subscription(platform):
    options = _checkout(platform=platform, superwall_paywall=False)
    del options['trial_period_days']
    params = _session_params(**options, superwall_metadata={'omi_checkout_platform': 'web'})
    expected = {'uid': 'uid_1', 'sub_type': 'unlimited'}
    if platform in ('ios', 'android', 'web', 'windows', 'macos', 'linux'):
        expected['omi_checkout_platform'] = platform
    assert params['metadata'] == params['subscription_data']['metadata'] == expected


def test_marker_reaches_the_subscription_and_changes_nothing_else():
    plain = _session_params()
    extra = {'superwall': '1'}
    marked = _session_params(superwall_metadata=extra)
    assert marked['subscription_data']['metadata'] == plain['subscription_data']['metadata'] | extra
    assert marked['metadata'] == plain['metadata'] | extra
    for params in (plain, marked):
        params['metadata'] = params['subscription_data']['metadata'] = None
    assert marked == plain


def test_marker_metadata_cannot_replace_the_account_or_plan():
    params = _session_params(superwall_metadata={'uid': 'someone-else', 'sub_type': 'x', 'superwall': '1'})
    assert params['subscription_data']['metadata'] == {'uid': 'uid_1', 'sub_type': 'unlimited', 'superwall': '1'}
    assert params['client_reference_id'] == 'uid_1'


# --- webhook --------------------------------------------------------------------------------


def _subscription_event(marked=True):
    metadata = {'uid': 'uid_1', 'sub_type': 'unlimited'} | ({'superwall': '1'} if marked else {})
    return {
        'id': 'evt_fixture',
        'type': 'customer.subscription.updated',
        'created': 1765238400,
        'livemode': False,
        'data': {
            'object': {'id': 'sub_fixture', 'status': 'active', 'metadata': metadata},
            'previous_attributes': {'cancel_at_period_end': False},
        },
    }


class _Request:
    async def body(self):
        return b'{}'


@pytest.fixture
def webhook(monkeypatch):
    """The webhook endpoint with its handler and observation stubbed, and the reporter configured."""
    order = []
    state = {'handler': {'status': 'success', 'message': 'handled'}}

    async def handle(event, background_tasks=None):
        order.append('handler')
        if isinstance(state['handler'], Exception):
            raise state['handler']
        if background_tasks is not None:
            background_tasks.add_task(lambda: order.append('handler_task'))
        return state['handler']

    async def observe(event):
        order.append('observe')

    monkeypatch.setattr(payment, '_handle_stripe_event', handle)
    monkeypatch.setattr(payment, 'observe_verified_event', observe)
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'false')
    monkeypatch.setenv(superwall_revenue.API_KEY_ENV, 'test-key-not-real')
    monkeypatch.delenv(superwall_revenue.ENABLED_ENV, raising=False)

    def deliver(event):
        monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda *args: event)

        async def run():
            tasks = BackgroundTasks()
            response = await payment.stripe_webhook(_Request(), 'fixture-signature', tasks)
            order.append('responded')
            await tasks()
            return response

        return asyncio.run(run())

    return deliver, order, state


def test_report_runs_last_after_the_response(webhook, monkeypatch):
    deliver, order, _state = webhook

    async def report(event):
        order.append('report')

    monkeypatch.setattr(superwall_revenue, 'report_stripe_event', report)
    assert deliver(_subscription_event()) == {'status': 'success', 'message': 'handled'}
    assert order == ['handler', 'responded', 'observe', 'handler_task', 'report']


def test_unmarked_subscription_schedules_nothing(webhook, monkeypatch):
    deliver, order, _state = webhook
    monkeypatch.setattr(superwall_revenue, 'report_stripe_event', lambda event: order.append('report'))
    assert deliver(_subscription_event(marked=False)) == {'status': 'success', 'message': 'handled'}
    assert 'report' not in order


def test_unconfigured_or_switched_off_schedules_nothing(webhook, monkeypatch):
    deliver, order, _state = webhook
    monkeypatch.setattr(superwall_revenue, 'report_stripe_event', lambda event: order.append('report'))
    monkeypatch.delenv(superwall_revenue.API_KEY_ENV)
    deliver(_subscription_event())
    monkeypatch.setenv(superwall_revenue.API_KEY_ENV, 'test-key-not-real')
    monkeypatch.setenv(superwall_revenue.ENABLED_ENV, 'false')
    deliver(_subscription_event())
    assert 'report' not in order


def test_a_failed_handler_is_retried_by_stripe_and_reports_nothing(webhook, monkeypatch):
    deliver, order, state = webhook
    monkeypatch.setattr(superwall_revenue, 'report_stripe_event', lambda event: order.append('report'))
    state['handler'] = HTTPException(503, 'retry')
    with pytest.raises(HTTPException):
        deliver(_subscription_event())
    assert 'report' not in order


def test_superwall_down_does_not_change_the_webhook_answer(webhook, monkeypatch):
    deliver, order, _state = webhook
    fallbacks = []
    monkeypatch.setattr(superwall_revenue, 'record_fallback', lambda **kw: fallbacks.append(kw))

    def exploding_build(event, **kwargs):
        order.append('report')
        raise RuntimeError('superwall reporter bug')

    monkeypatch.setattr(superwall_revenue, 'build_events', exploding_build)
    # The real report_stripe_event runs: its failure is telemetry, not an exception or a 5xx.
    assert deliver(_subscription_event()) == {'status': 'success', 'message': 'handled'}
    assert order[-1] == 'report'
    assert [f['reason'] for f in fallbacks] == ['other']


def test_a_broken_candidate_check_cannot_fail_the_webhook(webhook, monkeypatch):
    deliver, order, _state = webhook

    def broken(event):
        raise RuntimeError('bug')

    monkeypatch.setattr(superwall_revenue, 'is_candidate', broken)
    assert deliver(_subscription_event()) == {'status': 'success', 'message': 'handled'}
