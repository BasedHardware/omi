"""Tests for promotion code support in checkout and upgrade endpoints."""

import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.unit.fixtures.subscription_mutation import subscription_locks  # noqa: F401

PAYMENT_SOURCE = Path(__file__).resolve().parents[2] / "routers" / "payment.py"
STRIPE_UTILS_SOURCE = Path(__file__).resolve().parents[2] / "utils" / "stripe.py"
_MISSING = object()


@pytest.fixture(scope="module", autouse=True)
def warm_real_payment_dependencies():
    # Keep immutable dependencies imported before per-test module snapshots.
    # Deleting/re-importing the entire Stripe/payment dependency graph inside
    # every call made otherwise hermetic tests exceed the CPU-time contract.
    import routers.payment  # noqa: F401
    import utils.stripe  # noqa: F401


@pytest.fixture(autouse=True)
def restore_module_stubs(warm_real_payment_dependencies):
    modules = dict(sys.modules)
    routers_module = modules.get("routers")
    router_payment = getattr(routers_module, "payment", _MISSING) if routers_module else _MISSING
    utils_module = modules.get("utils")
    utils_stripe = getattr(utils_module, "stripe", _MISSING) if utils_module else _MISSING
    stripe_module = modules.get("utils.stripe")
    stripe_module_state = dict(stripe_module.__dict__) if stripe_module is not None else None
    yield
    for module_name in tuple(sys.modules):
        if module_name not in modules:
            del sys.modules[module_name]
    sys.modules.update(modules)
    if routers_module:
        if router_payment is _MISSING:
            routers_module.__dict__.pop("payment", None)
        else:
            routers_module.payment = router_payment
    # Parent attributes and the original module's own namespace both need repair:
    # later files imported production utils.stripe during collection, so installing
    # MagicMocks on that shared object otherwise survives a sys.modules reset.
    if utils_module:
        if utils_stripe is _MISSING:
            utils_module.__dict__.pop("stripe", None)
        else:
            utils_module.stripe = utils_stripe
    if stripe_module is not None and stripe_module_state is not None:
        stripe_module.__dict__.clear()
        stripe_module.__dict__.update(stripe_module_state)


def _read_source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Source-level structural tests (fast, no import needed)
# ---------------------------------------------------------------------------


def test_checkout_request_model_accepts_promotion_code():
    source = _read_source(PAYMENT_SOURCE)
    assert 'class CreateCheckoutRequest(BaseModel):' in source
    assert 'promotion_code: Optional[str] = None' in source


def test_upgrade_request_model_accepts_promotion_code():
    source = _read_source(PAYMENT_SOURCE)
    assert 'class UpgradeSubscriptionRequest(BaseModel):' in source
    assert 'promotion_code: Optional[str] = None' in source


def test_checkout_validates_promo_before_reactivation():
    """Promo validation must happen before _try_reactivate_subscription."""
    source = _read_source(PAYMENT_SOURCE)
    endpoint_start = source.index("def create_checkout_session_endpoint")
    promo_in_checkout = source.index("PromotionCode.list", endpoint_start)
    reactivation_in_checkout = source.index("_try_reactivate_subscription", endpoint_start)
    assert promo_in_checkout < reactivation_in_checkout, "Promo validation must run before reactivation check"


def test_upgrade_uses_promotion_code_id_not_coupon():
    """Upgrade must use promotion_code ID (preserves restrictions) not coupon ID."""
    source = _read_source(PAYMENT_SOURCE)
    upgrade_start = source.index("def upgrade_subscription_endpoint")
    upgrade_section = source[upgrade_start:]
    assert "{'promotion_code': resolved_promo_id}" in upgrade_section
    assert "{'coupon':" not in upgrade_section


def test_upgrade_applies_promo_to_schedule_phases():
    """Same-plan interval changes must apply promo discount to the target phase (SCA-9621)."""
    source = _read_source(PAYMENT_SOURCE)
    upgrade_section = source[source.index("def upgrade_subscription_endpoint") :]
    after_create = upgrade_section[upgrade_section.index("SubscriptionSchedule.create") :]
    assert "resolved_promo_id=resolved_promo_id" in after_create


def test_checkout_helper_uses_discounts_when_promo_provided():
    source = _read_source(STRIPE_UTILS_SOURCE)
    assert "if promotion_code_id:" in source
    assert "session_params['discounts'] = [{'promotion_code': promotion_code_id}]" in source


def test_checkout_helper_allows_promo_codes_when_no_promo():
    source = _read_source(STRIPE_UTILS_SOURCE)
    assert "session_params['allow_promotion_codes'] = True" in source


def test_upgrade_catches_stripe_invalid_request_error():
    source = _read_source(PAYMENT_SOURCE)
    upgrade_start = source.index("def upgrade_subscription_endpoint")
    upgrade_section = source[upgrade_start:]
    assert "stripe.error.InvalidRequestError" in upgrade_section


