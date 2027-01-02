"""Plan entitlement policy: trial paywall, desktop access tiers, per-platform
plan visibility, grandfathering, and the wire plan shapes clients decode.

Plan definitions come only from config.plan_catalog (generated from
config/plan_catalog.json; runtime never reads the JSON), and legacy-client
adaptation keeps released apps decoding the catalog as it evolves
(.github/agent-docs/plan-source-of-truth.md).
"""

from config.stt_cap_dispatch import any_legacy_admission_enabled as stt_cap_dispatch_enabled
from utils.observability.stt_cap_dispatch import CONFIG_ERRORS
import os
from database.fsr_read_cache import fresh_reader, observe_funding_snapshot
from config.policy.kill_switches import cloud_admission_enabled, cloud_admission_upload_scope
from utils.observability.stt_cap_dispatch import record_cloud_admission_shadow
from dataclasses import dataclass, replace
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Set, Tuple, assert_never, overload

from fastapi import HTTPException
import stripe

from utils.billing_reads import read_billing_db, read_billing_stripe, stripe_read
from database.firestore_read_scope import request_read_budget
from utils import screen_vector_entitlements, stripe_uid_heal

import database.users as users_db
import database.user_usage as user_usage_db
import database.play_subscriptions as play_subscriptions_db
from database._client import get_customer_firestore_client
from database.announcements import compare_versions
from config.plan_catalog import (
    configured_ladder_prices,
    DESKTOP_ENTITLED_PLAN_TYPES,
    MOBILE_PLAN_TYPES,
    PAID_PLAN_TYPES,
    PLAN_DISPLAY_NAMES,
    PRIMARY_BILLING_ENV_VARS,
    RECOGNIZED_STRIPE_PRICE_INTERVALS,
    allocation_limit,
    get_plan_allocation,
    plan_uses_overage,
    resolve_stripe_price_plan,
)
from models.stripe_subscription_write import StripeSubscriptionWrite
from models.users import PlanType, SubscriptionStatus, Subscription, PlanLimits
from utils.byok import get_byok_key, get_byok_uid, get_cached_byok_state, has_validated_byok_keys
from utils.log_sanitizer import sanitize
from utils.metrics import OMI_NEW_BUYER_CHECKOUT_REJECTED
from utils.plan_wire_capabilities import understands_plan_identity
from database.firestore_tier_context import capture_subscription
from utils.transcription_allowance import FIRST_PAIRING_WINDOW_REASON, PAID_RENEWAL_GRACE_REASON, TranscriptionAllowance
from utils.observability.fallback import record_fallback
import logging
from config import ladder_v1 as ladder_policy
from config import prepaid_code_redeem, prepaid_year
from config.refactor_modes import default_on as refactor_default_on
from config.stt_provider_policy import deepgram_cloud_serves_streaming
from utils import ladder_v1
from database import cloud_admission_grace
from utils import support_credit as credits
from utils.cloud_admission import (
    FIRST_PAIRING_WINDOW_SECONDS,
    Facts,
    FundingReason,
    Grace,
    RefuseKeepOnDevice,
    admit_cloud,
    first_pairing_window_live,
)

logger = logging.getLogger(__name__)


# Effective desktop tiers are used for Desktop-specific admission decisions.
# Never use DESKTOP_ENTITLED_PLAN_TYPES as a zero-access check: it represents
# full Desktop entitlement, while ``desktop_free`` is a valid usable floor.
DESKTOP_ACCESS_TIER_FREE = "desktop_free"
DESKTOP_ACCESS_TIER_FULL = "desktop_full"
DESKTOP_ACCESS_TIER_ARCHITECT = "desktop_architect"

# Grandfather: Neo subscriptions whose current billing period started before
# this cutoff retain desktop access until that period ends. At their next
# renewal, current_period_start advances past the cutoff and they fall under
# the new policy. Default is the merge timestamp of #7496 — the PR that first
# removed Neo from DESKTOP_ENTITLED_PLAN_TYPES — so users who bought Neo when
# desktop was de facto included aren't pulled mid-cycle. Env-overridable so
# the cutoff can shift if the policy date changes.
NEO_DESKTOP_GRANDFATHER_CUTOFF = int(os.getenv('NEO_DESKTOP_GRANDFATHER_CUTOFF', '1779748479'))


def plan_grants_desktop(plan: PlanType, subscription: Optional[Subscription] = None) -> bool:
    """True iff this plan unlocks the desktop (macOS) app for this subscriber.

    Operator and Architect always grant desktop. Neo grants desktop only under
    the legacy grandfather: when the subscription's current_period_start is
    before NEO_DESKTOP_GRANDFATHER_CUTOFF (or is None — existing pre-deploy
    subs without the field set are treated as legacy until their next webhook
    populates the field).
    """
    if ladder_policy.enabled('LADDER_V1_PRO_GATES_ENABLED') and subscription is not None:
        if ladder_policy.entitlements(subscription) is not None:
            return plan != PlanType.basic
    if plan in DESKTOP_ENTITLED_PLAN_TYPES:
        return True
    if plan == PlanType.unlimited and subscription is not None:
        cps = subscription.current_period_start
        if cps is None or cps < NEO_DESKTOP_GRANDFATHER_CUTOFF:
            return True
    return False


def effective_desktop_access_tier(plan: PlanType, subscription: Optional[Subscription] = None) -> str:
    """Return the usable Desktop tier for a subscription.

    Free is the minimum Desktop tier. A Neo (``unlimited``) subscriber who is
    not in the full-Desktop grandfather period therefore receives
    ``desktop_free`` rather than no Desktop access. Operator and grandfathered
    Neo receive ``desktop_full``; Architect receives its separate premium tier.
    """
    if plan == PlanType.architect:
        return DESKTOP_ACCESS_TIER_ARCHITECT
    if plan_grants_desktop(plan, subscription):
        return DESKTOP_ACCESS_TIER_FULL
    return DESKTOP_ACCESS_TIER_FREE


def neo_grandfather_until(subscription: Optional[Subscription]) -> Optional[int]:
    """If the subscriber is currently grandfathered onto Neo desktop, return
    the unix-seconds timestamp when that access ends (their current period end).
    Otherwise None. Used by the API response so the desktop client can render a
    "Neo desktop access ends on <date>" notice.
    """
    if subscription is None or subscription.plan != PlanType.unlimited:
        return None
    if not plan_grants_desktop(subscription.plan, subscription):
        return None
    return subscription.current_period_end


# Cloud screen-activity vectors are a paid desktop capability.
#
# Screen rows themselves are cheap; the vector is not. Embedding and storing a 3,072-dim vector
# per delivered row is the large majority of what a synced screen row costs, and the vector's
# only purpose server-side is semantic screen search. Free-tier desktop users keep their rows in
# Firestore (so cloud chat can still read screen history by time and app) and keep on-device
# semantic search, which reads embeddings from the local store and never needs Pinecone.
#
# Because the rows are retained, a user who upgrades can have their vectors backfilled from the
# stored OCR text: this gate defers the cost, it does not destroy the ability to recover.
async def grants_cloud_screen_vectors(uid: str) -> bool:
    """Return established capability; unknown authority requires a batch retry."""
    try:
        entitlement = await screen_vector_entitlements.resolve_for_uid(uid)
        return entitlement['capabilities']['cloud_screen_vectors']
    except Exception as error:
        record_fallback(
            component='firestore_read',
            from_mode='screen_vectors',
            to_mode='retry',
            reason='authorization_unavailable',
            outcome='degraded',
            log=logger,
        )
        raise screen_vector_entitlements.ScreenVectorAuthorityUnavailable(
            'Screen vector authority unavailable'
        ) from error


def clear_cloud_screen_vector_entitlement_cache(uid: str) -> None:
    screen_vector_entitlements.clear(uid)


def should_defer_desktop_processing(uid: str) -> bool:
    """True for Desktop users on the Free effective tier without active BYOK.

    Free and non-grandfathered Neo users store a raw transcript on capture and
    defer expensive LLM enrichment until the first open. This cost policy must
    not be interpreted as a no-Desktop-access policy.

    Operator / Architect (desktop-entitled) and BYOK users (who pay their own LLM bill) are
    processed normally. The caller restricts this to `source == desktop`. Fails safe to False
    (process normally) on any error so a Firestore blip never silently strips a paid user's
    summaries.
    """
    try:
        if users_db.is_byok_active(uid) and get_byok_key('openai'):
            return False
        subscription = users_db.get_user_valid_subscription(uid)
        plan = subscription.plan if subscription else PlanType.basic
        return effective_desktop_access_tier(plan, subscription) == DESKTOP_ACCESS_TIER_FREE
    except Exception as e:
        logger.warning("should_defer_desktop_processing lookup failed for uid=%s: %s", uid, e)
        return False


# Released desktop clients decode this duration even though the trial never expires.
# Platform identifiers used for desktop plan catalogs and entitlement treatment.
DESKTOP_PLATFORMS = {'macos', 'windows'}
DESKTOP_CHAT_BYOK_PROVIDER = 'anthropic'


def request_has_llm_byok_key() -> bool:
    """True when request carries validated LLM BYOK keys matching active enrollment."""
    uid = get_byok_uid()
    if not uid or not has_validated_byok_keys():
        return False
    try:
        fingerprints = get_cached_byok_state(uid).get('fingerprints', {})
    except Exception:
        return any(get_byok_key(provider) for provider in ('openrouter', 'openai', 'anthropic', 'gemini'))
    return any(
        provider in fingerprints and bool(get_byok_key(provider))
        for provider in ('openrouter', 'openai', 'anthropic', 'gemini')
    )


_request_has_llm_byok_key = request_has_llm_byok_key


def request_has_byok_provider(provider: str) -> bool:
    """Whether the request carries a validated key for this exact provider."""
    return has_validated_byok_keys() and bool(get_byok_key(provider))


def is_paid_plan(plan: PlanType) -> bool:
    return plan in PAID_PLAN_TYPES


def _configured_plan_price_id(plan: PlanType, interval: str) -> Optional[str]:
    return os.getenv(PRIMARY_BILLING_ENV_VARS[plan][interval])


