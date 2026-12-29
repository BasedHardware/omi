"""Payments surface: plan catalog serving, checkout/upgrade/cancel, Stripe
webhooks and Connect onboarding, PayPal details, and the customer portal.

Prices come only from the generated plan catalog -- current Stripe amounts are
import-blocked and must never be published or rebound from a code-change
workflow -- and webhook handlers answer replays, so mutations stay idempotent
under event re-delivery (.github/agent-docs/plan-source-of-truth.md,
backend/docs/checkout-admission.md).
"""

from config.plan_catalog import configured_ladder_prices, validate_ladder_price
from database.fsr_read_cache import fresh_reader, fresh_reads
import database.play_subscriptions as play_subscriptions_db
from database import stripe_checkout
from utils import new_owner_offer, play_stripe_guard
from utils.observability import checkout as checkout_metrics
from utils.billing_reads import billing_read_budget, read_billing_db, read_billing_stripe, run_billing_read, stripe_read
from config import prepaid_code_redeem as prepaid_code_config
from config import play_billing as play_billing_config
from config import prepaid_year
from config.subscription_promo import promo_subscription_payload
from utils import late_subscription_event
import functools
import os
from datetime import datetime, timezone

from fastapi import BackgroundTasks, Request, Response, Header, HTTPException, APIRouter, Depends, Query
from google.api_core.exceptions import NotFound as FirestoreNotFound
import stripe
from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing import Callable, List, Mapping, Optional
import uuid
import time
from urllib.parse import urljoin

from database import (
    apps as apps_db,
    notifications as notification_db,
    users as users_db,
    conversations as conversations_db,
    memories as memories_db,
    action_items as action_items_db,
    promotion_redemptions as redemptions_db,
)
from database.locked_content import has_recoverable_locked_content
from database.redis_db import claim_payment_recovery_notification, set_credits_invalidation_signal
from database.redis_db import claim_trial_ending_notification
from database import cloud_admission_grace
from database import trial_decline_deferred_push as trial_decline_store
from database import auto_monthly as auto_monthly_store
from config.plan_catalog import _paid_period_still_open, plan_uses_overage
from utils.subscription_state_machine import (
    project_subscription,
    preserves_current_paid_subscription,
    ResolvedStripeEvent,
    SUBSCRIPTION_EVENTS,
    transition,
    schedule_transition,
)
from utils.billing_currency import (
    BillingCurrencyUnavailable,
    management_binding,
    price_for_currency,
    subscription_currency,
)
from utils.storefront_copy import format_money
from utils.stripe_uid_heal import handover_enabled, stripe_binding_guard
from utils.billing_flags import (
    creator_app_subscription_isolation_enabled,
    payment_recovery_notification_enabled,
    stripe_dunning_grace_source,
    trial_decline_push_mode,
    webhook_ledger_enabled,
)
from utils.stripe_webhook_ledger import dispatch_with_ledger, RetryableBillingSkip
from config.stt_cap_dispatch import any_execution_admission_enabled as funded_processing_enabled
from utils.fair_use import clear_fair_use_on_upgrade
from utils.notifications import send_subscription_paid_personalized_notification
from utils.notification_dispatch import (
    NotificationIntent,
    NotificationKind,
    dispatch_notification,
    dispatch_notification_async,
)
from utils import billing_recovery
from utils import cancel_grace, cancel_grace_reads
from utils import stripe_dunning_grace, stripe_handover_retry, stripe_subscription_replacement
from utils import payment_recovery_push
from utils import local_currency
from utils import subscription_schedule_discounts as schedule_discounts
from utils import trial_reminder
from models.stripe_subscription_write import HANDOVER_FIELD, StripeHandover, StripeSubscriptionWrite
from models.users import PlanType, Subscription, SubscriptionStatus, PlanLimits
from utils.subscription import (
    get_basic_plan_limits,
    get_paid_plan_definitions,
    get_plan_type_from_price_id,
    is_purchasable_price_id,
    get_plan_limits,
    is_paid_plan,
    filter_plans_for_user,
    desktop_to_consumer_plan_change_error,
    should_show_new_plans,
    adapt_plans_for_legacy_client,
    find_active_paid_subscription_for_user,
    price_ids_match_plan_and_interval,
)
from utils.observability.fallback import record_fallback
from utils.observability.subscription_events import record_subscription_event
from utils.observability.renewal_observations import observe_verified_event
from database.users import (
    get_stripe_connect_account_id,
    set_stripe_connect_account_id,
    set_paypal_payment_details,
    get_default_payment_method,
    set_default_payment_method,
    get_paypal_payment_details,
    get_user_profile,
)
from utils import stripe as stripe_utils
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.apps import find_app_subscription, paid_app, set_user_app_sub_customer_id
from utils.other import endpoints as auth
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.background import BackgroundTask

from utils.stripe import base_url, create_connect_account, refresh_connect_account_link, is_onboarding_complete
from utils import subscription as subscription_utils
from utils.overage import (
    OVERAGE_EXPLAINER_TITLE,
    PROVIDER_REFERENCE_RATES,
    build_explainer_text,
    get_user_overage,
)
from utils.executors import db_executor, stripe_executor, run_blocking, start_background_task
from utils.log_sanitizer import sanitize
from utils import monthly_coupon, monthly_switch, subscription_mutation, yearly_switch, yearly_switch_price_test
from utils import auto_monthly_runner
from utils import omi_flags
from utils import onboarding_paywall_tests as paywall_tests
from utils import superwall_revenue
import os
import logging

logger = logging.getLogger(__name__)

router = APIRouter()


async def _deletion_webhook_blocks_entitlement(uid: str, subscription_id: str | None) -> bool:
    """Keep late Stripe deliveries from reopening a fenced account."""
    try:
        blocked = await run_blocking(db_executor, account_deletion_blocks_user_work, uid)
    except Exception as error:
        logger.error('Stripe webhook deletion authority unavailable: %s', type(error).__name__)
        raise HTTPException(503, 'Account deletion status is temporarily unavailable') from error
    if not blocked:
        return False
    if subscription_id:
        try:
            await run_blocking(stripe_executor, stripe_utils.cancel_subscription_for_account_deletion, subscription_id)
        except Exception as error:
            logger.error('Stripe webhook could not cancel a deletion-fenced subscription: %s', type(error).__name__)
            raise HTTPException(503, 'Subscription cancellation must be retried') from error
    return True


PREPAID_PLAN_DETAIL = (
    "Your prepaid plan ends on its own and nothing will be charged. It can't be changed until it ends."
)


def _stripe_client_error_detail(e: stripe.error.StripeError, fallback: str) -> str:
    """User-safe detail for a Stripe error HTTP response.

    Only a card error's message is written for end users. stripe-python's `user_message`
    is the raw message for every error type, so for any other error it can carry
    account/customer/subscription IDs; that detail belongs in server logs (via
    `sanitize()`), not the response body.
    """
    user_message = getattr(e, 'user_message', None)
    return user_message if isinstance(e, stripe.error.CardError) and user_message else fallback


class CreateCheckoutRequest(BaseModel):
    price_id: str = Field(..., min_length=1, max_length=255)
    promotion_code: Optional[str] = None
    # A free trial of this many days before the first charge. Honored only for a first-time
    # subscriber (no Stripe customer yet), so nobody chains trials by cancelling and re-subscribing.
    trial_days: Optional[int] = Field(None, ge=1, le=30)
    # The currency the app displayed for this price. Checkout refuses a different one.
    currency: Optional[str] = Field(None, pattern=r'^[A-Za-z]{3}$')
    # True: the app started this checkout from a Superwall paywall. False: from its own. Absent: older build.
    superwall_paywall: Optional[bool] = None


class UpgradeSubscriptionRequest(BaseModel):
    price_id: str = Field(..., min_length=1, max_length=255)
    promotion_code: Optional[str] = None
    # Omi Pro monthly to yearly, charged now: only the previewed amount at its proration_date (utils/yearly_switch.py).
    switch_now: bool = False
    proration_date: Optional[int] = None
    expected_amount_due: Optional[int] = None
    # The switch price test's first-year price (utils/yearly_switch_price_test.py); only with switch_now.
    first_year_offer: bool = False


class PaymentMutationResponse(BaseModel):
    status: str


class PaymentStatusMessageResponse(BaseModel):
    status: str
    message: str


class PaymentCheckoutSessionResponse(BaseModel):
    url: Optional[str] = None
    session_id: Optional[str] = None
    status: Optional[str] = None
    message: Optional[str] = None
    next_billing_date: Optional[int] = None

    @model_validator(mode='after')
    def validate_success_shape(self):
        if self.status == 'reactivated':
            if not self.message or self.next_billing_date is None:
                raise ValueError('reactivated checkout responses require message and next_billing_date')
            return self
        if not self.url or not self.session_id:
            raise ValueError('checkout session responses require url and session_id')
        return self