@pytest.fixture
def checkout_stripe_utils():
    from utils import stripe as stripe_utils

    return stripe_utils


def _issuance(**overrides):
    metadata = {
        'attribution_schema': '1',
        'attribution_source': 'shopify_bundle_code',
        'shopify_shop': 'fixture-shop.myshopify.com',
        'shopify_order_id': 'gid://shopify/Order/12345',
        'bundle_order_line_item_id': 'gid://shopify/LineItem/67890',
        'bundle_redemption_role': 'unknown',
    }
    metadata.update(overrides)
    return metadata


@pytest.mark.parametrize('role', ['self', 'gift', 'unknown'])
def test_promotion_attribution_accepts_only_the_verified_issuer_contract(checkout_stripe_utils, role):
    promo = {
        'id': 'promo_fixture',
        'max_redemptions': 1,
        'metadata': _issuance(bundle_redemption_role=role),
        'client_order': 'ignored',
    }
    attribution = checkout_stripe_utils.promotion_code_attribution(promo)
    assert attribution == {**promo['metadata'], 'bundle_promotion_code_id': 'promo_fixture'}
    assert 'client_order' not in attribution


@pytest.mark.parametrize(
    'metadata',
    [
        {},
        _issuance(attribution_schema='2'),
        _issuance(attribution_source='client'),
        _issuance(shopify_shop='https://fixture-shop.myshopify.com'),
        _issuance(shopify_order_id='gid://shopify/Product/12345'),
        _issuance(bundle_order_line_item_id='not-an-id'),
        _issuance(bundle_redemption_role='self-ish'),
        _issuance(shopify_order_id=12345),
    ],
)
def test_missing_or_malformed_promotion_attribution_fails_open(checkout_stripe_utils, metadata):
    assert (
        checkout_stripe_utils.promotion_code_attribution(
            {'id': 'promo_fixture', 'max_redemptions': 1, 'metadata': metadata}
        )
        == {}
    )


@pytest.mark.parametrize('max_redemptions', [None, 0, 2, True, '1', 1.0])
def test_only_single_use_promotion_codes_can_carry_order_provenance(checkout_stripe_utils, max_redemptions):
    promo = {'id': 'promo_fixture', 'max_redemptions': max_redemptions, 'metadata': _issuance()}
    assert checkout_stripe_utils.promotion_code_attribution(promo) == {}


def test_coupon_never_supplies_or_conflicts_with_unique_code_attribution(checkout_stripe_utils):
    coupon_only = {'id': 'promo_fixture', 'max_redemptions': 1, 'metadata': {}, 'coupon': {'metadata': _issuance()}}
    assert checkout_stripe_utils.promotion_code_attribution(coupon_only) == {}

    conflict = {
        'id': 'promo_fixture',
        'max_redemptions': 1,
        'metadata': _issuance(),
        'coupon': {'metadata': _issuance(shopify_shop='other')},
    }
    assert checkout_stripe_utils.promotion_code_attribution(conflict) == {}

    matching = {
        'id': 'promo_fixture',
        'max_redemptions': 1,
        'metadata': _issuance(),
        'coupon': {'metadata': _issuance()},
    }
    assert checkout_stripe_utils.promotion_code_attribution(matching)['shopify_order_id'].endswith('/12345')

    shared_coupon = {
        'id': 'promo_fixture',
        'max_redemptions': 1,
        'metadata': _issuance(),
        'coupon': {'id': 'coupon_shared'},
    }
    assert (
        checkout_stripe_utils.promotion_code_attribution(shared_coupon)['bundle_promotion_code_id'] == 'promo_fixture'
    )


