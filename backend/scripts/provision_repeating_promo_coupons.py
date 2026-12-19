"""Idempotent helper to provision the 3 multi-currency 100%-off repeating Omi Pro Stripe coupons (SCA-9585).

Owns the exact Stripe Coupon create/verify payloads replacing the USD-only fixed amount_off
coupons (``31HHBoYp``, ``J772qq1M``, ``B5XN4vco``) so international buyers across all
``STOREFRONT_LOCAL_CURRENCY_TABLE`` currencies can redeem 1-month and 3-month Pro codes.

Constraints upheld:
  1. Every coupon MUST use ``percent_off=100``, ``duration='repeating'``, and
     ``duration_in_months`` in ``{1, 3}`` (never ``duration='once'``, which
     ``utils/prepaid_code_redemption.py`` rejects as ``not_prepaid``).
  2. Defaults to dry-run (zero Stripe API calls or mutations unless ``--apply`` is passed).
  3. Idempotent and fail-closed: retrieves each coupon first and aborts if an existing
     coupon with the same ID has mismatched terms. Never touches legacy coupons.

Usage (from ``backend/``):
  Dry-run (default, no Stripe key required):
    .venv/bin/python scripts/provision_repeating_promo_coupons.py

  Live creation (requires David's Stripe key with ``coupon_write`` permission AND confirmation
  that SCA-9635 — gating annual Pro hosted Checkout ``allow_promotion_codes`` — is serving before
  minting/distributing promotion codes):
    STRIPE_API_KEY=sk_live_... .venv/bin/python scripts/provision_repeating_promo_coupons.py --apply --confirm-annual-checkout-gated
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

# Ensure ``backend/`` is importable when executed directly as ``python scripts/...``.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from utils import cancel_grace, monthly_coupon  # noqa: E402

OMI_PRO_PRODUCT_ID = 'prod_Uu6nrHIKWnnTWL'
LEGACY_COUPON_IDS = frozenset({'31HHBoYp', 'J772qq1M', 'B5XN4vco'})


@dataclass(frozen=True)
class CouponSpec:
    id: str
    name: str
    duration_in_months: int
    replaces: str
    channel: str

    def to_stripe_create_params(self) -> dict[str, Any]:
        return {
            'id': self.id,
            'name': self.name,
            'percent_off': 100,
            'duration': 'repeating',
            'duration_in_months': self.duration_in_months,
            'applies_to': {'products': [OMI_PRO_PRODUCT_ID]},
            'metadata': {
                'channel': self.channel,
                'replaces': self.replaces,
                'issue': 'SCA-9585',
                'scope': 'monthly-pro-only',
            },
        }


COUPON_SPECS: tuple[CouponSpec, ...] = (
    CouponSpec(
        id='omi_shopify_pro_month_20261217',
        name='Omi Pro Shopify 1st Month (100% off, multi-currency)',
        duration_in_months=1,
        replaces='31HHBoYp',
        channel='shopify-skypilot',
    ),
    CouponSpec(
        id='omi_late_ship_month_20261217',
        name='Omi Pro Late Shipping Free Month (100% off, multi-currency)',
        duration_in_months=1,
        replaces='J772qq1M',
        channel='klaviyo-late-shipping',
    ),
    CouponSpec(
        id='omi_shopify_pro_3month_20261217',
        name='Omi Pro Shopify First 3 Months (100% off, multi-currency)',
        duration_in_months=3,
        replaces='B5XN4vco',
        channel='shopify-skypilot',
    ),
)


def validate_specs_against_backend(specs: Sequence[CouponSpec] = COUPON_SPECS) -> None:
    """Ensure script specs match ``utils.cancel_grace`` and ``utils.monthly_coupon.MONTHLY_ONLY``."""
    spec_ids = frozenset(spec.id for spec in specs)
    if spec_ids != monthly_coupon.MONTHLY_ONLY:
        raise ValueError(f'Coupon spec IDs {sorted(spec_ids)} != MONTHLY_ONLY {sorted(monthly_coupon.MONTHLY_ONLY)}')
    for spec in specs:
        if spec.id in LEGACY_COUPON_IDS:
            raise ValueError(f'Refusing to mutate legacy coupon {spec.id}')
        if spec.duration_in_months not in (1, 3):
            raise ValueError(f'Unexpected duration_in_months={spec.duration_in_months} for {spec.id}')
        if spec.id == cancel_grace.REPEATING_FREE_MONTH:
            if spec.duration_in_months != 1:
                raise ValueError(f'Late-shipping coupon {spec.id} must have duration_in_months=1')
        else:
            expected_months = cancel_grace.SHOP_TERM_MONTHS.get(spec.id)
            if expected_months != spec.duration_in_months:
                raise ValueError(
                    f'Coupon {spec.id} duration_in_months={spec.duration_in_months} '
                    f'!= cancel_grace.SHOP_TERM_MONTHS={expected_months}'
                )


def _field(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, Mapping) else getattr(obj, key, None)


def verify_existing_coupon(existing: Any, spec: CouponSpec) -> None:
    """Fail closed if an already-created Stripe coupon diverges from the SCA-9585 contract."""
    percent_off = _field(existing, 'percent_off')
    amount_off = _field(existing, 'amount_off')
    duration = _field(existing, 'duration')
    duration_in_months = _field(existing, 'duration_in_months')
    valid = _field(existing, 'valid')
    applies_to = _field(existing, 'applies_to')
    products = _field(applies_to, 'products') if applies_to is not None else None

    mismatches: list[str] = []
    if percent_off != 100:
        mismatches.append(f'percent_off={percent_off!r} (expected 100)')
    if amount_off is not None:
        mismatches.append(f'amount_off={amount_off!r} (expected None)')
    if duration != 'repeating':
        mismatches.append(f'duration={duration!r} (expected "repeating")')
    if duration_in_months != spec.duration_in_months:
        mismatches.append(f'duration_in_months={duration_in_months!r} (expected {spec.duration_in_months})')
    if valid is not True:
        mismatches.append(f'valid={valid!r} (expected True)')
    if products is None or list(products) != [OMI_PRO_PRODUCT_ID]:
        mismatches.append(f'applies_to.products={products!r} (expected [{OMI_PRO_PRODUCT_ID!r}])')
    if mismatches:
        raise ValueError(f'Existing Stripe coupon {spec.id} mismatches contract: ' + '; '.join(mismatches))


def _is_not_found(error: Exception) -> bool:
    code = getattr(error, 'code', None)
    http_status = getattr(error, 'http_status', None)
    return code == 'resource_missing' or http_status == 404


def provision_coupons(
    *,
    apply: bool = False,
    confirm_annual_checkout_gated: bool = False,
    specs: Sequence[CouponSpec] = COUPON_SPECS,
    stripe_module: Any = None,
) -> list[dict[str, Any]]:
    """Plan (dry-run) or idempotently create the 3 replacement Stripe coupons."""
    validate_specs_against_backend(specs)
    results: list[dict[str, Any]] = []
    if not apply:
        for spec in specs:
            results.append({'id': spec.id, 'action': 'dry_run', 'params': spec.to_stripe_create_params()})
        return results

    if not confirm_annual_checkout_gated:
        raise ValueError(
            'Refusing --apply without --confirm-annual-checkout-gated: Omi Pro monthly and annual prices '
            'share prod_Uu6nrHIKWnnTWL, so SCA-9635 (gating annual hosted Checkout allow_promotion_codes) '
            'must be verified serving before provisioning and distributing codes on these 100%-off coupons.'
        )

    if stripe_module is None:
        import stripe as _stripe

        api_key = (os.environ.get('STRIPE_API_KEY') or '').strip()
        if not api_key:
            raise ValueError('STRIPE_API_KEY must be set when running with --apply')
        _stripe.api_key = api_key
        stripe_module = _stripe

    for spec in specs:
        params = spec.to_stripe_create_params()
        try:
            existing = stripe_module.Coupon.retrieve(spec.id, expand=['applies_to'])
        except Exception as error:
            if not _is_not_found(error):
                raise
            stripe_module.Coupon.create(**params, idempotency_key=f'sca-9585-create-{spec.id}')
            results.append({'id': spec.id, 'action': 'created', 'params': params})
            continue
        verify_existing_coupon(existing, spec)
        results.append({'id': spec.id, 'action': 'exists_ok', 'params': params})
    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='Idempotently provision the 3 multi-currency 100%-off repeating Omi Pro coupons (SCA-9585).'
    )
    parser.add_argument(
        '--apply',
        action='store_true',
        help='Execute live Stripe Coupon retrieve/create calls using STRIPE_API_KEY (default is dry-run).',
    )
    parser.add_argument(
        '--confirm-annual-checkout-gated',
        action='store_true',
        help='Required with --apply: confirms SCA-9635 (annual hosted Checkout promo-code gate) is serving.',
    )
    args = parser.parse_args(argv)
    results = provision_coupons(apply=args.apply, confirm_annual_checkout_gated=args.confirm_annual_checkout_gated)
    print(json.dumps({'mode': 'apply' if args.apply else 'dry_run', 'coupons': results}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