def get_paid_plan_definitions() -> List[Dict[str, Any]]:
    """All plan definitions.

    Unlimited is kept as legacy so existing subscribers keep their access
    and Stripe webhooks still resolve, but it's filtered out of the "new user"
    purchase catalog via `filter_plans_for_user`.
    """
    return [
        {
            "plan_type": PlanType.unlimited,
            "plan_id": "unlimited",
            "title": "Neo",
            "subtitle": f"{_chat_allowance_text(PlanType.unlimited)}",
            "description": f"{_chat_allowance_text(PlanType.unlimited)}. Shared with mobile and web.",
            "eyebrow": "Starter",
            "monthly_price_id": _configured_plan_price_id(PlanType.unlimited, 'month'),
            "annual_price_id": _configured_plan_price_id(PlanType.unlimited, 'year'),
            "annual_description": "Save ~17% with annual billing.",
            "legacy": False,
        },
        {
            "plan_type": PlanType.operator,
            "plan_id": "operator",
            "title": "Operator",  # Released macOS title parsers infer price ownership from this.
            "subtitle": f"{_chat_allowance_text(PlanType.operator)}",
            "description": f"{_chat_allowance_text(PlanType.operator)}. Shared with mobile and web.",
            "eyebrow": "Most popular",
            "monthly_price_id": _configured_plan_price_id(PlanType.operator, 'month'),
            "annual_price_id": _configured_plan_price_id(PlanType.operator, 'year'),
            "annual_description": "Save ~17% with annual billing.",
            "legacy": False,
        },
        {
            "plan_type": PlanType.architect,
            "plan_id": "architect",
            "title": "Architect",
            "subtitle": "Power-user AI — thousands of chats + agentic automations",
            "description": "Power-user AI for heavy agentic workflows and vibe coding.",
            "eyebrow": "Automation + coding",
            "monthly_price_id": _configured_plan_price_id(PlanType.architect, 'month'),
            "annual_price_id": _configured_plan_price_id(PlanType.architect, 'year'),
            "annual_description": "Save with annual billing.",
            "legacy": False,
        },
        {
            "plan_type": PlanType.plus,
            "plan_id": "plus",
            "title": "Plus",
            "subtitle": f"{_transcription_allowance_text(PlanType.plus)}",
            "description": f"{_transcription_allowance_text(PlanType.plus)}.",
            "eyebrow": "For everyday use",
            "monthly_price_id": _configured_plan_price_id(PlanType.plus, 'month'),
            "annual_price_id": _configured_plan_price_id(PlanType.plus, 'year'),
            "annual_description": "Save with annual billing.",
            "legacy": False,
        },
        {
            "plan_type": PlanType.unlimited_v2,
            "plan_id": "unlimited_v2",
            "title": "Omi Pro",
            "subtitle": "Unlimited transcription",
            "description": "Unlimited transcription — record all day.",
            "eyebrow": "Most popular",
            "monthly_price_id": _configured_plan_price_id(PlanType.unlimited_v2, 'month'),
            "annual_price_id": _configured_plan_price_id(PlanType.unlimited_v2, 'year'),
            "annual_description": "Save with annual billing.",
            "legacy": False,
        },
    ]


# Platform identifiers for the two mobile clients (X-App-Platform header).
_MOBILE_PLATFORM_TOKENS = {'ios', 'android'}

# The web storefront (X-App-Platform: web). It's an always-latest client that
# renders the full new catalog (Plus + Unlimited + Operator + Architect) and is
# the primary Stripe checkout surface; only deprecated Neo is hidden there.
WEB_PLATFORMS = {'web'}


NEW_BUYER_SINGLE_PLAN_ENV = 'NEW_BUYER_SINGLE_PLAN_ENABLED'
_NEW_BUYER_SINGLE_PLAN_OFF_VALUES = ('false', '0', 'off', 'no')


def new_buyer_single_plan_enabled() -> bool:
    """Kill switch for the new-buyer single-plan catalog. On unless set off.

    Omi Pro (`unlimited_v2`) is the only plan sold, on every platform
    (2026-10-26: Plus, Pro/Operator, Architect and Neo are retired; a current
    subscriber still sees and manages their own retired plan). Setting
    NEW_BUYER_SINGLE_PLAN_ENABLED to false/0/off/no restores the per-platform
    catalog.
    """
    return os.getenv(NEW_BUYER_SINGLE_PLAN_ENV, 'true').strip().lower() not in _NEW_BUYER_SINGLE_PLAN_OFF_VALUES


def new_buyer_single_plan_applies(current_plan: PlanType) -> bool:
    """True when a caller with no current paid subscription gets only Omi Pro.

    Applies on every platform, desktop included: Omi Pro grants full desktop.
    """
    if not new_buyer_single_plan_enabled():
        return False
    return current_plan == PlanType.basic


def retired_plan_change_error(current_plan: PlanType, target_plan: PlanType) -> Optional[str]:
    """Error text when a plan change targets a retired plan, else None.

    Omi Pro is the only plan sold. A subscriber on a retired plan may switch
    interval within it or move to Omi Pro, never onto another retired plan.
    """
    if not new_buyer_single_plan_enabled():
        return None
    if target_plan in (PlanType.unlimited_v2, current_plan):
        return None
    return "This plan is no longer available. Switch to Omi Pro instead."


def _platform_hidden_plans(platform: Optional[str]) -> Set[PlanType]:
    """Plans hidden from the purchase catalog per platform.

    Mobile sells Plus + Unlimited; desktop sells Operator + Architect; web sells
    all four. Neo is deprecated everywhere and hidden on every platform. A
    subscriber on a hidden plan still sees it via `filter_plans_for_user`'s
    current-plan escape (Neo) or the mobile manage-only fast path (Operator /
    Architect). See .github/agent-docs/plan-catalog.md.
    """
    p = (platform or '').lower()
    if p in _MOBILE_PLATFORM_TOKENS:
        return {PlanType.unlimited, PlanType.operator, PlanType.architect}
    if p in DESKTOP_PLATFORMS:
        return {PlanType.unlimited, PlanType.plus, PlanType.unlimited_v2}
    if p in WEB_PLATFORMS:
        return {PlanType.unlimited}
    return set()


def desktop_to_consumer_plan_change_error(current_plan: PlanType, target_plan: PlanType) -> Optional[str]:
    """Error text if a desktop-entitled plan would be swapped onto a consumer tier.

    Operator and Architect are manage-only from mobile: cancel or wait out the
    period. Immediate proration onto Plus / Unlimited / Neo strips desktop.
    Same-family desktop changes (Operator ↔ Architect) stay allowed for the
    desktop and web storefronts. Do not add a "user confirmed in the app"
    exception — confirmation is not this boundary. See .github/agent-docs/plan-catalog.md.
    """
    if current_plan in DESKTOP_ENTITLED_PLAN_TYPES and target_plan not in DESKTOP_ENTITLED_PLAN_TYPES:
        return (
            "This plan is managed from desktop. Switching to a mobile plan is not "
            "available here. Cancel at period end or contact support."
        )
    return None