@pytest.mark.parametrize('nested', [False, True])
@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize(
    'coupon_metadata,accepted,legacy_accepted',
    [
        ({}, True, True),
        ({'unrelated': 'ignored'}, True, True),
        ({'attribution_schema': '1'}, True, False),
        ({'shopify_order_id': _issuance()['shopify_order_id'], 'bundle_redemption_role': 'unknown'}, True, False),
        ({'shopify_order_id': '99999'}, False, False),
        ({'attribution_schema': None}, False, False),
        ({'shopify_order_id': 12345}, False, False),
        ({'attribution_schema': ''}, False, False),
        (_issuance(), True, True),
        (_issuance(shopify_order_id='99999'), False, False),
        (_issuance(bundle_order_line_item_id=None), False, False),
        ({k: v for k, v in _issuance().items() if k != 'bundle_order_line_item_id'}, False, False),
    ],
)
def test_coupon_contract_only_vetoes_code_provenance(
    checkout_stripe_utils, monkeypatch, nested, enabled, coupon_metadata, accepted, legacy_accepted
):
    monkeypatch.setenv('CONVERSION_BUNDLE_ATTRIBUTION_ENABLED', 'on' if enabled else 'off')
    coupon = {'metadata': coupon_metadata}
    promo = {'id': 'promo_fixture', 'max_redemptions': 1, 'metadata': _issuance()}
    promo.update({'promotion': {'coupon': coupon}} if nested else {'coupon': coupon})
    expected = {**_issuance(), 'bundle_promotion_code_id': 'promo_fixture'}
    result = checkout_stripe_utils.promotion_code_attribution(promo)
    assert result == (expected if (accepted if enabled else legacy_accepted) else {})
    promo['metadata'] = {}
    assert checkout_stripe_utils.promotion_code_attribution(promo) == {}


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('line', [None, '', 123, 'invalid', '67890', 'gid://shopify/LineItem/67890', _MISSING])
def test_optional_line_is_an_order_level_contract(checkout_stripe_utils, monkeypatch, enabled, line):
    monkeypatch.setenv('CONVERSION_BUNDLE_ATTRIBUTION_ENABLED', 'on' if enabled else 'off')
    metadata = _issuance()
    metadata.pop('bundle_order_line_item_id')
    if line is not _MISSING:
        metadata['bundle_order_line_item_id'] = line
    promo = {'id': 'promo_fixture', 'max_redemptions': 1, 'metadata': metadata}
    result = checkout_stripe_utils.promotion_code_attribution(promo)
    accepted = line is _MISSING or line in ('67890', 'gid://shopify/LineItem/67890') or (line is None and not enabled)
    if not accepted:
        assert result == {}
        return
    expected = {k: v for k, v in metadata.items() if v is not None}
    assert result == {**expected, 'bundle_promotion_code_id': 'promo_fixture'}


@pytest.mark.parametrize('nested', [False, True])
def test_coupon_cannot_add_a_line_to_an_order_level_code(checkout_stripe_utils, nested):
    metadata = _issuance()
    metadata.pop('bundle_order_line_item_id')
    promo = {'id': 'promo_fixture', 'max_redemptions': 1, 'metadata': metadata}
    for coupon_metadata in (metadata, {'bundle_order_line_item_id': '67890'}, _issuance()):
        coupon = {'metadata': coupon_metadata}
        promo.update({'promotion': {'coupon': coupon}} if nested else {'coupon': coupon})
        result = checkout_stripe_utils.promotion_code_attribution(promo)
        assert bool(result) is (coupon_metadata == metadata)


