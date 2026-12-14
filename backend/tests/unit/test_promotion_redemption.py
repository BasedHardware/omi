"""A promotion code is redeemed onto the caller's subscription, once.

Stripe checks a code's minimum amount against what is due today, which is zero during a
free trial, so codes with a minimum fail at a trial checkout. Redemption checks the
code's restrictions against the plan price and attaches the coupon to the subscription.
"""

import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

import utils.promotion_redemption as redemption  # noqa: E402
from utils.promotion_redemption import RedemptionError, redeem_promotion_code  # noqa: E402
from utils.subscription_schedule_discounts import phase_contains_coupon, serialize_schedule_phase  # noqa: E402

YEARLY = {'id': 'price_year', 'product': 'prod_unlimited', 'currency': 'usd', 'unit_amount': 26991}
MONTHLY = {'id': 'price_month', 'product': 'prod_unlimited', 'currency': 'usd', 'unit_amount': 2999}


def _obj(d):
    return SimpleNamespace(to_dict=lambda: d)


def _subscription(price=YEARLY, status='trialing', **extra):
    return {
        'id': 'sub_1',
        'customer': 'cus_1',
        'status': status,
        'cancel_at_period_end': False,
        'metadata': {'uid': 'uid_1'},
        'discounts': [],
        'trial_end': 1_900_000_000,
        'items': {'data': [{'price': price}]},
        **extra,
    }


def _promo(**extra):
    return {
        'id': 'promo_1',
        'coupon': {'id': 'coupon_full'},
        'max_redemptions': 1,
        'times_redeemed': 0,
        'expires_at': None,
        'customer': None,
        'restrictions': {'minimum_amount': 26900, 'minimum_amount_currency': 'usd', 'first_time_transaction': False},
        **extra,
    }


COUPON = {'id': 'coupon_full', 'valid': True, 'percent_off': 100.0, 'applies_to': {'products': ['prod_unlimited']}}

ISSUANCE = {
    'attribution_schema': '1',
    'attribution_source': 'shopify_bundle_code',
    'shopify_shop': 'fixture-shop.myshopify.com',
    'shopify_order_id': 'gid://shopify/Order/12345',
    'bundle_order_line_item_id': 'gid://shopify/LineItem/67890',
    'bundle_redemption_role': 'gift',
}
ATTRIBUTION = {**ISSUANCE, 'bundle_promotion_code_id': 'promo_1'}


