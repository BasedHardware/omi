"""Unit tests for the SCA-9585 idempotent Stripe coupon provisioning helper."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import provision_repeating_promo_coupons as helper
from utils import cancel_grace, monthly_coupon


class _NotFoundError(Exception):
    code = 'resource_missing'
    http_status = 404


def test_coupon_specs_match_cancel_grace_and_monthly_only_allowlist() -> None:
    helper.validate_specs_against_backend()
    ids = {spec.id for spec in helper.COUPON_SPECS}
    assert ids == monthly_coupon.MONTHLY_ONLY
    assert ids.isdisjoint(helper.LEGACY_COUPON_IDS)
    for spec in helper.COUPON_SPECS:
        params = spec.to_stripe_create_params()
        assert params['percent_off'] == 100
        assert params['duration'] == 'repeating'
        assert 'amount_off' not in params
        assert params['applies_to'] == {'products': [helper.OMI_PRO_PRODUCT_ID]}
        if spec.id == cancel_grace.REPEATING_FREE_MONTH:
            assert params['duration_in_months'] == 1
        else:
            assert cancel_grace.SHOP_TERM_MONTHS[spec.id] == params['duration_in_months']


def test_dry_run_makes_zero_stripe_calls_and_plans_all_three_coupons() -> None:
    fake_stripe = SimpleNamespace(Coupon=SimpleNamespace(retrieve=Mock(), create=Mock()))
    results = helper.provision_coupons(apply=False, stripe_module=fake_stripe)

    assert [row['id'] for row in results] == [spec.id for spec in helper.COUPON_SPECS]
    assert all(row['action'] == 'dry_run' for row in results)
    fake_stripe.Coupon.retrieve.assert_not_called()
    fake_stripe.Coupon.create.assert_not_called()


def test_apply_requires_annual_checkout_gate_confirmation() -> None:
    fake_stripe = SimpleNamespace(Coupon=SimpleNamespace(retrieve=Mock(), create=Mock()))
    with pytest.raises(ValueError, match='SCA-9635'):
        helper.provision_coupons(apply=True, stripe_module=fake_stripe)
    fake_stripe.Coupon.retrieve.assert_not_called()
    fake_stripe.Coupon.create.assert_not_called()


def test_apply_creates_missing_coupons_with_idempotency_keys() -> None:
    created: list[dict] = []

    def retrieve(coupon_id: str, **_kwargs):
        raise _NotFoundError(f'No such coupon: {coupon_id}')

    def create(**kwargs):
        created.append(kwargs)
        return kwargs

    fake_stripe = SimpleNamespace(Coupon=SimpleNamespace(retrieve=retrieve, create=create))
    results = helper.provision_coupons(apply=True, confirm_annual_checkout_gated=True, stripe_module=fake_stripe)

    assert [row['action'] for row in results] == ['created', 'created', 'created']
    assert len(created) == 3
    for spec, call in zip(helper.COUPON_SPECS, created):
        assert call['id'] == spec.id
        assert call['percent_off'] == 100
        assert call['duration'] == 'repeating'
        assert call['duration_in_months'] == spec.duration_in_months
        assert call['idempotency_key'] == f'sca-9585-create-{spec.id}'


def test_apply_is_idempotent_when_matching_coupons_exist() -> None:
    by_id = {
        spec.id: {
            'id': spec.id,
            'percent_off': 100.0,
            'amount_off': None,
            'duration': 'repeating',
            'duration_in_months': spec.duration_in_months,
            'valid': True,
            'applies_to': {'products': [helper.OMI_PRO_PRODUCT_ID]},
        }
        for spec in helper.COUPON_SPECS
    }
    create = Mock()
    fake_stripe = SimpleNamespace(Coupon=SimpleNamespace(retrieve=lambda cid, **_kw: by_id[cid], create=create))

    results = helper.provision_coupons(apply=True, confirm_annual_checkout_gated=True, stripe_module=fake_stripe)

    assert [row['action'] for row in results] == ['exists_ok', 'exists_ok', 'exists_ok']
    create.assert_not_called()


@pytest.mark.parametrize(
    'bad_override',
    [
        {'duration': 'once'},
        {'duration_in_months': 12},
        {'percent_off': 50.0},
        {'amount_off': 2999},
        {'valid': False},
        {'valid': None},
        {'applies_to': None},
        {'applies_to': {}},
        {'applies_to': {'products': ['prod_other']}},
    ],
)
def test_apply_fails_closed_when_existing_coupon_mismatches_contract(bad_override: dict) -> None:
    spec = helper.COUPON_SPECS[0]
    bad_existing = {
        'id': spec.id,
        'percent_off': 100.0,
        'amount_off': None,
        'duration': 'repeating',
        'duration_in_months': spec.duration_in_months,
        'valid': True,
        'applies_to': {'products': [helper.OMI_PRO_PRODUCT_ID]},
        **bad_override,
    }
    create = Mock()
    fake_stripe = SimpleNamespace(Coupon=SimpleNamespace(retrieve=lambda cid, **_kw: bad_existing, create=create))

    with pytest.raises(ValueError, match='mismatches contract'):
        helper.provision_coupons(apply=True, confirm_annual_checkout_gated=True, stripe_module=fake_stripe)
    create.assert_not_called()