@pytest.mark.parametrize('flag', [None, 'on', 'OFF', ' false ', '0', 'no'])
def test_bundle_flag_defaults_on_and_restores_legacy_numeric_equality(checkout_stripe_utils, monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv('CONVERSION_BUNDLE_ATTRIBUTION_ENABLED', raising=False)
    else:
        monkeypatch.setenv('CONVERSION_BUNDLE_ATTRIBUTION_ENABLED', flag)
    promo = {'id': 'promo_fixture', 'max_redemptions': 1.0, 'metadata': _issuance()}
    result = checkout_stripe_utils.promotion_code_attribution(promo)
    assert bool(result) is (flag not in (None, 'on'))


def test_multiple_codes_may_share_one_verified_order(checkout_stripe_utils):
    first = checkout_stripe_utils.promotion_code_attribution(
        {'id': 'promo_one', 'max_redemptions': 1, 'metadata': _issuance()}
    )
    second = checkout_stripe_utils.promotion_code_attribution(
        {'id': 'promo_two', 'max_redemptions': 1, 'metadata': _issuance()}
    )
    assert first['shopify_order_id'] == second['shopify_order_id']
    assert first['bundle_promotion_code_id'] != second['bundle_promotion_code_id']


@pytest.mark.parametrize('line', [None, '67890', 'invalid'])
def test_session_and_subscription_receive_identical_provenance_without_overriding_auth(checkout_stripe_utils, line):
    issuance = {k: v for k, v in _issuance().items() if k != 'bundle_order_line_item_id'}
    if line is not None:
        issuance['bundle_order_line_item_id'] = line
    attribution = checkout_stripe_utils.promotion_code_attribution(
        {'id': 'promo_fixture', 'max_redemptions': 1, 'metadata': issuance}
    )
    assert attribution == ({} if line == 'invalid' else {**issuance, 'bundle_promotion_code_id': 'promo_fixture'})
    captured = {}
    checkout_stripe_utils.base_url = 'https://api.example/'
    with (
        patch.object(checkout_stripe_utils.stripe.Price, 'retrieve', return_value=SimpleNamespace(currency='usd')),
        patch.object(
            checkout_stripe_utils.stripe.checkout.Session,
            'create',
            side_effect=lambda **kwargs: captured.update(kwargs) or SimpleNamespace(id='cs_fixture'),
        ),
    ):
        checkout_stripe_utils.create_subscription_checkout_session(
            'authenticated_uid',
            'price_fixture',
            idempotency_key='fixture',
            customer_id='cus_fixture',
            promotion_code_id='promo_fixture',
            trial_period_days=7,
            promotion_attribution={**attribution, 'uid': 'forged', 'sub_type': 'forged', 'raw_order': 'forged'},
        )

    expected = {**attribution, 'uid': 'authenticated_uid', 'sub_type': 'unlimited'}
    assert captured['metadata'] == expected
    assert captured['subscription_data']['metadata'] == expected
    assert captured['subscription_data']['trial_period_days'] == 7
    assert captured['discounts'] == [{'promotion_code': 'promo_fixture'}]
    assert captured['customer'] == 'cus_fixture'
    assert 'raw_order' not in captured['metadata']


# Function scope keeps router stub installation inside the restoration fixture.
@pytest.fixture
def payment_router(subscription_locks):
    return _setup_payment_module(include_client=False)


def test_upgrade_rejects_subscription_pending_cancellation(payment_router):
    router = payment_router
    current_subscription = SimpleNamespace(stripe_subscription_id="sub_pending", plan="paid")
    router.users_db.get_user_subscription.return_value = current_subscription

    stripe_subscription = MagicMock()
    stripe_subscription.to_dict.return_value = {
        "id": "sub_pending",
        "status": "active",
        "cancel_at_period_end": True,
        "current_period_end": 2_000_000_000,
        "items": {"data": [{"id": "si_1", "price": {"id": "price_current"}}]},
    }

    with patch.object(router, "_validate_price_id"), patch.object(
        router.is_paid_plan, "__call__", return_value=True
    ), patch.object(router.stripe.Subscription, "retrieve", return_value=stripe_subscription):
        with pytest.raises(router.HTTPException) as exc_info:
            router.upgrade_subscription_endpoint(router.UpgradeSubscriptionRequest(price_id="price_target"), uid="u1")

    assert exc_info.value.status_code == 409
    assert "after the current subscription ends" in exc_info.value.detail


def test_upgrade_releases_attached_schedule_before_change():
    """A subscription already attached to a schedule must be released before
    Subscription.modify() / SubscriptionSchedule.create(), otherwise Stripe
    rejects the change ("cannot migrate a subscription already attached to a
    schedule") and the user can never switch plans."""
    source = _read_source(PAYMENT_SOURCE)
    assert "def _release_attached_schedules" in source
    upgrade_section = source[source.index("def upgrade_subscription_endpoint") :]
    assert "_release_attached_schedules(stripe_sub)" in upgrade_section
    release_pos = upgrade_section.index("_release_attached_schedules(stripe_sub)")
    assert release_pos < upgrade_section.index("stripe.Subscription.modify"), "release must precede modify"
    assert release_pos < upgrade_section.index("SubscriptionSchedule.create"), "release must precede schedule create"


def test_reactivate_falls_back_to_stripe_when_local_subscription_is_stale():
    """A pending-cancellation subscription found from Stripe must still reactivate.

    When the local Firestore row is missing/stale (no stripe_subscription_id),
    _try_reactivate_subscription must fall back to Stripe as source of truth and
    clear cancel_at_period_end instead of dropping into a fresh-checkout flow.
    """
    router = _setup_payment_module(include_client=False)

    # Local row is stale: no stripe_subscription_id.
    router.users_db.get_user_subscription.return_value = SimpleNamespace(
        plan="basic", status="active", stripe_subscription_id=None
    )
    # Stripe is the recovery source of truth: it holds the pending-cancellation sub.
    stripe_found = MagicMock()
    stripe_found.stripe_subscription_id = "sub_from_stripe"
    stripe_found.plan = "pro"
    stripe_found.status = "active"
    stripe_found.current_price_id = "price_same"
    stripe_found.cancel_at_period_end = True
    stripe_found.model_dump.return_value = {"stripe_subscription_id": "sub_from_stripe"}
    router.find_active_paid_subscription_for_user.return_value = stripe_found

    stripe_subscription = MagicMock()
    stripe_subscription.to_dict.return_value = {
        "id": "sub_from_stripe",
        "status": "active",
        "cancel_at_period_end": True,
        "current_period_end": 2_000_000_000,
        "items": {"data": [{"id": "si_1", "price": {"id": "price_same"}}]},
    }

    with patch.object(router.stripe.Subscription, "retrieve", return_value=stripe_subscription), patch.object(
        router.stripe.Subscription, "modify", return_value={"status": "active", "cancel_at_period_end": False}
    ) as mock_modify:
        result = router._try_reactivate_subscription("u1", "price_same")

    assert result is not None
    assert result["status"] == "reactivated"
    # The Stripe-side subscription must be reactivated, not a new checkout created.
    mock_modify.assert_called_once_with("sub_from_stripe", cancel_at_period_end=False)
    router.set_credits_invalidation_signal.assert_called_once_with("u1")
    router.record_fallback.assert_called_once_with(
        component="other",
        from_mode="firestore_subscription",
        to_mode="stripe_subscription",
        reason="local_heal",
        outcome="recovered",
        log=router.logger,
    )


def test_reactivate_resumes_a_cancelled_free_trial(payment_router):
    """Resubscribe during a free trial that is set to cancel clears the cancellation.

    Stripe reports such a subscription as trialing, not active. It used to fall through to the
    409 "You already have a subscription", so a reader who cancelled in the trial could not undo it.
    """
    router = payment_router
    router.users_db.get_user_subscription.return_value = SimpleNamespace(stripe_subscription_id="sub_trial")
    router.users_db.set_stripe_renewal_state.return_value = True
    stripe_subscription = MagicMock()
    stripe_subscription.to_dict.return_value = {
        "id": "sub_trial",
        "status": "trialing",
        "cancel_at_period_end": True,
        "current_period_end": 2_000_000_000,
        "items": {"data": [{"id": "si_1", "price": {"id": "price_same"}}]},
    }

    with patch.object(router.stripe.Subscription, "retrieve", return_value=stripe_subscription), patch.object(
        router.stripe.Subscription, "modify", return_value={"status": "trialing", "cancel_at_period_end": False}
    ) as mock_modify:
        result = router._try_reactivate_subscription("u1", "price_same")

    assert result is not None and result["status"] == "reactivated"
    assert result["next_billing_date"] == 2_000_000_000
    mock_modify.assert_called_once_with("sub_trial", cancel_at_period_end=False)
    router.users_db.set_stripe_renewal_state.assert_called_once_with("u1", "sub_trial", cancel_at_period_end=False)


def test_reactivate_refuses_when_stripe_does_not_confirm_the_trial_resumed(payment_router):
    router = payment_router
    router.users_db.get_user_subscription.return_value = SimpleNamespace(stripe_subscription_id="sub_trial")
    stripe_subscription = MagicMock()
    stripe_subscription.to_dict.return_value = {
        "id": "sub_trial",
        "status": "trialing",
        "cancel_at_period_end": True,
        "current_period_end": 2_000_000_000,
        "items": {"data": [{"id": "si_1", "price": {"id": "price_same"}}]},
    }

    with patch.object(router.stripe.Subscription, "retrieve", return_value=stripe_subscription), patch.object(
        router.stripe.Subscription, "modify", return_value={"status": "canceled", "cancel_at_period_end": False}
    ):
        with pytest.raises(router.HTTPException) as error:
            router._try_reactivate_subscription("u1", "price_same")

    assert error.value.status_code == 503
    router.users_db.set_stripe_renewal_state.assert_not_called()


def test_reactivate_records_exhausted_recovery_when_stripe_has_no_subscription(payment_router):
    router = payment_router
    router.users_db.get_user_subscription.return_value = SimpleNamespace(stripe_subscription_id=None)
    router.find_active_paid_subscription_for_user.return_value = None

    assert router._try_reactivate_subscription("u1", "price_same") is None
    router.record_fallback.assert_called_once_with(
        component="other",
        from_mode="firestore_subscription",
        to_mode="stripe_subscription",
        reason="local_heal",
        outcome="exhausted",
        log=router.logger,
    )


def test_checkout_catches_stripe_invalid_request_error():
    source = _read_source(PAYMENT_SOURCE)
    checkout_start = source.index("def create_checkout_session_endpoint")
    checkout_section = source[checkout_start : source.index("def upgrade_subscription_endpoint")]
    assert "stripe.error.InvalidRequestError" in checkout_section


# ---------------------------------------------------------------------------
# Behavioral tests (import and call endpoints via mocked dependencies)
# ---------------------------------------------------------------------------


def _setup_payment_module(include_client: bool = True) -> Any:
    """Import payment router with all heavy deps mocked."""
    # Mock heavy modules before importing
    for mod_name in [
        "database._client",
        "database.redis_db",
        "database.locked_content",
        "database.users",
        "database.conversations",
        "database.memories",
        "database.action_items",
        "database",
        "utils.fair_use",
        "utils.notifications",
        "utils.subscription",
        "utils.stripe",
        "utils.apps",
        "utils.other.endpoints",
        "utils.other",
        "utils.overage",
        "utils.executors",
        "utils.log_sanitizer",
        "models.users",
    ]:
        if mod_name not in sys.modules:
            sys.modules[mod_name] = types.ModuleType(mod_name)

    # Provide required names in mocked modules
    db_mod = sys.modules["database"]
    db_mod.__path__ = [str(PAYMENT_SOURCE.parents[1] / "database")]
    db_mod.users = MagicMock()
    db_mod.conversations = MagicMock()
    db_mod.memories = MagicMock()
    db_mod.action_items = MagicMock()

    redis_mod = sys.modules["database.redis_db"]
    redis_mod.claim_payment_recovery_notification = MagicMock()
    redis_mod.claim_trial_ending_notification = MagicMock()
    redis_mod.delete_user_paid_app = MagicMock()
    redis_mod.release_payment_recovery_notification = MagicMock()
    redis_mod.release_trial_ending_notification = MagicMock()
    redis_mod.set_credits_invalidation_signal = MagicMock()

    locked_content_mod = sys.modules["database.locked_content"]
    locked_content_mod.has_recoverable_locked_content = MagicMock(return_value=False)

    fair_use_mod = sys.modules["utils.fair_use"]
    fair_use_mod.clear_fair_use_on_upgrade = MagicMock()

    notif_mod = sys.modules["utils.notifications"]
    notif_mod.send_notification = MagicMock()
    notif_mod.send_subscription_paid_personalized_notification = MagicMock()

    sub_mod = sys.modules["utils.subscription"]
    sub_mod.can_user_make_payment = MagicMock(return_value=(True, None))
    # Checkout's new-buyer single-plan guard is a no-op here: these tests are
    # about promotion codes, and `price_123` is not a real plan price.
    sub_mod.new_buyer_single_plan_violation = MagicMock(return_value=None)
    sub_mod.get_basic_plan_limits = MagicMock()
    sub_mod.get_paid_plan_definitions = MagicMock()
    sub_mod.get_plan_type_from_price_id = MagicMock()
    sub_mod.is_purchasable_price_id = MagicMock(return_value=True)
    sub_mod.get_plan_limits = MagicMock()
    sub_mod.is_paid_plan = MagicMock(return_value=True)
    sub_mod.filter_plans_for_user = MagicMock()
    sub_mod.should_show_new_plans = MagicMock()
    sub_mod.adapt_plans_for_legacy_client = MagicMock()
    sub_mod.find_active_paid_subscription_for_user = MagicMock()
    sub_mod.price_ids_match_plan_and_interval = MagicMock(return_value=True)
    sub_mod.desktop_to_consumer_plan_change_error = MagicMock(return_value=None)
    sub_mod.retired_plan_change_error = MagicMock(return_value=None)

    fallback_mod = types.ModuleType("utils.observability.fallback")
    fallback_mod.record_fallback = MagicMock()
    sys.modules["utils.observability.fallback"] = fallback_mod

    # Preload the sibling so importing the ledger does not execute
    # utils.observability against the incomplete fallback stub.
    billing_ledger_mod = types.ModuleType("utils.observability.billing_ledger")
    billing_ledger_mod.record_outcome = MagicMock()
    sys.modules["utils.observability.billing_ledger"] = billing_ledger_mod

    subscription_events_mod = types.ModuleType("utils.observability.subscription_events")
    subscription_events_mod.record_subscription_event = MagicMock()
    sys.modules["utils.observability.subscription_events"] = subscription_events_mod

    # The webhook seam imports this sibling; preload it so the parent package
    # is not executed against the incomplete fallback stub above.
    renewal_observations_mod = types.ModuleType("utils.observability.renewal_observations")
    renewal_observations_mod.observe_verified_event = AsyncMock()
    sys.modules["utils.observability.renewal_observations"] = renewal_observations_mod

    stripe_utils_mod = sys.modules["utils.stripe"]
    stripe_utils_mod.base_url = "http://test/"
    stripe_utils_mod.TERMINAL_SUBSCRIPTION_STATUSES = frozenset({'canceled', 'incomplete_expired'})
    stripe_utils_mod.create_subscription_checkout_session = MagicMock()
    stripe_utils_mod.promotion_code_attribution = MagicMock(return_value={})
    stripe_utils_mod.checkout_promotion_code_ids = MagicMock(return_value=[])
    stripe_utils_mod.merge_promotion_attribution = MagicMock(side_effect=lambda metadata, attribution: metadata)
    stripe_utils_mod.create_connect_account = MagicMock()
    stripe_utils_mod.refresh_connect_account_link = MagicMock()
    stripe_utils_mod.is_onboarding_complete = MagicMock()

    apps_mod = sys.modules["utils.apps"]
    apps_mod.find_app_subscription = MagicMock()
    apps_mod.get_is_user_paid_app = MagicMock()
    apps_mod.paid_app = MagicMock()
    apps_mod.set_user_app_sub_customer_id = MagicMock()

    endpoints_mod = sys.modules["utils.other.endpoints"]
    endpoints_mod.get_current_user_uid = lambda: "test-uid"
    endpoints_mod.get_current_user_uid_no_byok_validation = lambda: "test-uid"

    overage_mod = sys.modules["utils.overage"]
    overage_mod.OVERAGE_EXPLAINER_TITLE = ""
    overage_mod.PROVIDER_REFERENCE_RATES = {}
    overage_mod.build_explainer_text = MagicMock()
    overage_mod.get_user_overage = MagicMock()
    overage_mod.is_overage_plan = MagicMock()

    exec_mod = sys.modules["utils.executors"]
    exec_mod.db_executor = MagicMock()
    exec_mod.stripe_executor = MagicMock()
    exec_mod.run_blocking = MagicMock()

    sanitizer_mod = sys.modules["utils.log_sanitizer"]
    sanitizer_mod.sanitize = lambda x: x

    models_mod = sys.modules["models.users"]
    models_mod.PlanType = MagicMock()
    models_mod.Subscription = MagicMock()
    models_mod.SubscriptionStatus = MagicMock()
    models_mod.PlanLimits = MagicMock()
    models_mod.PaymentIssue = MagicMock()

    users_db_mod = sys.modules["database.users"]
    users_db_mod.get_stripe_connect_account_id = MagicMock()
    users_db_mod.get_user_profile = MagicMock(return_value={})
    users_db_mod.set_stripe_connect_account_id = MagicMock()
    users_db_mod.set_paypal_payment_details = MagicMock()
    users_db_mod.get_default_payment_method = MagicMock()
    users_db_mod.set_default_payment_method = MagicMock()
    users_db_mod.get_paypal_payment_details = MagicMock()

    # Force re-import of payment router
    if "routers.payment" in sys.modules:
        del sys.modules["routers.payment"]
    routers_module = sys.modules.get("routers")
    if routers_module:
        routers_module.__dict__.pop("payment", None)

    from routers import payment as payment_router

    payment_router.redemptions_db = MagicMock()
    payment_router.redemptions_db.get.return_value = None

    if not include_client:
        return payment_router

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(payment_router.router)
    app.dependency_overrides[payment_router.auth.get_current_user_uid] = lambda: "test-uid"
    app.dependency_overrides[payment_router.auth.get_current_user_uid_no_byok_validation] = lambda: "test-uid"

    return TestClient(app), payment_router


# --- Checkout endpoint tests ---


def test_checkout_invalid_promo_returns_400():
    """Invalid promo code returns 400 and does not create a session."""
    client, router = _setup_payment_module()

    with patch.object(router.stripe, "PromotionCode") as mock_promo:
        mock_promo.list.return_value = MagicMock(data=[])
        response = client.post("/v1/payments/checkout-session", json={"price_id": "price_123", "promotion_code": "BAD"})

    assert response.status_code == 400
    assert "Invalid or expired" in response.json()["detail"]
    router.stripe_utils.create_subscription_checkout_session.assert_not_called()


def test_checkout_valid_promo_passes_id_to_session():
    """Valid promo code resolves ID and passes it to create_subscription_checkout_session."""
    client, router = _setup_payment_module()

    mock_promo_obj = MagicMock()
    mock_promo_obj.id = "promo_abc123"
    mock_session = MagicMock()
    mock_session.url = "https://checkout.stripe.com/test"
    mock_session.id = "cs_test_123"

    with patch.object(router.stripe, "PromotionCode") as mock_promo:
        mock_promo.list.return_value = MagicMock(data=[mock_promo_obj])
        router.stripe_utils.create_subscription_checkout_session.return_value = mock_session
        router.subscription_utils.can_user_make_payment.return_value = (True, None)
        router.users_db.get_stripe_customer_id.return_value = None

        with patch.object(router, "_try_reactivate_subscription", return_value=None):
            response = client.post(
                "/v1/payments/checkout-session", json={"price_id": "price_123", "promotion_code": "WELCOME50"}
            )

    assert response.status_code == 200
    assert response.json() == {"url": "https://checkout.stripe.com/test", "session_id": "cs_test_123"}
    call_kwargs = router.stripe_utils.create_subscription_checkout_session.call_args
    assert call_kwargs[1].get("promotion_code_id") == "promo_abc123" or (
        len(call_kwargs[0]) > 4 and call_kwargs[0][4] == "promo_abc123"
    )


def test_checkout_refuses_a_code_omi_already_redeemed():
    """A code with a redemption claim stays used even if its Stripe deactivation failed."""
    client, router = _setup_payment_module()
    router.redemptions_db.get.return_value = {'uid': 'other-uid', 'subscription_id': 'sub_other'}

    with patch.object(router.stripe, "PromotionCode") as mock_promo:
        mock_promo.list.return_value = MagicMock(data=[MagicMock(id="promo_abc123")])
        router.subscription_utils.can_user_make_payment.return_value = (True, None)
        router.stripe_utils.create_subscription_checkout_session.reset_mock()
        with patch.object(router, "_try_reactivate_subscription", return_value=None) as reactivate:
            response = client.post(
                "/v1/payments/checkout-session", json={"price_id": "price_123", "promotion_code": "WELCOME50"}
            )

    assert response.status_code == 409
    assert response.json()["detail"] == "This code has already been used."
    router.redemptions_db.get.assert_called_once_with("promo_abc123")
    reactivate.assert_not_called()
    router.stripe_utils.create_subscription_checkout_session.assert_not_called()


def test_native_preapplied_code_uses_server_provenance_and_ignores_forged_client_fields():
    client, router = _setup_payment_module()
    promo = MagicMock(id='promo_abc123')
    attribution = {'shopify_order_id': '12345', 'bundle_promotion_code_id': 'promo_abc123'}
    mock_session = MagicMock(url='https://checkout.stripe.com/test', id='cs_test_123')

    with patch.object(router.stripe, 'PromotionCode') as mock_promo:
        mock_promo.list.return_value = MagicMock(data=[promo])
        router.stripe_utils.promotion_code_attribution.return_value = attribution
        router.stripe_utils.create_subscription_checkout_session.return_value = mock_session
        with patch.object(router, '_try_reactivate_subscription', return_value=None):
            response = client.post(
                '/v1/payments/checkout-session',
                json={
                    'price_id': 'price_123',
                    'promotion_code': 'BUNDLE-CODE',
                    'shopify_order_id': 'client-forged',
                    'metadata': {'shopify_order_id': 'client-forged'},
                },
            )

    assert response.status_code == 200
    mock_promo.list.assert_called_once_with(code='BUNDLE-CODE', active=True, limit=1, expand=['data.coupon'])
    router.stripe_utils.promotion_code_attribution.assert_called_once_with(promo)
    call_kwargs = router.stripe_utils.create_subscription_checkout_session.call_args.kwargs
    assert call_kwargs['promotion_code_id'] == 'promo_abc123'
    assert call_kwargs['promotion_attribution'] == attribution
    assert call_kwargs['promotion_attribution']['shopify_order_id'] == '12345'


def test_checkout_no_promo_omits_promo_id():
    """No promo code passes None as promotion_code_id."""
    client, router = _setup_payment_module()

    mock_session = MagicMock()
    mock_session.url = "https://checkout.stripe.com/test"
    mock_session.id = "cs_test_456"
    router.stripe_utils.create_subscription_checkout_session.return_value = mock_session
    router.subscription_utils.can_user_make_payment.return_value = (True, None)
    router.users_db.get_stripe_customer_id.return_value = None

    with patch.object(router, "_try_reactivate_subscription", return_value=None):
        response = client.post("/v1/payments/checkout-session", json={"price_id": "price_123"})

    assert response.status_code == 200
    assert response.json() == {"url": "https://checkout.stripe.com/test", "session_id": "cs_test_456"}
    call_kwargs = router.stripe_utils.create_subscription_checkout_session.call_args
    assert call_kwargs[1].get("promotion_code_id") is None


def test_checkout_response_model_rejects_malformed_success_payloads():
    """Checkout success must be either a full session or a full reactivation response."""
    client, router = _setup_payment_module()

    router.PaymentCheckoutSessionResponse.model_validate(
        {"url": "https://checkout.stripe.com/test", "session_id": "cs"}
    )
    router.PaymentCheckoutSessionResponse.model_validate(
        {"status": "reactivated", "message": "Reactivated", "next_billing_date": 123}
    )

    with pytest.raises(ValueError):
        router.PaymentCheckoutSessionResponse.model_validate({"url": "https://checkout.stripe.com/test"})
    with pytest.raises(ValueError):
        router.PaymentCheckoutSessionResponse.model_validate({"status": "reactivated", "message": "missing date"})


# --- _release_attached_schedules helper ---


def test_release_attached_schedules_releases_only_matching_active():
    """Releases active/not_started schedules attached to THIS subscription;
    skips completed schedules and schedules for other subscriptions."""
    router = _setup_payment_module(include_client=False)

    sched_match = MagicMock(id="ss_active", status="active", subscription="sub_1")
    sched_not_started = MagicMock(id="ss_pending", status="not_started", subscription="sub_1")
    sched_other_sub = MagicMock(id="ss_other", status="active", subscription="sub_OTHER")
    sched_completed = MagicMock(id="ss_done", status="completed", subscription="sub_1")

    with patch.object(router.stripe, "SubscriptionSchedule") as mock_ss:
        mock_ss.list.return_value = MagicMock(data=[sched_match, sched_not_started, sched_other_sub, sched_completed])
        router._release_attached_schedules({"id": "sub_1", "customer": "cus_1"})

    mock_ss.list.assert_called_once_with(customer="cus_1", limit=10)
    released = {c.args[0] for c in mock_ss.release.call_args_list}
    assert released == {"ss_active", "ss_pending"}


def test_release_attached_schedules_noop_without_customer():
    """No customer/sub id -> no Stripe calls (defensive)."""
    router = _setup_payment_module(include_client=False)
    with patch.object(router.stripe, "SubscriptionSchedule") as mock_ss:
        router._release_attached_schedules({"id": "sub_1"})  # missing customer
        router._release_attached_schedules({"customer": "cus_1"})  # missing id
    mock_ss.list.assert_not_called()


def test_release_attached_schedules_swallows_list_errors():
    """A Stripe failure while listing schedules must not break the upgrade."""
    router = _setup_payment_module(include_client=False)
    with patch.object(router.stripe, "SubscriptionSchedule") as mock_ss:
        mock_ss.list.side_effect = Exception("stripe down")
        # Should not raise
        router._release_attached_schedules({"id": "sub_1", "customer": "cus_1"})
    mock_ss.release.assert_not_called()