class _Env:
    def __init__(self, subscription=None, promos=None, coupon=None, claim=True, schedule=None, prices=None):
        self.subscription = subscription or _subscription()
        self.promos = [_promo()] if promos is None else promos
        self.coupon = coupon or COUPON
        self.claim_result = claim
        self.schedule = schedule
        self.prices = {YEARLY['id']: YEARLY, MONTHLY['id']: MONTHLY, **(prices or {})}
        self.promo_modify = MagicMock()
        self.sub_retrieve = MagicMock(side_effect=lambda sub_id: _obj(self.subscription))
        self.sub_modify = MagicMock(side_effect=lambda sub_id, **kw: _obj({**self.subscription, **kw}))
        self.schedule_retrieve = MagicMock(side_effect=lambda sched_id: _obj(self.schedule))
        self.schedule_modify = MagicMock(
            side_effect=lambda sched_id, **kw: _obj(
                {
                    **(self.schedule or {'id': sched_id, 'status': 'active'}),
                    'phases': kw.get('phases', (self.schedule or {}).get('phases', [])),
                }
            )
        )
        self.claim = MagicMock(return_value=claim)
        self.release = MagicMock()

    def __enter__(self):
        fake_stripe = SimpleNamespace(
            PromotionCode=SimpleNamespace(
                list=lambda **kw: SimpleNamespace(data=[_obj(p) for p in self.promos]),
                modify=self.promo_modify,
            ),
            Coupon=SimpleNamespace(retrieve=lambda coupon_id, **kw: _obj(self.coupon)),
            Price=SimpleNamespace(retrieve=lambda price_id, **kw: _obj(self.prices[price_id])),
            Subscription=SimpleNamespace(retrieve=self.sub_retrieve, modify=self.sub_modify),
            SubscriptionSchedule=SimpleNamespace(
                retrieve=self.schedule_retrieve,
                modify=self.schedule_modify,
            ),
            error=redemption.stripe.error,
            InvalidRequestError=redemption.stripe.InvalidRequestError,
            StripeError=redemption.stripe.StripeError,
        )
        self._patches = [
            patch.object(redemption, 'stripe', fake_stripe),
            patch.object(
                redemption.users_db,
                'get_user_subscription',
                return_value=SimpleNamespace(stripe_subscription_id=self.subscription and 'sub_1'),
            ),
            patch.object(redemption.redemptions_db, 'claim', self.claim),
            patch.object(redemption.redemptions_db, 'release', self.release),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()


def test_trial_subscription_gets_the_coupon_and_the_code_is_used_up():
    with _Env() as env:
        result = redeem_promotion_code('uid_1', ' OMI-AAAA-BBBB ')
    assert result['status'] == 'applied'
    assert result['percent_off'] == 100.0
    assert result['applies_at'] == 1_900_000_000
    env.claim.assert_called_once_with(
        'promo_1', uid='uid_1', subscription_id='sub_1', coupon_id='coupon_full', attribution={}
    )
    assert env.promo_modify.call_args.kwargs['active'] is False
    assert env.sub_modify.call_args.kwargs['discounts'] == [{'coupon': 'coupon_full'}]


def test_monthly_plan_is_below_the_code_minimum():
    with _Env(subscription=_subscription(price=MONTHLY)) as env:
        with pytest.raises(RedemptionError) as excinfo:
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    assert excinfo.value.status_code == 400
    env.claim.assert_not_called()
    env.sub_modify.assert_not_called()


def test_code_for_another_product_is_refused():
    other = {**YEARLY, 'product': 'prod_other'}
    with _Env(subscription=_subscription(price=other)) as env:
        with pytest.raises(RedemptionError):
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    env.sub_modify.assert_not_called()


def test_unknown_or_used_code_is_refused():
    with _Env(promos=[]) as env:
        with pytest.raises(RedemptionError):
            redeem_promotion_code('uid_1', 'NOPE')
    env.claim.assert_not_called()
    with _Env(promos=[_promo(times_redeemed=1)]) as env:
        with pytest.raises(RedemptionError):
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    with _Env(promos=[_promo(expires_at=int(time.time()) - 1)]) as env:
        with pytest.raises(RedemptionError):
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')


def test_second_claim_of_the_same_code_loses():
    with _Env(claim=False) as env:
        with pytest.raises(RedemptionError) as excinfo:
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    assert excinfo.value.status_code == 409
    env.promo_modify.assert_not_called()
    env.sub_modify.assert_not_called()


def test_no_subscription_or_canceling_subscription_is_refused():
    with _Env(subscription=_subscription(status='canceled')) as env:
        with pytest.raises(RedemptionError):
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    with _Env(subscription=_subscription(cancel_at_period_end=True)) as env:
        with pytest.raises(RedemptionError):
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    env.claim.assert_not_called()


def test_subscription_with_a_discount_already_is_refused():
    with _Env(subscription=_subscription(discounts=['di_1'])) as env:
        with pytest.raises(RedemptionError) as excinfo:
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    assert excinfo.value.status_code == 409
    env.claim.assert_not_called()


def test_failed_stripe_update_gives_the_code_back():
    with _Env() as env:
        env.sub_modify.side_effect = redemption.stripe.error.InvalidRequestError('nope', None)
        with pytest.raises(RedemptionError):
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    env.promo_modify.assert_not_called()
    env.release.assert_called_once_with('promo_1')


def test_redemption_retains_issuance_provenance_without_coupling_it_to_code_benefit():
    subscription = _subscription(metadata={'uid': 'uid_1', 'sub_type': 'unlimited', 'unrelated': 'kept'})
    with _Env(subscription=subscription, promos=[_promo(metadata=ISSUANCE)]) as env:
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result['status'] == 'applied'
    assert env.claim.call_args.kwargs['attribution'] == ATTRIBUTION
    promo_params = env.promo_modify.call_args.kwargs
    assert promo_params['active'] is False
    assert promo_params['metadata'] == {
        'redeemed_by_uid': 'uid_1',
        'redeemed_subscription_id': 'sub_1',
    }
    assert env.sub_modify.call_args_list[0].kwargs == {
        'discounts': [{'coupon': 'coupon_full'}],
        'metadata': {'redeemed_promotion_code_id': 'promo_1'},
    }
    # Stripe merges this optional allowlist without rewriting unrelated fields or uid.
    assert env.sub_modify.call_args_list[1].kwargs == {'metadata': ATTRIBUTION}
    assert set(promo_params) == {'active', 'metadata'}


@pytest.mark.parametrize('role', ['self', 'gift', 'unknown'])
def test_redemption_preserves_verified_redemption_role(role):
    with _Env(promos=[_promo(metadata={**ISSUANCE, 'bundle_redemption_role': role})]) as env:
        redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    assert env.claim.call_args.kwargs['attribution']['bundle_redemption_role'] == role
    assert env.sub_modify.call_args.kwargs['metadata']['bundle_redemption_role'] == role


def test_redemption_preserves_conflicting_existing_order_provenance():
    original = {
        **ISSUANCE,
        'shopify_order_id': 'gid://shopify/Order/99999',
        'bundle_redemption_role': 'unknown',
        'bundle_promotion_code_id': 'promo_original',
    }
    subscription = _subscription(metadata={'uid': 'uid_1', 'sub_type': 'unlimited', **original})
    with _Env(subscription=subscription, promos=[_promo(metadata=ISSUANCE)]) as env:
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result['status'] == 'applied'
    metadata = env.sub_modify.call_args.kwargs['metadata']
    assert metadata == original
    assert 'uid' not in metadata
    assert 'sub_type' not in metadata
    assert env.sub_modify.call_args_list[0].kwargs['metadata']['redeemed_promotion_code_id'] == 'promo_1'
    assert subscription['metadata'] == {'uid': 'uid_1', 'sub_type': 'unlimited', **original}


@pytest.mark.parametrize('line', [None, '67890', 'invalid'])
def test_direct_redemption_optional_line_propagation(line):
    metadata = {k: v for k, v in ISSUANCE.items() if k != 'bundle_order_line_item_id'}
    if line is not None:
        metadata['bundle_order_line_item_id'] = line
    with _Env(promos=[_promo(metadata=metadata)]) as env:
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    assert result['status'] == 'applied'
    expected = {} if line == 'invalid' else {**metadata, 'bundle_promotion_code_id': 'promo_1'}
    assert env.claim.call_args.kwargs['attribution'] == expected
    assert env.sub_modify.call_count == (2 if expected else 1)
    if expected:
        assert env.sub_modify.call_args.kwargs['metadata'] == expected


@pytest.mark.parametrize('enabled', [False, True])
def test_matching_partial_coupon_changes_only_optional_attribution_write(monkeypatch, enabled):
    monkeypatch.setenv('CONVERSION_BUNDLE_ATTRIBUTION_ENABLED', 'on' if enabled else 'off')
    promo = _promo(metadata=ISSUANCE, coupon={'id': 'coupon_full', 'metadata': {'attribution_schema': '1'}})
    with _Env(promos=[promo]) as env:
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    assert result['status'] == 'applied'
    assert env.claim.call_args.kwargs['attribution'] == (ATTRIBUTION if enabled else {})
    assert env.sub_modify.call_count == (2 if enabled else 1)
    assert env.sub_modify.call_args_list[0].kwargs == {
        'discounts': [{'coupon': 'coupon_full'}],
        'metadata': {'redeemed_promotion_code_id': 'promo_1'},
    }
    assert env.promo_modify.call_count == 1
    env.release.assert_not_called()


@pytest.mark.parametrize(
    'metadata,coupon',
    [
        ({**ISSUANCE, 'shopify_order_id': 'malformed'}, None),
        (ISSUANCE, {'id': 'coupon_full', 'metadata': {**ISSUANCE, 'shopify_shop': 'other'}}),
    ],
)
def test_invalid_or_conflicting_provenance_does_not_change_redemption_result(metadata, coupon):
    promo = _promo(metadata=metadata)
    if coupon is not None:
        promo['coupon'] = coupon
    with _Env(promos=[promo]) as env:
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result == {
        'status': 'applied',
        'percent_off': 100.0,
        'amount_off': None,
        'currency': None,
        'applies_at': 1_900_000_000,
    }
    assert env.claim.call_args.kwargs['attribution'] == {}
    subscription_metadata = env.sub_modify.call_args.kwargs['metadata']
    assert subscription_metadata == {'redeemed_promotion_code_id': 'promo_1'}


def test_endpoint_returns_the_refusal_as_a_client_error():
    from fastapi import HTTPException

    import routers.redeem_code as payment

    with patch.object(payment, 'redeem_promotion_code', side_effect=RedemptionError(409, 'used')):
        with pytest.raises(HTTPException) as excinfo:
            payment.redeem_code_endpoint(payment.RedeemCodeRequest(code='OMI-AAAA-BBBB'), uid='uid_1')
    assert (excinfo.value.status_code, excinfo.value.detail) == (409, 'used')


@pytest.mark.parametrize(
    'failure', [RuntimeError('optional metadata unavailable'), redemption.stripe.StripeError('metadata')]
)
def test_optional_attribution_write_failure_does_not_undo_code_benefit(failure):
    with _Env(promos=[_promo(metadata=ISSUANCE)]) as env:

        def apply_or_fail_metadata(subscription_id, **kwargs):
            if kwargs.get('metadata', {}).get('attribution_schema'):
                raise failure
            return _obj({**env.subscription, **kwargs})

        env.sub_modify.side_effect = apply_or_fail_metadata
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result['status'] == 'applied'
    assert env.sub_modify.call_args_list[0].kwargs == {
        'discounts': [{'coupon': 'coupon_full'}],
        'metadata': {'redeemed_promotion_code_id': 'promo_1'},
    }
    assert env.sub_modify.call_count == 2
    env.release.assert_not_called()
    assert env.promo_modify.call_count == 1
    assert env.promo_modify.call_args.kwargs['active'] is False


def test_a_prepaid_plan_refuses_another_code_and_the_code_is_not_consumed():
    # A "once" prepaid plan after its first invoice: active, no discount left, the redeem marker set.
    prepaid = _subscription(
        price={'id': 'price_month', 'product': 'prod_unlimited', 'currency': 'usd', 'unit_amount': 2999},
        status='active',
        metadata={'uid': 'uid_1', 'prepaid_code_redemption': '1'},
        cancel_at=1_900_000_000,
    )
    with _Env(subscription=prepaid) as env:
        with pytest.raises(RedemptionError) as error:
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')
    assert error.value.status_code == 409
    env.claim.assert_not_called()
    env.promo_modify.assert_not_called()
    env.sub_modify.assert_not_called()


def _two_phase_schedule(phase0_discounts=None, phase1_discounts=None, phase1_item_discounts=None):
    return {
        'id': 'sub_sched_1',
        'status': 'active',
        'subscription': 'sub_1',
        'current_phase': {'start_date': 1_794_000_000, 'end_date': 1_796_600_000},
        'phases': [
            {
                'start_date': 1_794_000_000,
                'end_date': 1_796_600_000,
                'currency': 'usd',
                'proration_behavior': 'create_prorations',
                'coupon': None,
                'discounts': phase0_discounts or [],
                'items': [{'price': MONTHLY['id'], 'quantity': 1, 'discounts': []}],
            },
            {
                'start_date': 1_796_600_000,
                'end_date': 1_828_136_000,
                'currency': 'usd',
                'proration_behavior': 'none',
                'coupon': None,
                'discounts': phase1_discounts or [],
                'items': [{'price': YEARLY['id'], 'quantity': 1, 'discounts': phase1_item_discounts or []}],
            },
        ],
    }


def test_discount_is_attached_before_promotion_code_is_deactivated():
    order = []
    with _Env() as env:

        def record_sub(sub_id, **kw):
            order.append('sub_modify')
            return _obj({**env.subscription, **kw})

        def record_promo(promo_id, **kw):
            order.append('promo_modify')

        env.sub_modify.side_effect = record_sub
        env.promo_modify.side_effect = record_promo
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result['status'] == 'applied'
    assert order == ['sub_modify', 'promo_modify']


def test_transient_promotion_code_deactivation_failure_retries_once():
    with _Env() as env:
        env.promo_modify.side_effect = [redemption.stripe.error.APIConnectionError('flake'), None]
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result['status'] == 'applied'
    assert env.promo_modify.call_count == 2
    env.release.assert_not_called()


def test_persistent_deactivation_failure_keeps_attached_discount_and_claim():
    with _Env() as env:
        env.promo_modify.side_effect = redemption.stripe.error.APIConnectionError('still down')
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result['status'] == 'applied'
    assert env.promo_modify.call_count == 2
    env.release.assert_not_called()


def test_scheduled_monthly_to_annual_redemption_attaches_coupon_to_phase_1():
    order = []
    sub = _subscription(price=MONTHLY, status='active', current_period_end=1_796_600_000, schedule='sub_sched_1')
    schedule = _two_phase_schedule()
    with _Env(subscription=sub, schedule=schedule) as env:

        def record_schedule(sched_id, **kw):
            order.append('schedule_modify')
            return _obj({**schedule, 'phases': kw['phases']})

        def record_promo(promo_id, **kw):
            order.append('promo_modify')

        env.schedule_modify.side_effect = record_schedule
        env.promo_modify.side_effect = record_promo
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result == {
        'status': 'applied',
        'percent_off': 100.0,
        'amount_off': None,
        'currency': None,
        'applies_at': 1_796_600_000,
    }
    assert order == ['schedule_modify', 'promo_modify']
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert len(phases) == 2
    assert 'discounts' not in phases[0]
    assert phases[0]['start_date'] == 1_794_000_000
    assert phases[0]['end_date'] == 1_796_600_000
    assert phases[0]['items'] == [{'price': MONTHLY['id'], 'quantity': 1}]
    assert 'start_date' not in phases[1]
    assert phases[1]['discounts'] == [{'coupon': 'coupon_full'}]
    assert phases[1]['end_date'] == 1_828_136_000
    assert phases[1]['items'] == [{'price': YEARLY['id'], 'quantity': 1}]
    assert env.sub_modify.call_args.kwargs == {'metadata': {'redeemed_promotion_code_id': 'promo_1'}}
    assert env.promo_modify.call_args.kwargs['active'] is False


def test_scheduled_redemption_merges_promo_id_and_attribution_into_single_metadata_write():
    sub = _subscription(price=MONTHLY, status='active', current_period_end=1_796_600_000, schedule='sub_sched_1')
    with _Env(subscription=sub, promos=[_promo(metadata=ISSUANCE)], schedule=_two_phase_schedule()) as env:
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result['status'] == 'applied'
    assert env.sub_modify.call_count == 1
    assert env.sub_modify.call_args.kwargs == {'metadata': {'redeemed_promotion_code_id': 'promo_1', **ATTRIBUTION}}


def test_not_started_single_phase_schedule_targets_phase_0_and_sets_applies_at():
    sub = _subscription(price=MONTHLY, status='active', current_period_end=1_795_000_000, schedule='sub_sched_future')
    not_started = {
        'id': 'sub_sched_future',
        'status': 'not_started',
        'subscription': 'sub_1',
        'current_phase': None,
        'phases': [
            {
                'start_date': 1_796_600_000,
                'end_date': 1_828_136_000,
                'currency': 'usd',
                'discounts': [],
                'items': [{'price': YEARLY['id'], 'quantity': 1, 'discounts': []}],
            }
        ],
    }
    with _Env(subscription=sub, schedule=not_started) as env:
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result['status'] == 'applied'
    assert result['applies_at'] == 1_796_600_000
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert phases[0]['start_date'] == 1_796_600_000
    assert phases[0]['discounts'] == [{'coupon': 'coupon_full'}]


@pytest.mark.parametrize('status,phase_count', [('active', 3), ('not_started', 2)])
def test_multi_phase_schedule_beyond_two_active_or_multi_not_started_fails_closed(status, phase_count):
    sub = _subscription(price=MONTHLY, status='active', schedule='sub_sched_multi')
    phases = [
        {
            'start_date': 1_794_000_000 + i * 2_600_000,
            'end_date': 1_794_000_000 + (i + 1) * 2_600_000,
            'currency': 'usd',
            'discounts': [],
            'items': [{'price': YEARLY['id'], 'quantity': 1, 'discounts': []}],
        }
        for i in range(phase_count)
    ]
    schedule = {
        'id': 'sub_sched_multi',
        'status': status,
        'subscription': 'sub_1',
        'current_phase': {'start_date': phases[0]['start_date']} if status == 'active' else None,
        'phases': phases,
    }
    with _Env(subscription=sub, schedule=schedule) as env:
        with pytest.raises(RedemptionError) as excinfo:
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert excinfo.value.status_code == 409
    env.claim.assert_not_called()
    env.schedule_modify.assert_not_called()
    env.promo_modify.assert_not_called()


def test_direct_sub_modify_missing_discount_on_readback_rechecks_and_never_deactivates_code():
    with _Env() as env:
        env.sub_modify.side_effect = lambda sub_id, **kw: _obj(env.subscription)
        with pytest.raises(RedemptionError) as excinfo:
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert excinfo.value.status_code == 502
    env.promo_modify.assert_not_called()
    env.release.assert_called_once_with('promo_1')


def test_indeterminate_network_error_where_coupon_landed_completes_and_deactivates_code():
    with _Env() as env:
        env.sub_modify.side_effect = redemption.stripe.error.APIConnectionError('read timeout')
        landed = {
            **env.subscription,
            'discounts': [{'id': 'di_landed', 'source': {'coupon': {'id': 'coupon_full'}}}],
        }
        env.sub_retrieve.side_effect = [_obj(env.subscription), _obj(landed)]
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result['status'] == 'applied'
    env.release.assert_not_called()
    assert env.promo_modify.call_args.kwargs['active'] is False


def test_indeterminate_network_error_where_recheck_also_fails_keeps_claim_locked():
    with _Env() as env:
        env.sub_modify.side_effect = redemption.stripe.error.APIConnectionError('read timeout')
        env.sub_retrieve.side_effect = [_obj(env.subscription), redemption.stripe.error.APIConnectionError('down')]
        with pytest.raises(RedemptionError) as excinfo:
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert excinfo.value.status_code == 502
    env.promo_modify.assert_not_called()
    env.release.assert_not_called()


def test_indeterminate_error_with_different_expanded_coupon_never_deactivates_code():
    with _Env() as env:
        env.sub_modify.side_effect = redemption.stripe.error.APIConnectionError('read timeout')
        other_sub = {
            **env.subscription,
            'discount': {'id': 'di_other', 'coupon': {'id': 'other_coupon'}},
            'discounts': ['di_other'],
        }
        env.sub_retrieve.side_effect = [_obj(env.subscription), _obj(other_sub)]
        with pytest.raises(RedemptionError) as excinfo:
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert excinfo.value.status_code == 502
    env.promo_modify.assert_not_called()
    env.release.assert_called_once_with('promo_1')


def test_phase_contains_coupon_rejects_mismatched_coupon_even_when_allow_existing_discount():
    assert not phase_contains_coupon(
        {'discounts': [{'coupon': 'other_coupon', 'discount': 'di_other'}]},
        'coupon_full',
        allow_existing_discount=True,
    )
    assert not phase_contains_coupon(
        {'discounts': [{'discount': {'id': 'di_other', 'source': {'coupon': {'id': 'other_coupon'}}}}]},
        'coupon_full',
        allow_existing_discount=True,
    )


def test_serialize_schedule_phase_preserves_mutable_fields_and_normalizes_trial_end():
    phase0 = serialize_schedule_phase(
        {
            'start_date': 1_700_000_000,
            'end_date': 1_700_500_000,
            'trial_end': 1_700_500_000,
            'currency': 'usd',
            'default_payment_method': {'id': 'pm_1'},
            'description': 'Omi Pro',
            'invoice_settings': {'days_until_due': 7, 'issuer': {'type': 'self'}, 'footer': 'ignored'},
            'automatic_tax': {'enabled': True, 'disabled_reason': None, 'liability': {'type': 'self'}},
            'billing_thresholds': {'amount_gte': 1000},
            'add_invoice_items': [{'price': {'id': 'price_setup'}, 'quantity': 1}],
            'metadata': {'k': 'v'},
            'items': [
                {
                    'price': {'id': 'price_month'},
                    'quantity': 1,
                    'tax_rates': [{'id': 'txr_1'}],
                    'discounts': [{'coupon': {'id': 'item_c'}}],
                    'metadata': {'item_k': 'item_v'},
                }
            ],
        },
        is_first=True,
        now=1_700_100_000,
    )
    assert phase0['start_date'] == 1_700_000_000
    assert phase0['trial'] is True
    assert 'trial_end' not in phase0
    assert phase0['default_payment_method'] == 'pm_1'
    assert phase0['description'] == 'Omi Pro'
    assert phase0['invoice_settings'] == {'days_until_due': 7, 'issuer': {'type': 'self'}}
    assert phase0['automatic_tax'] == {'enabled': True, 'liability': {'type': 'self'}}
    assert phase0['billing_thresholds'] == {'amount_gte': 1000}
    assert phase0['add_invoice_items'] == [{'price': 'price_setup', 'quantity': 1}]
    assert phase0['items'] == [
        {
            'price': 'price_month',
            'quantity': 1,
            'tax_rates': ['txr_1'],
            'metadata': {'item_k': 'item_v'},
            'discounts': [{'coupon': 'item_c'}],
        }
    ]

    past_trial = serialize_schedule_phase(
        {
            'start_date': 1_700_000_000,
            'end_date': 1_702_500_000,
            'trial_end': 1_700_600_000,
            'items': [{'price': 'price_month', 'quantity': 1}],
        },
        is_first=True,
        now=1_701_000_000,
    )
    assert 'trial_end' not in past_trial
    assert 'trial' not in past_trial

    phase1 = serialize_schedule_phase(
        {
            'start_date': 1_702_500_000,
            'end_date': 1_734_000_000,
            'items': [{'price': 'price_year', 'quantity': 1}],
        },
        is_first=False,
        coupon_id='coupon_full',
    )
    assert 'start_date' not in phase1
    assert phase1['end_date'] == 1_734_000_000
    assert phase1['discounts'] == [{'coupon': 'coupon_full'}]


@pytest.mark.parametrize(
    'schedule',
    [
        _two_phase_schedule(phase1_discounts=[{'coupon': 'other_coupon', 'discount': None, 'promotion_code': None}]),
        _two_phase_schedule(phase1_item_discounts=[{'coupon': 'other_item_coupon', 'discount': None}]),
    ],
)
def test_scheduled_subscription_with_existing_phase_discount_is_refused(schedule):
    sub = _subscription(price=MONTHLY, status='active', schedule='sub_sched_1')
    with _Env(subscription=sub, schedule=schedule) as env:
        with pytest.raises(RedemptionError) as excinfo:
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert excinfo.value.status_code == 409
    env.claim.assert_not_called()
    env.schedule_modify.assert_not_called()
    env.promo_modify.assert_not_called()


def test_scheduled_subscription_modify_failure_never_deactivates_promo_code():
    sub = _subscription(price=MONTHLY, status='active', schedule='sub_sched_1')
    with _Env(subscription=sub, schedule=_two_phase_schedule()) as env:
        env.schedule_modify.side_effect = redemption.stripe.error.InvalidRequestError('phase error', None)
        with pytest.raises(RedemptionError) as excinfo:
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert excinfo.value.status_code == 400
    env.promo_modify.assert_not_called()
    env.release.assert_called_once_with('promo_1')


def test_scheduled_subscription_missing_phase_1_coupon_on_readback_never_deactivates_code():
    sub = _subscription(price=MONTHLY, status='active', schedule='sub_sched_1')
    schedule = _two_phase_schedule()
    with _Env(subscription=sub, schedule=schedule) as env:
        # Simulate Stripe dropping Phase 1 discounts on readback
        env.schedule_modify.side_effect = lambda sched_id, **kw: _obj(schedule)
        with pytest.raises(RedemptionError) as excinfo:
            redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert excinfo.value.status_code == 502
    env.promo_modify.assert_not_called()
    env.release.assert_called_once_with('promo_1')


def test_single_phase_active_schedule_accepts_instantiated_discount_on_readback():
    sub = _subscription(price=YEARLY, status='active', current_period_end=1_828_136_000, schedule='sub_sched_single')
    single = {
        'id': 'sub_sched_single',
        'status': 'active',
        'subscription': 'sub_1',
        'current_phase': {'start_date': 1_796_600_000, 'end_date': 1_828_136_000},
        'phases': [
            {
                'start_date': 1_796_600_000,
                'end_date': 1_828_136_000,
                'currency': 'usd',
                'coupon': None,
                'discounts': [],
                'items': [{'price': YEARLY['id'], 'quantity': 1, 'discounts': []}],
            }
        ],
    }
    returned = {
        **single,
        'phases': [
            {
                **single['phases'][0],
                'discounts': [{'coupon': None, 'discount': 'di_instantiated', 'promotion_code': None}],
            }
        ],
    }
    with _Env(subscription=sub, schedule=single) as env:
        env.schedule_modify.side_effect = lambda sched_id, **kw: _obj(returned)
        result = redeem_promotion_code('uid_1', 'OMI-AAAA-BBBB')

    assert result['status'] == 'applied'
    assert result['applies_at'] == 1_828_136_000
    assert env.schedule_modify.call_args.kwargs['phases'][0]['discounts'] == [{'coupon': 'coupon_full'}]
    assert env.promo_modify.call_args.kwargs['active'] is False