class PaymentSubscriptionResponse(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    plan: str = 'basic'
    status: str = 'active'
    stripe_subscription_id: Optional[str] = None
    current_period_start: Optional[int] = None
    current_period_end: Optional[int] = None
    cancel_at_period_end: bool = False
    current_price_id: Optional[str] = None
    features: List[str] = Field(default_factory=list)
    limits: PlanLimits = Field(default_factory=get_basic_plan_limits)
    deprecated: bool = False
    deprecation_message: Optional[str] = None


class AppSubscriptionDetails(BaseModel):
    id: Optional[str] = None
    status: Optional[str] = None
    current_period_end: Optional[int] = None
    cancel_at_period_end: Optional[bool] = None
    price_id: Optional[str] = None
    customer_id: Optional[str] = None


class AppSubscriptionResponse(BaseModel):
    subscription: Optional[AppSubscriptionDetails] = None
    has_cancellable_subscription: Optional[bool] = None


class AppSubscriptionCancelResponse(BaseModel):
    status: str
    message: str
    cancel_at_period_end: Optional[bool] = None
    current_period_end: Optional[int] = None


class PaymentUpgradeSubscriptionResponse(BaseModel):
    status: str
    message: str
    subscription: PaymentSubscriptionResponse
    days_remaining: int
    schedule_id: Optional[str] = None


class CustomerPortalSessionResponse(BaseModel):
    url: str


class StripeConnectAccountResponse(BaseModel):
    account_id: str
    url: str


class StripeOnboardingStatusResponse(BaseModel):
    onboarding_complete: bool


class StripeSupportedCountryResponse(BaseModel):
    id: str
    name: str


class PayPalPaymentDetailsResponse(BaseModel):
    email: str
    paypalme_url: str


class SavePayPalPaymentDetailsRequest(BaseModel):
    email: str
    paypalme_url: str


class PaymentMethodStatusResponse(BaseModel):
    stripe: str
    paypal: str
    default: Optional[str] = None


class SetDefaultPaymentMethodRequest(BaseModel):
    method: str


class PricingOption(BaseModel):
    id: str  # price_id
    plan_id: str = ''  # "unlimited", "operator", "architect"
    title: str  # "Monthly" or "Annual"
    price_string: str  # "$19/month" or "$199/year"
    description: Optional[str] = None
    subtitle: Optional[str] = None  # e.g. "2000 questions per month"
    eyebrow: Optional[str] = None  # e.g. "Starter", "Most popular"
    interval: str  # "month" or "year"
    unit_amount: int  # Stripe minor units (whole yen for JPY)
    currency: str = 'usd'
    billing_total: Optional[str] = None
    is_active: bool = False  # Added for active status


class AvailablePlansResponse(BaseModel):
    plans: List[PricingOption]


def _cancel_grace_window_open(stripe_sub: dict, now: int) -> bool:
    """True when a canceled snapshot could still keep its plan past ``now`` (``utils.cancel_grace``)."""
    end = cancel_grace.latest_end(stripe_sub)
    return stripe_sub.get('status') == 'canceled' and end is not None and end > now


def _stripe_id(value) -> str | None:
    if isinstance(value, str):
        return value or None
    if value is not None and hasattr(value, 'get'):
        return value.get('id')
    return None


def _latest_invoice_id(stripe_sub: dict) -> str | None:
    return _stripe_id(stripe_sub.get('latest_invoice'))


async def _schedule_cancel_grace(stripe_sub: dict) -> dict:
    """Builder grace arguments for a schedule event's live sub, the same rule as subscription events.

    A Stripe read failure (other than resource_missing, which means unpaid) is a 503 so Stripe retries rather
    than downgrading on a guess.
    """
    now = int(time.time())
    try:
        graced = await run_blocking(stripe_executor, cancel_grace_reads.with_discounts, stripe_sub)
        if not _cancel_grace_window_open(graced, now):
            return {}
        kept_until = await run_blocking(stripe_executor, cancel_grace_reads.grace_end, graced, now)
    except Exception as error:
        raise HTTPException(503, f"Schedule grace read: {type(error).__name__}") from None
    return {'grant_cancel_grace': True, 'now': now, 'kept_until': kept_until}


def _invoice_subscription_id(invoice: dict) -> str | None:
    subscription_id = invoice.get('subscription')
    if isinstance(subscription_id, str) and subscription_id:
        return subscription_id
    if subscription_id is not None and hasattr(subscription_id, 'get'):
        return subscription_id.get('id')
    details = ((invoice.get('parent') or {}).get('subscription_details') or {}) if hasattr(invoice, 'get') else {}
    nested = details.get('subscription')
    return nested if isinstance(nested, str) and nested else None


def _build_subscription_from_stripe_object(
    stripe_sub: dict,
    grant_cancel_grace: bool = False,
    now: int | None = None,
    kept_until: int | None = None,
    grant_dunning_grace: bool = False,
) -> Subscription | None:
    """Builds a Subscription object from a Stripe Subscription object.

    ``kept_until`` is the date an immediate cancel keeps the plan to (``cancel_grace_reads.grace_end``); None ends it.
    ``grant_dunning_grace`` keeps the plan for a past_due renewal the caller proved
    payable (``utils.stripe_dunning_grace``); an unknown price then returns None.
    """
    stripe_status = stripe_sub['status']
    # For inactive subscriptions (canceled, unpaid, etc.), always downgrade to Basic
    # regardless of price ID — ensures deleted/canceled users don't keep paid access.
    # Exception (subscription-event paths only): an immediately-canceled subscription
    # (e.g. the customer portal's "cancel immediately" mode) keeps its plan to the date
    # Support's rule gives (``utils.cancel_grace``): the paid period's end, a paid Shopify
    # term's end or an ordinary trial's end; an unpaid renewal or a $0 code ends now. The
    # candidate still routes through the stale-downgrade shield in the webhook handler, so
    # a newer stored paid subscription or an adopted replacement always wins over this grace.
    if stripe_status not in ('active', 'trialing'):
        period_end = stripe_sub.get('current_period_end')
        if (
            grant_dunning_grace
            and stripe_status == 'past_due'
            and period_end
            and period_end > (now if now is not None else int(time.time()))
        ):
            items = stripe_sub.get('items', {}).get('data', [])
            price_id = items[0]['price']['id'] if items else None
            try:
                dunning_plan = get_plan_type_from_price_id(price_id) if price_id else None
            except ValueError:
                dunning_plan = None
            if dunning_plan is None:
                record_fallback(
                    component='other',
                    from_mode='stripe_dunning_grace_price',
                    to_mode='skip_subscription_write',
                    reason='config_incomplete',
                    outcome='degraded',
                    log=logger,
                )
                logger.error(f"Unresolvable Stripe price {sanitize(str(price_id))} on a dunning-grace subscription")
                return None
            if is_paid_plan(dunning_plan):
                # Omi's stored status is active; Stripe's past_due stays in _first_week_payment_status.
                return Subscription(
                    plan=dunning_plan,
                    status=SubscriptionStatus.active,
                    current_period_end=period_end,
                    current_period_start=stripe_sub.get('current_period_start'),
                    stripe_subscription_id=stripe_sub['id'],
                    cancel_at_period_end=False,
                    limits=get_plan_limits(dunning_plan),
                )
        if (
            grant_cancel_grace
            and kept_until
            and stripe_status == 'canceled'
            and kept_until > (now if now is not None else int(time.time()))
        ):
            items = stripe_sub.get('items', {}).get('data', [])
            price_id = items[0]['price']['id'] if items else None
            try:
                paid_plan = get_plan_type_from_price_id(price_id) if price_id else None
            except ValueError:
                paid_plan = None
            if paid_plan is not None:
                return Subscription(
                    plan=paid_plan,
                    status=SubscriptionStatus.active,
                    current_period_end=kept_until,
                    current_period_start=stripe_sub.get('current_period_start'),
                    stripe_subscription_id=stripe_sub['id'],
                    cancel_at_period_end=True,
                    limits=get_plan_limits(paid_plan),
                )
        return project_subscription(stripe_sub, None, get_basic_plan_limits())

    # Active subscriptions: resolve plan from price ID
    price_id = stripe_sub['items']['data'][0]['price']['id'] if stripe_sub['items']['data'] else None

    if not price_id:
        return None

    try:
        plan = get_plan_type_from_price_id(price_id)
    except ValueError as e:
        # Preserve observable unknown-price skips (the prior multi-week billing
        # drop shape); see .github/agent-docs/plan-source-of-truth.md.
        record_fallback(
            component='other',
            from_mode='stripe_price_resolution',
            to_mode='skip_subscription_write',
            # Must be a member of ALLOWED_REASONS, or bucket_reason() relabels it
            # 'other' and the reason dimension is lost. The price is absent from both
            # the catalog ledger and the env binding: a configuration gap.
            reason='config_incomplete',
            outcome='degraded',
            log=logger,
        )
        logger.error(
            f"Unresolvable Stripe price {sanitize(str(price_id))} on an active subscription; "
            f"local row will not be updated: {sanitize(str(e))}"
        )
        return None

    return project_subscription(stripe_sub, plan, get_plan_limits(plan))


def _subscription_write_data(
    subscription: Subscription,
    stripe_sub: dict,
    previous_attributes: Mapping | None = None,
) -> dict:
    """Add private, provider-authoritative first-week payment context to a write."""
    result = subscription.model_dump()
    status = stripe_sub.get('status')
    if isinstance(status, str):
        result['_first_week_payment_status'] = status
        if status == 'active':
            result['_first_week_paid_since'] = stripe_sub.get('current_period_start') or stripe_sub.get('trial_end')
            if isinstance(previous_attributes, Mapping) and previous_attributes.get('status') == 'trialing':
                result['_first_week_trial_conversion'] = True
    return result


def _confirm_checkout_replacement(
    uid: str, token: str, incoming: str, old_ids: set[str], canceling: set[str], stored_id: str | None
) -> str | None:
    """Validate the whole set before stopping any subscription."""
    live = {}
    incoming_created = 0
    for sid in [incoming, *sorted(old_ids - {incoming})]:
        try:
            sub = stripe.Subscription.retrieve(sid)
        except stripe.InvalidRequestError as error:
            if sid != incoming and error.code == 'resource_missing' and error.http_status == 404:
                continue
            raise
        if sid == incoming:
            # A retry may arrive after the immediate cancellation succeeded.
            incoming_created = sub.get('created') or 0
        if sub.get('status') in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
            if sid == incoming and incoming not in canceling:
                return None
            continue
        metadata = sub.get('metadata') or {}
        if metadata.get('app_id') or (metadata.get('uid') and metadata['uid'] != uid):
            raise stripe_utils.CancellationUnconfirmed
        live[sid] = sub

    candidate = live.get(incoming)
    if candidate and candidate.get('status') not in ('active', 'trialing'):
        raise stripe_utils.CancellationUnconfirmed
    protected = {
        sid
        for sid, sub in live.items()
        if prepaid_code_config.is_prepaid_subscription(sub) or stripe_utils.has_prepaid_year(sub, int(time.time()))
    }
    eligible = {
        sid for sid, sub in live.items() if sid not in canceling and sub.get('status') in ('active', 'trialing')
    }

    # Stripe creation time survives webhook reorder and retries. Prefer an
    # existing prepaid term to an ordinary replacement, even if created first.
    def rank(sid: str):
        created = live[sid].get('created') or 0
        # On a same-second tie keep the stored survivor.
        return created, bool(created and sid == stored_id), sid == incoming, sid

    newest = max(eligible, key=rank, default=None)
    if len(protected) > 1 or (incoming in protected and newest != incoming) or protected & canceling:
        # Do not shorten prepaid access or cancel a newer survivor on replay.
        stripe_checkout.renew(uid, token, set(live), set())
        logger.warning('Checkout reconciliation pending: conflicting prepaid terms or prepaid replay')
        return None
    winner = next(iter(protected), newest)
    if winner is None and live.keys() - canceling:
        raise stripe_utils.CancellationUnconfirmed
    losers = {sid for sid in live if sid != winner}
    for sid in sorted(losers):
        stripe_checkout.renew(uid, token, set(live), losers)
        result = stripe.Subscription.cancel(sid)
        if result.get('status') not in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
            raise stripe_utils.CancellationUnconfirmed

    # The ordinary replacement has stopped. End an older Shopify renewal at
    # the paid boundary, never on a replay against a newer subscription.
    stop_year_renewal = (
        winner is not None
        and winner != incoming
        and winner in protected
        and not prepaid_code_config.is_prepaid_subscription(live[winner])
        and 0 < (live[winner].get('created') or 0) < incoming_created
    )
    scheduled_end = None
    if winner and stop_year_renewal:
        year = live[winner]
        keep_until = prepaid_year.cancel_end(year, int(time.time()))
        updated, _, scheduled_end = _stop_plan_renewal(
            winner, year, before_write=lambda: stripe_checkout.renew(uid, token, set(live), losers)
        )
        if scheduled_end is None and keep_until is not None and prepaid_year.kept_end(updated) != keep_until:
            raise stripe_utils.CancellationUnconfirmed
        live[winner] = updated

    if winner and winner != incoming and (winner != stored_id or stop_year_renewal):
        # Restore a displaced pointer or project the confirmed paid-through date.
        snapshot = live[winner].to_dict()
        plan = _build_subscription_from_stripe_object(snapshot)
        if plan is None:
            raise stripe_utils.CancellationUnconfirmed
        if scheduled_end is not None:
            # Stripe sets cancel_at only in the final phase. The schedule already confirmed this end.
            plan.current_period_end = scheduled_end
            plan.cancel_at_period_end = True
        users_db.update_user_subscription(
            uid,
            _subscription_write_data(plan, snapshot),
            checkout_token=token,
            checkout_customer=snapshot.get('customer'),
        )
    return winner


def _update_subscription_from_session(uid: str, session: stripe.checkout.Session, token: str | None = None) -> bool:
    with fresh_reads():
        customer_id = session.get('customer')
        subscription_id = session.get('subscription')

        try:
            if customer_id and (not subscription_id or not token):
                users_db.set_stripe_customer_id(uid, customer_id)

            if subscription_id:
                stripe_sub = stripe.Subscription.retrieve(subscription_id)
                if stripe_sub:
                    new_subscription = _build_subscription_from_stripe_object(stripe_sub.to_dict())
                    if new_subscription is None:
                        return False
                    users_db.update_user_subscription(
                        uid,
                        _subscription_write_data(new_subscription, stripe_sub.to_dict()),
                        checkout_token=token,
                        checkout_customer=customer_id,
                    )
                    logger.info(f"Subscription for user {uid} updated from session {session.id}.")
        except FirestoreNotFound:
            logger.warning(
                f"Stripe webhook: user {uid} not found in Firestore, " f"skipping checkout session subscription update"
            )

        return True


@fresh_reader
def _try_reactivate_subscription(uid: str, target_price_id: str) -> dict | None:
    """
    Admit fresh checkout only after ruling out an existing Stripe subscription.

    When the local Firestore row is missing or stale (no ``stripe_subscription_id``),
    fall back to Stripe as the source of truth so a pending-cancellation
    subscription Stripe still holds for this user can be reactivated instead of
    dropping into a fresh-checkout flow.

    Returns:
        Reactivation details, or None when fresh checkout is safe. An existing
        nonterminal subscription raises 409; an inconclusive check raises 503.
    """
    current_subscription = users_db.get_user_subscription(uid)
    recovered_from_stripe = False
    if not current_subscription or not current_subscription.stripe_subscription_id:
        # The local row may be missing/stale (e.g. read-after-write lag or a
        # sync issue). Stripe is the recovery source of truth: find the active
        # paid subscription there and use its id to attempt reactivation.
        current_subscription = find_active_paid_subscription_for_user(uid)
        recovered_from_stripe = True
        if not current_subscription or not current_subscription.stripe_subscription_id:
            record_fallback(
                component='other',
                from_mode='firestore_subscription',
                to_mode='stripe_subscription',
                reason='local_heal',
                outcome='exhausted',
                log=logger,
            )
            return None

    # Organization grants store a one-time PaymentIntent in this legacy field;
    # it is not a recurring subscription and must not be retrieved as one.
    if current_subscription.stripe_subscription_id.startswith('pi_'):
        return None

    try:
        # Retrieve current subscription from Stripe to check status
        try:
            stripe_sub = stripe.Subscription.retrieve(current_subscription.stripe_subscription_id)
        except stripe.InvalidRequestError as exc:
            # Only a definitive absence from *retrieve* permits new checkout.
            # A timeout, bad credentials, or a failed modify is not that proof.
            if exc.code == 'resource_missing' and exc.http_status == 404:
                return None
            raise
        stripe_sub_dict = stripe_sub.to_dict()
        status = stripe_sub_dict['status']
        if not isinstance(status, str) or not status:
            raise ValueError('Missing subscription status')
        if status in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
            return None

        # Check if subscription is active or in its free trial but scheduled to cancel. A prepaid no-card
        # subscription is never un-cancelled (it has no card to renew with): it falls through to the 409 below.
        if (
            status in ('active', 'trialing')
            and stripe_utils.cancellation_confirmed(stripe_sub_dict)
            and not prepaid_code_config.is_prepaid_subscription(stripe_sub_dict)
        ):
            current_price_id = stripe_sub_dict['items']['data'][0]['price']['id']

            # If resubscribing to the same plan, just remove cancellation
            current_interval = stripe_sub_dict['items']['data'][0]['price'].get('recurring', {}).get('interval')
            if price_ids_match_plan_and_interval(current_price_id, target_price_id, current_interval):
                resumed = stripe.Subscription.modify(
                    current_subscription.stripe_subscription_id, cancel_at_period_end=False
                )
                if resumed.get('status') != status or resumed.get('cancel_at_period_end') is not False:
                    raise HTTPException(status_code=503, detail="Could not confirm subscription reactivation.")
                if recovered_from_stripe:
                    current_subscription.cancel_at_period_end = False
                    users_db.update_user_subscription(uid, current_subscription.model_dump())
                if not users_db.set_stripe_renewal_state(
                    uid, current_subscription.stripe_subscription_id, cancel_at_period_end=False
                ):
                    raise HTTPException(
                        status_code=409, detail="Your subscription changed. Refresh your plan and try again."
                    )
                set_credits_invalidation_signal(uid)
                if recovered_from_stripe:
                    record_fallback(
                        component='other',
                        from_mode='firestore_subscription',
                        to_mode='stripe_subscription',
                        reason='local_heal',
                        outcome='recovered',
                        log=logger,
                    )

                # Calculate next billing date
                next_billing = datetime.fromtimestamp(stripe_sub_dict['current_period_end'], tz=timezone.utc).strftime(
                    '%B %d, %Y'
                )

                return {
                    "status": "reactivated",
                    "message": f"Your subscription has been reactivated! No charge now - your plan will automatically renew on {next_billing}.",
                    "next_billing_date": stripe_sub_dict['current_period_end'],
                }
        # Nonterminal Stripe state takes precedence over the projected Free
        # plan, even when the root customer ID or local billing period is stale.
        # Plan changes belong on the existing upgrade/management rail.
        raise HTTPException(
            status_code=409,
            detail='You already have a subscription. Manage your existing subscription instead of starting a new checkout.',
        )
    except HTTPException:
        raise
    except Exception as exc:
        # Provider errors may contain account data. Log only the failure type.
        logger.error('Checkout subscription verification failed (%s)', type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="We couldn't verify your existing subscription. Please try again before starting checkout.",
        ) from exc


@router.get('/v1/payments/available-plans', response_model=AvailablePlansResponse)
async def get_available_plans_endpoint(
    request: Request,
    # Payment / plan surfaces must stay reachable even if BYOK fingerprints
    # drift (e.g. user rotated a key locally without re-activating). Otherwise
    # a broken-BYOK user can't see or change their plan to recover.
    uid: str = Depends(auth.get_current_user_uid_no_byok_validation),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_app_version: Optional[str] = Header(None, alias='X-App-Version'),
    x_billing_currency: Optional[str] = Header(None, alias='X-Omi-Billing-Currency'),
    x_storefront_region: Optional[str] = Header(None, alias=local_currency.REGION_HEADER),
):
    """Get available subscription plans with their price IDs and billing intervals."""
    budget = billing_read_budget(request, 'available_plans')
    response, localize = await run_billing_read(
        budget, lambda: _get_available_plans(uid, x_app_platform, x_app_version, x_billing_currency)
    )
    if not localize:
        return response
    return await run_billing_read(
        budget,
        lambda: _localize_available_plans(response, uid, x_app_platform, x_storefront_region),
        on_exhaustion=lambda: response,
    )


async def _get_available_plans(uid, x_app_platform, x_app_version, x_billing_currency):
    try:
        # Get user's current subscription to determine which plan is active
        current_subscription = await read_billing_db(users_db.get_user_subscription, uid)
        current_price_id = None
        scheduled_price_id = None
        billing_currency = None
        billed_in_option = False

        # Read currency for current paid subscriptions, including pending cancellation.
        if (
            current_subscription
            and is_paid_plan(current_subscription.plan)
            and current_subscription.status == SubscriptionStatus.active
            and current_subscription.stripe_subscription_id
            and current_subscription.stripe_subscription_id.startswith('sub_')
            and (
                not current_subscription.current_period_end
                or current_subscription.current_period_end > int(time.time())
            )
        ):
            try:
                stripe_sub = (
                    await read_billing_stripe(
                        stripe_read,
                        stripe.Subscription.retrieve,
                        'subscriptions',
                        'retrieve',
                        current_subscription.stripe_subscription_id,
                    )
                ).to_dict()
                billing_currency = subscription_currency(stripe_sub)
                if stripe_sub and stripe_sub['items']['data']:
                    current_price_id = stripe_sub['items']['data'][0]['price']['id']
                    billed_in_option = (
                        local_currency.billed_option_amount(stripe_sub['items']['data'][0]['price'], billing_currency)
                        is not None
                    )

                    # Check for pending subscription schedules
                    customer_id = stripe_sub.get('customer')
                    if customer_id:
                        try:
                            # Get all subscription schedules for this customer
                            schedules = await read_billing_stripe(
                                stripe_read,
                                stripe.SubscriptionSchedule.list,
                                'subscription_schedules',
                                'list',
                                customer=customer_id,
                                limit=2,
                            )

                            for schedule in schedules.data:
                                # Check if this is an active schedule (not completed or canceled)
                                if schedule.status in ['active', 'not_started']:
                                    if hasattr(schedule, 'phases') and schedule.phases and len(schedule.phases) > 1:
                                        phase = schedule.phases[1]
                                        if hasattr(phase, 'items') and phase.items:
                                            phase_dict = phase.to_dict()
                                            if phase_dict.get('items') and len(phase_dict['items']) > 0:
                                                scheduled_price_id = phase_dict['items'][0]['price']
                                                break
                        except Exception as e:
                            logger.error(f"Error checking subscription schedules: {sanitize(str(e))}")

            except Exception as e:
                logger.error(f"Error retrieving current subscription: {sanitize(str(e))}")
                raise HTTPException(status_code=503, detail="Could not verify your billing currency. Please try again.")
        else:
            logger.info(f"No active paid subscription found for user {uid}")

        # Older installed sheets hardcode USD in the annual confirmation. Do
        # not offer them JPY targets until they advertise currency-safe rendering.
        if billing_currency and billing_currency != 'usd' and x_billing_currency != '1':
            raise HTTPException(status_code=409, detail="Please update Omi to change plans in your billing currency.")

        # Version-gate the new Operator + Architect catalog. Mobile and older
        # desktop builds see the pre-rollout plan shape. Then legacy-filter so
        # existing subscribers still see their current plan.
        new_plans_enabled = should_show_new_plans(x_app_platform, x_app_version)
        all_definitions = get_paid_plan_definitions()
        if not new_plans_enabled:
            all_definitions = adapt_plans_for_legacy_client(all_definitions)
            # Operator subscriber on old client: map their Stripe prices to Unlimited
            # so is_active detection works against the legacy catalog.
            if current_subscription and current_subscription.plan == PlanType.operator:
                op_monthly = os.getenv('STRIPE_OPERATOR_MONTHLY_PRICE_ID', '')
                op_annual = os.getenv('STRIPE_OPERATOR_ANNUAL_PRICE_ID', '')
                unlim_monthly = os.getenv('STRIPE_UNLIMITED_MONTHLY_PRICE_ID', '')
                unlim_annual = os.getenv('STRIPE_UNLIMITED_ANNUAL_PRICE_ID', '')
                price_map = {}
                if op_monthly and unlim_monthly:
                    price_map[op_monthly] = unlim_monthly
                if op_annual and unlim_annual:
                    price_map[op_annual] = unlim_annual
                current_price_id = price_map.get(current_price_id, current_price_id)
                scheduled_price_id = price_map.get(scheduled_price_id, scheduled_price_id)

        # Catalog filtering keys off the same period-valid plan lookup as
        # checkout (new_buyer_single_plan_violation): a lapsed Operator or
        # Architect record keeps its stored plan after the paid period ends,
        # and the mobile manage-only fast path would otherwise leave that user
        # with only their expired desktop SKU instead of the Omi Pro offer.
        valid_subscription = await read_billing_db(users_db.get_user_valid_subscription, uid)
        current_plan = valid_subscription.plan if valid_subscription else PlanType.basic
        if not new_plans_enabled and current_plan == PlanType.operator:  # old clients: remapped Unlimited price
            current_plan = PlanType.unlimited
        pricing_options: List[PricingOption] = []
        active_price_ids = {current_price_id, scheduled_price_id}
        if current_subscription and current_subscription.cancel_at_period_end:
            active_price_ids.clear()
        for definition in filter_plans_for_user(all_definitions, current_plan, platform=x_app_platform):
            monthly_price_id = definition["monthly_price_id"]
            annual_price_id = definition["annual_price_id"]
            if monthly_price_id:
                try:
                    monthly_price = price_for_currency(
                        await read_billing_stripe(
                            stripe_read, stripe.Price.retrieve, 'prices', 'retrieve', monthly_price_id
                        ),
                        billing_currency,
                        allow_options=billed_in_option,
                    )
                    pricing_options.append(
                        PricingOption(
                            id=monthly_price.id,
                            plan_id=definition["plan_id"],
                            title=f'{definition["title"]} Monthly',
                            price_string=f"{format_money(monthly_price.unit_amount, monthly_price.currency)}/mo",
                            currency=monthly_price.currency,
                            billing_total=format_money(monthly_price.unit_amount, monthly_price.currency),
                            description=definition.get("description"),
                            subtitle=definition.get("subtitle"),
                            eyebrow=definition.get("eyebrow"),
                            interval=monthly_price.recurring.interval,
                            unit_amount=monthly_price.unit_amount,
                            is_active=monthly_price.id in active_price_ids,
                        )
                    )
                except Exception as e:
                    logger.error(
                        f"Error retrieving monthly price from Stripe for {definition['plan_id']} "
                        f"(price_id={monthly_price_id}): {sanitize(str(e))}"
                    )
            if annual_price_id:
                try:
                    annual_price = price_for_currency(
                        await read_billing_stripe(
                            stripe_read, stripe.Price.retrieve, 'prices', 'retrieve', annual_price_id
                        ),
                        billing_currency,
                        allow_options=billed_in_option,
                    )
                    pricing_options.append(
                        PricingOption(
                            id=annual_price.id,
                            plan_id=definition["plan_id"],
                            title=f'{definition["title"]} Annual',
                            price_string=f"{format_money(annual_price.unit_amount // 12, annual_price.currency)}/mo",
                            currency=annual_price.currency,
                            billing_total=format_money(annual_price.unit_amount, annual_price.currency),
                            description=f'{definition.get("description", "")} {definition["annual_description"]}'.strip(),
                            subtitle=definition.get("subtitle"),
                            eyebrow=definition.get("eyebrow"),
                            interval=annual_price.recurring.interval,
                            unit_amount=annual_price.unit_amount,
                            is_active=annual_price.id in active_price_ids,
                        )
                    )
                except Exception as e:
                    logger.error(
                        f"Error retrieving annual price from Stripe for {definition['plan_id']} "
                        f"(price_id={annual_price_id}): {sanitize(str(e))}"
                    )

        if not pricing_options:
            raise HTTPException(
                status_code=409 if billing_currency else 500,
                detail="No plans are available in your billing currency. Please contact support.",
            )

        return (
            AvailablePlansResponse(plans=pricing_options),
            billing_currency is None and current_plan == PlanType.basic,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching available plans: {sanitize(str(e))}")
        raise HTTPException(status_code=500, detail="Failed to fetch available plans")


async def _localize_available_plans(response, uid, platform, region):
    try:
        offer = await local_currency.billing_buyer_offer(
            platform, region, lambda: users_db.get_stripe_customer_id(uid), [option.id for option in response.plans]
        )
    except Exception as exc:  # noqa: BLE001 - today's catalog
        logger.warning('Local currency offer unavailable: %s', type(exc).__name__)
        return response
    if offer.currency and offer.amounts:
        return AvailablePlansResponse(plans=_localized_pricing_options(response.plans, offer))
    return response


def _localized_pricing_options(options: List[PricingOption], offer: local_currency.BuyerOffer) -> List[PricingOption]:
    """The same offers in the buyer's currency (``local_currency.new_buyer_offer``)."""
    currency, amounts = offer.currency or '', offer.amounts or {}
    localized = []
    for option in options:
        amount = amounts[option.id]
        per_month = amount if option.interval == 'month' else amount // 12
        localized.append(
            option.model_copy(
                update={
                    'currency': currency,
                    'unit_amount': amount,
                    'price_string': f"{local_currency.display_money(per_month, currency)}/mo",
                    'billing_total': local_currency.display_money(amount, currency),
                }
            )
        )
    return localized


class OverageInfoResponse(BaseModel):
    plan: str
    plan_type: str
    is_overage_plan: bool
    included_questions: Optional[int] = None
    included_cost_usd: Optional[float] = None
    used_questions: int = 0
    excess_questions: int = 0
    real_cost_usd: float = 0.0
    overage_usd: float = 0.0
    markup_multiplier: float
    markup_percent: float
    reset_at: Optional[int] = None
    explainer_title: str
    explainer_body: str
    provider_reference_rates: dict
    byok_available: bool = True


@router.get('/v1/payments/overage-info', response_model=OverageInfoResponse)
def get_overage_info_endpoint(uid: str = Depends(auth.get_current_user_uid_no_byok_validation)):
    """Explain overage billing + return the user's current accrued charge.

    Powers the clickable "What happens past the limit?" text on the plan page.
    Safe to call on any plan — non-overage plans just get a zero snapshot plus
    the explainer copy.
    """
    subscription = users_db.get_user_subscription(uid)
    plan = subscription.plan if subscription else PlanType.basic
    snapshot = get_user_overage(uid, plan)

    return OverageInfoResponse(
        plan=subscription_utils.get_plan_display_name(plan),
        plan_type=plan.value,
        is_overage_plan=plan_uses_overage(plan),
        included_questions=snapshot['included_questions'],
        included_cost_usd=snapshot.get('included_cost_usd'),
        used_questions=snapshot['used_questions'],
        excess_questions=snapshot['excess_questions'],
        real_cost_usd=snapshot['real_cost_usd'],
        overage_usd=snapshot['overage_usd'],
        markup_multiplier=snapshot['markup_multiplier'],
        markup_percent=round((snapshot['markup_multiplier'] - 1.0) * 100.0, 2),
        reset_at=snapshot['reset_at'],
        explainer_title=OVERAGE_EXPLAINER_TITLE,
        explainer_body=build_explainer_text(),
        provider_reference_rates=PROVIDER_REFERENCE_RATES,
    )


def _validate_price_id(price_id: str) -> None:
    """Reject a blank/whitespace-only or non-purchasable price_id before any Stripe call.

    A valid checkout or upgrade target must be a currently-purchasable plan price. Retained catalog
    prices are intentionally rejected here: they exist for existing subscribers' renewals and
    reconciliation, not as new purchase targets, so a caller cannot select a hidden or deprecated
    price by posting its ID directly. This is the checkout and upgrade boundary check.
    """
    if not price_id or not price_id.strip():
        raise HTTPException(status_code=400, detail="price_id is required")
    if not is_purchasable_price_id(price_id):
        raise HTTPException(status_code=400, detail="Unknown price_id")
    if price_id in configured_ladder_prices():
        try:
            validate_ladder_price(price_id, stripe.Price.retrieve(price_id).to_dict_recursive())
        except Exception as error:
            raise HTTPException(status_code=503, detail='Ladder price unavailable') from error


def play_client_refusal(http_request: Optional[Request], uid: str) -> Optional[JSONResponse]:
    """A build that buys through Google Play never starts a new Stripe charge; management routes stay open."""
    if http_request is None:
        return None
    headers = http_request.headers
    if not play_billing_config.client_uses_play(headers.get('X-App-Platform'), headers.get('X-App-Build'), uid):
        return None
    logger.info(f"Stripe charge refused for a Google Play client: {sanitize(http_request.url.path)}")
    return JSONResponse(
        status_code=409,
        content={'detail': play_billing_config.USE_GOOGLE_PLAY_MESSAGE, 'code': play_billing_config.USE_GOOGLE_PLAY},
    )


@router.post(
    '/v1/payments/checkout-session',
    response_model=PaymentCheckoutSessionResponse,
    response_model_exclude_none=True,
)
@fresh_reader
@checkout_metrics.measure
def create_checkout_session_endpoint(
    request: CreateCheckoutRequest,
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    http_request: Request = None,
    x_storefront_region: Optional[str] = Header(None, alias=local_currency.REGION_HEADER),
):
    # Retained currency prices are management-only; ordinary targets keep the
    # existing purchase and eligibility checks before promotion-code lookup.
    currency_binding = management_binding(request.price_id)
    management_only = currency_binding is not None and not is_purchasable_price_id(request.price_id)
    if not management_only:
        _validate_price_id(request.price_id)
        # Check if user can make a new payment
        can_pay, reason = subscription_utils.can_user_make_payment(uid, request.price_id)
        if not can_pay and reason in subscription_utils.PLAY_REFUSAL_CODES:
            code = subscription_utils.PLAY_REFUSAL_CODES[reason]
            return JSONResponse(status_code=400, content={'detail': reason, 'code': code})
        if not can_pay:
            raise HTTPException(status_code=400, detail=reason)

    # The new-owner price is one reader's, for a few days, on the yearly plan, charged today. It is a
    # coupon the server applies, never a promotion code, so it cannot be typed in at Checkout.
    new_owner_coupon_id = None
    if new_owner_offer.is_offer_code(request.promotion_code):
        if not new_owner_offer.is_open(new_owner_offer.reader_for(uid), new_owner_offer.read_record(uid)):
            raise HTTPException(status_code=400, detail="This offer has ended.")
        if request.price_id != new_owner_offer.price_id() or request.trial_days:
            raise HTTPException(status_code=400, detail="This offer is for the yearly plan, starting today.")
        new_owner_coupon_id = new_owner_offer.coupon_id()

    # Validate promotion code early — reject invalid codes before any subscription changes
    resolved_checkout_promo_id = None
    resolved_checkout_attribution = None
    if request.promotion_code and new_owner_coupon_id is None:
        promo_list = stripe.PromotionCode.list(
            code=request.promotion_code, active=True, limit=1, expand=['data.coupon']
        )
        if not promo_list.data:
            raise HTTPException(status_code=400, detail="Invalid or expired promotion code.")
        resolved_promotion = promo_list.data[0]
        if monthly_coupon.requires_monthly_pro(resolved_promotion):
            try:
                price = stripe.Price.retrieve(request.price_id)
            except stripe.StripeError as error:
                raise HTTPException(status_code=503, detail="Could not load this price. Please try again.") from error
            if not monthly_coupon.is_monthly_pro(price):
                raise HTTPException(status_code=400, detail=monthly_coupon.WRONG_PLAN)
        resolved_checkout_promo_id = resolved_promotion.id
        if redemptions_db.get(resolved_checkout_promo_id) is not None:  # used even if deactivation failed; fails closed
            raise HTTPException(status_code=409, detail="This code has already been used.")
        resolved_checkout_attribution = stripe_utils.promotion_code_attribution(resolved_promotion)

    # A trial is only for a first-time subscriber. A client that asked for one on behalf of a former
    # subscriber promised something this checkout cannot give, so refuse rather than charge at once.
    # Checked before either reactivation path: a stale free-trial button must never undo a scheduled
    # cancellation (reactivation clears cancel_at_period_end); a plain resubscribe sends no trial.
    if request.trial_days and (users_db.get_stripe_customer_id(uid) or play_subscriptions_db.is_play_customer(uid)):
        raise HTTPException(status_code=400, detail="trial_unavailable")
    # Trial-terms experiment: a reader assigned yearly-only gets free days on the yearly plan alone.
    if request.trial_days and paywall_tests.monthly_trial_refused(
        uid,
        request.price_id,
        platform=x_app_platform,
        resolve=omi_flags.resolve,
        stored=lambda: users_db.get_onboarding_paywall_test_arms(uid),
    ):
        raise HTTPException(status_code=400, detail="trial_unavailable")

    # Only the exact current JPY price may reactivate; never open new Checkout.
    if management_only and currency_binding is not None:
        current = users_db.get_user_subscription(uid)
        if current and current.stripe_subscription_id and current.stripe_subscription_id.startswith('sub_'):
            try:
                snapshot = stripe.Subscription.retrieve(current.stripe_subscription_id).to_dict()
            except stripe.error.StripeError as error:
                logger.warning(f"Could not verify subscription for reactivation: {sanitize(str(error))}")
                raise HTTPException(status_code=503, detail="Could not verify your subscription. Please try again.")
            current_price = snapshot['items']['data'][0]['price']['id']
            if current_price == request.price_id and subscription_currency(snapshot) == currency_binding[2]:
                reactivation = _try_reactivate_subscription(uid, request.price_id)
                if reactivation:
                    return reactivation
        raise HTTPException(status_code=400, detail="This price is only available to manage an existing subscription.")

    # Try to reactivate canceled subscription (Scenario A)
    reactivation_result = _try_reactivate_subscription(uid, request.price_id)
    if reactivation_result:
        return reactivation_result

    play_refusal = play_client_refusal(http_request, uid)
    if play_refusal:
        return play_refusal

    # Omi Pro only; runs after every subscriber escape (stale records can look basic).
    single_plan_error = subscription_utils.new_buyer_single_plan_violation(uid, request.price_id)
    if single_plan_error:
        raise HTTPException(status_code=400, detail=single_plan_error)

    # The currency this buyer was shown (utils.local_currency); released apps send no region.
    checkout_currency = _new_buyer_checkout_currency(uid, request.price_id, x_app_platform, x_storefront_region)
    shown_currency = request.currency.lower() if request.currency else None
    if shown_currency is not None and shown_currency != (checkout_currency or 'usd'):
        raise HTTPException(status_code=400, detail="Prices have changed. Please reopen the plan page.")

    # Normal checkout flow for new subscriptions (Scenario B or first-time subscribers)
    try:
        checkout_options = {
            'customer_id': users_db.get_stripe_customer_id(uid),
            'promotion_code_id': resolved_checkout_promo_id,
            'trial_period_days': request.trial_days or None,
        }
        if resolved_checkout_attribution is not None:
            checkout_options['promotion_attribution'] = resolved_checkout_attribution
        if new_owner_coupon_id is not None:
            checkout_options['coupon_id'] = new_owner_coupon_id
        if checkout_currency is not None:
            checkout_options['local_currency_code'] = checkout_currency
        # This is the initiating client's declaration, never evidence of consent or a verified web sale.
        if isinstance(x_app_platform, str):
            checkout_options['checkout_platform'] = x_app_platform
        superwall_metadata = superwall_revenue.checkout_metadata(uid, x_app_platform, request.superwall_paywall)
        if superwall_metadata:
            checkout_options['superwall_metadata'] = superwall_metadata
        session = stripe_utils.create_subscription_checkout_session(uid, request.price_id, None, **checkout_options)
    except stripe_utils.AlreadySubscribed as error:
        raise HTTPException(status_code=400, detail="User already has an active subscription (pending sync)") from error
    except stripe_utils.AccountChanged as error:
        raise HTTPException(status_code=409, detail="Subscription status changed. Please refresh.") from error
    except ValueError as e:
        if str(e) != 'local_currency_unavailable':
            raise
        raise HTTPException(status_code=400, detail="Prices have changed. Please reopen the plan page.")
    except stripe.error.InvalidRequestError as e:
        detail = str(e.user_message) if hasattr(e, 'user_message') and e.user_message else str(e)
        raise HTTPException(status_code=400, detail=detail)
    if not session:
        raise HTTPException(status_code=500, detail="Could not create checkout session.")
    return {"url": session.url, "session_id": session.id}


def _new_buyer_checkout_currency(
    uid: str, price_id: str, platform: Optional[str], region: Optional[str]
) -> Optional[str]:
    """The buyer's currency for a new Checkout (read live), or None for today's USD price.

    Same rule as the offer pages: an existing Stripe customer's currency wins, else the
    region's approved price. Never a currency the Price lacks or the customer cannot use.
    """
    try:
        offer = local_currency.new_buyer_offer(
            platform,
            region,
            lambda: users_db.get_stripe_customer_id(uid),
            [price_id],
            retrieve=lambda key: local_currency.retrieve_with_options(key).to_dict_recursive(),
        )
    except stripe.error.StripeError as error:
        logger.warning(f"Local currency price lookup failed: {type(error).__name__}")
        raise HTTPException(status_code=503, detail="Could not load this price. Please try again.")
    return offer.currency


def _release_attached_schedules(stripe_sub: dict) -> list[dict]:
    """Detach any active/not-started SubscriptionSchedule from ``stripe_sub`` before a plan change."""
    return schedule_discounts.release_attached_schedules(stripe_sub, stripe_module=stripe)


def _unlock_paid_content(uid: str) -> None:
    """Idempotent unlock for a paid plan that is already stored.

    ``DestructiveOperationInProgress`` and data-plane read errors propagate.
    Callers must not acknowledge the upgrade until this returns.
    """
    conversations_db.unlock_all_conversations(uid)
    memories_db.unlock_all_memories(uid)
    action_items_db.unlock_all_action_items(uid)


def _store_modified_subscription(
    uid: str, price_id: str, current_subscription: Subscription, updated_sub_dict: dict
) -> Optional[Subscription]:
    """Store an immediately modified subscription, or 402 if Stripe left it incomplete."""
    if updated_sub_dict.get('status') not in ('active', 'trialing') or updated_sub_dict.get('pending_update'):
        logger.warning(
            f"Subscription upgrade payment incomplete for user {uid}: status={sanitize(str(updated_sub_dict.get('status')))}"
        )
        raise HTTPException(
            status_code=402,
            detail="Payment for the plan change could not be completed. Your current subscription remains active.",
        )

    new_subscription = _build_subscription_from_stripe_object(updated_sub_dict)
    if new_subscription:
        users_db.update_user_subscription(uid, _subscription_write_data(new_subscription, updated_sub_dict))
        set_credits_invalidation_signal(uid)
        if is_paid_plan(new_subscription.plan):
            conversations_db.unlock_all_conversations(uid)
            memories_db.unlock_all_memories(uid)
            action_items_db.unlock_all_action_items(uid)
            clear_fair_use_on_upgrade(uid)
            if funded_processing_enabled(uid):
                from utils.processing_backlog_worker import plan_changed

                plan_changed(uid, price_id, current_subscription, new_subscription, updated_sub_dict.get('status'))
    return new_subscription


@router.post('/v1/payments/upgrade-subscription', response_model=PaymentUpgradeSubscriptionResponse)
@fresh_reader
def upgrade_subscription_endpoint(
    request: UpgradeSubscriptionRequest,
    uid: str = Depends(auth.get_current_user_uid),
    http_request: Request = None,
):
    """Upgrade or change a user's subscription plan.

    - Cross-plan changes (e.g. Unlimited→Pro): immediate swap via Subscription.modify(),
      Stripe prorates automatically. User gets new features right away.
    - Same plan, different interval (e.g. monthly→annual): scheduled via SubscriptionSchedule,
      takes effect at end of current billing period.
    """
    play_refusal = play_client_refusal(http_request, uid)
    if play_refusal:
        return play_refusal
    currency_binding = management_binding(request.price_id)
    if currency_binding is None:
        _validate_price_id(request.price_id)
    current_subscription = users_db.get_user_subscription(uid)

    if not current_subscription or not current_subscription.stripe_subscription_id:
        raise HTTPException(status_code=400, detail="No active Stripe subscription found to upgrade.")

    if not is_paid_plan(current_subscription.plan):
        raise HTTPException(status_code=400, detail="Can only upgrade paid plan subscriptions.")

    try:
        with subscription_mutation.claim_lock(uid), subscription_mutation.exclusive(
            current_subscription.stripe_subscription_id
        ):
            return _change_plan(request, uid, http_request, current_subscription, currency_binding)
    except subscription_mutation.Unavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


def _change_plan(
    request: UpgradeSubscriptionRequest,
    uid: str,
    http_request: Optional[Request],
    current_subscription: Subscription,
    currency_binding: Optional[tuple[PlanType, str, str]],
):
    try:
        # Retrieve current subscription to get current price ID
        stripe_sub = stripe.Subscription.retrieve(current_subscription.stripe_subscription_id).to_dict()
        if prepaid_code_config.is_prepaid_subscription(stripe_sub):
            raise HTTPException(status_code=409, detail=PREPAID_PLAN_DETAIL)
        if stripe_sub.get('cancel_at_period_end') and (
            not stripe_sub.get('current_period_end') or stripe_sub['current_period_end'] > int(time.time())
        ):
            raise HTTPException(
                status_code=409,
                detail="Plan changes are available after the current subscription ends. Reactivate your current plan to keep it.",
            )
        current_price_id = stripe_sub['items']['data'][0]['price']['id']
        current_item_id = stripe_sub['items']['data'][0]['id']

        # Same price as the stored plan. A previous attempt may have stored
        # this paid price and then failed the unlock fence. Replay the
        # unbounded unlock only when locked rows remain, then clear free-tier
        # fair use before the 400. The response body stays the installed-client
        # contract. A fence or data-plane error stays a 500 so the client retries.
        if current_price_id == request.price_id:
            if has_recoverable_locked_content(uid):
                _unlock_paid_content(uid)
            clear_fair_use_on_upgrade(uid)
            raise HTTPException(
                status_code=400,
                detail="You are already subscribed to this plan. Please select a different plan to upgrade or downgrade.",
            )

        target_plan = get_plan_type_from_price_id(request.price_id)
        target_price = stripe.Price.retrieve(request.price_id)
        target_recurring = target_price.recurring
        if target_recurring is None:
            raise HTTPException(status_code=409, detail="This plan price is not a recurring subscription.")
        target_interval = target_recurring.interval  # "month" or "year"
        option_currency = None
        try:
            currency = subscription_currency(stripe_sub)
            if target_price.currency != currency:
                if (
                    currency_binding is not None
                    or local_currency.billed_option_amount(stripe_sub['items']['data'][0]['price'], currency) is None
                ):
                    raise BillingCurrencyUnavailable(
                        'Please reopen Plans & Billing to select a price in your billing currency.'
                    )
                # A local-currency subscription keeps its currency: the target must carry that option.
                price_for_currency(target_price, currency, allow_options=True)
                option_currency = currency
            if currency_binding is not None:
                plan, interval, expected_currency = currency_binding
                if stripe_sub.get('status') not in ('active', 'trialing'):
                    raise BillingCurrencyUnavailable('An active subscription is required to change this plan.')
                base_id = next(
                    (
                        definition['monthly_price_id' if interval == 'month' else 'annual_price_id']
                        for definition in get_paid_plan_definitions()
                        if definition['plan_type'] == plan
                    ),
                    None,
                )
                if not base_id or expected_currency != currency:
                    raise BillingCurrencyUnavailable('This price is not available for your subscription.')
                offered = price_for_currency(stripe.Price.retrieve(base_id), currency)
                if offered.id != request.price_id:
                    raise BillingCurrencyUnavailable(
                        'This price is no longer available. Please reopen Plans & Billing.'
                    )
        except BillingCurrencyUnavailable as error:
            raise HTTPException(status_code=409, detail=str(error))
        except local_currency.OptionLookupFailed:
            raise HTTPException(status_code=503, detail="Could not verify your billing currency. Please try again.")

        current_plan = get_plan_type_from_price_id(current_price_id)

        change_error = desktop_to_consumer_plan_change_error(
            current_plan, target_plan
        ) or subscription_utils.retired_plan_change_error(current_plan, target_plan)
        if change_error:
            raise HTTPException(status_code=400, detail=change_error)

        # The switch price test: its holdout has no switch offer, and only its first-year arm gets the coupon.
        switch_arm = yearly_switch_price_test.arm(uid) if request.switch_now else None
        first_year_coupon = None
        if request.first_year_offer:
            if switch_arm != yearly_switch_price_test.FIRST_YEAR:
                raise HTTPException(status_code=409, detail="This offer has ended.")
            first_year_coupon = yearly_switch.first_year_coupon(target_price.unit_amount)
            if first_year_coupon is None:
                raise HTTPException(status_code=409, detail="This offer has ended.")
        elif switch_arm == yearly_switch_price_test.FIRST_YEAR:
            # This switch used the full-price offer, including on older clients.
            switch_arm = None
        if switch_arm == yearly_switch_price_test.HOLDOUT:
            logger.info(f"Yearly switch refused for user {uid}: holdout")
            raise HTTPException(status_code=409, detail="Switching to yearly is not available for this subscription.")

        # The yearly switch offer's rules: no trial (#23298), past_due, scheduled change or discount.
        refusal = request.switch_now and yearly_switch.upgrade_refusal(stripe_sub, request, first_year_coupon)
        if refusal:
            logger.info(f"Yearly switch refused for user {uid}: {refusal}")
            raise HTTPException(status_code=409, detail="Switching to yearly is not available for this subscription.")

        # Validate and resolve promotion code if provided
        monthly_target = target_plan == PlanType.unlimited_v2 and monthly_coupon.is_monthly(target_price)
        resolved_promo_id = None
        if request.promotion_code:
            promo_list = stripe.PromotionCode.list(code=request.promotion_code, active=True, limit=1)
            if not promo_list.data:
                raise HTTPException(status_code=400, detail="Invalid or expired promotion code.")
            if not monthly_target and monthly_coupon.requires_monthly_pro(promo_list.data[0]):
                raise HTTPException(status_code=400, detail=monthly_coupon.WRONG_PLAN)
            resolved_promo_id = promo_list.data[0].id
            if redemptions_db.get(resolved_promo_id) is not None:  # Omi already redeemed it; fails closed
                raise HTTPException(status_code=409, detail="This code has already been used.")
            # One discount per plan, as on the redemption endpoint: never stack or replace one.
            if schedule_discounts.has_existing_discount(stripe_sub, stripe_module=stripe):
                raise HTTPException(status_code=409, detail="A discount is already applied to your plan.")

        # A subscription update can carry an existing discount onto the new price even
        # when the request contains no code. Check before detaching any schedule.
        if not monthly_target and monthly_coupon.has_monthly_coupon(stripe_sub):
            raise HTTPException(status_code=400, detail=monthly_coupon.WRONG_PLAN)

        # Check before releasing a schedule or swapping plans. A cross-plan change also preserves a running trial.
        trialing = stripe_sub.get('status') == 'trialing'
        trial_end = stripe_sub.get('trial_end')
        if trialing and paywall_tests.monthly_trial_refused(
            uid,
            request.price_id,
            platform=http_request.headers.get('X-App-Platform') if http_request is not None else None,
            resolve=omi_flags.resolve,
            stored=lambda: users_db.get_onboarding_paywall_test_arms(uid),
        ):
            raise HTTPException(status_code=400, detail="trial_unavailable")

        # A previously-scheduled change (e.g. monthly→annual) leaves a schedule attached to the subscription.
        ctx = schedule_discounts.prepare_released_schedule_context(
            stripe_sub,
            _release_attached_schedules(stripe_sub),
            same_plan=(current_plan == target_plan),
            target_interval=target_interval,
        )

        # Cross-plan change (e.g. Unlimited→Architect), or the yearly switch: immediate swap with proration
        if current_plan != target_plan or request.switch_now:
            modify_params = {
                'items': [{'id': current_item_id, 'price': request.price_id}],
                'proration_behavior': 'always_invoice',
                'payment_behavior': 'error_if_incomplete',
                'metadata': {'uid': uid, 'sub_type': target_plan.value},
            }
            if request.switch_now:
                modify_params['metadata']['omi_yearly_switch'] = 'in_app'
                if switch_arm:
                    modify_params['metadata'].update(yearly_switch_price_test.switch_metadata(stripe_sub, switch_arm))
                coupon_id = first_year_coupon[0] if first_year_coupon else None
                modify_params.update(yearly_switch.charge_params(stripe_sub['id'], request.proration_date, coupon_id))

            try:
                if resolved_promo_id:  # has_existing_discount refused any existing discount above
                    modify_params['discounts'] = [{'promotion_code': resolved_promo_id}]
                updated_sub = stripe.Subscription.modify(stripe_sub['id'], **modify_params)
            except Exception:
                schedule_discounts.restore_if_needed(stripe_sub['id'], ctx, stripe_module=stripe)
                raise
            new_subscription = _store_modified_subscription(
                uid, request.price_id, current_subscription, updated_sub.to_dict()
            )

            logger.info(f"Immediate plan change for user {uid}: {current_plan.value} -> {target_plan.value}")

            return {
                "status": "success",
                "message": f"You've been upgraded to {target_plan.value.title()}! Your new plan is active now.",
                "subscription": (
                    new_subscription.model_dump() if new_subscription else current_subscription.model_dump()
                ),
                "days_remaining": 0,
                "schedule_id": None,
            }

        # Same plan, different interval during a Stripe trial: swap the price in place (#23298).
        if trialing and trial_end:
            modify_params = {
                'items': [{'id': current_item_id, 'price': request.price_id}],
                'proration_behavior': 'none',
                'payment_behavior': 'error_if_incomplete',
                'trial_end': trial_end,
                'metadata': {'uid': uid, 'upgrade_type': f'{current_plan.value}_{target_interval}'},
                'idempotency_key': (
                    f"omi-trial-interval-{stripe_sub['id']}-{stripe_sub.get('latest_invoice')}"
                    f"-{request.price_id}-{trial_end}"
                ),
            }
            try:
                trial_discounts = schedule_discounts.build_subscription_modify_discounts(
                    stripe_sub,
                    released_future=ctx.released_future_discounts,
                    resolved_promo_id=resolved_promo_id,
                    stripe_module=stripe,
                )
                if trial_discounts:
                    modify_params['discounts'] = trial_discounts
                updated_sub = stripe.Subscription.modify(stripe_sub['id'], **modify_params)
            except Exception:
                schedule_discounts.restore_if_needed(stripe_sub['id'], ctx, stripe_module=stripe)
                raise
            new_subscription = _store_modified_subscription(
                uid, request.price_id, current_subscription, updated_sub.to_dict()
            )

            logger.info(f"Trial interval change for user {uid}: {current_plan.value} -> {target_interval}")

            remaining_days = max(0, (trial_end - int(time.time())) // 86400)
            label = {'month': 'monthly', 'year': 'annual'}.get(target_interval, target_interval)
            return {
                "status": "success",
                "message": f"Your free trial continues for {remaining_days} more days, then your {label} plan starts.",
                "subscription": (
                    new_subscription.model_dump() if new_subscription else current_subscription.model_dump()
                ),
                "days_remaining": remaining_days,
                "schedule_id": None,
            }

        # Same plan, different interval (e.g. monthly→annual): schedule for end of period.
        schedule = None
        try:
            schedule = stripe.SubscriptionSchedule.create(from_subscription=stripe_sub['id'])
            phases, phase1_discounts = schedule_discounts.build_upgrade_schedule_phases(
                schedule,
                stripe_sub,
                ctx,
                current_price_id=current_price_id,
                target_price_id=request.price_id,
                option_currency=option_currency,
                resolved_promo_id=resolved_promo_id,
                stripe_module=stripe,
            )
            modified_schedule = stripe.SubscriptionSchedule.modify(
                schedule.id,
                phases=phases,
                metadata={'uid': uid, 'upgrade_type': f'{current_plan.value}_{target_interval}'},
            )  # phase1 carries active discounts and resolved_promo_id
            schedule_discounts.verify_schedule_phase1_discounts(modified_schedule, phase1_discounts)
        except Exception:
            if schedule is None:
                schedule_discounts.restore_if_needed(stripe_sub['id'], ctx, stripe_module=stripe)
            else:
                schedule_discounts.rollback_failed_schedule_modify(
                    stripe_sub['id'], schedule.id, ctx.prior_coupon_schedule, stripe_module=stripe
                )
            raise

        logger.info(f"Scheduled interval change for user {uid}: {current_plan.value} monthly -> {target_interval}")

        remaining_seconds = stripe_sub['current_period_end'] - int(time.time())
        remaining_days = max(0, remaining_seconds // 86400)

        return {
            "status": "success",
            "message": f"Upgrade scheduled! Your monthly plan continues for {remaining_days} more days, then automatically switches to annual.",
            "subscription": current_subscription.model_dump(),
            "days_remaining": remaining_days,
            "schedule_id": schedule.id,
        }

    except HTTPException:
        raise
    except stripe.error.CardError as e:
        logger.warning(f"Stripe declined subscription change for user {uid}: {sanitize(str(e))}")
        raise HTTPException(
            status_code=402,
            detail=_stripe_client_error_detail(
                e, "Payment for the plan change was declined. Your current subscription remains active."
            ),
        )
    except stripe.error.InvalidRequestError as e:
        logger.error(f"Stripe rejected subscription change: {sanitize(str(e))}")
        detail = str(e.user_message) if hasattr(e, 'user_message') and e.user_message else str(e)
        raise HTTPException(status_code=400, detail=detail)
    except Exception as e:
        logger.error(f"Error processing subscription change: {sanitize(str(e))}")
        raise HTTPException(status_code=500, detail="Failed to process subscription change. Please try again.")


class CancelSubscriptionRequest(BaseModel):
    reason: Optional[str] = None
    reason_details: Optional[str] = None


def _stop_plan_renewal(subscription_id: str, stripe_sub, *, before_write: Callable[[], None] | None = None):
    stripe_status = stripe_sub.get('status') or 'unknown'
    keep_until = prepaid_year.cancel_end(stripe_sub, int(time.time()))  # a Shopify prepaid year ends at its end
    if keep_until is not None or not stripe_utils.cancellation_confirmed(stripe_sub):
        customer_id = stripe_sub.get('customer')
        if not customer_id:
            raise HTTPException(status_code=400, detail="No customer ID found for subscription.")
        if stripe_status == 'unknown':
            raise ValueError('Missing Stripe subscription status')

        if stripe_sub.get('schedule'):
            return stripe_utils.cancel_scheduled_subscription(
                subscription_id, stripe_sub, keep_until, int(time.time()), before_write=before_write
            )
        if before_write:
            before_write()
        stripe_sub = stripe_utils.cancel_subscription(subscription_id, keep_until=keep_until)
    return stripe_sub, None, None


def _plan_target_owned(uid: str, sub, customers: set[str]) -> bool:
    metadata = sub.get('metadata') or {}
    if metadata.get('app_id'):
        return False
    if metadata.get('uid'):
        return metadata['uid'] == uid
    return sub.get('customer') in customers


@router.delete('/v1/payments/subscription', response_model=PaymentStatusMessageResponse)
@fresh_reader
def cancel_subscription_endpoint(
    request: CancelSubscriptionRequest = CancelSubscriptionRequest(),
    response: Response = None,
    uid: str = Depends(auth.get_current_user_uid),
):
    subscription = users_db.get_user_subscription(uid, read_only=True)
    if subscription.provider == 'play':
        raise HTTPException(status_code=409, detail=play_stripe_guard.PLAY_MANAGED_DETAIL)
    stored_id = subscription.stripe_subscription_id
    stripe_status = 'unknown'
    forfeited_discount_schedule: Optional[str] = None
    kept_prepaid = False
    try:
        renewal_state = users_db.stripe_renewal_state(uid) if stored_id else {}
        renewal_revision = renewal_state.get('revision')
        stripe_sub = None
        if stored_id:
            try:
                stripe_sub = stripe.Subscription.retrieve(stored_id)
            except stripe.InvalidRequestError as e:
                if e.code != 'resource_missing' and e.http_status != 404:
                    raise

        if stripe_sub is not None:
            if prepaid_code_config.is_prepaid_subscription(stripe_sub):
                # Cancelling would move its end to this month's end and lose the prepaid months.
                raise HTTPException(status_code=409, detail=PREPAID_PLAN_DETAIL)

            metadata = stripe_sub.get('metadata') or {}
            if metadata.get('app_id') or (metadata.get('uid') and metadata['uid'] != uid):
                raise HTTPException(
                    status_code=409, detail="Your subscription changed. Refresh your plan and try again."
                )

            stripe_status = stripe_sub.get('status') or 'unknown'
            if not stripe_sub.get('customer') and not stripe_utils.cancellation_confirmed(stripe_sub):
                raise HTTPException(status_code=400, detail="No customer ID found for subscription.")
        customers = {
            customer
            for customer in ((stripe_sub or {}).get('customer'), users_db.get_stripe_customer_id(uid))
            if customer
        }
        targets, discovery_complete = stripe_utils.plan_cancellation_ids(uid, customers)
        # Keep the stored subscription actionable until all extra renewals are confirmed.
        confirmed = False
        ordered = sorted(targets - {stored_id})
        if stored_id and stripe_sub is not None:
            ordered.append(stored_id)
        for target in ordered:
            live = stripe_sub if target == stored_id else stripe.Subscription.retrieve(target)
            if target != stored_id and (
                not _plan_target_owned(uid, live, customers) or prepaid_code_config.is_prepaid_subscription(live)
            ):
                continue
            stripe_status = live.get('status') or 'unknown'
            updated, forfeited, prepaid_end = _stop_plan_renewal(target, live)
            stripe_status = updated.get('status') or 'unknown'
            forfeited_discount_schedule = forfeited or forfeited_discount_schedule
            kept_prepaid = kept_prepaid or prepaid_end is not None
            confirmed = True
        if stored_id and stripe_sub is not None:
            if stripe_status in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
                users_db.clear_stripe_renewal_state(uid, stored_id)
            elif not users_db.set_stripe_renewal_state(
                uid,
                stored_id,
                cancel_at_period_end=True,
                expected_revision=renewal_revision,
            ):
                raise HTTPException(
                    status_code=409, detail="Your subscription changed. Refresh your plan and try again."
                )
        if not discovery_complete:
            logger.warning('Subscription cancellation unconfirmed: plan discovery incomplete')
            raise HTTPException(status_code=503, detail="Could not check all subscriptions. Please try again.")
        if not confirmed and stored_id:
            raise HTTPException(status_code=404, detail="Stripe subscription not found.")
        if not confirmed:
            raise HTTPException(status_code=400, detail="No active Stripe subscription found.")
        if request.reason:
            users_db.set_user_cancellation_feedback(uid, request.reason, request.reason_details)

        logger.info('Subscription cancellation recorded: stripe_status=%s', stripe_status)
        if forfeited_discount_schedule:
            logger.info('Cancellation forfeited a discount on schedule_id=%s', forfeited_discount_schedule)
            if response is not None:
                response.headers['X-Omi-Cancel-Warning'] = 'upcoming_discount_forfeited'
            message = "Subscription scheduled for cancellation. Your upcoming scheduled discount was forfeited."
            if kept_prepaid:
                message = "Your upcoming promotion was forfeited. Your subscription will end after your prepaid year."
        elif kept_prepaid:
            message = "Your subscription will end after your prepaid year. You will not be charged for renewal."
        elif stripe_status in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
            message = "Subscription already canceled."
        else:
            message = "Subscription scheduled for cancellation."
        return {"status": "ok", "message": message}
    except HTTPException:
        raise
    except stripe_utils.CancellationUnconfirmed as e:
        logger.warning('Subscription cancellation unconfirmed: stripe_status=%s', stripe_status)
        raise HTTPException(
            status_code=503, detail="Could not confirm cancellation with Stripe. Please try again."
        ) from e
    except stripe.error.StripeError as e:
        logger.error('Error canceling subscription: stripe_status=%s', stripe_status)
        raise HTTPException(
            status_code=500,
            detail=_stripe_client_error_detail(e, "Could not cancel subscription. Please try again."),
        ) from e
    except Exception as e:
        logger.error('Error canceling subscription: stripe_status=%s', stripe_status)
        raise HTTPException(status_code=500, detail="Could not cancel subscription. Please try again.") from e


async def _schedule_payment_recovery_notification(
    background_tasks: BackgroundTasks | None,
    uid: str,
    subscription_obj: Mapping,
    previous_attributes: Mapping | None,
    persisted_subscription: Subscription,
    billing_owner_confirmed: bool,
    event_created: Optional[int] = None,
) -> None:
    """Stamp first-charge grace after persistence, then apply push switches and quiet hours."""
    renewal_enabled = payment_recovery_notification_enabled()
    trial_mode = trial_decline_push_mode()
    if (
        not billing_owner_confirmed
        or (not renewal_enabled and trial_mode == 'off' and not subscription_obj.get('trial_end'))
        or persisted_subscription.stripe_subscription_id != subscription_obj.get('id')
        or not billing_recovery.payment_recovery_transition(subscription_obj, previous_attributes)
    ):
        return

    latest_invoice = subscription_obj.get('latest_invoice')
    invoice = latest_invoice if isinstance(latest_invoice, Mapping) else None
    if invoice is None and isinstance(latest_invoice, str) and latest_invoice:
        invoice = await run_blocking(stripe_executor, lambda: stripe.Invoice.retrieve(latest_invoice).to_dict())
    invoice_id = invoice.get('id') if invoice is not None else None
    if not isinstance(invoice_id, str) or not invoice_id.strip():
        invoice_id = latest_invoice if isinstance(latest_invoice, str) else None
    if not isinstance(invoice_id, str) or not invoice_id.strip():
        raise ValueError('Payment recovery notification requires a current invoice id')
    issue = billing_recovery.payment_recovery_issue(uid, subscription_obj, previous_attributes, invoice)
    if issue is None:
        return
    if issue.kind == billing_recovery.TRIAL_CHARGE_DECLINED and isinstance(event_created, int):
        await run_blocking(db_executor, cloud_admission_grace.stamp, uid, invoice_id.strip(), event_created)
    if not billing_recovery.can_notify(issue, invoice) or not billing_recovery.push_switched_on(
        issue, renewal_enabled, trial_mode
    ):
        return
    if issue.kind == billing_recovery.TRIAL_CHARGE_DECLINED:
        try:
            time_zone = await run_blocking(db_executor, notification_db.get_user_time_zone, uid)
        except Exception:
            record_fallback(
                component='webhook',
                from_mode='trial_decline_time_zone',
                to_mode='quiet_hours',
                reason='unavailable',
                outcome='degraded',
                log=logger,
            )
            time_zone = None
        hour = payment_recovery_push.local_hour(time_zone)
        quiet = payment_recovery_push.in_quiet_hours(hour)
        if trial_mode == 'dry_run' or quiet:
            # Claims nothing. No later webhook re-triggers this invoice; a quiet skip is left to the
            # notifications job as a pending marker (uid, invoice id, event time and this mode only).
            if quiet:
                created = event_created if isinstance(event_created, int) else int(time.time())
                await run_blocking(
                    db_executor, trial_decline_store.add_pending, uid, invoice_id.strip(), created, trial_mode
                )
            logger.info(
                'trial decline push skipped mode=%s quiet=%s uid=%s invoice=%s local_hour=%s',
                trial_mode,
                quiet,
                uid,
                invoice_id.strip(),
                hour,
            )
            return
    title, body = billing_recovery.notification_copy(issue)
    claimed = await run_blocking(db_executor, claim_payment_recovery_notification, uid, invoice_id.strip())
    if not claimed:
        return

    intent = NotificationIntent(
        user_id=uid,
        title=title,
        body=body,
        source=payment_recovery_push.PAYMENT_RECOVERY_NOTIFICATION_SOURCE,
        kind=NotificationKind.PAYMENT_RECOVERY,
        data=dict(payment_recovery_push.PAYMENT_RECOVERY_NOTIFICATION_DATA),
    )
    if background_tasks is not None:
        background_tasks.add_task(dispatch_notification, intent)
    else:
        # Direct Python callers have no FastAPI response task container.
        await dispatch_notification_async(intent)


async def _record_trial_decline_owner_state(uid: str, subscription_obj: Mapping, event_created: object) -> None:
    """Keep the owner's newest Stripe state for the deferred trial decline push.

    The stored subscription cannot tell past_due from cancelled and keeps no invoice id, so the job
    that sends a deferred push checks this instead of Stripe: status, a scheduled cancel, whether a
    retry is scheduled (only when the event carries the invoice), and the latest invoice id.
    Live Stripe subscription events carry latest_invoice as an id, so in production the retry
    field stays empty; the end of retries reaches the pass as the cancel event Stripe sends.

    Off records only while markers written before the switch went off are still waiting (one
    EXISTS per event, nothing once the set has expired), so a cancel or a payment in the off
    window is not missed when the switch comes back. An off-mode Redis error is logged, not raised.
    """
    if not isinstance(event_created, int):
        return
    latest_invoice = subscription_obj.get('latest_invoice')
    retry_scheduled = None
    if isinstance(latest_invoice, Mapping):
        if 'next_payment_attempt' in latest_invoice:
            retry_scheduled = bool(latest_invoice.get('next_payment_attempt'))
        latest_invoice = latest_invoice.get('id')
    state = (
        uid,
        event_created,
        str(subscription_obj.get('status') or ''),
        bool(subscription_obj.get('cancel_at_period_end') or subscription_obj.get('cancel_at')),
        retry_scheduled,
        latest_invoice.strip() if isinstance(latest_invoice, str) else '',
    )
    if trial_decline_push_mode() != 'off':
        await run_blocking(db_executor, trial_decline_store.record_owner_state, *state)
        return
    try:
        # A waiting automatic-move push (yearly-decline-step-down) is checked against this state too;
        # without that test's rule there is none, and nothing more is read.
        if await run_blocking(db_executor, trial_decline_store.pending_exists) or (
            auto_monthly_runner.rule_active() and await run_blocking(db_executor, auto_monthly_store.pushes_exist)
        ):
            await run_blocking(db_executor, trial_decline_store.record_owner_state, *state)
    except Exception as error:
        logger.warning('trial decline owner state skipped mode=off error_type=%s', type(error).__name__)
        # The state may now be stale: a cancel or payment in the off window was not recorded.
        record_fallback(
            component='webhook',
            from_mode='trial_decline_owner_state',
            to_mode='skip_state_write',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )


async def _schedule_trial_ending_notification(
    background_tasks: BackgroundTasks | None, subscription_obj: Mapping
) -> None:
    """Remind a trialing reader before the first charge (`customer.subscription.trial_will_end`).

    Only the account whose stored subscription is this one is reminded; a stale or foreign
    subscription sends nothing. Pre-claim failures propagate so Stripe retries the event.
    """
    subscription_id = subscription_obj.get('id')
    uid = (subscription_obj.get('metadata') or {}).get('uid')
    if not uid or not isinstance(subscription_id, str):
        return
    stored = await run_blocking(db_executor, users_db.get_user_subscription, uid)
    if stored is None or stored.stripe_subscription_id != subscription_id:
        return
    items = (subscription_obj.get('items') or {}).get('data') or []
    first_price = (items[0].get('price') or {}) if items else {}
    local_currency_trial = subscription_obj.get('currency') and subscription_obj.get('currency') != first_price.get(
        'currency'
    )
    discount = subscription_obj.get('discount') or {}
    coupon_by_id = isinstance(discount, Mapping) and isinstance(discount.get('coupon'), str)
    if local_currency_trial or coupon_by_id:
        # The charged amount needs a Stripe read: the Price's currency option, or a coupon sent as an id.
        body = await run_blocking(
            stripe_executor,
            functools.partial(trial_reminder.trial_ending_reminder_body, retrieve_coupon=stripe.Coupon.retrieve),
            uid,
            subscription_obj,
            int(time.time()),
        )
    else:
        body = trial_reminder.trial_ending_reminder_body(uid, subscription_obj, int(time.time()))
    if body is None:
        return
    claimed = await run_blocking(
        db_executor, claim_trial_ending_notification, uid, subscription_id, int(subscription_obj['trial_end'])
    )
    if not claimed:
        return
    intent = NotificationIntent(
        user_id=uid,
        title=trial_reminder.TRIAL_ENDING_NOTIFICATION_TITLE,
        body=body,
        source='stripe_trial_will_end',
        kind=NotificationKind.TRIAL_ENDING,
        data={'type': 'trial_ending', 'navigate_to': '/settings'},
    )
    if background_tasks is not None:
        background_tasks.add_task(dispatch_notification, intent)
    else:
        await dispatch_notification_async(intent)


def _update_checkout_subscription_metadata(uid: str, session: dict) -> None:
    """Converge account and optional order attribution from verified Stripe objects."""
    subscription_id = session.get('subscription')
    if not subscription_id:
        return
    stripe_sub = stripe.Subscription.retrieve(subscription_id)
    subscription_obj = stripe_sub.to_dict() if stripe_sub else {}
    promotion_ids = stripe_utils.checkout_promotion_code_ids(session)
    if not promotion_ids and (subscription_obj.get('discounts') or subscription_obj.get('discount')):
        # Legacy or non-expanded Checkout payloads can omit total_details. Discount IDs
        # themselves are not resolvable, so ask Stripe for the authoritative expansion.
        stripe_sub = stripe.Subscription.retrieve(subscription_id, expand=['discounts'])
        subscription_obj = stripe_sub.to_dict() if stripe_sub else {}
        promotion_ids = stripe_utils.subscription_promotion_code_ids(subscription_obj)
    items = (subscription_obj.get('items') or {}).get('data') or []
    price_id = items[0]['price']['id'] if items else None
    sub_type = get_plan_type_from_price_id(price_id).value if price_id else 'unknown'

    if len(promotion_ids) > 1:
        logger.warning('Ignoring ambiguous Checkout promotion attribution')
    promotion_id = promotion_ids[0] if len(promotion_ids) == 1 else None
    attribution = {}
    if promotion_id:
        # The signed Session supplies only the discount reference. Fresh server-side
        # retrieval is the sole authority for issuer-written provenance and code ID.
        promotion = stripe.PromotionCode.retrieve(promotion_id, expand=['coupon'])
        if promotion.get('id') == promotion_id:
            attribution = stripe_utils.promotion_code_attribution(promotion)
        else:
            logger.warning('Ignoring mismatched Checkout promotion attribution')

    metadata = {
        **(subscription_obj.get('metadata') or {}),
        'uid': uid,
        'sub_type': sub_type,
    }
    if promotion_id:
        metadata['redeemed_promotion_code_id'] = promotion_id
    metadata = stripe_utils.merge_promotion_attribution(metadata, attribution)
    stripe.Subscription.modify(subscription_id, metadata=metadata)


@router.post('/v1/stripe/webhook', tags=['v1', 'stripe', 'webhook'], response_model=PaymentMutationResponse)
async def stripe_webhook(
    request: Request, stripe_signature: str = Header(None), background_tasks: BackgroundTasks = None
):
    payload = await request.body()

    try:
        event = stripe_utils.parse_event(payload, stripe_signature)
    except ValueError as e:
        raise HTTPException(status_code=400, detail="Invalid payload")
    except stripe.error.SignatureVerificationError as e:
        raise HTTPException(status_code=400, detail="Invalid signature")

    async def run_db(function, *args, **kwargs):
        return await run_blocking(db_executor, function, *args, **kwargs)

    result = await dispatch_with_ledger(event, lambda: _handle_stripe_event(event, background_tasks), run_db)
    if background_tasks is not None:
        background_tasks.tasks.insert(0, BackgroundTask(observe_verified_event, event))
    else:
        await observe_verified_event(event)
    # Last, after the response and every other background task: tells Superwall about a
    # subscription its paywall sold. Reads no entitlement state and cannot fail the webhook.
    if background_tasks is not None and superwall_revenue.wants(event):
        background_tasks.add_task(superwall_revenue.report_stripe_event, event)
    return result


PLAY_CHECKOUT_REFUSED = 'Checkout refused: Google Play already bills this user.'


async def _restore_paid_cancel_grace(invoice: dict, subscription_obj: dict) -> None:
    """Grant the paid-through grace once a canceled subscription's latest invoice is paid late.

    A dunning cancel projects Basic while the renewal invoice is still open; paying
    that invoice afterwards (hosted invoice link, a settling bank debit) pays the
    period, so the grace that the cancel withheld applies now. A row the cancel kept
    to an earlier date (a paid Shopify month before an unpaid year) moves to the paid
    one; a date is never shortened here. Only the user's stored subscription for this
    same canceled subscription is changed.
    """
    now = int(time.time())
    invoice_id = invoice.get('id')
    if not invoice_id or invoice.get('status', 'paid') != 'paid' or _latest_invoice_id(subscription_obj) != invoice_id:
        return
    subscription_obj = await run_blocking(stripe_executor, cancel_grace_reads.with_discounts, subscription_obj)
    if not _cancel_grace_window_open(subscription_obj, now):
        return
    uid = (subscription_obj.get('metadata') or {}).get('uid')
    if not uid:
        customer_id = subscription_obj.get('customer')
        user = (
            await run_blocking(db_executor, users_db.get_user_by_stripe_customer_id, customer_id)
            if customer_id
            else None
        )
        uid = user.get('uid') if user else None
    if not uid:
        return
    subscription_id = subscription_obj.get('id')
    if await _deletion_webhook_blocks_entitlement(uid, subscription_id):
        return
    current = await run_blocking(db_executor, users_db.get_existing_user_subscription, uid)
    if current is None or current.stripe_subscription_id != subscription_id or current.provider is not None:
        return
    # The event invoice is paid (checked above); a refund since then ends the grace (rule 6).
    kept_until = await run_blocking(
        stripe_executor, cancel_grace_reads.grace_end, subscription_obj, now, dict(invoice, status='paid')
    )
    restored = _build_subscription_from_stripe_object(
        subscription_obj, grant_cancel_grace=True, now=now, kept_until=kept_until
    )
    if restored is None or not is_paid_plan(restored.plan):
        return
    if is_paid_plan(current.plan) and (current.current_period_end or 0) >= (restored.current_period_end or 0):
        return
    active_paid = await run_blocking(stripe_executor, find_active_paid_subscription_for_user, uid)
    if active_paid and active_paid.stripe_subscription_id != subscription_id:
        logger.info(f"Late payment for user {uid} adds no grace: active paid sub {active_paid.stripe_subscription_id}.")
        return
    try:
        await run_blocking(db_executor, conversations_db.unlock_all_conversations, uid)
        await run_blocking(db_executor, memories_db.unlock_all_memories, uid)
        await run_blocking(db_executor, action_items_db.unlock_all_action_items, uid)
        await run_blocking(db_executor, users_db.update_user_subscription, uid, restored.model_dump())
    except FirestoreNotFound:
        logger.warning(f"Stripe webhook: user {uid} not found in Firestore, skipping late-paid grace restore")
        return
    await run_blocking(db_executor, set_credits_invalidation_signal, uid)
    logger.info(
        f"Early-cancel paid-through grace for user {uid}: invoice {invoice_id} paid after cancel of sub "
        f"{subscription_id}; keeping plan until {restored.current_period_end}."
    )


class _GraceUntouched(Exception):
    """An invoice or refund event that leaves entitlement alone; carries the webhook response."""

    def __init__(self, response: dict | None = None):
        super().__init__('grace untouched')
        self.response = response or {"status": "success"}


async def _stored_cancel_grace(
    invoice_id: str | None, subscription_id: str | None, statuses: tuple[str, ...] = ('canceled',)
):
    """(uid, canceled subscription, stored grace row) when the user's stored row is still its paid grace.

    Acts only when the invoice is the latest invoice of a subscription in one of
    ``statuses`` (canceled; past_due too for a dunning grace) and that subscription is the user's stored paid subscription, so a voided
    invoice that a live subscription superseded (e.g. the monthly switch voiding
    the old yearly invoice) or a replacement subscription never changes
    entitlement. Raises _GraceUntouched otherwise; a Stripe read failure raises
    so Stripe retries.
    """
    if not subscription_id or not invoice_id:
        raise _GraceUntouched()
    try:
        subscription_obj = await run_blocking(stripe_executor, lambda: stripe.Subscription.retrieve(subscription_id))
    except stripe.error.InvalidRequestError as e:
        if e.code == 'resource_missing':
            raise _GraceUntouched() from None
        raise
    if subscription_obj.get('status') not in statuses or _latest_invoice_id(subscription_obj) != invoice_id:
        raise _GraceUntouched()
    metadata = subscription_obj.get('metadata') or {}
    if metadata.get('app_id'):
        raise _GraceUntouched()
    uid = metadata.get('uid')
    if not uid:
        customer_id = subscription_obj.get('customer')
        user = (
            await run_blocking(db_executor, users_db.get_user_by_stripe_customer_id, customer_id)
            if customer_id
            else None
        )
        uid = user.get('uid') if user else None
    if not uid:
        raise _GraceUntouched()
    if await _deletion_webhook_blocks_entitlement(uid, subscription_id):
        raise _GraceUntouched({"status": "success", "message": "Account deletion is in progress."})
    current = await run_blocking(db_executor, users_db.get_existing_user_subscription, uid)
    if (
        current is None
        or current.stripe_subscription_id != subscription_id
        or current.provider is not None
        or current.status != SubscriptionStatus.active
        or not is_paid_plan(current.plan)
    ):
        raise _GraceUntouched()
    return uid, await run_blocking(stripe_executor, cancel_grace_reads.with_discounts, subscription_obj), current


async def _end_unpaid_cancel_grace(event: dict) -> dict:
    """End a paid-through or past_due dunning grace whose period's invoice was voided or marked uncollectible."""
    invoice = event['data']['object']
    try:
        uid, subscription_obj, current = await _stored_cancel_grace(
            invoice.get('id'), _invoice_subscription_id(invoice), statuses=('canceled', 'past_due')
        )
    except _GraceUntouched as untouched:
        return untouched.response
    if await run_blocking(stripe_executor, cancel_grace_reads.grace_end, subscription_obj, int(time.time()), invoice):
        return {"status": "success"}  # a paid Shopify term runs to its date whatever its latest invoice
    basic = project_subscription(subscription_obj, None, get_basic_plan_limits())
    return await _write_cancel_grace_end(event, uid, subscription_obj, current, basic)


async def _end_refunded_cancel_grace(event: dict) -> dict:
    """End or shorten a paid-through grace once a refund or credit note returns the period's unused time.

    Support often cancels at once and refunds a minute later, after
    customer.subscription.deleted already granted the grace. charge.refunded and
    credit_note.created recompute the canceled subscription with the same builder;
    a grace the refund does not cover stays, one with an earlier date left (a paid
    Shopify month under a refunded year) is cut to it, never lengthened, and a different
    active paid subscription is left to its own events (the stale-downgrade shield).
    """
    invoice_id = _stripe_id(event['data']['object'].get('invoice'))
    try:
        if not invoice_id:
            raise _GraceUntouched()
        try:
            invoice = await run_blocking(
                stripe_executor, lambda: stripe.Invoice.retrieve(invoice_id, expand=cancel_grace_reads.INVOICE_EXPAND)
            )
        except stripe.error.InvalidRequestError as e:
            if e.code == 'resource_missing':
                raise _GraceUntouched() from None
            raise
        uid, subscription_obj, current = await _stored_cancel_grace(invoice_id, _invoice_subscription_id(invoice))
    except _GraceUntouched as untouched:
        return untouched.response
    now = int(time.time())
    kept_until = await run_blocking(stripe_executor, cancel_grace_reads.grace_end, subscription_obj, now, invoice)
    rebuilt = _build_subscription_from_stripe_object(
        subscription_obj, grant_cancel_grace=True, now=now, kept_until=kept_until
    )
    if rebuilt is None:
        return {"status": "success"}
    if is_paid_plan(rebuilt.plan) and (rebuilt.current_period_end or 0) >= (current.current_period_end or 0):
        return {"status": "success"}
    active_paid = await run_blocking(stripe_executor, find_active_paid_subscription_for_user, uid)
    if active_paid and active_paid.stripe_subscription_id != subscription_obj.get('id'):
        logger.info(f"Refund for user {uid} leaves grace: active paid sub {active_paid.stripe_subscription_id} exists.")
        return {"status": "success"}
    return await _write_cancel_grace_end(event, uid, subscription_obj, current, rebuilt)


def _promo_fallback_subscription(uid: str, now: int) -> Optional[Subscription]:
    """Restore an unexpired ``subscription_promo`` floor when a paid Stripe subscription ends."""
    promo = users_db.get_user_subscription_promo(uid)
    payload = promo_subscription_payload(promo, now=datetime.fromtimestamp(now, tz=timezone.utc))
    if payload is None:
        return None
    plan = PlanType(payload['plan'])
    return Subscription(**payload, limits=get_plan_limits(plan))


async def _write_cancel_grace_end(
    event: dict, uid: str, subscription_obj: dict, current: Subscription, basic: Subscription
) -> dict:
    """Store ``basic`` (or an unexpired promo fallback / shortened paid grace) over ``current``;
    the transaction rechecks the row and deletion authority."""
    target = basic
    if not is_paid_plan(target.plan):
        promo_fallback = await run_blocking(db_executor, _promo_fallback_subscription, uid, int(time.time()))
        if promo_fallback is not None:
            target = promo_fallback
    try:
        outcome = await run_blocking(
            db_executor, users_db.update_user_subscription, uid, target.model_dump(), expected_stripe_grace=current
        )
    except FirestoreNotFound:
        logger.warning(f"Stripe webhook: user {uid} not found in Firestore, skipping {event['type']} grace end")
        return {"status": "success"}
    if outcome == 'deleting':
        return {"status": "success", "message": "Account deletion is in progress."}
    if outcome == 'changed':
        raise HTTPException(status_code=503, detail='Subscription term changed while ending invoice grace')
    if outcome == 'applied':
        await run_blocking(db_executor, set_credits_invalidation_signal, uid)
        change = (
            f'Shortened (to {basic.current_period_end})'
            if is_paid_plan(basic.plan)
            else ('Restored promo after ending' if is_paid_plan(target.plan) else 'Ended')
        )
        logger.info(
            f"{change} paid-through grace for user {uid}: {event['type']} {event['data']['object'].get('id')} "
            f"for canceled sub {subscription_obj.get('id')}."
        )
    return {"status": "success"}


@router.post(
    stripe_handover_retry.PATH, include_in_schema=False, dependencies=[Depends(stripe_handover_retry.verify_task)]
)
async def retry_stripe_handover(task: stripe_handover_retry.Retry | stripe_handover_retry.HoldCheck):
    if isinstance(task, stripe_handover_retry.HoldCheck):
        if not await run_blocking(db_executor, account_deletion_blocks_user_work, task.uid):
            await run_blocking(db_executor, task.observe)
        return {"status": "success"}
    return await _handle_stripe_event({}, retry=task)


@fresh_reader
async def _handle_stripe_event(
    event: dict, background_tasks: BackgroundTasks | None = None, *, retry: stripe_handover_retry.Retry | None = None
):
    started = time.monotonic()
    attempt = stripe_handover_retry.Decision(retry)
    try:
        if retry:
            attempt.outcome = 'ignored'
            if await run_blocking(db_executor, account_deletion_blocks_user_work, retry.uid):
                return {"status": "success"}
            loaded = await retry.load()
            if not loaded:
                return {"status": "success"}
            event = loaded
        return await _apply_stripe_event(event, background_tasks, attempt)
    except HTTPException as exc:
        if exc.status_code == 503 and attempt.wake:
            await attempt.defer(event['created'], stripe_subscription_replacement.SEARCH_SETTLE_SECONDS)
        else:
            attempt.outcome = 'error'
        raise
    except Exception as exc:
        attempt.outcome = 'error'
        if attempt.wake and not retry:
            logger.warning('Stripe handover unavailable (%s)', type(exc).__name__)
            await attempt.defer(event['created'], stripe_subscription_replacement.SEARCH_SETTLE_SECONDS)
            raise HTTPException(503, 'Checking replacement subscription') from None
        if retry:
            raise HTTPException(503, 'Handover retry unavailable') from None
        raise
    finally:
        if retry or attempt.wake or event.get('type') in SUBSCRIPTION_EVENTS:
            attempt.observe(started)


async def _apply_handover_schedule(uid: str, event: dict, attempt: stripe_handover_retry.Decision) -> dict:
    """A late schedule cannot overwrite a different binding or skip the second-customer check."""
    attempt.outcome = 'ignored'
    schedule = event['data']['object']
    sid = schedule['subscription']
    previous, fields = await run_blocking(
        db_executor, users_db.get_existing_user_subscription_and_fields, uid, ('stripe_customer_id', HANDOVER_FIELD)
    )
    customer = fields.get('stripe_customer_id')
    if (
        not previous
        or previous.provider is not None
        or previous.stripe_subscription_id != sid
        or not customer
        or schedule.get('customer') not in (None, customer)
        or (schedule.get('metadata') or {}).get('app_id')
    ):
        return {"status": "success"}
    expected = fields.get(HANDOVER_FIELD)
    binding = stripe_handover_retry.fingerprint(uid, customer, previous, expected)
    if attempt.retry and attempt.retry.binding != binding:
        return {"status": "success"}
    attempt.wake = stripe_handover_retry.Retry(uid=uid, event=event['id'], binding=binding)
    live = (await run_blocking(stripe_executor, stripe.Subscription.retrieve, sid)).to_dict()
    tags = live.get('metadata') or {}
    if live.get('id') != sid or live.get('customer') != customer or tags.get('uid') != uid or tags.get('app_id'):
        return {"status": "success"}
    projected = _build_subscription_from_stripe_object(live, **await _schedule_cancel_grace(live))
    if not projected:
        raise HTTPException(503, 'Schedule projection unavailable')
    now = int(time.time())
    decision = schedule_transition(event, projected, now)
    candidate = decision.next_state
    if candidate is None:
        return {"status": "success"}
    handover = adopted = None
    if live.get('status') in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
        handover = StripeHandover(expected)
        found = await stripe_subscription_replacement.resolve(
            uid,
            dict(event, data={'object': live}),
            now,
            not is_paid_plan(candidate.plan),
            _build_subscription_from_stripe_object,
            handover,
            previous,
            customer,
        )
        if found:
            candidate, snapshot = found
            adopted = snapshot['customer']
    if (
        attempt.retry
        and await run_blocking(db_executor, stripe_checkout.rollout, uid, stripe_handover_retry.RULE) == 'legacy'
    ):
        return {"status": "success"}
    saved = await run_blocking(
        db_executor,
        users_db.update_user_subscription,
        uid,
        candidate.model_dump(),
        stripe_write=StripeSubscriptionWrite(previous, adopted, customer, handover),
    )
    if saved == 'changed':
        raise HTTPException(503, 'Subscription changed during schedule reconciliation')
    if saved == 'deleting':
        return {"status": "success", "message": "Account deletion is in progress."}
    attempt.outcome = 'adopted' if adopted else ('retained' if is_paid_plan(candidate.plan) else 'ended')
    await run_blocking(db_executor, set_credits_invalidation_signal, uid)
    if 'clear_fair_use' in decision.effects and not adopted:
        await run_blocking(db_executor, clear_fair_use_on_upgrade, uid)
    return {"status": "success"}


async def _apply_stripe_event(
    event: dict, background_tasks: BackgroundTasks | None, attempt: stripe_handover_retry.Decision
):
    if event['type'] == 'customer.subscription.trial_will_end':
        await _schedule_trial_ending_notification(background_tasks, event['data']['object'])
        return {"status": "success", "message": "Trial ending reminder handled."}

    if event['type'] == 'checkout.session.completed':
        session = event['data']['object']
        client_reference_id = session.get('client_reference_id')

        # App payments for creators
        session_metadata = session.get('metadata') or {}
        if session_metadata.get('app_id'):
            logger.info(f"Payment completed for session: {session['id']}")
            app_id = session_metadata['app_id']
            uid = session.get('client_reference_id')
            if not uid or len(uid) < 4:
                raise HTTPException(status_code=400, detail="Invalid client")
            uid = uid[4:]

            if await _deletion_webhook_blocks_entitlement(uid, session.get('subscription')):
                return {"status": "success", "message": "Account deletion is in progress."}

            current_period_end = None
            if session.get("subscription"):
                subscription_id = session["subscription"]
                try:
                    await run_blocking(
                        db_executor, apps_db.record_paid_app_subscription_id, uid, app_id, subscription_id
                    )
                except Exception as error:
                    # Acknowledge only when a later cancel can find this purchase without Stripe Search.
                    logger.warning('App subscription checkout receipt failed: %s', type(error).__name__)
                    raise HTTPException(503, 'App subscription receipt unavailable') from error
                try:
                    subscription = await run_blocking(
                        stripe_executor,
                        stripe_utils.modify_subscription,
                        subscription_id,
                        metadata={"uid": uid, "app_id": app_id},
                    )
                except Exception:  # modify_subscription logs; keep granting the app as before
                    subscription = None
                current_period_end = subscription.get('current_period_end') if subscription else None
                # Store the customer ID for app subscription so that it is easy to cancel the subscription
                customer_id = session.get("customer")
                if customer_id:
                    await run_blocking(db_executor, set_user_app_sub_customer_id, app_id, uid, customer_id)
            await run_blocking(db_executor, paid_app, app_id, uid, current_period_end)

        # Regular user subscription - check for sub_type metadata or client_reference_id
        elif client_reference_id or session_metadata.get('sub_type'):
            # Get uid from client_reference_id or fallback to metadata
            uid = client_reference_id or session_metadata.get('uid')

            if not uid:
                # It should not happen, ref id might be missing but never the metadata
                logger.error(f"[WEBHOOK ERROR] No uid found in checkout session {session.get('id')}")
                return {"status": "error", "message": "No user identifier found"}

            if await _deletion_webhook_blocks_entitlement(uid, session.get('subscription')):
                return {"status": "success", "message": "Account deletion is in progress."}

            logger.info(
                f"Processing subscription for user {uid} (from {'client_reference_id' if client_reference_id else 'metadata'})"
            )

            # Verify user exists before processing — the subscription getter has
            # create-on-miss behavior that would resurrect a deleted user's doc
            if not await run_blocking(db_executor, users_db.get_user_profile, uid):
                logger.warning(
                    f"Stripe webhook: user {uid} not found in Firestore, " f"skipping checkout session processing"
                )
                return {"status": "success"}

            incoming = session.get('subscription')
            token = uuid.uuid4().hex
            completed = None
            try:
                old_ids, canceling = set(), set()
                if incoming:
                    old_ids, canceling = await run_blocking(db_executor, stripe_checkout.claim, uid, token, incoming)
            except stripe_checkout.CheckoutBusy as error:
                raise HTTPException(status_code=503, detail="Checkout is already processing.") from error
            try:
                # An incomplete Basic row is not a completed paid checkout;
                # preserve the existing duplicate/replacement decision in pure code.
                existing_subscription = await run_blocking(db_executor, users_db.get_user_valid_subscription, uid)
                if play_stripe_guard.live_play_row(existing_subscription) and session.get('subscription'):
                    await play_stripe_guard.refuse_stripe_for_play_subscriber(uid, session['subscription'])
                    return {"status": "success", "message": PLAY_CHECKOUT_REFUSED}
                checkout_decision = transition(
                    existing_subscription,
                    ResolvedStripeEvent(event['type'], session.get('subscription'), None, int(time.time())),
                )
                if 'cancel_old_subscription' in checkout_decision.effects:
                    old_ids.add(existing_subscription.stripe_subscription_id)
                if incoming and (old_ids or canceling):
                    try:
                        winner = await run_blocking(
                            stripe_executor,
                            _confirm_checkout_replacement,
                            uid,
                            token,
                            incoming,
                            old_ids,
                            canceling,
                            existing_subscription.stripe_subscription_id if existing_subscription else None,
                        )
                    except Exception as error:
                        logger.warning('Subscription cancellation unconfirmed: checkout replacement')
                        raise HTTPException(status_code=503, detail="Checkout reconciliation pending.") from error
                    if winner != incoming:
                        completed = winner
                        return {"status": "success", "message": "Checkout superseded."}
                if checkout_decision.outcome == 'duplicate_checkout':
                    completed = incoming
                    logger.warning(f"Duplicate webhook event for existing subscription: {session.get('subscription')}")
                    # Code-bearing replays can converge optional provenance, but legacy
                    # discount-free duplicate Checkouts must not gain a Stripe dependency.
                    if stripe_utils.checkout_promotion_code_ids(session):
                        try:
                            await run_blocking(stripe_executor, _update_checkout_subscription_metadata, uid, session)
                        except Exception:
                            logger.warning(
                                'Optional Checkout attribution update failed; continuing entitlement reconciliation'
                            )
                    # The paid plan is already stored. Stripe retries this
                    # delivery when unlock raises. Do not acknowledge it until
                    # unlock and the idempotent fair-use clear both finish:
                    # the first delivery writes metadata uid only after that
                    # clear, so this retry is what drops free_exhausted.
                    await run_blocking(db_executor, _unlock_paid_content, uid)
                    await run_blocking(db_executor, clear_fair_use_on_upgrade, uid)
                    return {"status": "success", "message": "Subscription already processed."}
                persisted = await run_blocking(stripe_executor, _update_subscription_from_session, uid, session, token)
                if persisted:
                    completed = incoming
            except stripe_checkout.CheckoutBusy as error:
                raise HTTPException(status_code=503, detail="Checkout lease expired.") from error
            finally:
                if incoming:
                    try:
                        await run_blocking(db_executor, stripe_checkout.finish, uid, token, completed)
                    except stripe_checkout.CheckoutBusy as error:
                        raise HTTPException(status_code=503, detail="Checkout lease expired.") from error
            await run_blocking(db_executor, set_credits_invalidation_signal, uid)
            # A stored paid label with a missing, zero, or past period is Basic
            # on get_user_valid_subscription. Unlock only an open paid period.
            subscription = await run_blocking(db_executor, users_db.get_user_valid_subscription, uid)
            period_open = subscription is not None and _paid_period_still_open(
                subscription.current_period_end, datetime.fromtimestamp(time.time(), tz=timezone.utc)
            )
            if subscription and is_paid_plan(subscription.plan) and period_open:
                await run_blocking(db_executor, conversations_db.unlock_all_conversations, uid)
                await run_blocking(db_executor, memories_db.unlock_all_memories, uid)
                await run_blocking(db_executor, action_items_db.unlock_all_action_items, uid)
                await run_blocking(db_executor, clear_fair_use_on_upgrade, uid)
                if funded_processing_enabled(uid):
                    from utils.processing_backlog_worker import checkout_completed_async

                    await checkout_completed_async(uid, event, session, existing_subscription, subscription)
            if persisted is False and webhook_ledger_enabled():
                return RetryableBillingSkip(status='success')
            subscription_id = session.get('subscription')
            if subscription_id:
                try:
                    await run_blocking(stripe_executor, _update_checkout_subscription_metadata, uid, session)
                except Exception:
                    # Optional provenance and the pre-existing best-effort metadata write
                    # must never become an entitlement or notification dependency.
                    logger.warning('Optional Checkout attribution update failed; continuing entitlement reconciliation')

                # Send paid notification if applicable
                try:
                    stripe_sub = await run_blocking(
                        stripe_executor, lambda: stripe.Subscription.retrieve(subscription_id)
                    )
                    if stripe_sub:
                        subscription_obj = stripe_sub.to_dict()
                        if subscription_obj and subscription_obj['items']['data']:
                            price_id = subscription_obj['items']['data'][0]['price']['id']
                            try:
                                plan_type = get_plan_type_from_price_id(price_id)
                                if is_paid_plan(plan_type):
                                    await send_subscription_paid_personalized_notification(uid)
                            except ValueError:
                                logger.warning(
                                    f"Ignoring checkout session for subscription with unknown price_id: {price_id}"
                                )
                except Exception as e:
                    logger.error(f"Error retrieving subscription for notification: {sanitize(str(e))}")

    if event['type'] in [
        'customer.subscription.updated',
        'customer.subscription.deleted',
        'customer.subscription.created',
    ]:
        subscription_obj = event['data']['object']
        record_subscription_event(
            stripe_event_type=event['type'],
            subscription_obj=subscription_obj,
            previous_attributes=(event.get('data') or {}).get('previous_attributes'),
        )
        # A creator-app (marketplace) subscription is not the consumer plan: invoice.paid renews its
        # app entitlement, and its snapshot must never read or write users/{uid}.subscription.
        if creator_app_subscription_isolation_enabled() and (subscription_obj.get('metadata') or {}).get('app_id'):
            return {"status": "success"}
        uid = (subscription_obj.get('metadata') or {}).get('uid')

        if not uid:
            customer_id = subscription_obj.get('customer')
            if not customer_id:
                return {"status": "success", "message": "No customer ID or UID in subscription event."}

            user = await run_blocking(db_executor, users_db.get_user_by_stripe_customer_id, customer_id)
            if user and user.get('uid'):
                uid = user['uid']

        if uid:
            if not attempt.retry and await _deletion_webhook_blocks_entitlement(uid, subscription_obj.get('id')):
                return {"status": "success", "message": "Account deletion is in progress."}
            # A portal or Support cancellation can cut short a prepaid year or discard a future discount.
            if (
                not attempt.retry
                and event['type'] == 'customer.subscription.updated'
                and (
                    prepaid_year.scheduled_cancel(subscription_obj)
                    or prepaid_year.cut_short(subscription_obj, int(time.time()))
                )
            ):
                kept = await run_blocking(stripe_executor, stripe_utils.keep_prepaid_year, subscription_obj['id'])
                subscription_obj = kept or subscription_obj
            guarded = await run_blocking(db_executor, stripe_binding_guard, uid)
            previous_subscription = previous_customer = previous_paid_id = None
            handover = None
            verified_renewal = False
            if attempt.retry:
                # Unlike the default-off webhook gate, an unavailable switch must retry a queued decision.
                if (
                    await run_blocking(db_executor, stripe_checkout.rollout, uid, stripe_handover_retry.RULE)
                    == 'legacy'
                ):
                    return {"status": "success"}
                opted_in = True
            else:
                opted_in = await run_blocking(db_executor, handover_enabled, uid)
            read_fields = ('stripe_customer_id', HANDOVER_FIELD)
            if guarded or opted_in:
                previous_subscription, fields = await run_blocking(
                    db_executor, users_db.get_existing_user_subscription_and_fields, uid, read_fields
                )
                previous_customer = fields.get('stripe_customer_id')
                if opted_in:
                    attempt.outcome = 'ignored'
                    if previous_subscription and previous_subscription.stripe_subscription_id and not previous_customer:
                        # The stored owner has no customer binding to compare against.
                        if (
                            previous_subscription.provider is None
                            and previous_subscription.stripe_subscription_id != subscription_obj.get('id')
                        ):
                            return {"status": "success"}
                    if previous_subscription and previous_customer and previous_subscription.stripe_subscription_id:
                        binding = stripe_handover_retry.fingerprint(
                            uid, previous_customer, previous_subscription, fields.get(HANDOVER_FIELD)
                        )
                        if attempt.retry and attempt.retry.binding != binding:
                            return {"status": "success"}
                        if previous_subscription.provider is None and (
                            previous_customer != subscription_obj.get('customer')
                            or previous_subscription.stripe_subscription_id == subscription_obj.get('id')
                        ):
                            guarded = True
                            attempt.wake = stripe_handover_retry.Retry(uid=uid, event=event['id'], binding=binding)
                    if attempt.retry and not attempt.wake:
                        return {"status": "success"}
                now = int(time.time())
                previous_paid_id = (
                    previous_subscription.stripe_subscription_id
                    if previous_subscription
                    and previous_subscription.status == SubscriptionStatus.active
                    and is_paid_plan(previous_subscription.plan)
                    else None
                )
                keep_current = (
                    guarded
                    and previous_subscription
                    and previous_subscription.provider is None
                    and previous_paid_id
                    and previous_paid_id != subscription_obj.get('id')
                    and subscription_obj.get('status') in late_subscription_event.LIVE_PAID_STATUSES
                    and (
                        not previous_subscription.current_period_end or previous_subscription.current_period_end >= now
                    )
                    and not await stripe_subscription_replacement.redeems_trial(
                        uid, previous_subscription, previous_customer, subscription_obj, now
                    )
                )
                if (
                    opted_in
                    and previous_subscription
                    and previous_subscription.provider is None
                    and previous_subscription.stripe_subscription_id
                    and previous_customer
                ):
                    expected = fields.get(HANDOVER_FIELD)
                    same_id = previous_subscription.stripe_subscription_id == subscription_obj.get('id')
                    same_customer = previous_customer == subscription_obj.get('customer')
                    if same_id and not same_customer:
                        return {"status": "success"}
                    if (
                        same_id
                        and subscription_obj.get('status') in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES
                        and (
                            (subscription_obj.get('metadata') or {}).get('uid') != uid
                            or (subscription_obj.get('metadata') or {}).get('app_id')
                        )
                    ):
                        return {"status": "success"}
                    hold = (expected or {}).get('hold') or {}
                    if hold and previous_subscription.current_period_end == hold.get('until'):
                        if (
                            same_id
                            and subscription_obj.get('status') in late_subscription_event.LIVE_PAID_STATUSES
                            and event['created'] <= hold['created']
                        ):
                            return {"status": "success"}
                        if hold['original'] <= now:
                            keep_current = False
                    if not same_customer:
                        live = await stripe_subscription_replacement.other_customer_event(
                            uid,
                            event,
                            previous_subscription,
                            previous_customer,
                            expected,
                            bool(keep_current),
                            _build_subscription_from_stripe_object,
                            attempt,
                        )
                        if not live and not keep_current:
                            return {"status": "success"}
                        if live:
                            subscription_obj = live
                            verified_renewal = True
                    if verified_renewal or (
                        same_id and subscription_obj.get('status') in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES
                    ):
                        handover = StripeHandover(expected)
                    elif same_id:
                        attempt.wake = None
                if keep_current:
                    from utils.observability.billing_ledger import BINDING_KEPT

                    BINDING_KEPT.inc()
                    logger.info('stripe_binding_guard result=kept_active')
                    return {"status": "success"}
            previous = event['data'].get('previous_attributes') or {}
            if 'cancel_at_period_end' in previous and subscription_obj.get('status') in ('active', 'trialing'):
                # A portal edit can change renewal, but the event may be delayed.
                # Reread Stripe against a local revision before changing the display fence.
                renewal = await run_blocking(db_executor, users_db.stripe_renewal_state, uid)
                event_subscription_id = subscription_obj.get('id')
                if renewal.get('revision') and renewal.get('subscription_id') == event_subscription_id:
                    live = await run_blocking(stripe_executor, stripe.Subscription.retrieve, event_subscription_id)
                    live_flag = live.get('cancel_at_period_end')
                    if live.get('status') in ('active', 'trialing') and isinstance(live_flag, bool):
                        confirmed = stripe_utils.cancellation_confirmed(live)
                        saved_renewal = await run_blocking(
                            db_executor,
                            users_db.set_stripe_renewal_state,
                            uid,
                            event_subscription_id,
                            cancel_at_period_end=confirmed,
                            expected_revision=renewal['revision'],
                        )
                        if saved_renewal and previous_subscription and previous_paid_id == event_subscription_id:
                            previous_subscription = previous_subscription.model_copy(
                                update={'cancel_at_period_end': confirmed}
                            )
            now = int(time.time())
            graced = await run_blocking(stripe_executor, cancel_grace_reads.with_discounts, subscription_obj)
            kept_until = (
                await run_blocking(stripe_executor, cancel_grace_reads.grace_end, graced, now)
                if _cancel_grace_window_open(graced, now)
                else None
            )
            # Recheck live only for eligible owners so a late past_due event never undoes a cancel.
            dunning_grace = stripe_dunning_grace.local_candidate(subscription_obj, now, uid) and await run_blocking(
                stripe_executor, stripe_dunning_grace.live_renewal_payable, subscription_obj, now, uid
            )
            new_subscription = _build_subscription_from_stripe_object(
                subscription_obj,
                grant_cancel_grace=True,
                now=now,
                kept_until=kept_until,
                grant_dunning_grace=dunning_grace,
            )
            dunning_grace = dunning_grace and new_subscription is not None and is_paid_plan(new_subscription.plan)
            stale_guard = late_subscription_event.guard_enabled()
            if new_subscription and stale_guard and not verified_renewal and is_paid_plan(new_subscription.plan):
                live_subscription = await run_blocking(
                    stripe_executor, late_subscription_event.resolve_stale_paid_snapshot, subscription_obj
                )
                if live_subscription is not None:
                    if live_subscription.get('status') not in late_subscription_event.LIVE_PAID_STATUSES:
                        logger.info(
                            f"Ignoring late {event['type']} (sub {subscription_obj.get('id')}) for user {uid}: "
                            "Stripe no longer reports the subscription as active."
                        )
                        return {"status": "success", "message": "Late subscription event ignored."}
                    logger.info(
                        f"Projecting live state for late {event['type']} (sub {subscription_obj.get('id')}) "
                        f"for user {uid}: a newer paid snapshot already landed."
                    )
                    subscription_obj = live_subscription
                    new_subscription = _build_subscription_from_stripe_object(
                        subscription_obj, grant_cancel_grace=True, now=now, kept_until=kept_until
                    )
            if new_subscription:
                if not guarded:
                    previous_subscription, fields = await run_blocking(
                        db_executor, users_db.get_existing_user_subscription_and_fields, uid, read_fields
                    )
                if not opted_in and await stripe_subscription_replacement.preserve_after_rollback(
                    uid, event, previous_subscription, fields
                ):
                    return {"status": "success"}
                # A dunning-grace candidate never cancels or refunds: like a past_due downgrade, the stale
                # shield below keeps a live Play row untouched.
                if (
                    is_paid_plan(new_subscription.plan)
                    and not dunning_grace
                    and subscription_obj.get('status') in ('active', 'trialing', 'past_due')
                    and play_stripe_guard.live_play_row(previous_subscription)
                ):
                    await play_stripe_guard.refuse_stripe_for_play_subscriber(
                        uid, subscription_obj['id'], subscription_obj
                    )
                    return {"status": "success", "message": PLAY_CHECKOUT_REFUSED}
                # Resolve prior entitlement before reconciliation; emit only
                # after the authoritative write so stale deletion is not churn.
                billing_owner_confirmed = False
                try:
                    owner = await run_blocking(db_executor, users_db.get_user_profile, uid)
                    if owner:
                        billing_owner_confirmed = True
                        if (
                            previous_subscription
                            and previous_subscription.stripe_subscription_id
                            and previous_subscription.status == SubscriptionStatus.active
                            and is_paid_plan(previous_subscription.plan)
                        ):
                            previous_paid_id = previous_subscription.stripe_subscription_id
                except Exception:
                    logger.warning(
                        'Stripe billing product telemetry owner lookup skipped for event=%s',
                        event.get('type'),
                        exc_info=True,
                    )
                # Preserve the existing stale-downgrade guard before looking up
                # an alternative Stripe subscription. Decisions are pure;
                # all customer/storage IO remains in this adapter.
                current_subscription = None
                active_paid = None
                replacement_snapshot = None
                # A paid-through canceled snapshot or a past_due dunning grace is
                # downgrade-shaped for the stale shield: a newer stored paid sub or
                # an adoptable active paid sub must still win over the grace candidate.
                if (
                    not is_paid_plan(new_subscription.plan)
                    or subscription_obj.get('status') == 'canceled'
                    or dunning_grace
                ):
                    event_sub_id = subscription_obj.get('id')
                    current_subscription = (
                        previous_subscription
                        if guarded
                        else await run_blocking(db_executor, users_db.get_existing_user_subscription, uid)
                    )
                    if preserves_current_paid_subscription(current_subscription, event_sub_id, now):
                        logger.info(
                            f"Ignoring downgrade from {event['type']} (sub {event_sub_id}) for user {uid}: "
                            f"stored paid sub {current_subscription.stripe_subscription_id} is still valid."
                        )
                        return {"status": "success"}
                    if guarded and not handover:
                        from utils.subscription import _find_active_paid_subscription_for_customer

                        active_paid = await run_blocking(
                            stripe_executor,
                            _find_active_paid_subscription_for_customer,
                            uid,
                            previous_customer,
                            verify_customer=True,
                        )
                    elif not guarded:
                        active_paid = await run_blocking(stripe_executor, find_active_paid_subscription_for_user, uid)
                    if (
                        guarded
                        and not active_paid
                        and event_sub_id
                        and (previous_paid_id == event_sub_id or (handover and handover.expected))
                        and subscription_obj.get('status') in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES
                    ):
                        found = await stripe_subscription_replacement.resolve(
                            uid,
                            event,
                            now,
                            not is_paid_plan(new_subscription.plan),
                            _build_subscription_from_stripe_object,
                            handover,
                            previous_subscription,
                            previous_customer,
                        )
                        if found:
                            active_paid, replacement_snapshot = found
                    if active_paid and active_paid.stripe_subscription_id != event_sub_id:
                        logger.info(
                            f"Ignoring downgrade from {event['type']} (sub {event_sub_id}) for user {uid}: "
                            f"a different active paid sub {active_paid.stripe_subscription_id} exists."
                        )
                decision_candidate = new_subscription
                # Paid-through grace applies only when the canceled event belongs
                # to the user's current subscription (the portal cancel flow). A
                # canceled snapshot for a different, superseded subscription id
                # keeps main's downgrade semantics: project Basic and let the
                # stale guard / replacement adoption decide.
                grace_candidate = (
                    subscription_obj.get('status') == 'canceled'
                    and is_paid_plan(new_subscription.plan)
                    and (
                        current_subscription is None
                        or current_subscription.stripe_subscription_id == subscription_obj.get('id')
                    )
                )
                if (
                    subscription_obj.get('status') == 'canceled'
                    and is_paid_plan(new_subscription.plan)
                    and not grace_candidate
                ):
                    decision_candidate = project_subscription(subscription_obj, None, get_basic_plan_limits())
                decision = transition(
                    None,
                    ResolvedStripeEvent(
                        event['type'],
                        subscription_obj.get('id'),
                        decision_candidate,
                        now,
                        active_paid,
                        billing_owner_confirmed,
                        grace_paid=grace_candidate or dunning_grace,
                        adopt_live_same_subscription=stale_guard,
                    ),
                )
                if decision.next_state is None:
                    raise ValueError('Subscription transition requires a projected state')
                new_subscription = decision.next_state
                projected_stripe_subscription = new_subscription
                if (
                    not is_paid_plan(new_subscription.plan)
                    and subscription_obj.get('status') in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES
                    and not _cancel_grace_window_open(graced, now)
                ):
                    promo_fallback = await run_blocking(db_executor, _promo_fallback_subscription, uid, now)
                    if promo_fallback is not None:
                        logger.info(
                            f"Restoring unexpired promo plan {promo_fallback.plan.value} for user {uid} "
                            f"until {promo_fallback.current_period_end} after terminal Stripe sub "
                            f"{subscription_obj.get('id')}."
                        )
                        new_subscription = promo_fallback
                adopted_active_paid = decision.adopted_active_paid
                if adopted_active_paid and new_subscription.stripe_subscription_id == subscription_obj.get('id'):
                    logger.info(
                        f"Ignoring late downgrade from {event['type']} (sub {subscription_obj.get('id')}) for user "
                        f"{uid}: Stripe lists the subscription as active paid; keeping the live state."
                    )
                elif adopted_active_paid:
                    logger.info(
                        f"Early-cancel paid-through grace for user {uid}: adopted replacement paid sub "
                        f"{new_subscription.stripe_subscription_id} over canceled event sub "
                        f"{subscription_obj.get('id')}."
                    )
                elif (
                    is_paid_plan(new_subscription.plan)
                    and decision.outcome != 'preserved_current'
                    and subscription_obj.get('status') == 'canceled'
                ):
                    logger.info(
                        f"Early-cancel paid-through grace for user {uid}: keeping plan until period end "
                        f"for canceled sub {subscription_obj.get('id')}."
                    )
                elif dunning_grace and decision.outcome == 'projected':
                    logger.info(
                        f"Stripe dunning grace for user {uid}: keeping plan while past_due sub "
                        f"{subscription_obj.get('id')} cohort={stripe_dunning_grace_source(uid)}"
                    )
                try:
                    if guarded:
                        if (
                            attempt.retry
                            and await run_blocking(
                                db_executor, stripe_checkout.rollout, uid, stripe_handover_retry.RULE
                            )
                            == 'legacy'
                        ):
                            return {"status": "success"}
                        customer_id = replacement_snapshot.get('customer') if replacement_snapshot else None
                        if 'set_customer' in decision.effects:
                            customer_id = subscription_obj.get('customer')
                        saved = await run_blocking(
                            db_executor,
                            users_db.update_user_subscription,
                            uid,
                            _subscription_write_data(
                                new_subscription,
                                replacement_snapshot or subscription_obj,
                                None if adopted_active_paid else event.get('data', {}).get('previous_attributes'),
                            ),
                            stripe_write=StripeSubscriptionWrite(
                                previous_subscription, customer_id, previous_customer, handover
                            ),
                        )
                        if saved == 'deleting':
                            return {"status": "success", "message": "Account deletion is in progress."}
                        if saved == 'changed':
                            from utils.observability.billing_ledger import BINDING_CHANGED

                            BINDING_CHANGED.inc()
                            raise HTTPException(status_code=503, detail='Subscription changed during reconciliation')
                        if handover:
                            attempt.outcome = (
                                'adopted'
                                if replacement_snapshot or verified_renewal
                                else ('retained' if is_paid_plan(new_subscription.plan) else 'ended')
                            )
                    if 'unlock_conversations' in decision.effects:
                        # An adopted replacement keeps its own customer identity;
                        # the incoming event belongs to the stale subscription.
                        if not guarded and 'set_customer' in decision.effects:
                            customer_id = subscription_obj.get('customer')
                            if customer_id:
                                await run_blocking(db_executor, users_db.set_stripe_customer_id, uid, customer_id)
                        await run_blocking(db_executor, conversations_db.unlock_all_conversations, uid)
                        await run_blocking(db_executor, memories_db.unlock_all_memories, uid)
                        await run_blocking(db_executor, action_items_db.unlock_all_action_items, uid)
                    if not guarded:
                        await run_blocking(
                            db_executor,
                            users_db.update_user_subscription,
                            uid,
                            _subscription_write_data(
                                new_subscription,
                                subscription_obj,
                                event.get('data', {}).get('previous_attributes'),
                            ),
                        )
                    event_subscription_id = subscription_obj.get('id')
                    if subscription_obj.get('status') in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES and isinstance(
                        event_subscription_id, str
                    ):
                        await run_blocking(
                            db_executor,
                            users_db.clear_stripe_renewal_state,
                            uid,
                            event_subscription_id,
                        )
                    await _record_trial_decline_owner_state(uid, subscription_obj, event.get('created'))
                    # An adopted live state means this event is late or belongs to a replaced
                    # subscription: never send a declined-payment push for it.
                    if not adopted_active_paid:
                        await _schedule_payment_recovery_notification(
                            background_tasks,
                            uid,
                            subscription_obj,
                            event.get('data', {}).get('previous_attributes'),
                            projected_stripe_subscription,
                            billing_owner_confirmed,
                            event.get('created'),
                        )
                    # Emit after the durable write; replacement adoption is
                    # reconciliation, not an incoming-event start or churn.
                    if 'billing_telemetry' in decision.effects:
                        from utils.observability.billing_webhook import schedule_billing_webhook_events

                        await schedule_billing_webhook_events(
                            background_tasks,
                            uid=uid,
                            stripe_event_id=str(event.get('id') or ''),
                            stripe_event_created=event.get('created'),
                            stripe_event_type=event['type'],
                            subscription_obj=subscription_obj,
                            previous_attributes=event.get('data', {}).get('previous_attributes'),
                            previous_paid_subscription_id=previous_paid_id,
                            resulting_paid_subscription_id=(
                                new_subscription.stripe_subscription_id
                                if new_subscription.status == SubscriptionStatus.active
                                and is_paid_plan(new_subscription.plan)
                                else None
                            ),
                        )
                    await run_blocking(db_executor, set_credits_invalidation_signal, uid)
                    if 'clear_fair_use' in decision.effects:
                        await run_blocking(db_executor, clear_fair_use_on_upgrade, uid)
                    if funded_processing_enabled(uid) and not adopted_active_paid:
                        from utils.processing_backlog_worker import subscription_changed_async

                        await subscription_changed_async(
                            uid, event, subscription_obj, current_subscription, new_subscription
                        )
                    logger.info(f"Subscription for user {uid} updated from webhook event: {event['type']}.")
                except FirestoreNotFound:
                    logger.warning(
                        f"Stripe webhook: user {uid} not found in Firestore, "
                        f"skipping subscription update for event {event['type']}"
                    )
            else:
                subscription_id = subscription_obj.get('id', 'unknown')
                price_id = 'unknown'
                sub_items = (subscription_obj.get('items') or {}).get('data') or []
                if sub_items and isinstance(sub_items, list) and isinstance(sub_items[0], dict):
                    price_id = (sub_items[0].get('price') or {}).get('id', 'unknown')
                logger.warning(
                    f"Stripe webhook: could not build subscription for user {uid}, "
                    f"subscription {subscription_id}, price {price_id} — unknown price ID"
                )
                return RetryableBillingSkip(status='success')

    # Handle subscription schedule events
    if event['type'] in [
        'subscription_schedule.completed',
        'subscription_schedule.updated',
        'subscription_schedule.canceled',
    ]:
        schedule_obj = event['data']['object']
        uid = (schedule_obj.get('metadata') or {}).get('uid')

        if uid:
            if not attempt.retry and await _deletion_webhook_blocks_entitlement(uid, schedule_obj.get('subscription')):
                return {"status": "success", "message": "Account deletion is in progress."}
            if schedule_obj.get('subscription') and schedule_obj.get('status') in ('completed', 'canceled'):
                if attempt.retry or await run_blocking(db_executor, handover_enabled, uid):
                    return await _apply_handover_schedule(uid, event, attempt)
                current, fields = await run_blocking(
                    db_executor,
                    users_db.get_existing_user_subscription_and_fields,
                    uid,
                    ('stripe_customer_id', HANDOVER_FIELD),
                )
                if await stripe_subscription_replacement.preserve_after_rollback(uid, event, current, fields):
                    return {"status": "success"}
            if schedule_obj.get('status') == 'completed':
                try:
                    if schedule_obj.get('subscription'):
                        new_subscription_id = schedule_obj['subscription']
                        new_stripe_sub = await run_blocking(
                            stripe_executor, lambda: stripe.Subscription.retrieve(new_subscription_id)
                        )
                        new_stripe_obj = new_stripe_sub.to_dict()
                        new_subscription = _build_subscription_from_stripe_object(
                            new_stripe_obj, **await _schedule_cancel_grace(new_stripe_obj)
                        )
                        if not new_subscription:
                            logger.warning(
                                f"Could not build subscription from scheduled upgrade for user {uid}, "
                                f"subscription {new_subscription_id} — unknown price ID"
                            )
                            return RetryableBillingSkip(status='success')
                        else:
                            decision = schedule_transition(event, new_subscription, int(time.time()))
                            if decision.next_state is None:
                                raise ValueError('Schedule transition requires a projected state')
                            new_subscription = decision.next_state
                            await run_blocking(
                                db_executor, users_db.update_user_subscription, uid, new_subscription.model_dump()
                            )
                            await run_blocking(db_executor, set_credits_invalidation_signal, uid)
                            if 'clear_fair_use' in decision.effects:
                                await run_blocking(db_executor, clear_fair_use_on_upgrade, uid)
                            logger.info(
                                f"Scheduled upgrade completed for user {uid}. New subscription: {new_subscription_id}"
                            )
                except FirestoreNotFound:
                    logger.warning(
                        f"Stripe webhook: user {uid} not found in Firestore, " f"skipping scheduled upgrade update"
                    )
                except HTTPException:
                    raise
                except Exception as e:
                    if isinstance(e, stripe.error.InvalidRequestError) and e.code == 'resource_missing':
                        logger.warning('Schedule subscription no longer exists in Stripe')
                        return {"status": "success"}
                    logger.error(f"Error updating subscription after scheduled upgrade: {sanitize(str(e))}")
                    if webhook_ledger_enabled():
                        raise HTTPException(503, "Subscription schedule update must be retried") from None
            elif schedule_obj.get('status') == 'canceled':
                try:
                    if schedule_obj.get('subscription'):
                        subscription_id = schedule_obj['subscription']
                        stripe_sub = await run_blocking(
                            stripe_executor, lambda: stripe.Subscription.retrieve(subscription_id)
                        )
                        subscription_obj = stripe_sub.to_dict()

                        new_subscription = _build_subscription_from_stripe_object(
                            subscription_obj, **await _schedule_cancel_grace(subscription_obj)
                        )
                        if not new_subscription:
                            logger.warning(
                                f"Could not build subscription from schedule cancellation for user {uid}, "
                                f"subscription {subscription_id} — unknown price ID"
                            )
                            return RetryableBillingSkip(status='success')
                        else:
                            decision = schedule_transition(event, new_subscription, int(time.time()))
                            if decision.next_state is None:
                                raise ValueError('Schedule transition requires a projected state')
                            new_subscription = decision.next_state
                            await run_blocking(
                                db_executor, users_db.update_user_subscription, uid, new_subscription.model_dump()
                            )
                            await run_blocking(db_executor, set_credits_invalidation_signal, uid)
                            logger.info(
                                f"Subscription schedule canceled for user {uid}. Subscription: {subscription_id}"
                            )
                except FirestoreNotFound:
                    logger.warning(
                        f"Stripe webhook: user {uid} not found in Firestore, " f"skipping schedule cancellation update"
                    )
                except HTTPException:
                    raise
                except Exception as e:
                    if isinstance(e, stripe.error.InvalidRequestError) and e.code == 'resource_missing':
                        logger.warning('Schedule subscription no longer exists in Stripe')
                        return {"status": "success"}
                    logger.error(f"Error updating subscription after schedule cancellation: {sanitize(str(e))}")
                    if webhook_ledger_enabled():
                        raise HTTPException(503, "Subscription schedule update must be retried") from None

    if event['type'] == 'invoice.payment_failed':
        # Test yearly-decline-step-down: the notice and the one automatic monthly charge follow a
        # failed Stripe attempt. Without an active rule nothing is read and Stripe is not called.
        if auto_monthly_runner.rule_active():
            # It may wait a minute for Stripe's next date: the answer and the event's other tasks do not.
            start_background_task(
                auto_monthly_runner.follow_payment_failed(event['data']['object']), name='auto_monthly_payment_failed'
            )
        return {"status": "success"}

    if event['type'] in ('invoice.voided', 'invoice.marked_uncollectible'):
        return await _end_unpaid_cancel_grace(event)

    if event['type'] in ('charge.refunded', 'credit_note.created'):
        return await _end_refunded_cancel_grace(event)

    if event['type'] in ['invoice.paid', 'invoice.payment_succeeded']:
        invoice = event['data']['object']
        subscription_id = _invoice_subscription_id(invoice)
        if subscription_id:
            try:
                try:
                    subscription = await run_blocking(
                        stripe_executor, lambda: stripe.Subscription.retrieve(subscription_id)
                    )
                except (stripe.error.APIConnectionError, stripe.error.RateLimitError, stripe.error.APIError) as error:
                    # A transient read failure must be retried: a 200 here would drop a late
                    # renewal payment (grace restore) or a paid app renewal for good.
                    raise HTTPException(503, f"Invoice subscription read: {type(error).__name__}") from None
                metadata = subscription.get('metadata') or {}
                app_id = metadata.get('app_id')
                uid = metadata.get('uid')
                if app_id and uid:
                    if await _deletion_webhook_blocks_entitlement(uid, subscription_id):
                        return {"status": "success", "message": "Account deletion is in progress."}
                    await run_blocking(db_executor, paid_app, app_id, uid, subscription.get('current_period_end'))
                    logger.info(f"Paid app entitlement renewed for user {uid}. App: {app_id}")
                if not app_id:
                    try:
                        await _restore_paid_cancel_grace(invoice, subscription)
                    except Exception as error:
                        raise HTTPException(503, f"Late-paid grace restore: {type(error).__name__}") from None
                if metadata.get(monthly_switch.SUPERSEDED_INVOICE_KEY):  # a failed void of the yearly invoice: retry
                    try:
                        await run_blocking(stripe_executor, monthly_switch.void_superseded, subscription)
                    except Exception as error:
                        raise HTTPException(503, f"Monthly switch void retry: {type(error).__name__}") from None
            except HTTPException:
                raise
            except Exception as e:
                logger.error(f"Error renewing paid app entitlement for subscription {subscription_id}: {e}")

    return {"status": "success"}


@router.post('/v1/stripe/connect/webhook', tags=['v1', 'stripe', 'webhook'], response_model=PaymentMutationResponse)
async def stripe_connect_webhook(request: Request, stripe_signature: str = Header(None)):
    payload = await request.body()

    try:
        event = stripe_utils.parse_connect_event(payload, stripe_signature)
    except ValueError as e:
        raise HTTPException(status_code=400, detail="Invalid payload")
    except stripe.error.SignatureVerificationError as e:
        raise HTTPException(status_code=400, detail="Invalid signature")

    if event['type'] == 'account.updated':
        # this event occurs for the connected account, check if the account is fully onboarded to set default method
        account = event['data']['object']
        if account['charges_enabled'] and account['details_submitted']:
            # account is fully onboarded
            uid = (account.get('metadata') or {}).get('uid')
            if uid and await run_blocking(db_executor, get_default_payment_method, uid) is None:
                await run_blocking(db_executor, set_default_payment_method, uid, 'stripe')

    return {"status": "success"}


@router.post("/v1/stripe/connect-accounts", response_model=StripeConnectAccountResponse)
def create_connect_account_endpoint(
    country: str | None = Query(default=None), uid: str = Depends(auth.get_current_user_uid)
):
    """
    Create a Stripe Connect account and return the account creation response
    """
    try:
        account_id = get_stripe_connect_account_id(uid)

        if account_id:
            account = refresh_connect_account_link(account_id)
        else:
            # Require a real user record before creating a Stripe Connect account, so a UID that is
            # valid in auth but missing from Firestore surfaces as a 404 rather than leaving an
            # orphaned Stripe account (cubic on #8567).
            if not get_user_profile(uid):
                raise HTTPException(status_code=404, detail="User not found")
            if country is None or country.strip() == "":
                raise HTTPException(status_code=400, detail="Country is required")
            account = create_connect_account(uid, country)
            set_stripe_connect_account_id(uid, account['account_id'])

        return account
    except stripe.error.StripeError as e:
        logger.error(f"Stripe error creating connect account for {uid}: {sanitize(str(e))}")
        raise HTTPException(
            status_code=400,
            detail=_stripe_client_error_detail(e, "Could not create Stripe account. Please try again."),
        )


@router.get('/v1/stripe/supported-countries', response_model=List[StripeSupportedCountryResponse])
def get_supported_countries():
    return stripe_utils.get_supported_countries()


@router.get("/v1/stripe/onboarded", response_model=StripeOnboardingStatusResponse, tags=['v1', 'stripe'])
def check_onboarding_status(uid: str = Depends(auth.get_current_user_uid)):
    """
    Check the onboarding status of a Connect account
    """
    try:
        account_id = get_stripe_connect_account_id(uid)
        if not account_id:
            return {"onboarding_complete": False}
        return {"onboarding_complete": is_onboarding_complete(account_id)}
    except stripe.error.StripeError as e:
        logger.error(f"Stripe error checking onboarding status for {uid}: {sanitize(str(e))}")
        raise HTTPException(
            status_code=400,
            detail=_stripe_client_error_detail(e, "Could not check onboarding status. Please try again."),
        )


@router.post("/v1/stripe/refresh/{account_id}", response_model=StripeConnectAccountResponse)
def refresh_account_link_endpoint(request: Request, account_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """
    Generate a fresh account link if the previous one expired
    """
    user_account_id = get_stripe_connect_account_id(uid)
    if not user_account_id or user_account_id != account_id:
        raise HTTPException(status_code=403, detail="Forbidden")

    try:
        account = refresh_connect_account_link(account_id)
        return account
    except stripe.error.StripeError as e:
        logger.error(f"Stripe error refreshing account link for {account_id}: {sanitize(str(e))}")
        raise HTTPException(
            status_code=400,
            detail=_stripe_client_error_detail(e, "Could not refresh account link. Please try again."),
        )


@router.get("/v1/stripe/return/{account_id}", response_class=HTMLResponse)
def stripe_return(account_id: str):
    """
    Handle the return flow from Stripe Connect account creation.
    Account onboarding status is updated via webhook and queried by authenticated
    clients at /v1/stripe/onboarded. This landing page provides user feedback without
    leaking account onboarding status to unauthenticated callers.
    """
    title = "Stripe Account Setup"
    message = "Your setup session has ended. You can now close this window and return to the app to verify your account status."

    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Return to App</title>
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            body {{                
                display: flex;
                flex-direction: column;
                justify-content: center;
                align-items: center;
                min-height: 100vh;
                margin: 0;
                padding: 20px;
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
                box-sizing: border-box;
            }}
            .heading {{
                font-size: clamp(20px, 5vw, 24px);
                font-weight: bold;
                margin-bottom: 20px;
                color: #333;
                text-align: center;
            }}
            .message {{
                font-size: clamp(14px, 4vw, 16px);
                color: #666;
                text-align: center;
                margin-bottom: 30px;
                max-width: 600px;
                line-height: 1.5;
            }}
            .close-instruction {{
                font-size: clamp(14px, 4vw, 16px);
                color: #4CAF50;
                text-align: center;
                margin-top: 20px;
            }}
        </style>
    </head>
    <body>
        <h1 class="heading">{title}</h1>
        <p class="message">{message}</p>
        <p class="close-instruction">You can now close this window and return to the app</p>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content)


@router.post("/v1/paypal/payment-details", response_model=PaymentMutationResponse)
def save_paypal_payment_details(data: SavePayPalPaymentDetailsRequest, uid: str = Depends(auth.get_current_user_uid)):
    """
    Save PayPal payment details (email and paypal.me link)
    """
    try:
        email = data.email.lower()
        paypalme_url = data.paypalme_url.lower()
        if paypalme_url and not paypalme_url.startswith('http'):
            paypalme_url = 'https://' + paypalme_url
        set_paypal_payment_details(uid, {'email': email, 'paypalme_url': paypalme_url})
        if get_default_payment_method(uid) is None:
            set_default_payment_method(uid, 'paypal')
        return {"status": "success"}
    except Exception as e:
        # Broad catch around a Firestore write — unlike the ValidationError/
        # StripeError sites elsewhere in this file (whose messages are
        # designed to be user-facing), an unexpected exception here could be
        # anything, so log the real detail server-side and don't echo it.
        logger.error(f"Failed to save PayPal payment details for uid={uid}: {e}")
        raise HTTPException(status_code=400, detail="Could not save PayPal payment details. Please try again.")


@router.get("/v1/paypal/payment-details", response_model=Optional[PayPalPaymentDetailsResponse])
def get_paypal_payment_details_endpoint(uid: str = Depends(auth.get_current_user_uid)):
    """
    Get the PayPal payment details for the user
    """
    details = get_paypal_payment_details(uid)
    # remove the starting https:// from the paypalme_url
    if details:
        details['paypalme_url'] = details.get('paypalme_url', '').replace('https://', '')
    return details


@router.get("/v1/payments/success", response_class=HTMLResponse)
def stripe_success(session_id: str = Query(...)):
    # The subscription is updated via webhook. This page is just for user feedback.
    return HTMLResponse(content="""
        <html>
            <head><title>Success</title></head>
            <body style="font-family: sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; flex-direction: column;">
                <h1>Payment Successful!</h1>
                <p>Your subscription is now active. You can close this window and return to the app.</p>
            </body>
        </html>
    """)


@router.get("/v1/payments/cancel", response_class=HTMLResponse)
def stripe_cancel():
    return HTMLResponse(content="""
        <html>
            <head><title>Cancelled</title></head>
            <body style="font-family: sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; flex-direction: column;">
                <h1>Payment Cancelled</h1>
                <p>Your payment process was cancelled. You can return to the app.</p>
            </body>
        </html>
    """)


def _customer_has_prepaid_subscription(customer_id: str) -> bool:
    """Any subscription that can still bill and carries the prepaid marker, read from Stripe itself."""
    subscriptions = stripe.Subscription.list(customer=customer_id, status='all', limit=20)
    return any(
        sub.get('status') not in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES
        and prepaid_code_config.is_prepaid_subscription(sub)
        for sub in subscriptions.data
    )


@router.post('/v1/payments/customer-portal', response_model=CustomerPortalSessionResponse)
def create_customer_portal_endpoint(uid: str = Depends(auth.get_current_user_uid)):
    """Create a Stripe Customer Portal session for managing payment methods and subscriptions."""
    # Released clients open this URL as-is; a Play subscriber is sent to Google Play's subscription center.
    current = users_db.get_user_subscription(uid)
    if current.provider == 'play':
        return {"url": play_billing_config.manage_subscription_url()}
    # The portal could renew, switch or cancel a prepaid no-card plan; it ends on its own.
    if current.prepaid:
        raise HTTPException(status_code=409, detail=PREPAID_PLAN_DETAIL)

    customer_id = users_db.get_stripe_customer_id(uid)

    # If no customer ID stored, try to get it from subscription
    if not customer_id:
        subscription = users_db.get_user_subscription(uid)
        if subscription and subscription.stripe_subscription_id:
            stripe_sub = stripe.Subscription.retrieve(subscription.stripe_subscription_id)
            customer_id = stripe_sub.customer
            if customer_id:
                users_db.set_stripe_customer_id(uid, customer_id)

    if not customer_id:
        raise HTTPException(status_code=400, detail="No Stripe customer found. Please create a subscription first.")

    # The stored row gets the prepaid marker only when the webhook lands; Stripe has it from creation.
    # A live paid non-prepaid row cannot sit next to a prepaid plan (redeem refuses a live plan), so only
    # a free, ended or unmarked row can be in that window and needs the Stripe read.
    live_paid_row = (
        is_paid_plan(current.plan)
        and current.status == SubscriptionStatus.active
        and (current.current_period_end or 0) >= int(time.time())
    )
    # Switch off and no prepaid marker on the row: nobody can be mid-redemption, so the portal is exactly
    # as before the feature (no extra Stripe read, no new failure mode). Cohort or on turns the read back on.
    if not live_paid_row and prepaid_code_config.mode() != 'off':
        try:
            has_prepaid = _customer_has_prepaid_subscription(customer_id)
        except stripe.error.StripeError as error:
            logger.error(f"Customer portal: could not read subscriptions for {uid}: {sanitize(str(error))}")
            raise HTTPException(status_code=503, detail="Could not verify your subscription. Please try again.")
        if has_prepaid:
            raise HTTPException(status_code=409, detail=PREPAID_PLAN_DETAIL)

    return_url = urljoin(base_url, 'v1/payments/portal-return')

    portal_session = stripe.billing_portal.Session.create(
        customer=customer_id,
        return_url=return_url,
    )

    return {"url": portal_session.url}


@router.get("/v1/payments/portal-return", response_class=HTMLResponse)
def portal_return():
    return HTMLResponse(content="""
        <html>
            <head><title>Portal Complete</title></head>
            <body style="font-family: sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; flex-direction: column;">
                <h1>Settings Updated</h1>
                <p>Your payment settings have been updated. You can close this window and return to the app.</p>
            </body>
        </html>
    """)


@router.get("/v1/payment-methods/status", response_model=PaymentMethodStatusResponse)
def get_payment_method_status(uid: str = Depends(auth.get_current_user_uid)):
    """Get the statuses of the payment methods for the user"""
    default_payment_method = get_default_payment_method(uid)

    # Check Stripe status
    stripe_account_id = get_stripe_connect_account_id(uid)
    stripe_status = 'not_connected'
    if stripe_account_id:
        stripe_status = 'connected' if is_onboarding_complete(stripe_account_id) else 'incomplete'

    # Check PayPal status
    paypal_status = 'connected' if get_paypal_payment_details(uid) else 'not_connected'

    return {"stripe": stripe_status, "paypal": paypal_status, "default": default_payment_method}


@router.post("/v1/payment-methods/default", response_model=PaymentMutationResponse)
def set_default_payment_method_endpoint(
    data: SetDefaultPaymentMethodRequest, uid: str = Depends(auth.get_current_user_uid)
):
    """Set the default payment method for the user"""
    method = data.method
    if method not in ['stripe', 'paypal']:
        raise HTTPException(status_code=400, detail="Invalid method")
    set_default_payment_method(uid, method)
    return {"status": "success"}


@router.get("/v1/apps/{app_id}/subscription", response_model=AppSubscriptionResponse)
def get_app_subscription(app_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """Get user's subscription for a specific app"""
    try:
        latest_subscription = find_app_subscription(app_id, uid, status_filter='all')
        subscription_ids = []
        if latest_subscription and latest_subscription.get('id'):
            subscription_ids.append(latest_subscription['id'])
        try:
            subscription_ids.extend(apps_db.get_paid_app_subscription_ids(uid, app_id))
        except Exception as error:
            logger.warning('App subscription receipts unavailable: %s', type(error).__name__)
        try:
            subscription_ids.extend(stripe_utils.find_app_subscription_ids(app_id, uid))
        except Exception as error:
            logger.warning('App subscription search unavailable: %s', type(error).__name__)

        has_cancellable_subscription = False
        for subscription_id in dict.fromkeys(subscription_ids):
            try:
                candidate = (
                    latest_subscription
                    if latest_subscription and latest_subscription.get('id') == subscription_id
                    else stripe.Subscription.retrieve(subscription_id)
                )
            except stripe.InvalidRequestError as error:
                if error.code == 'resource_missing' or error.http_status == 404:
                    continue
                logger.warning('App subscription status unavailable: %s', type(error).__name__)
                has_cancellable_subscription = True
                break
            except stripe.error.StripeError as error:
                logger.warning('App subscription status unavailable: %s', type(error).__name__)
                has_cancellable_subscription = True
                break
            if candidate.get('status') in stripe_utils.CANCELABLE_SUBSCRIPTION_STATUSES and not candidate.get(
                'cancel_at_period_end'
            ):
                has_cancellable_subscription = True
                break

        if latest_subscription:
            return {
                "has_cancellable_subscription": has_cancellable_subscription,
                "subscription": {
                    "id": latest_subscription.get('id'),
                    "status": latest_subscription.get('status'),
                    "current_period_end": latest_subscription.get('current_period_end'),
                    "cancel_at_period_end": latest_subscription.get('cancel_at_period_end'),
                    "price_id": (
                        latest_subscription.get('items', {}).get('data', [{}])[0].get('price', {}).get('id')
                        if latest_subscription.get('items', {}).get('data')
                        else None
                    ),
                    "customer_id": latest_subscription.get('customer'),
                },
            }

        return {"subscription": None, "has_cancellable_subscription": has_cancellable_subscription}
    except Exception as e:
        logger.error(f"Error getting app subscription: {e}")
        raise HTTPException(status_code=500, detail="Could not retrieve subscription information")


@router.delete("/v1/apps/{app_id}/subscription", response_model=AppSubscriptionCancelResponse)
def cancel_app_subscription(app_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """Cancel user's subscription for a specific app"""
    try:

        # A payment link makes a new customer + subscription per purchase, so cancel every live one.
        target_subscription = find_app_subscription(app_id, uid, status_filter='active')
        subscription_ids = []
        if target_subscription:
            if not target_subscription.get('id'):
                raise HTTPException(status_code=404, detail="Invalid subscription data")
            subscription_ids.append(target_subscription['id'])
        discovery_incomplete = False
        try:
            recorded_ids = apps_db.get_paid_app_subscription_ids(uid, app_id)
        except Exception as error:
            recorded_ids = []
            discovery_incomplete = True
            logger.warning('App subscription receipts unavailable: %s', type(error).__name__)
        subscription_ids = list(dict.fromkeys(subscription_ids + recorded_ids))
        try:
            # Legacy purchases predate the checkout receipt. Search can be stale or unavailable.
            legacy_ids = stripe_utils.find_app_subscription_ids(app_id, uid)
            subscription_ids = list(dict.fromkeys(subscription_ids + legacy_ids))
        except stripe.error.StripeError as error:
            discovery_incomplete = True
            logger.warning('Legacy app subscription search unavailable: %s', type(error).__name__)

        # Finish every known purchase before reporting partial progress.
        confirmed = False
        scheduled = False
        paid_through = None
        unconfirmed = discovery_incomplete
        for sub_id in subscription_ids:
            try:
                current = stripe.Subscription.retrieve(sub_id)
                metadata = current.get('metadata') or {}
                if (
                    (metadata.get('uid') and metadata['uid'] != uid)
                    or (metadata.get('app_id') and metadata['app_id'] != app_id)
                    or (sub_id not in recorded_ids and (metadata.get('uid') != uid or metadata.get('app_id') != app_id))
                ):
                    unconfirmed = True
                    continue
                status = current.get('status')
                if status in {'incomplete', 'paused'}:
                    continue
                if not stripe_utils.cancellation_confirmed(current):
                    if status not in stripe_utils.CANCELABLE_SUBSCRIPTION_STATUSES:
                        raise stripe_utils.CancellationUnconfirmed
                    current = stripe_utils.cancel_subscription(sub_id)
                confirmed = True
                if current.get('status') not in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
                    scheduled = True
                    period_end = current.get('current_period_end')
                    if isinstance(period_end, int):
                        paid_through = max(paid_through or period_end, period_end)
            except (stripe.error.StripeError, stripe_utils.CancellationUnconfirmed):
                unconfirmed = True
        if unconfirmed:
            logger.warning('App subscription cancellation unconfirmed')
            raise HTTPException(
                status_code=503, detail="Could not confirm cancellation for all purchases. Please try again."
            )
        if not confirmed:
            raise HTTPException(status_code=404, detail="Active subscription not found for this app")

        logger.info('App subscription cancellation recorded')
        return {
            "status": "success",
            "message": (
                "Subscription scheduled for cancellation at the end of the current billing period"
                if scheduled
                else "Subscription already ended."
            ),
            "cancel_at_period_end": scheduled,
            "current_period_end": paid_through,
        }
    except HTTPException:
        raise
    except stripe.error.StripeError as e:
        logger.error(f"Stripe error canceling app subscription: {sanitize(str(e))}")
        raise HTTPException(
            status_code=400,
            detail=_stripe_client_error_detail(e, "Could not cancel subscription. Please try again."),
        )
    except Exception as e:
        logger.error('App subscription cancellation failed: %s', type(e).__name__)
        raise HTTPException(status_code=500, detail="Could not cancel subscription")