def filter_plans_for_user(
    definitions: List[Dict[str, Any]],
    current_plan: PlanType,
    platform: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Drop legacy / platform-hidden plans from the purchase catalog.

    Locked audience rules (.github/agent-docs/plan-catalog.md) — do not re-widen:

    1. Neo (`unlimited`) is shown only when `current_plan` is already Neo
       (active or cancel-at-period-end). Never gate it on "has ever paid".
    2. On mobile, Operator / Architect are manage-only: return *only* the
       current desktop plan so cheaper mobile tiers cannot be purchased
       from the phone. Desktop and web keep selling both.
    3. Fully churned ex-Neo users are `basic` and receive Plus + Unlimited,
       the replacement catalog, not the deprecated Neo SKU.
    4. While NEW_BUYER_SINGLE_PLAN_ENABLED is on (default), Omi Pro
       (`unlimited_v2`) is the only plan sold on every platform. A subscriber
       on a retired plan also sees their own plan so they can manage it. The
       rules above apply only when the kill switch restores the old catalog.
    """
    if new_buyer_single_plan_enabled():
        visible = {PlanType.unlimited_v2, current_plan}
        return [d for d in definitions if d.get('plan_type') in visible]

    is_mobile = (platform or '').lower() in _MOBILE_PLATFORM_TOKENS
    if is_mobile and current_plan in DESKTOP_ENTITLED_PLAN_TYPES:
        return [d for d in definitions if d.get('plan_type') == current_plan]

    hidden = _platform_hidden_plans(platform)
    out: List[Dict[str, Any]] = []
    for d in definitions:
        plan_type = d.get('plan_type')
        if d.get('legacy') and plan_type != current_plan:
            continue
        if plan_type in hidden and plan_type != current_plan:
            continue
        out.append(d)
    return out


# Minimum macOS desktop build that ships with the new plan catalog + quota UI.
NEW_PLANS_MIN_DESKTOP_VERSION = os.getenv('NEW_PLANS_MIN_DESKTOP_VERSION', '0.11.324')

# Minimum Windows desktop build that ships the new plan catalog. Windows is
# pre-release and versions independently of macOS, so this defaults permissive
# ('0.0.0' → every Windows build qualifies); set a floor once Windows ships a
# build that must be gated out.
NEW_PLANS_MIN_WINDOWS_VERSION = os.getenv('NEW_PLANS_MIN_WINDOWS_VERSION', '0.0.0')

# Minimum mobile build that ships with the `operator` enum value and new plan UI.
# Mobile builds below this version get the legacy catalog with operator→unlimited mapping.
NEW_PLANS_MIN_MOBILE_VERSION = os.getenv('NEW_PLANS_MIN_MOBILE_VERSION', '1.0.530')

# Per-desktop-platform minimum client version that understands the Operator +
# Architect plan shape. Desktop platforms fail *open* (a missing/unparseable
# version still gets the new catalog); mobile fails *closed* (old builds crash
# on the operator enum).
_NEW_PLANS_MIN_DESKTOP_VERSION_BY_PLATFORM = {
    'macos': NEW_PLANS_MIN_DESKTOP_VERSION,
    'windows': NEW_PLANS_MIN_WINDOWS_VERSION,
}


def should_show_new_plans(platform: Optional[str], app_version: Optional[str]) -> bool:
    """True iff this caller's client understands the Operator + Architect plan shape.

    Desktop (macOS / Windows): any build at or above the platform's minimum
    qualifies; a missing or unparseable version defaults to the new catalog
    (macOS shipped it long ago, Windows is pre-release).
    Mobile (android/ios): any build at or above NEW_PLANS_MIN_MOBILE_VERSION
    qualifies; a missing or unparseable version defaults to the legacy catalog
    (old mobile builds crash on the operator enum).
    Web: always the new catalog (it's an always-latest client, version-agnostic).
    Unknown platform: legacy catalog.
    """
    if not platform:
        return False

    platform_lower = platform.lower()

    if platform_lower in WEB_PLATFORMS:
        return True

    if platform_lower in DESKTOP_PLATFORMS:
        if not app_version:
            return True
        try:
            return compare_versions(app_version, _NEW_PLANS_MIN_DESKTOP_VERSION_BY_PLATFORM[platform_lower]) >= 0
        except Exception:
            return True

    if platform_lower in _MOBILE_PLATFORM_TOKENS:
        if not app_version:
            return False
        try:
            return compare_versions(app_version, NEW_PLANS_MIN_MOBILE_VERSION) >= 0
        except Exception:
            return False

    return False


def wire_plan_for_client(
    plan: PlanType, platform: Optional[str], app_version: Optional[str], plan_identity_version: Optional[str] = None
) -> PlanType:
    """Remap labels for old decoders; entitlement/limits use the true plan."""
    if plan in MOBILE_PLAN_TYPES and not understands_plan_identity(
        platform, app_version, plan_identity_version, compare_versions
    ):
        return PlanType.unlimited
    return plan


def adapt_plans_for_legacy_client(definitions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Transform the new-shape plan catalog back into the pre-v0.11.324 shape
    so older clients (mobile, stable desktop) keep showing the old plan titles
    and don't see desktop-only plans.

    Hides Operator and Architect (pro) entirely — both are desktop-only.
    Drops the legacy suffix + flag from Unlimited so pre-rollout clients
    still see it as "Omi Unlimited".
    """
    out: List[Dict[str, Any]] = []
    for d in definitions:
        if d['plan_id'] in ('operator', 'pro'):
            continue
        adapted = dict(d)
        if d['plan_id'] == 'architect':
            adapted['title'] = 'Omi Pro'
        elif d['plan_id'] == 'unlimited':
            adapted['title'] = 'Unlimited Plan'
            adapted['legacy'] = False
        out.append(adapted)
    return out


def legacy_plan_features(plan: PlanType) -> List[str]:
    """Feature strings matching the pre-v0.11.324 plan catalog.

    Mirrors what `get_plan_features` used to return before the Operator /
    Architect rename so older clients' UI doesn't change under them.
    """
    if plan == PlanType.architect:
        return [
            "Automations",
            "Vibe coding",
            "Unlimited actions",
            "Priority desktop AI features",
        ]
    if plan in (PlanType.unlimited, PlanType.operator):
        return [
            "Unlimited listening time",
            "Unlimited words transcribed",
            "Unlimited insights",
            "Unlimited memories",
        ]
    return get_plan_features(plan)


def get_plan_type_from_price_id(price_id: str) -> PlanType:
    """Resolve retained and configured Stripe prices through the catalog."""

    return resolve_stripe_price_plan(price_id)


def price_ids_match_plan_and_interval(
    current_price_id: Optional[str], target_price_id: Optional[str], current_interval: Optional[str] = None
) -> bool:
    if not current_price_id or not target_price_id:
        return False
    try:
        if get_plan_type_from_price_id(current_price_id) != get_plan_type_from_price_id(target_price_id):
            return False
    except ValueError:
        return False

    configured_intervals = {price: row['interval'] for price, row in configured_ladder_prices().items()}
    target_interval = RECOGNIZED_STRIPE_PRICE_INTERVALS.get(target_price_id) or configured_intervals.get(
        target_price_id
    )
    for definition in get_paid_plan_definitions():
        if target_price_id == definition['monthly_price_id']:
            target_interval = 'month'
        elif target_price_id == definition['annual_price_id']:
            target_interval = 'year'
        if target_interval:
            break
    if not target_interval:
        return False

    if not current_interval:
        current_interval = RECOGNIZED_STRIPE_PRICE_INTERVALS.get(current_price_id) or configured_intervals.get(
            current_price_id
        )
    if not current_interval:
        for definition in get_paid_plan_definitions():
            if current_price_id == definition['monthly_price_id']:
                current_interval = 'month'
            elif current_price_id == definition['annual_price_id']:
                current_interval = 'year'
            if current_interval:
                break
    if not current_interval:
        try:
            current_price = stripe.Price.retrieve(current_price_id)
            recurring = getattr(current_price, 'recurring', None)
            if recurring is not None:
                current_interval = getattr(recurring, 'interval', None)
        except Exception as e:
            logger.error(f"Error retrieving current price interval: {sanitize(str(e))}")
            return False
    return current_interval == target_interval


def is_purchasable_price_id(price_id: str) -> bool:
    """True only if price_id is a currently-purchasable plan price (the active catalog).

    Unlike get_plan_type_from_price_id, this deliberately excludes the retained recognition
    ledger: retained prices exist for current subscribers' renewals and reconciliation, not as
    new checkout or upgrade targets. Use this at the checkout/upgrade request boundary so a
    caller cannot select a hidden or deprecated price by posting its ID directly.
    """
    if not price_id:
        return False
    if price_id in configured_ladder_prices():
        return os.getenv('STOREFRONT_LADDER_V1_ENABLED', 'false') == 'true'
    for definition in get_paid_plan_definitions():
        if price_id in (definition["monthly_price_id"], definition["annual_price_id"]):
            return True
    return False


def validate_stripe_price_ids():
    """Check that each configured Stripe price ID resolves, outside the dev environment.

    Operator/test use only. Do not call this at import or startup: every booting container would
    issue one ``stripe.Price.retrieve`` per configured price, and a fleet-wide Cloud Run rollout
    exhausts the account's shared Stripe rate limit (429s that also reach user requests). Plan
    identity comes from the local catalog, and ``/v1/payments/available-plans`` handles Stripe
    errors per request.
    """
    if os.getenv('OMI_ENV_STAGE', '').strip().lower() == 'dev':
        record_fallback(
            component='other',
            from_mode='stripe_price_validation',
            to_mode='dev_skip',
            reason='policy',
            outcome='degraded',
            log=logger,
        )
        logger.info('Skipping Stripe price validation during dev startup.')
        return

    for definition in get_paid_plan_definitions():
        for interval in ('monthly', 'annual'):
            price_id = definition[f'{interval}_price_id']
            if not price_id:
                continue
            try:
                stripe.Price.retrieve(price_id)
            except Exception as e:
                logger.error(
                    f"Stripe price validation failed for {definition['plan_id']} {interval} "
                    f"(price_id={price_id}): {sanitize(str(e))}"
                )


def transcription_allowance_seconds(plan: PlanType) -> Optional[int]:
    """Monthly plan seconds shared by display and admission. None means unlimited."""
    return allocation_limit(plan, 'transcription')


if transcription_allowance_seconds(PlanType.basic) is None:
    raise ValueError('basic.transcription must declare a finite allowance')


# Fixed non-human UID the desktop-backend release probe signs in as
# (`PROBE_UID` in backend/scripts/firebase_release_probe_token.py). Its chat turns
# are deploy-gate traffic, not a user's questions, so they must never be metered
# against a plan cap — otherwise the gate blocks itself once the probe's own turns
# exhaust the Free allowance and every desktop-backend deploy fails with 402.
RELEASE_PROBE_UID = 'omi-release-probe'


def _legacy_chat_env_name(plan: PlanType, unit: str) -> str:
    """Return the historical chat overlay name for a catalog plan/unit."""
    prefix = {'basic': 'FREE', 'unlimited': 'NEO'}.get(plan.value, plan.value.upper())
    if unit == 'question':
        return f'{prefix}_CHAT_QUESTIONS_PER_MONTH'
    if unit == 'usd_cent':
        return 'ARCHITECT_CHAT_COST_USD_PER_MONTH'
    raise ValueError(f'{plan.value}.chat has unsupported catalog unit {unit!r}')


def _effective_chat_limit(plan: PlanType) -> Optional[int]:
    """Return the catalog chat limit in its declared unit.

    Chat env overlays are retained only as a migration bridge until D2 removes
    plan quota values from service configuration. Reporting and admission both
    call this helper, so an overlay cannot recreate the old B3 disagreement.
    """
    allocation = get_plan_allocation(plan, 'chat')
    unit = allocation['unit']
    catalog_value = allocation_limit(plan, 'chat')
    env_name = _legacy_chat_env_name(plan, unit)
    raw_value = os.getenv(env_name)
    if raw_value is None:
        return catalog_value
    if unit == 'question':
        return int(raw_value)
    if unit == 'usd_cent':
        return int(round(float(raw_value) * 100))
    raise ValueError(f'{plan.value}.chat has unsupported catalog unit {unit!r}')


def _chat_allowance_text(plan: PlanType) -> str:
    allocation = get_plan_allocation(plan, 'chat')
    limit = _effective_chat_limit(plan)
    if allocation['unit'] == 'question':
        if limit is None:
            return 'Unlimited chat questions per month'
        # Keep the word "chat": the pre-catalog copy was
        # "{N} chat questions per month. Shared with mobile and web." and this is
        # user-visible storefront text. A consolidation must not quietly reword the
        # product; changing it is a copy decision, not a refactor.
        return f'{limit} chat questions per month'
    if allocation['unit'] == 'usd_cent':
        if limit is None:
            return 'Unlimited AI compute per month'
        return f'~${limit / 100:g} of monthly AI compute included'
    raise ValueError(f'{plan.value}.chat has unsupported catalog unit {allocation["unit"]!r}')


def _transcription_allowance_text(plan: PlanType) -> str:
    limit = transcription_allowance_seconds(plan)
    if limit is None:
        return 'Unlimited transcription'
    return f'{limit // 60:,} minutes of transcription per month'


# Compatibility names for callers and fixtures still importing the old
# projections. These are derived values, not plan policy sources; all runtime
# decisions below resolve the catalog allocation through the helpers above.
FREE_CHAT_QUESTIONS_PER_MONTH = _effective_chat_limit(PlanType.basic)
NEO_CHAT_QUESTIONS_PER_MONTH = _effective_chat_limit(PlanType.unlimited)
OPERATOR_CHAT_QUESTIONS_PER_MONTH = _effective_chat_limit(PlanType.operator)
_architect_chat_cents = _effective_chat_limit(PlanType.architect)
ARCHITECT_CHAT_COST_USD_PER_MONTH = None if _architect_chat_cents is None else _architect_chat_cents / 100.0
PLUS_CHAT_QUESTIONS_PER_MONTH = _effective_chat_limit(PlanType.plus)
UNLIMITED_V2_CHAT_QUESTIONS_PER_MONTH = _effective_chat_limit(PlanType.unlimited_v2)


# Features available during the 3-day desktop trial (matches paid-plan behavior).
def get_plan_display_name(plan: PlanType) -> str:
    return PLAN_DISPLAY_NAMES.get(plan, plan.value.capitalize())


def get_chat_quota_snapshot(
    uid: str,
    platform: Optional[str] = None,
    *,
    firestore_client: Any | None = None,
    provision: bool = True,
    required_llm_provider: str | None = None,
) -> Dict[str, Any]:
    """Cheap computation of `is_allowed / used / limit / unit / plan` — shared
    between the `/v1/users/me/usage-quota` endpoint and the enforcement helper.

    Platform is retained for callers; all platforms use the real plan quota.
    """
    subscription = users_db.get_user_valid_subscription(uid, firestore_client=firestore_client, provision=provision)
    plan = subscription.plan if subscription else PlanType.basic
    limits = get_plan_limits(plan)
    usage = user_usage_db.get_monthly_chat_usage(uid, firestore_client=firestore_client)

    chat_unit = get_plan_allocation(plan, 'chat')['unit']
    if chat_unit == 'usd_cent':
        unit = 'cost_usd'
        used = float(usage['cost_usd'])
        limit_value = None if limits.chat_cost_usd_per_month is None else float(limits.chat_cost_usd_per_month)
    elif chat_unit == 'question':
        unit = 'questions'
        used = float(usage['questions'])
        limit_value = float(limits.chat_questions_per_month) if limits.chat_questions_per_month is not None else None
    else:
        raise ValueError(f'{plan.value}.chat has unsupported catalog unit {chat_unit!r}')

    allowed = True
    if limit_value is not None:
        allowed = used < limit_value

    result = {
        'plan': plan,
        'unit': unit,
        'used': used,
        'limit': limit_value,
        'allowed': allowed,
        'reset_at': usage['reset_at'],
    }
    return result


def enforce_chat_quota(
    uid: str,
    platform: Optional[str] = None,
    *,
    firestore_client: Any | None = None,
    provision: bool = True,
    required_llm_provider: str | None = None,
    byok_exempt: bool = True,
) -> None:
    """Block or allow a chat request based on the user's plan + usage.

    - Shared funded-compute admission also pauses legacy/overage tiers at cap.
    - Otherwise BYOK users with a validated LLM provider key attached: allowed —
      unless ``byok_exempt`` is False, for surfaces that only ever spend Omi's
      own key regardless of the user's (the realtime hub mints platform tokens).
    - Below the funded cap, plans whose catalog exhaustion policy is overage
      are ALLOWED — the call is
      served and the excess accrues a charge. See ``utils.overage``.
    - Hard-capped plans: blocked → 402, which the chat endpoint converts into
      a canned AI reply for mobile UX. Plus and Unlimited-v2 are explicitly
      hard-capped by the catalog.
    """
    # Import at call time: funded_processing imports this module's allowance
    # resolver, so importing its adapter at module scope would close a cycle.
    from utils.generated_compute import require_generated_compute

    funded_kwargs = {'firestore_client': firestore_client} if firestore_client is not None else {}

    # Release probes retain their legacy question-quota exemption. The flagged
    # funded cap still applies, so denial cannot first occur inside their stream.
    if uid == RELEASE_PROBE_UID:
        require_generated_compute(
            uid, 'chat_agent', allow_byok=byok_exempt, provider=required_llm_provider, **funded_kwargs
        )
        return

    # Admission must fail before chat persists a turn or constructs an SSE
    # response, including legacy/overage tiers under funded-seconds enforcement.
    require_generated_compute(
        uid, 'chat_agent', allow_byok=byok_exempt, provider=required_llm_provider, **funded_kwargs
    )

    # BYOK users pay their own LLM provider — no Omi-side cost to cap.
    # Require an LLM provider key on this request (not just any BYOK header)
    # so a user can't activate with fake fingerprints or send only x-byok-deepgram
    # to bypass chat quota while chat falls back to Omi's OpenAI/Anthropic keys.
    has_exempt_llm = (
        request_has_byok_provider(required_llm_provider) if required_llm_provider else _request_has_llm_byok_key()
    )
    if byok_exempt and users_db.is_byok_active(uid, firestore_client=firestore_client) and has_exempt_llm:
        return

    snapshot = get_chat_quota_snapshot(
        uid,
        platform=platform,
        firestore_client=firestore_client,
        provision=provision,
        required_llm_provider=required_llm_provider,
    )
    if snapshot['allowed']:
        return

    plan = snapshot['plan']

    # Reporting and enforcement share the catalog's one exhaustion predicate.
    if plan_uses_overage(plan):
        return

    raise HTTPException(
        status_code=402,
        detail={
            'error': 'quota_exceeded',
            'plan': get_plan_display_name(plan),
            'plan_type': plan.value,
            'unit': snapshot['unit'],
            'used': round(snapshot['used'], 4),
            'limit': snapshot['limit'],
            'reset_at': snapshot['reset_at'],
        },
    )


def enforce_desktop_chat_quota(uid: str, platform: Optional[str] = None, *, byok_exempt: bool = True) -> None:
    """Quota for the desktop serving plane: production customer data, no Free provision.

    Development desktop-backend ADC stays on the compute project for ``agentVm``.
    Entitlements read the customer SA (``SERVICE_ACCOUNT_JSON`` or the Auth file).
    ``byok_exempt=False`` is for surfaces that hand out Omi's own credential no
    matter what key the user holds (the realtime hub); a user's Anthropic key
    must not buy them a managed OpenAI or Gemini session past the cap.
    """
    # Desktop agent chat only consumes Anthropic. An OpenRouter/Gemini/OpenAI
    # key must not exempt this path while the request still uses Omi's managed
    # Anthropic credential.
    enforce_chat_quota(
        uid,
        platform,
        firestore_client=get_customer_firestore_client(),
        provision=False,
        required_llm_provider=DESKTOP_CHAT_BYOK_PROVIDER,
        byok_exempt=byok_exempt,
    )


def get_basic_plan_limits() -> PlanLimits:
    """Returns the PlanLimits object for the basic (Free) tier."""
    return get_plan_limits(PlanType.basic)


def get_default_basic_subscription() -> Subscription:
    """Returns a default Subscription object for the basic plan."""
    return Subscription(limits=get_basic_plan_limits())


def get_plan_limits(plan: PlanType) -> PlanLimits:
    """Return typed limits projected from the catalog allocation row.

    ``None`` means the catalog explicitly declared ``kind=unlimited``. A
    finite zero remains zero and is therefore enforced as exhausted.
    """
    plan = PlanType(plan)
    chat_allocation = get_plan_allocation(plan, 'chat')
    chat_limit = _effective_chat_limit(plan)
    chat_questions: Optional[int] = None
    chat_cost_usd: Optional[float] = None
    if chat_allocation['unit'] == 'question':
        chat_questions = chat_limit
    elif chat_allocation['unit'] == 'usd_cent':
        chat_cost_usd = None if chat_limit is None else chat_limit / 100.0
    else:
        raise ValueError(f'{plan.value}.chat has unsupported catalog unit {chat_allocation["unit"]!r}')

    return PlanLimits(
        transcription_seconds=transcription_allowance_seconds(plan),
        chat_questions_per_month=chat_questions,
        chat_cost_usd_per_month=chat_cost_usd,
    )


def free_plan_has_monthly_minutes(uid: str, plan: PlanType) -> bool:
    """False once cloud admission is enforced for a free user: no monthly cloud minutes for live transcription."""
    return not (plan == PlanType.basic and cloud_admission_enabled(uid))


def free_plan_uploads_use_cloud(
    uid: str, plan: PlanType, allowance: TranscriptionAllowance, window_ends_at: Optional[int] = None
) -> bool:
    """False when uploaded or kept recordings are refused and stay on the phone.

    A percentage stage refuses only phone-first uploads, so there this is False while live minutes stay.
    Support credit, the declined-charge grace, the user's own key and an open first-pairing window
    (``window_ends_at``) still pay for a free account's uploads.
    """
    if allowance.managed and allowance.reason != 'plan_within_allowance':
        return True
    if window_ends_at is not None and time.time() < window_ends_at:
        return True
    return not (plan == PlanType.basic and cloud_admission_upload_scope(uid, phone_first=True) is not None)


def get_plan_features(plan: PlanType, simplified: bool = False, *, monthly_cloud_minutes: bool = True) -> List[str]:
    """Returns the list of feature strings for the given plan.

    Args:
        plan: The plan type.
        simplified: If True, returns only plan-differentiating features (for mobile),
                    omitting items already shown in the top-level highlights section.
                    If False, returns the full feature list (for desktop).
    """
    chat_feature = _chat_allowance_text(plan)
    transcription_feature = _transcription_allowance_text(plan)
    definition = get_plan_allocation(plan, 'transcription')

    if get_plan_allocation(plan, 'chat')['unit'] == 'usd_cent':
        if simplified:
            return [
                "Automations and vibe coding",
                "Priority desktop AI features",
                chat_feature,
            ]
        return [
            "Automations and vibe coding",
            "Unlimited listening, memories, and insights",
            "Priority desktop AI features",
            chat_feature,
        ]

    if plan in (PlanType.operator, PlanType.unlimited):
        if simplified:
            return [chat_feature]
        return [
            chat_feature,
            "Unlimited listening and transcription",
            "Unlimited memories and insights",
            (
                "Available on Mac, mobile, and web"
                if plan == PlanType.operator
                else "Desktop capture with Free-tier allowance"
            ),
        ]

    if plan == PlanType.basic and not monthly_cloud_minutes:
        return [
            'Unlimited transcription on your phone',
            'Cloud transcription on paid plans',
            'Unlimited insights',
            'Unlimited memories',
        ]

    if plan == PlanType.basic:
        seconds = transcription_allowance_seconds(plan)
        return [
            f'{seconds // 60:,} minutes of listening per month' if seconds is not None else 'Unlimited listening',
            'Unlimited words transcribed',
            'Unlimited insights',
            'Unlimited memories',
        ]

    if definition['limit']['kind'] == 'finite':
        if simplified:
            return [
                transcription_feature,
                chat_feature,
            ]
        return [
            transcription_feature,
            chat_feature,
            "Unlimited memories and insights",
        ]

    if simplified:
        return [transcription_feature, chat_feature]
    return [transcription_feature, chat_feature, "Unlimited memories and insights"]


def _has_active_stripe_subscription(uid: str) -> bool:
    """Check Stripe directly for live non-canceling subscriptions owned by this user.

    This catches cases where Firestore hasn't been updated yet (e.g. webhook
    write hasn't propagated) or the 60 s S4 subscription cache is still warm,
    but Stripe already has an active, trialing, or dunning subscription.
    """
    customer_id = users_db.get_stripe_customer_id(uid)
    if not customer_id:
        return False
    try:
        subs = stripe.Subscription.list(customer=customer_id, status='all', limit=100)
        items = subs.auto_paging_iter() if hasattr(subs, 'auto_paging_iter') else subs.data
        for sub in items:
            sub_dict: Dict[str, Any] = sub.to_dict()  # type: ignore[reportDeprecated]  # stripe public serialization API
            metadata = sub_dict.get('metadata') or {}
            if metadata.get('app_id'):
                continue
            status = sub_dict.get('status')
            if status in ('canceled', 'incomplete_expired'):
                continue
            if sub_dict.get('cancel_at_period_end') and status == 'active':
                continue
            if metadata.get('uid') in (None, uid):
                return True
    except Exception as e:
        logger.error(f"Error checking Stripe for active subscriptions: {e}")
        return True  # fail-closed: block checkout if Stripe is unreachable
    return False


def _check_stripe_checkout_lag(uid: str, target_price_id: Optional[str]) -> Tuple[bool, str]:
    """Guard new Checkout against Firestore/cache read-after-write lag by checking Stripe."""
    if _has_active_stripe_subscription(uid):
        return False, "User already has an active subscription (pending sync)"
    # A cancel-at-period-end subscription is still active until the period
    # ends but is skipped by _has_active_stripe_subscription (it continues
    # past cancel_at_period_end subs). Enforce the same defer-plan-change rule
    # so a different target price can't be checked out before the current
    # period ends, while allowing same-price reactivation.
    pending_cancel_sub = find_active_paid_subscription_for_user(uid)
    if pending_cancel_sub is not None and is_pending_cancellation(pending_cancel_sub):
        if target_price_id and not price_ids_match_plan_and_interval(
            pending_cancel_sub.current_price_id, target_price_id
        ):
            return False, "Plan changes are available after the current subscription ends"
        return True, "User can reactivate the current subscription"
    return True, "User can make payment"


def find_active_paid_subscription_for_user(uid: str) -> Optional[Subscription]:
    """Resolve the user's current active *paid* subscription straight from Stripe.

    Lists the customer's active subscriptions and returns the first one that
    maps to a paid plan (matching this uid's metadata when present). Returns
    None if there's no customer, no active paid sub, or Stripe is unreachable.

    Used to (a) self-heal a Firestore record stuck on `basic` whose stored
    subscription id points at an old/canceled sub, and (b) stop an old
    subscription's cancellation webhook from clobbering an active plan when the
    user canceled one sub and started another near-simultaneously (possibly on a
    different Stripe customer).
    """
    customer_id = users_db.get_stripe_customer_id(uid)
    return _find_active_paid_subscription_for_customer(uid, customer_id)


def _find_active_paid_subscription_for_customer(
    uid: str, customer_id: str | None, *, verify_customer: bool = False
) -> Optional[Subscription]:
    if not customer_id:
        return None
    try:
        subs = stripe_read(
            stripe.Subscription.list, 'subscriptions', 'list', customer=customer_id, status='active', limit=10
        )
    except Exception as e:
        if request_read_budget.get() is not None:
            raise
        logger.error(f"[find_active_paid_subscription_for_user] Stripe lookup failed for uid={uid}: {e}")
        return None
    subscriptions = subs.data
    if verify_customer:
        subscriptions = [
            sub
            for sub in subscriptions
            if sub.get('customer') == customer_id and not (sub.get('metadata') or {}).get('app_id')
        ]
    found = _first_active_paid(uid, subscriptions)
    return found[0] if found else None


def _find_active_paid_subscription_by_uid(uid: str) -> Optional[Tuple[Subscription, Any]]:
    """An active or trialing paid subscription on any Stripe customer, with that customer (#27876)."""
    try:
        subs = stripe_uid_heal.search_active(uid)
    except Exception as e:
        if request_read_budget.get() is not None:
            raise
        logger.error(f"[find_active_paid_subscription_by_uid] Stripe search failed: {type(e).__name__}")
        return None
    return _first_active_paid(uid, subs)


def _verified_paid_subscription_by_uid(uid: str) -> Optional[Tuple[Subscription, Any]]:
    """An active or trialing paid subscription on any Stripe customer, with that customer (#27876)."""
    try:
        for live in stripe_uid_heal.verified_candidates(uid):
            found = _first_active_paid(uid, [live])
            if found and not _stored_paid_period_lapsed(found[0]):
                return found
    except Exception as e:
        if request_read_budget.get() is not None:
            raise
        logger.error(f"[find_active_paid_subscription_by_uid] Stripe search failed: {type(e).__name__}")
        return None
    return None


def _first_active_paid(uid: str, subs: List[Any]) -> Optional[Tuple[Subscription, Any]]:
    for sub in subs:
        d: Dict[str, Any] = sub.to_dict()  # type: ignore[reportDeprecated]  # stripe public serialization API
        sub_uid = d.get('metadata', {}).get('uid')
        if sub_uid and sub_uid != uid:
            continue
        items: List[Dict[str, Any]] = d.get('items', {}).get('data') or []
        if not items or not items[0].get('price'):
            continue
        price_id: Any = items[0]['price'].get('id')
        try:
            plan = get_plan_type_from_price_id(price_id)
        except ValueError:
            continue
        if not is_paid_plan(plan):
            continue
        fixed_end = prepaid_code_redeem.prepaid_end(d) or prepaid_year.kept_end(d)
        subscription = Subscription(
            plan=plan,
            status=SubscriptionStatus.active,
            stripe_subscription_id=d.get('id'),
            current_price_id=price_id,
            current_period_end=fixed_end or d.get('current_period_end'),
            current_period_start=d.get('current_period_start'),
            cancel_at_period_end=fixed_end is not None or d.get('cancel_at_period_end', False),
            prepaid=True if prepaid_code_redeem.prepaid_end(d) is not None else None,
            limits=get_plan_limits(plan),
        )
        return subscription, d.get('customer')
    return None


RENEWING_STATUSES = (*stripe_uid_heal.LIVE_STATUSES, 'past_due')


def is_renewing_plan(uid: str, sub: Any) -> bool:
    """An Omi plan of this account that can charge again. ``cancel_at`` also ends one (a prepaid year)."""
    status = sub.get('status')
    # Stripe can still collect a past_due renewal, even on a plan set to end.
    ends = status != 'past_due' and (sub.get('cancel_at_period_end') or sub.get('cancel_at'))
    return status in RENEWING_STATUSES and not ends and _first_active_paid(uid, [sub]) is not None


def renewing_plans(uid: str, except_id: Optional[str] = None) -> List[Any]:
    """This account's renewing plans on any Stripe customer, verified by id. Raises when Stripe cannot answer."""
    found = stripe_uid_heal.verified_candidates(uid, except_id, RENEWING_STATUSES)
    return [live for live in found if is_renewing_plan(uid, live)]


def link_renewing_plan(uid: str) -> None:
    """Store the plan that refused a checkout, so a refresh shows it and the billing portal opens. Never raises.

    Same proof as the heal: ``verified_candidates`` and a write that fails if the account changed meanwhile.
    """
    try:
        previous, fields = users_db.get_existing_user_subscription_and_fields(uid, ('stripe_customer_id',))
        # A grant, a promo or Google Play can give access without a Stripe subscription.
        if previous and (
            previous.provider or (is_paid_plan(previous.plan) and not _stored_paid_period_lapsed(previous))
        ):
            return
        plans = renewing_plans(uid)
        paid = _first_active_paid(uid, [live for live in plans if live.get('status') != 'past_due'])
        if paid:
            plan, customer = paid
        elif plans:
            # An unpaid renewal gives no access. Stored as the webhook stores it, the app offers to pay it.
            owed = plans[0]
            customer = owed['customer']
            plan = Subscription(
                plan=PlanType.basic,
                status=SubscriptionStatus.active,
                stripe_subscription_id=owed['id'],
                current_period_end=owed.get('current_period_end'),
                current_period_start=owed.get('current_period_start'),
                limits=get_basic_plan_limits(),
            )
        else:
            return
        users_db.update_user_subscription(
            uid,
            plan.model_dump(),
            stripe_write=StripeSubscriptionWrite(previous, customer, fields.get('stripe_customer_id')),
        )
    except Exception as error:
        # The refusal stands without the link. Provider errors can carry account data: log the type only.
        logger.warning('Refused checkout could not link the existing plan: %s', type(error).__name__)


def is_pending_cancellation(subscription: Optional[Subscription], now: Optional[int] = None) -> bool:
    if not subscription or not subscription.cancel_at_period_end:
        return False
    if not subscription.current_period_end:
        return True
    return subscription.current_period_end > (now or int(time.time()))


NEW_BUYER_SINGLE_PLAN_ERROR = (
    "Omi Pro is the only plan available for new subscriptions. Existing subscribers keep their current plan."
)


def _target_price_is_unlimited_v2(target_price_id: Optional[str]) -> bool:
    if not target_price_id:
        return False
    try:
        return get_plan_type_from_price_id(target_price_id) == PlanType.unlimited_v2
    except ValueError:
        return False


NEW_BUYER_CHECKOUT_REJECT_PLANS = tuple(sorted({plan.value for plan in PlanType} | {'unknown'}))


def _rejected_price_plan_label(target_price_id: Optional[str]) -> str:
    if not target_price_id:
        return 'unknown'
    try:
        return get_plan_type_from_price_id(target_price_id).value
    except ValueError:
        return 'unknown'


def record_new_buyer_checkout_rejection(target_price_id: Optional[str]) -> None:
    """Count one checkout rejection under the single-plan rule.

    Never raises on the checkout path; the label surfaces are closed by
    construction (no ids, no exception text). The reason is a literal at the
    call site — the reason-label contract accepts literals only (a variable
    needs a reviewed CLOSED_HELPERS helper or debt).
    """
    try:
        OMI_NEW_BUYER_CHECKOUT_REJECTED.labels(
            reason='non_omi_pro_price', plan=_rejected_price_plan_label(target_price_id)
        ).inc()
    except Exception:
        logger.warning('new-buyer checkout guard metric failed', exc_info=True)


def _zero_initialize_rejection_children() -> None:
    """Create every reachable label child so each series is born at 0.

    A Counter child does not exist until its first ``.inc()``, and then reads
    as a flat 1, invisible to rate()/increase() on a rare counter. Reasons are
    literals at each call site (see the recorders above).
    """
    for plan in NEW_BUYER_CHECKOUT_REJECT_PLANS:
        OMI_NEW_BUYER_CHECKOUT_REJECTED.labels(reason='non_omi_pro_price', plan=plan)
        OMI_NEW_BUYER_CHECKOUT_REJECTED.labels(reason='unknown_platform_allowed', plan=plan)


_zero_initialize_rejection_children()


def _has_personal_recurring_subscription(subscription: Any) -> bool:
    """True when this stored entitlement is a personal recurring Stripe subscription.

    Organization grants store a one-time PaymentIntent (`pi_…`) in the legacy
    `stripe_subscription_id` field (see `_try_reactivate_subscription` and
    billing_reconciliation's `manual_payment_entitlement` bucket), and some
    grant shapes carry no id at all. A granted plan without a personal
    subscription is a new buyer for the single-plan rule: the exemption is
    only for a current recurring subscriber.
    """
    sid = getattr(subscription, 'stripe_subscription_id', None)
    return bool(sid) and not str(sid).startswith('pi_')


@fresh_reader
def new_buyer_single_plan_violation(uid: str, target_price_id: Optional[str]) -> Optional[str]:
    """Error text when checkout targets a retired plan, else None.

    Omi Pro (`unlimited_v2`) is the only plan sold, on every platform. Call this
    AFTER every subscriber escape (same-price reactivation, plan-change
    deferrals). Only a current *recurring* personal subscription on the target's
    own plan is exempt — a granted plan (`pi_…` PaymentIntent or no
    subscription id) is not a personal subscription.
    """
    if not target_price_id or not new_buyer_single_plan_enabled():
        return None
    if _target_price_is_unlimited_v2(target_price_id):
        return None
    subscription = users_db.get_user_valid_subscription(uid)
    if (
        subscription is not None
        and subscription.plan != PlanType.basic
        and _has_personal_recurring_subscription(subscription)
        and _rejected_price_plan_label(target_price_id) == subscription.plan.value
    ):
        return None
    record_new_buyer_checkout_rejection(target_price_id)
    return NEW_BUYER_SINGLE_PLAN_ERROR


PLAY_ON_HOLD_STATES = frozenset({'SUBSCRIPTION_STATE_ON_HOLD', 'SUBSCRIPTION_STATE_PAUSED'})
PLAY_PENDING_REASON = "Your Google Play purchase is still being processed. Try again once it completes."
PLAY_BILLED_REASON = "Your Omi Pro subscription is billed through Google Play. Manage it in the Play Store."
PLAY_ON_HOLD_REASON = "You have a Google Play subscription on hold. Fix the payment in Google Play."
PLAY_CHECK_UNAVAILABLE_REASON = "We could not check your Google Play subscription. Try again in a minute."
# Typed codes for the refusals added with the Play guards (released clients read ``detail`` only).
PLAY_REFUSAL_CODES = {
    PLAY_ON_HOLD_REASON: 'play_subscription_on_hold',
    PLAY_CHECK_UNAVAILABLE_REASON: 'play_check_unavailable',
}


def play_admission_refusal(uid: str, fields: Optional[dict] = None) -> Optional[str]:
    """Why a new Stripe agreement must wait for a Google Play one, or None.

    ``fields`` are the user's Play fields when the caller already read them; otherwise they are read here
    (the read the pending check always made). A user with no Play history gets no further read. Otherwise
    every purchase they own that is not provably ended, pending included, is re-read from Google.
    Independent of ``ANDROID_BILLING``: a rollback keeps it.
    """
    if fields is None:
        fields = play_subscriptions_db.get_user_fields(uid)
    if not play_subscriptions_db.has_play_history(fields):
        return None
    from utils import play_publisher

    try:
        state = play_publisher.recoverable_play_purchase(uid)
    except play_publisher.PlayStateUnavailable:
        return PLAY_CHECK_UNAVAILABLE_REASON
    if state in PLAY_ON_HOLD_STATES:
        return PLAY_ON_HOLD_REASON
    if state == 'SUBSCRIPTION_STATE_PENDING':
        return PLAY_PENDING_REASON
    return PLAY_BILLED_REASON if state else None


@fresh_reader
def can_user_make_payment(uid: str, target_price_id: Optional[str] = None) -> Tuple[bool, str]:
    """
    Checks if a user can make a new payment based on their current subscription status.

    Args:
        uid: User ID
        target_price_id: Optional target price ID to check if this is an upgrade/downgrade

    Returns:
        tuple: (can_pay: bool, reason: str)
    """
    subscription = users_db.get_user_valid_subscription(uid)
    # A live Google Play subscription is managed in Play; never start a second (Stripe) one.
    if subscription is not None and subscription.provider == 'play' and is_paid_plan(subscription.plan):
        return False, "Your Omi Pro subscription is billed through Google Play. Manage it in the Play Store."
    play_refusal = play_admission_refusal(uid)
    if play_refusal:
        return False, play_refusal
    if target_price_id in configured_ladder_prices() and subscription is not None:
        if subscription.plan != PlanType.basic and ladder_policy.entitlements(subscription) is None:
            return False, "Legacy subscriptions keep their current plan"

    # If no subscription or basic plan, check Stripe as source of truth
    # to guard against Firestore read-after-write lag
    if not subscription or subscription.plan == PlanType.basic:
        return _check_stripe_checkout_lag(uid, target_price_id)

    # If unlimited plan but inactive, check Stripe for lag before allowing new checkout
    if is_paid_plan(subscription.plan) and subscription.status == SubscriptionStatus.inactive:
        return _check_stripe_checkout_lag(uid, target_price_id)

    # If subscription is canceled (cancel_at_period_end=True), allow resubscription
    # This handles the case where user canceled but period hasn't ended yet
    if is_pending_cancellation(subscription):
        if target_price_id:
            current_price_id = subscription.current_price_id
            if not current_price_id and subscription.stripe_subscription_id:
                try:
                    stripe_sub = stripe.Subscription.retrieve(subscription.stripe_subscription_id)
                    stripe_sub_dict = stripe_sub.to_dict() if stripe_sub else {}
                    items = stripe_sub_dict.get('items', {}).get('data', [])
                    if items:
                        current_price_id = items[0].get('price', {}).get('id')
                except Exception as e:
                    logger.error(f"Error retrieving current price ID: {sanitize(str(e))}")

            if price_ids_match_plan_and_interval(current_price_id, target_price_id):
                return True, "User can reactivate the current subscription"

            return False, "Plan changes are available after the current subscription ends"

        return True, "User can resubscribe (current subscription is scheduled for cancellation)"

    # If unlimited plan and active, check if this is a plan change
    if is_paid_plan(subscription.plan) and subscription.status == SubscriptionStatus.active:
        has_recurring_stripe_sub = (subscription.stripe_subscription_id or '').startswith('sub_')
        if subscription.current_period_end:
            period_end_dt = datetime.fromtimestamp(subscription.current_period_end, tz=timezone.utc)

            # If subscription has expired, check Stripe for lag before allowing new checkout
            if period_end_dt <= datetime.now(timezone.utc):
                return _check_stripe_checkout_lag(uid, target_price_id)

            # A granted paid plan (no recurring Stripe sub_ id, e.g. promotional backer grant
            # or one-time pi_ org payment) starts Checkout instead of upgrading an existing sub.
            # Run the same Stripe-side lag check as Basic so double-clicks cannot create two subs.
            if not has_recurring_stripe_sub:
                if target_price_id:
                    return _check_stripe_checkout_lag(uid, target_price_id)
                return False, "User already has an active subscription for this plan"

            # If target price is provided, check if it's different from current plan
            if target_price_id:
                current_price_id = None
                # Try to get current price ID from Stripe subscription
                if subscription.stripe_subscription_id:
                    try:
                        stripe_sub = stripe.Subscription.retrieve(subscription.stripe_subscription_id)
                        if stripe_sub:
                            stripe_sub_dict: Dict[str, Any] = stripe_sub.to_dict()  # type: ignore[reportDeprecated]  # stripe public serialization API
                            if stripe_sub_dict['items']['data']:
                                current_price_id = stripe_sub_dict['items']['data'][0]['price']['id']
                    except Exception as e:
                        logger.error(f"Error retrieving current price ID: {e}")

                # If different price, allow upgrade/downgrade
                if current_price_id and current_price_id != target_price_id:
                    return True, "User can upgrade/downgrade to different plan"
                elif not current_price_id:
                    return True, "User can make payment (current price unknown)"

            # Same plan, active subscription
            return False, "User already has an active subscription for this plan"

        if not has_recurring_stripe_sub:
            return _check_stripe_checkout_lag(uid, target_price_id)

    return True, "User can make payment"


@overload
def get_monthly_usage_for_subscription(uid: str, *, ready_only: Literal[False] = False) -> Dict[str, Any]: ...


@overload
def get_monthly_usage_for_subscription(uid: str, *, ready_only: Literal[True]) -> Dict[str, Any] | None: ...


def get_monthly_usage_for_subscription(uid: str, *, ready_only: bool = False) -> Dict[str, Any] | None:
    """
    Gets the current monthly usage for subscription purposes, considering the launch date from env variables.
    The launch date format is expected to be YYYY-MM-DD.
    Legacy mode treats unset, invalid and future dates as zero usage. Dispatch
    enforcement rejects missing/invalid configuration; an explicit future date
    is the intentionally unlaunched policy in both modes.
    """
    subscription_launch_date_str = os.getenv('SUBSCRIPTION_LAUNCH_DATE')
    if stt_cap_dispatch_enabled(uid) and not subscription_launch_date_str:
        CONFIG_ERRORS.labels(reason='missing').inc()
        logger.error('event=stt_cap_launch_config outcome=invalid reason=missing')
        raise ValueError('missing subscription launch date')
    if not subscription_launch_date_str:
        # Subscription not launched, so no usage is counted against limits.
        return None if ready_only else {}

    try:
        # Use strptime to enforce YYYY-MM-DD format
        launch_date = datetime.strptime(subscription_launch_date_str, '%Y-%m-%d').replace(tzinfo=timezone.utc)
    except ValueError:
        if stt_cap_dispatch_enabled(uid):
            CONFIG_ERRORS.labels(reason='invalid').inc()
            logger.error('event=stt_cap_launch_config outcome=invalid reason=invalid')
            raise
        # Invalid date format, treat as not launched.
        return None if ready_only else {}

    now = datetime.now(timezone.utc)
    if now < launch_date:
        # Launch date is in the future, so no usage is counted yet.
        return None if ready_only else {}

    if ready_only:
        return user_usage_db.get_ready_monthly_usage_stats_since(uid, now, launch_date)
    return user_usage_db.get_monthly_usage_stats_since(uid, now, launch_date)


# --- transcription allowance: one answer -------------------------------------------------------

TRANSCRIPTION_MODE_MANAGED = 'managed'
TRANSCRIPTION_MODE_ON_DEVICE = 'on_device'
# Sentinel for "the caller did not pass one; read it" — distinct from None,
# which is a real answer (no valid subscription).
_UNRESOLVED: Any = object()


def _closed(reason: str, *, limit_seconds: Optional[int] = 0) -> TranscriptionAllowance:
    """No managed minutes; preserve a known total without reopening enforcement.

    A zero total here means unresolved, not unlimited. Snapshot serialization
    retains its existing finite plan cap when this result has no known total.
    """
    return TranscriptionAllowance(TRANSCRIPTION_MODE_ON_DEVICE, 0, reason, limit_seconds=limit_seconds)


# Transients may stop an immediate dispatch but must never become a durable denial.
TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS = frozenset({'allowance_unavailable', 'usage_invalid'})


from utils.marketplace_reviewers import is_marketplace_reviewer


def _usage_seconds(usage: Any) -> Optional[int]:
    """Transcription seconds used this month, or ``None`` when the record is not trustworthy."""
    if not isinstance(usage, dict):
        return None
    value = usage.get('transcription_seconds', 0)
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _shadow_allowance(now, subscription, usage, support_credit, snapshots, result):
    """Use only facts from the serving lookup. Never add a read or change its answer."""
    try:
        if is_paid_plan(subscription.plan):
            facts = Facts(
                now,
                paid=result.managed and result.reason != credits.REASON,
                trialing=getattr(subscription, 'status', None) == 'trialing',
                support_seconds=(result.remaining_seconds or 0) if result.reason == credits.REASON else 0,
                invalid_usage=result.reason == 'usage_invalid',
                unavailable=result.reason == 'allowance_unavailable',
            )
        elif snapshots:
            data = snapshots[0].to_dict() or {}
            facts, _ = _funding_facts(
                None, subscription, result.limit_seconds, usage, False, support_credit, None, now, shadow_data=data
            )
        else:
            # A cache hit or an injected subscription may lack the user-root
            # grants. Count incomplete samples separately from refusals.
            record_cloud_admission_shadow('unknown')
            return
        decision = admit_cloud(facts)
        record_cloud_admission_shadow(decision.reason.value if isinstance(decision, RefuseKeepOnDevice) else 'admitted')
    except Exception:
        record_cloud_admission_shadow('unknown')


def _funding_facts(
    uid,
    subscription,
    limit,
    usage,
    ready_usage_only,
    support_credit,
    firestore_client,
    now,
    *,
    shadow_data=None,
    usage_read=None,
):
    def seconds_used():
        record = usage
        if record is _UNRESOLVED:
            record = (
                get_monthly_usage_for_subscription(uid, ready_only=True)
                if ready_usage_only
                else get_monthly_usage_for_subscription(uid)
            )
        if record is None:
            raise LookupError('Usage unavailable')
        if usage_read is not None:
            usage_read.append(record)
        return credits.usage_seconds(record)

    paid = is_paid_plan(subscription.plan)
    used = None
    if paid:
        if limit is not None:
            used = seconds_used()
            if used is None:
                return Facts(now, invalid_usage=True), 0
        if limit is None or used < limit:
            trialing = getattr(subscription, 'status', None) == 'trialing'
            return Facts(now, paid=True, trialing=trialing), None if limit is None else limit - used

    credit_enabled = credits.enabled()
    if paid:
        if credit_enabled and support_credit is credits.UNREAD:
            support_credit = credits.read_credit(uid, firestore_client=firestore_client)
    else:
        read_credit = credit_enabled and support_credit is credits.UNREAD
        if shadow_data is None:
            percent = cloud_admission_upload_scope(uid, phone_first=True) == 'percent'
            raw, stored, first_paired_at = cloud_admission_grace.read_funding(
                uid,
                include_credit=read_credit,
                firestore_client=firestore_client,
                window=None if percent else (now - FIRST_PAIRING_WINDOW_SECONDS, now),
            )
            # An expired stamp or proven pendant use closes the window. Sync falls through
            # on an unresolved window. The monthly path checks history only at exhaustion.
            if percent and (first_paired_at is None or first_paired_at > now - FIRST_PAIRING_WINDOW_SECONDS):
                return Facts(now, unavailable=True), 0
        else:
            raw, stored = shadow_data.get(cloud_admission_grace.FIELD), shadow_data.get(credits.FIELD)
            first_paired_at = cloud_admission_grace.first_paired_seconds(shadow_data)
        if first_pairing_window_live(first_paired_at, now):
            return Facts(now, first_paired_at=first_paired_at), None
        grace = Grace(**raw) if raw is not None else None
        if grace and grace.live(now):
            return Facts(now, grace=grace), None
        if read_credit:
            support_credit = stored

    grants = credits.retained(credits.parse_grants(support_credit), now) if credit_enabled else []
    if not grants:
        return Facts(now), 0
    if used is None:
        used = seconds_used()
        if used is None:
            return Facts(now, invalid_usage=True), 0
    if shadow_data is not None and credits.month_of(grants[0].granted_at) != credits.month_of(now):
        raise LookupError('Shadow admission never loads prior months')
    balance = credits.balance(uid, grants, used=used, allowance=limit if paid else 0, now=now)
    return Facts(now, support_seconds=balance), balance


def _with_go_published(allowance: TranscriptionAllowance, usage: Any) -> TranscriptionAllowance:
    """Every finite answer carries the Go seconds its usage already counts, so the edge can add them back once."""
    if not allowance.managed or allowance.remaining_seconds is None or not isinstance(usage, dict):
        return allowance
    published = usage.get('go_published_seconds', 0)
    if published is not None and (type(published) is not int or published < 0):
        published = 0
    return replace(allowance, go_published_seconds=published)


def _monthly_allowance(uid, limit, usage, support_credit):
    used = _usage_seconds(usage)
    if used is None:
        logger.warning('transcription allowance: untrusted usage record for uid=%s', uid)
        return _closed('usage_invalid', limit_seconds=limit)
    remaining = max(0, limit - used)
    if remaining > 0:
        plan = TranscriptionAllowance(
            TRANSCRIPTION_MODE_MANAGED, remaining, 'plan_within_allowance', limit_seconds=limit
        )
        return _with_go_published(plan, usage)
    exhausted = TranscriptionAllowance(TRANSCRIPTION_MODE_ON_DEVICE, 0, 'plan_allowance_exhausted', limit_seconds=limit)
    return _with_go_published(credits.after_plan(uid, support_credit, used=used, allowance=limit) or exhausted, usage)


def pairing_cloud_window_ends_at(uid: str, subscription: Any, first_paired_at: Optional[int]) -> Optional[int]:
    """Unix second the first-pairing window ends (or ended) for a Free account the policy covers, else None.

    None while the policy is off for this account: nothing ends then, so no client may say it does.
    """
    if first_paired_at is None or subscription is None or is_paid_plan(subscription.plan):
        return None
    if cloud_admission_upload_scope(uid, phone_first=True) is None:
        return None
    return first_paired_at + FIRST_PAIRING_WINDOW_SECONDS


def _percentage_pairing_window(uid, subscription, now, firestore_client, *, credit_funded) -> bool:
    """Whether the window funds a percentage user whose monthly credits just ran out.

    They keep monthly credits outside the upload gate, so the history check happens only at exhaustion. A failed
    read keeps a support-credit answer; with nothing else funding the user it is transient, never a denial.
    """
    if is_paid_plan(subscription.plan) or cloud_admission_upload_scope(uid, phone_first=True) is None:
        return False
    try:
        _, _, first_paired_at = cloud_admission_grace.read_funding(
            uid,
            include_credit=False,
            firestore_client=firestore_client,
            window=(now - FIRST_PAIRING_WINDOW_SECONDS, now),
        )
    except Exception:
        if credit_funded:
            return False
        raise
    return first_pairing_window_live(first_paired_at, now)


PAID_RENEWAL_GRACE_SECONDS = 86400


def _renewing_plan(uid, stored, now, firestore_client):
    """Keep active, noncanceling paid access for less than 24 hours after a known end.
    Zero is an expired Unix timestamp. None means no known expiry for legacy, comped or
    incomplete rows. Never infer an end from the start, which may be months ago on annual plans.
    """
    if stored is _UNRESOLVED:
        stored = users_db.get_cached_existing_user_subscription(uid, firestore_client=firestore_client)
    if (
        stored is not None
        and is_paid_plan(stored.plan)
        and stored.status == SubscriptionStatus.active
        and not getattr(stored, 'cancel_at_period_end', False)
        and (stored.current_period_end is None or now - stored.current_period_end < PAID_RENEWAL_GRACE_SECONDS)
    ):
        return stored
    return None


def resolve_transcription_allowance(
    uid: str,
    source: Optional[str] = None,
    *,
    subscription: Any = _UNRESOLVED,
    stored_subscription: Any = _UNRESOLVED,
    usage: Any = _UNRESOLVED,
    byok_active: Any = _UNRESOLVED,
    omi_funded: bool = False,
    firestore_client: Any = None,
    provision_subscription: bool = True,
    ready_usage_only: bool = False,
    support_credit: Any = credits.UNREAD,
    enforce: Optional[bool] = None,
) -> TranscriptionAllowance:
    """Resolve once for sync, batch and listen. Only the enabled gate retires monthly admission.

    ``enforce`` None follows named and full enrolment. For the percentage canary, sync passes True
    to check the stamp and False for monthly admission, including history at exhaustion."""
    now = time.time()
    limit = remaining = None
    enforce = cloud_admission_enabled(uid) if enforce is None else enforce
    snapshots = []
    usage_read: list = []
    try:
        if is_marketplace_reviewer(uid):
            return TranscriptionAllowance('managed', None, 'marketplace_reviewer', limit_seconds=None)
        if uid == RELEASE_PROBE_UID:
            return TranscriptionAllowance('managed', None, 'release_probe', limit_seconds=None)
        if not omi_funded and byok_active is _UNRESOLVED:
            if enforce:
                byok_active = users_db.is_byok_active(uid)
            else:
                with observe_funding_snapshot(uid) as snapshots:
                    byok_active = users_db.is_byok_active(uid)
        # Require the Deepgram header (so fake fingerprints cannot ride Omi's key) and
        # a Deepgram Cloud streaming route (else Omi-funded providers serve the socket).
        if not omi_funded and byok_active and get_byok_key('deepgram') and deepgram_cloud_serves_streaming():
            facts = Facts(now, byok=True)
        else:
            if subscription is _UNRESOLVED:
                kwargs = {} if provision_subscription else {'provision': False}
                with capture_subscription(uid) as rows:
                    subscription = users_db.get_user_valid_subscription(uid, **kwargs)
                stored_subscription = rows[-1] if rows else None
            if subscription is None or (not enforce and not subscription):
                facts = Facts(now, active=False)
            else:
                limit = transcription_allowance_seconds(subscription.plan)
                lookup = usage is _UNRESOLVED
                if not enforce and limit is not None and lookup:
                    usage = (
                        get_monthly_usage_for_subscription(uid, ready_only=True)
                        if ready_usage_only
                        else get_monthly_usage_for_subscription(uid)
                    )
                renewal = None
                if subscription.plan == PlanType.basic:
                    # Batch has no upload header. At Basic exhaustion, check the same
                    # percentage cohort as pairing, before spending support credit.
                    used = None if enforce else _usage_seconds(usage)
                    if enforce or (
                        used is not None
                        and limit is not None
                        and used >= limit
                        and cloud_admission_upload_scope(uid, phone_first=True) == 'percent'
                    ):
                        renewal = _renewing_plan(uid, stored_subscription, now, firestore_client)
                        if renewal is not None:
                            subscription = renewal
                            limit = transcription_allowance_seconds(subscription.plan)
                if not enforce and renewal is None:
                    if limit is None:
                        result = TranscriptionAllowance('managed', None, 'plan_unlimited', limit_seconds=None)
                    else:
                        result = (
                            _closed('allowance_unavailable', limit_seconds=limit)
                            if lookup and ready_usage_only and usage is None
                            else _monthly_allowance(uid, limit, usage, support_credit)
                        )
                    if result.reason in ('plan_allowance_exhausted', credits.REASON) and _percentage_pairing_window(
                        uid, subscription, now, firestore_client, credit_funded=result.managed
                    ):
                        result = TranscriptionAllowance(
                            'managed', None, FIRST_PAIRING_WINDOW_REASON, limit_seconds=limit
                        )
                    _shadow_allowance(now, subscription, usage, support_credit, snapshots, result)
                    return result
                facts, remaining = _funding_facts(
                    uid,
                    subscription,
                    limit,
                    usage,
                    ready_usage_only,
                    support_credit,
                    firestore_client,
                    now,
                    usage_read=usage_read,
                )
                if renewal is not None and facts.paid:
                    facts = Facts(now, paid_renewal_grace=True)
    except Exception as exc:
        logger.warning('transcription allowance unavailable for uid=%s: %s', uid, type(exc).__name__)
        facts = Facts(now, unavailable=True)

    decision = admit_cloud(facts)
    if not enforce:
        record_cloud_admission_shadow(decision.reason.value if isinstance(decision, RefuseKeepOnDevice) else 'admitted')
    if isinstance(decision, RefuseKeepOnDevice):
        return _closed(decision.reason.value, limit_seconds=limit or 0)
    match decision.reason:
        case FundingReason.BYOK:
            return TranscriptionAllowance('managed', None, 'byok', limit_seconds=None)
        case FundingReason.SUPPORT_CREDIT:
            credit = TranscriptionAllowance('managed', facts.support_seconds, credits.REASON, limit_seconds=limit)
            return _with_go_published(credit, usage_read[-1] if usage_read else None)
        case FundingReason.PAID_RENEWAL_GRACE:
            plan = TranscriptionAllowance(
                TRANSCRIPTION_MODE_MANAGED, remaining, PAID_RENEWAL_GRACE_REASON, limit_seconds=limit
            )
            return _with_go_published(plan, usage_read[-1] if usage_read else None)
        case FundingReason.PAID | FundingReason.TRIAL:
            reason_code = 'plan_unlimited' if remaining is None else 'plan_within_allowance'
            plan = TranscriptionAllowance('managed', remaining, reason_code, limit_seconds=limit)
            return _with_go_published(plan, usage_read[-1] if usage_read else None)
        case FundingReason.ONE_TIME_DECLINED_TRIAL_GRACE:
            return TranscriptionAllowance('managed', None, 'trial_charge_declined', limit_seconds=limit)
        case FundingReason.FIRST_PAIRING_WINDOW:
            return TranscriptionAllowance('managed', None, FIRST_PAIRING_WINDOW_REASON, limit_seconds=limit)
        case FundingReason.EXPLICIT_USER_CLICK:
            raise AssertionError('No explicit click producer')
    assert_never(decision.reason)


def has_transcription_credits(uid: str, source: Optional[str] = None, *, enforce: Optional[bool] = None) -> bool:
    """Whether the user may open Omi's managed STT right now — a thin wrapper over the one resolver.

    ``source`` is the listen-WS ``source`` query param (see
    :func:`resolve_transcription_allowance`).
    """
    if enforce is None:
        return resolve_transcription_allowance(uid, source).managed
    return resolve_transcription_allowance(uid, source, enforce=enforce).managed


CONVERSATION_PROCESSING_MODE_ALLOWED = 'allowed'
CONVERSATION_PROCESSING_MODE_SKIPPED = 'skipped'


@dataclass(frozen=True)
class ConversationProcessingAllowance:
    """The one answer to "may Omi run paid structuring/summary/memory right now?".

    Independent of managed-STT credits. Custom-STT users skip
    :func:`has_transcription_credits` at listen connect; they still hit this
    gate before Omi-paid post-processing (#7690). ``remaining_seconds`` is
    ``None`` when the processing budget is unlimited (unlimited plans, LLM
    BYOK, reviewers).
    """

    mode: str
    remaining_seconds: Optional[int]
    reason: str

    @property
    def allowed(self) -> bool:
        return self.mode == CONVERSATION_PROCESSING_MODE_ALLOWED


def _processing_closed(reason: str) -> ConversationProcessingAllowance:
    return ConversationProcessingAllowance(CONVERSATION_PROCESSING_MODE_SKIPPED, 0, reason)


# Ops kill (default on): once a plan's monthly listening allowance is spent,
# transcripts made on the phone (on-device / custom STT) still get Omi's
# summary, memories and tasks. David 2026-11-16: keep summaries on for free
# users past the cap until free-user cost is re-measured. false/0/off/no
# restores the cap (`plan_allowance_exhausted` skip).
PROCESSING_PAST_CAP_ENV = 'CONVERSATION_PROCESSING_PAST_CAP_ENABLED'
PROCESSING_PAST_CAP_REASON = 'plan_allowance_exhausted_kept_on'


def conversation_processing_past_cap_enabled() -> bool:
    return refactor_default_on(PROCESSING_PAST_CAP_ENV)


def _usage_speech_seconds(usage: Any) -> Optional[int]:
    """Speech seconds attributed this month, or ``None`` when the record is not trustworthy.

    Custom-STT sessions record ``speech_seconds`` without ``transcription_seconds``
    so the LLM processing budget can move independently of STT billing.
    """
    if not isinstance(usage, dict):
        return None
    value = usage.get('speech_seconds', 0)
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def resolve_conversation_processing_allowance(
    uid: str,
    source: Optional[str] = None,
    *,
    subscription: Any = _UNRESOLVED,
    usage: Any = _UNRESOLVED,
    byok_active: Any = _UNRESOLVED,
) -> ConversationProcessingAllowance:
    """Resolve the Omi-paid conversation-processing budget for one uid. Never raises.

    Uses the catalog's monthly listening allowance as the processing budget and
    meters it from ``speech_seconds`` (not ``transcription_seconds``). Lookup
    failures fail open so a Firestore blip cannot strip summaries from fair
    paid use (#12663).
    """
    try:
        _ = source  # plan-wide budget; signature matches the transcription resolver
        if is_marketplace_reviewer(uid):
            return ConversationProcessingAllowance(CONVERSATION_PROCESSING_MODE_ALLOWED, None, 'marketplace_reviewer')
        if byok_active is _UNRESOLVED:
            byok_active = users_db.is_byok_active(uid)
        from utils.stt.allowance_watch import observe

        customer_funded = bool(byok_active and _request_has_llm_byok_key())
        observe(uid, 'processing', 'llm', customer_funded=customer_funded)
        if customer_funded:
            return ConversationProcessingAllowance(CONVERSATION_PROCESSING_MODE_ALLOWED, None, 'llm_byok')
        if subscription is _UNRESOLVED:
            subscription = users_db.get_user_valid_subscription(uid)
        if not subscription:
            return _processing_closed('subscription_inactive')
        allowance = transcription_allowance_seconds(subscription.plan)
        if allowance is None:
            return ConversationProcessingAllowance(CONVERSATION_PROCESSING_MODE_ALLOWED, None, 'plan_unlimited')
        if usage is _UNRESOLVED:
            usage = get_monthly_usage_for_subscription(uid)
        used = _usage_speech_seconds(usage)
        if used is None:
            logger.warning('conversation processing allowance: untrusted usage record for uid=%s', uid)
            record_fallback(
                component='conversation_finalization',
                from_mode='processing_gate',
                to_mode='fail_open',
                reason='malformed_doc',
                outcome='degraded',
                log=logger,
            )
            return ConversationProcessingAllowance(CONVERSATION_PROCESSING_MODE_ALLOWED, None, 'usage_invalid')
        remaining = max(0, allowance - used)
        if remaining > 0:
            return ConversationProcessingAllowance(
                CONVERSATION_PROCESSING_MODE_ALLOWED, remaining, 'plan_within_allowance'
            )
        if conversation_processing_past_cap_enabled():
            return ConversationProcessingAllowance(
                CONVERSATION_PROCESSING_MODE_ALLOWED, None, PROCESSING_PAST_CAP_REASON
            )
        return _processing_closed('plan_allowance_exhausted')
    except Exception as exc:
        logger.warning('conversation processing allowance unavailable for uid=%s: %s', uid, type(exc).__name__)
        record_fallback(
            component='conversation_finalization',
            from_mode='processing_gate',
            to_mode='fail_open',
            reason='authorization_unavailable',
            outcome='degraded',
            log=logger,
        )
        return ConversationProcessingAllowance(CONVERSATION_PROCESSING_MODE_ALLOWED, None, 'allowance_unavailable')


def has_conversation_processing_credits(uid: str, source: Optional[str] = None) -> bool:
    """Whether Omi may run paid structuring/summary/memory for this user right now.

    Custom-STT does not skip this check. See :func:`resolve_conversation_processing_allowance`.
    """
    return resolve_conversation_processing_allowance(uid, source).allowed


def should_skip_omi_paid_postprocessing(
    uid: str,
    *,
    uses_custom_stt: bool,
    source: Optional[str] = None,
) -> bool:
    """Skip Omi-paid structuring/summary/memory for an exhausted custom-STT session.

    Regular conversations stay bounded by transcription credits at listen
    time and are never skipped here. Custom-STT skips those credits, so this
    is the remaining cap. Fail-open on errors so a lookup blip cannot strip
    summaries (#12663).
    """
    if not uses_custom_stt:
        return False
    try:
        return not has_conversation_processing_credits(uid, source)
    except Exception as exc:
        logger.warning('custom-STT LLM gate unavailable for uid=%s: %s', uid, type(exc).__name__)
        record_fallback(
            component='conversation_finalization',
            from_mode='processing_gate',
            to_mode='fail_open',
            reason='authorization_unavailable',
            outcome='degraded',
            log=logger,
        )
        return False


def get_remaining_transcription_seconds(uid: str, source: Optional[str] = None) -> int | None:
    """Managed transcription seconds left this month — a thin wrapper over the one resolver.

    ``None`` means unlimited (unlimited plans, BYOK, reviewers); ``0`` means
    spent, inactive or unresolvable. Used for the freemium switch to
    on-device transcription.
    """
    return resolve_transcription_allowance(uid, source).remaining_seconds


def _stored_paid_period_lapsed(subscription: Subscription) -> bool:
    end = subscription.current_period_end
    return not end or datetime.fromtimestamp(end, tz=timezone.utc) < datetime.now(timezone.utc)


def _persist_reconciled_subscription(uid: str, subscription: Subscription, customer_id: Any = None) -> None:
    if customer_id and isinstance(customer_id, str):
        users_db.set_stripe_customer_id(uid, customer_id)
    users_db.update_user_subscription(uid, subscription.model_dump())


async def reconcile_basic_plan_with_stripe(
    uid: str, subscription: Subscription | None, *, stripe_snapshot: Optional[Dict[str, Any]] = None
) -> Subscription | None:
    """
    If Firestore says `basic`, or a paid plan whose period has passed, but Stripe holds an
    active paid subscription, fix it once by reconciling with Stripe.
    When requested, share the retrieved Stripe snapshot with the caller's recovery check.
    """
    if not subscription:
        return subscription
    # A stored paid plan whose period has passed reads as Basic everywhere
    # (get_user_valid_subscription), so heal it the same way: a missed renewal
    # webhook otherwise leaves a paying subscriber on Free indefinitely.
    if subscription.plan != PlanType.basic and not _stored_paid_period_lapsed(subscription):
        return subscription

    if await read_billing_db(stripe_uid_heal.stripe_binding_guard, uid):
        return await _reconcile_verified_binding(uid, subscription, stripe_snapshot)

    try:
        if subscription.stripe_subscription_id:
            try:
                stripe_sub = await read_billing_stripe(
                    stripe_read,
                    stripe.Subscription.retrieve,
                    'subscriptions',
                    'retrieve',
                    subscription.stripe_subscription_id,
                )
            except Exception as e:
                if request_read_budget.get() is not None and not (
                    isinstance(e, stripe.InvalidRequestError) and e.code == 'resource_missing'
                ):
                    raise
                logger.warning('Stripe subscription reconciliation lookup failed: %s', type(e).__name__)
                stripe_sub = None
            stripe_sub_dict: Optional[Dict[str, Any]] = (
                stripe_sub.to_dict() if stripe_sub else None  # type: ignore[reportDeprecated]  # stripe public serialization API
            )
            if stripe_snapshot is not None and stripe_sub_dict:
                stripe_snapshot.update(stripe_sub_dict)
            if stripe_sub_dict:
                items: List[Dict[str, Any]] = stripe_sub_dict.get('items', {}).get('data') or []
                price_id: Optional[str] = None
                if items and items[0].get('price'):
                    price_id = items[0]['price'].get('id')

                stripe_status = stripe_sub_dict.get('status')
                if stripe_status in ('active', 'trialing') and price_id:
                    try:
                        plan_type = get_plan_type_from_price_id(price_id)
                    except ValueError:
                        plan_type = None

                    if plan_type and is_paid_plan(plan_type):
                        sub_period_end = stripe_sub_dict.get('current_period_end')
                        if sub_period_end:
                            period_end_dt = datetime.fromtimestamp(sub_period_end, tz=timezone.utc)
                            if period_end_dt >= datetime.now(timezone.utc):
                                subscription.plan = plan_type
                                subscription.status = SubscriptionStatus.active
                                subscription.current_period_end = sub_period_end
                                subscription.current_period_start = stripe_sub_dict.get('current_period_start')
                                subscription.cancel_at_period_end = stripe_sub_dict.get('cancel_at_period_end', False)
                                subscription.current_price_id = price_id
                                subscription.limits = get_plan_limits(plan_type)
                                await read_billing_db(
                                    _persist_reconciled_subscription, uid, subscription, stripe_sub_dict.get('customer')
                                )
                                return subscription

        customer_id = await read_billing_db(users_db.get_stripe_customer_id, uid)
        if not customer_id:
            return subscription
        active = await read_billing_stripe(_find_active_paid_subscription_for_customer, uid, customer_id)
        if active:
            await read_billing_db(_persist_reconciled_subscription, uid, active)
            return active
        # The owner may pay on another Stripe customer; adopt that subscription and its customer (#27876).
        claimed = await read_billing_db(stripe_uid_heal.claim, uid)
        elsewhere = await read_billing_stripe(_find_active_paid_subscription_by_uid, uid) if claimed else None
        if elsewhere:
            await read_billing_db(_persist_reconciled_subscription, uid, elsewhere[0], elsewhere[1])
            return elsewhere[0]

    except Exception as e:
        if request_read_budget.get() is not None:
            raise
        # Don't break other user flows on reconciliation issues.
        logger.error(f"[reconcile_basic_plan_with_stripe] Error reconciling Stripe subscription for user {uid}: {e}")

    return subscription


async def _reconcile_verified_binding(
    uid: str, subscription: Subscription, stripe_snapshot: Optional[Dict[str, Any]]
) -> Subscription:
    if subscription.provider:
        return subscription
    try:
        customer_id = await read_billing_db(users_db.get_stripe_customer_id, uid)
        active = None
        replacement_customer = None
        verified_history = False
        if subscription.stripe_subscription_id:
            try:
                stripe_sub = await read_billing_stripe(
                    stripe_read,
                    stripe.Subscription.retrieve,
                    'subscriptions',
                    'retrieve',
                    subscription.stripe_subscription_id,
                )
            except Exception as e:
                if request_read_budget.get() is not None and not (
                    isinstance(e, stripe.InvalidRequestError) and e.code == 'resource_missing'
                ):
                    raise
                logger.warning('Stripe subscription reconciliation lookup failed: %s', type(e).__name__)
                stripe_sub = None
            if stripe_sub:
                row = stripe_sub.to_dict()
                metadata = row.get('metadata') or {}
                owner = metadata.get('uid')
                # A legacy subscription without metadata can only confirm its existing customer.
                if (
                    row.get('id') == subscription.stripe_subscription_id
                    and not metadata.get('app_id')
                    and (owner == uid or (not owner and customer_id and customer_id == row.get('customer')))
                ):
                    if stripe_snapshot is not None:
                        stripe_snapshot.update(row)
                    verified_history = owner == uid and row.get('status') in (
                        'canceled',
                        'incomplete_expired',
                        'unpaid',
                        'paused',
                    )
                    if row.get('status') in stripe_uid_heal.LIVE_STATUSES and row.get('customer'):
                        direct = _first_active_paid(uid, [stripe_sub])
                        if direct and not _stored_paid_period_lapsed(direct[0]):
                            active, replacement_customer = direct

        if not active and customer_id:
            active = await read_billing_stripe(
                _find_active_paid_subscription_for_customer, uid, customer_id, verify_customer=True
            )
        # Search only for a known customer or a verified historical Stripe relationship.
        if not active and (customer_id or verified_history) and await read_billing_db(stripe_uid_heal.claim, uid):
            elsewhere = await read_billing_stripe(_verified_paid_subscription_by_uid, uid)
            if elsewhere:
                active, replacement_customer = elsewhere
        if active:
            saved = await read_billing_db(
                users_db.update_user_subscription,
                uid,
                active.model_dump(),
                stripe_write=StripeSubscriptionWrite(subscription, replacement_customer, customer_id),
            )
            if saved == 'applied':
                return active
    except Exception as e:
        if request_read_budget.get() is not None:
            raise
        # Don't break other user flows on reconciliation issues.
        logger.error(f"[reconcile_basic_plan_with_stripe] Error reconciling Stripe subscription for user {uid}: {e}")

    return subscription


def get_usage_units(uid: str) -> dict:
    """Storefront display projection; enforcement remains separately flagged."""
    return ladder_v1.usage_snapshot(uid) or {}
