"""Admission-time STT route selection across GPU and vendors (all-vendor routing, slice B).

``select_route`` replaces intake's direct ``provider_stt_admission.resolve_route`` call. Outside the
vendor-routing cohort, with the kill switch off, or for an owner whose legacy sync is still
on, it returns ``resolve_route`` itself, so today's routing is unchanged byte for byte. Inside
the cohort it reads the route table (configured -> last valid -> builtin), keeps only the
options code-owned capability admits, applies vendor health and the GPU floor share, then
picks the cheapest (or first, for an ordered table) route that is not failover-only. GPU
capacity never changes where a unit starts: a GPU unit that waits past the overflow threshold
moves later, oldest first, into a free vendor slot (``overflow_pump``; ``overflow_language``
stamps the units that may). The backend-sync upload recovery path may pass an immediate
overflow callback to preserve its predecessor route.

Selection only chooses where a unit starts. It never mints a vendor intent: the provider
stage owns paid-once, failover and ``vendor_held``. A vendor that is unhealthy at admission
is skipped; when no capable route is healthy the unit still takes its first capable vendor
route and the stage holds it with its audio, so an outage never stops admission.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
import logging
import time
from threading import Lock
from typing import Any

from config.batch_pipeline_vendor_routing import (
    paid_soniox_first_enabled,
    parse_route_table,
    route_table_raw,
    vendor_routing_enabled,
    vendor_routing_percent,
)
from config.plan_catalog import PAID_PLAN_IDS
from config.policy.batch import cohort_bucket
from utils.batch_pipeline import vendor_route_contracts as contracts
from utils.batch_pipeline import vendor_route_metrics as metrics
from utils.batch_pipeline.provider_stt_admission import SttRoute, resolve_route
from utils.observability.reasons import VendorHealthReason, VendorRouteReason, VendorRouteTableOutcome

logger = logging.getLogger(__name__)


class VendorTier(StrEnum):
    PAID_TRIAL = 'paid_trial'
    FREE = 'free'
    UNKNOWN = 'unknown'


def vendor_tier(subscription: Any) -> VendorTier:
    """Classify only the authorized owner's stored subscription, without fetching or provisioning one."""
    if not isinstance(subscription, dict):
        return VendorTier.UNKNOWN
    plan, status = subscription.get('plan'), subscription.get('status')
    if plan in ('basic', 'free') and status == 'active':
        return VendorTier.FREE
    # Stripe and Play can project trials as active. Cancelled plans retain their paid-through period.
    end = subscription.get('current_period_end')
    if (
        isinstance(plan, str)
        and plan in PAID_PLAN_IDS
        and status in ('active', 'trialing', 'inactive')
        and isinstance(end, (int, float))
        and not isinstance(end, bool)
        and time.time() < end < float('inf')
    ):
        return VendorTier.PAID_TRIAL
    return VendorTier.UNKNOWN


def log_vendor_start(source: str, tier: VendorTier, route: SttRoute) -> None:
    if route.stt_route == 'provider' and not contracts.route_capable(contracts.GPU, route.language):
        logger.info(
            'event=batch_vendor_start source=%s tier=%s language_class=gpu_unsupported provider=%s',
            source,
            tier.value,
            route.provider_service,
        )


@dataclass(frozen=True)
class RouteDecision:
    """What intake stamps (``route``) plus why, for metrics and the provider stage."""

    route: SttRoute
    selected: str  # a contracts.ROUTES member
    reason: VendorRouteReason
    table_version: str
    # Capable vendor routes after ``selected`` in row order, healthy at admission. The stage
    # re-checks health and the paid-once bounds before any failover; this is a hint only.
    failover: tuple[str, ...] = ()


class _TableCache:
    """Parses each distinct payload once; the ladder keeps last-valid across payloads."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._ladder = contracts.RouteTableLadder()
        self._raw: str | None = None
        self._resolved: tuple[contracts.RouteTable, VendorRouteTableOutcome] | None = None

    def resolve(self, raw: str | None) -> tuple[contracts.RouteTable, VendorRouteTableOutcome]:
        with self._lock:
            if self._resolved is None or raw != self._raw:
                self._resolved = self._ladder.resolve(parse_route_table(raw))
                self._raw = raw
                if self._resolved[1] is not VendorRouteTableOutcome.CONFIGURED and raw is not None:
                    # Fixed text: a rejected payload is never logged.
                    logger.warning('event=batch_vendor_route_table outcome=rejected served=%s', self._resolved[1].value)
            return self._resolved


_tables = _TableCache()
# Until serving binds slice C's service (serving_health) or a caller configures one.
_UNBOUND: contracts.VendorHealth = contracts.AlwaysHealthy()
_health: contracts.VendorHealth = _UNBOUND
_bind_lock = Lock()


def configure_health(health: contracts.VendorHealth) -> None:
    """Bind an explicit ``VendorHealth`` (tests, tools); serving binds slice C's via ``serving_health``."""
    global _health
    _health = health


def serving_health() -> contracts.VendorHealth:
    """The process's vendor health: slice C's cross-pod service reading the served table's route
    configs (daily caps, monthly budgets), bound once on first use unless one was configured.

    Admission selection and the provider stage share it, so an outage steers new units to GPU
    where it is capable and a configured cap is enforced at the mint.
    """
    global _health
    if _health is _UNBOUND:
        with _bind_lock:
            if _health is _UNBOUND:
                from utils.batch_pipeline.vendor_health import get_vendor_health

                _health = get_vendor_health(routes=lambda: current_table()[0].routes)
    return _health


def current_table() -> tuple[contracts.RouteTable, VendorRouteTableOutcome]:
    if not vendor_routing_enabled():
        return contracts.BUILTIN_TABLE, VendorRouteTableOutcome.BUILTIN
    return _tables.resolve(route_table_raw())


def route_allowed(service: str) -> bool:
    """Health gate for one route; GPU always passes. Never raises."""
    if service == contracts.GPU:
        return True
    try:
        # Selection only chooses where a unit starts, so it never takes slice C's half-open probe
        # (``peek``): the stage's mint does, or the breaker could never close.
        health = serving_health()
        allowed, _reason = getattr(health, 'peek', health.allows)(service)
    except Exception:
        # The contract says allows() never raises; if it does, fail toward GPU or the hold.
        allowed, _reason = False, VendorHealthReason.STATE_UNAVAILABLE
    return allowed is True


def _builtin(language: str | None, byok: bool, reason: VendorRouteReason) -> RouteDecision:
    route = resolve_route(language, byok=byok)
    selected = contracts.GPU if route.stt_route == 'parakeet' else route.provider_service
    return RouteDecision(route, selected, reason, contracts.BUILTIN_TABLE.table_version)


def _as_stt_route(selected: str, language: str | None, byok: bool) -> SttRoute:
    normalized = contracts.normalized_language(language)
    if selected == contracts.GPU:
        return SttRoute('parakeet', 'byok' if byok else 'none', 'none', normalized)
    # Same reason vocabulary as resolve_route: a vendor serving a language the GPU cannot is
    # 'unsupported_language'; a vendor chosen over a capable GPU records no special reason.
    reason = (
        'byok' if byok else ('none' if contracts.route_capable(contracts.GPU, normalized) else 'unsupported_language')
    )
    return SttRoute('provider', reason, selected, normalized[:16])  # type: ignore[arg-type]


def _price(table: contracts.RouteTable, route: str) -> float:
    price = table.routes[route].price_usd_per_audio_hour
    if price is None:  # RouteTable.from_dict refuses a cheapest table with an unpriced route
        raise contracts.RouteTableInvalid('cheapest selection requires a price on every route')
    return price


def _primary(table: contracts.RouteTable, capable: list[str], primaries: list[str]) -> tuple[str, VendorRouteReason]:
    if len([route for route in capable if not table.routes[route].failover_only]) == 1:
        return primaries[0], VendorRouteReason.SOLE_CAPABLE
    if table.selection == 'cheapest':
        # Stable on ties: row order breaks them. Validation guarantees every price is set.
        return min(primaries, key=lambda route: _price(table, route)), VendorRouteReason.CHEAPEST
    return primaries[0], VendorRouteReason.ORDERED


def decide(
    table: contracts.RouteTable,
    language: str | None,
    *,
    byok: bool,
    uid: str,
    prefer_soniox: bool = False,
    immediate_gpu_overflow: Callable[[], bool] | None = None,
) -> RouteDecision | None:
    """Selection over one table; ``None`` when the table offers no capable route."""
    options = contracts.capable_options(table, language)
    capable = [option.route for option in options]
    healthy = [route for route in capable if route_allowed(route)]
    primaries = [route for route in healthy if not table.routes[route].failover_only]

    # The floor is a fleet share, not a row preference: it holds wherever deployed Parakeet can
    # serve the language (code-owned capability), even when the row leaves GPU out.
    if (
        contracts.route_capable(contracts.GPU, language)
        and cohort_bucket(uid, contracts.GPU_FLOOR_COHORT_SALT) < table.gpu_floor_percent
    ):
        selected, reason = contracts.GPU, VendorRouteReason.GPU_FLOOR
    elif not capable or all(table.routes[route].failover_only for route in capable):
        # No capable route, or only failover capacity (Soniox, admitted by slice D): today's routing.
        return None
    elif prefer_soniox and contracts.SONIOX in primaries and not contracts.route_capable(contracts.GPU, language):
        # Only reorder capable, healthy primaries. Keep the served row intact for failover and overflow.
        selected, reason = contracts.SONIOX, VendorRouteReason.ORDERED
    elif primaries:
        selected, reason = _primary(table, capable, primaries)
        if selected == contracts.GPU and immediate_gpu_overflow is not None:
            vendors = [route for route in primaries if route != contracts.GPU]
            if vendors and immediate_gpu_overflow():
                selected, reason = _primary(table, capable, vendors)[0], VendorRouteReason.GPU_OVERFLOW
    elif healthy:
        # Only failover capacity is healthy (e.g. Modulate down for a language the GPU cannot serve).
        selected, reason = healthy[0], VendorRouteReason.FAILOVER
    else:
        # Nothing healthy: GPU is always healthy, so this is a vendor-only row. Start on the first
        # capable vendor that is not failover-only; the stage holds the unit with its audio.
        selected = next((route for route in capable if not table.routes[route].failover_only), capable[0])
        reason = VendorRouteReason.NO_HEALTHY_ROUTE
    failover = tuple(route for route in healthy if route != selected and route in contracts.VENDOR_SERVICES)
    return RouteDecision(_as_stt_route(selected, language, byok), selected, reason, table.table_version, failover)


def failover_vendors(language: str | None, exclude: frozenset[str] | set[str] = frozenset()) -> tuple[str, ...]:
    """Vendor routes the provider stage may fail a unit over to, in table row order.

    Capable and healthy now, from the currently served table (kill switch: builtin), minus
    ``exclude`` (vendors already attempted). The stage still applies ``check_new_attempt``.
    Never raises: on any error there is no failover candidate and the stage holds the unit.
    """
    try:
        table, _outcome = current_table()
        options = contracts.capable_options(table, language)
        return tuple(
            option.route
            for option in options
            if option.route in contracts.VENDOR_SERVICES and option.route not in exclude and route_allowed(option.route)
        )
    except Exception as error:
        logger.warning('event=batch_vendor_failover_candidates outcome=none exception_type=%s', type(error).__name__)
        return ()


def _in_cohort(uid: str, percent: float) -> bool:
    # The batch-pipeline bucket (empty salt): with percent <= batch percent the cohort nests.
    return bool(uid) and cohort_bucket(uid, contracts.VENDOR_ROUTING_COHORT_SALT) < percent


def _table_decision(
    language: str | None,
    *,
    byok: bool,
    uid: str,
    prefer_soniox: bool,
    immediate_gpu_overflow: Callable[[], bool] | None,
) -> RouteDecision:
    table, outcome = current_table()
    metrics.table_load(outcome)
    decision = (
        None
        if table is contracts.BUILTIN_TABLE
        else decide(
            table,
            language,
            byok=byok,
            uid=uid,
            prefer_soniox=prefer_soniox,
            immediate_gpu_overflow=immediate_gpu_overflow,
        )
    )
    if decision is None:
        # No configured table, or one with no capable route for this language: today's routing,
        # whose exact implementation is resolve_route (the builtin table has no floor share).
        return _builtin(language, byok, VendorRouteReason.ORDERED)
    return decision


def select_route(
    language: str | None,
    *,
    byok: bool,
    uid: str,
    batch_percent: float,
    vendor_eligible: bool,
    tier: VendorTier = VendorTier.UNKNOWN,
    gpu_saturated: Any = None,
    immediate_gpu_overflow: Callable[[], bool] | None = None,
) -> RouteDecision:
    """The admission route for one upload. Never raises past today's routing.

    ``vendor_eligible`` is false while the owner's legacy sync is on: the provider route only
    exists once legacy is draining or dark (intake), so those owners keep today's routing.
    ``gpu_saturated`` is retired (SCA-5986: overflow is the pump's, never admission's); it is
    accepted and ignored so pinned older intake callers (sync parity tests) still route.
    The backend-sync upload passes its predecessor sampler explicitly as ``immediate_gpu_overflow``.
    """
    del gpu_saturated
    try:
        if not vendor_routing_enabled():
            decision = _builtin(language, byok, VendorRouteReason.KILL_SWITCH)
        elif not vendor_eligible or not _in_cohort(uid, vendor_routing_percent(batch_percent)):
            decision = _builtin(language, byok, VendorRouteReason.NOT_IN_COHORT)
        else:
            decision = _table_decision(
                language,
                byok=byok,
                uid=uid,
                immediate_gpu_overflow=immediate_gpu_overflow,
                prefer_soniox=tier is VendorTier.PAID_TRIAL and paid_soniox_first_enabled(),
            )
    except Exception as error:
        logger.error('event=batch_vendor_route outcome=builtin exception_type=%s', type(error).__name__)
        decision = _builtin(language, byok, VendorRouteReason.UNKNOWN)
    metrics.route_decision(decision.selected, decision.reason)
    return decision


def overflow_vendors(language: str | None) -> tuple[str, ...]:
    """Vendors the overflow pump may move a waiting GPU unit to, in the served table's row order.

    Capable, primary (never failover-only, as at admission) and healthy now. Never raises.
    """
    try:
        table, _outcome = current_table()
        if table is contracts.BUILTIN_TABLE:
            return ()  # today's routing: only a configured table sends GPU work to a vendor
        return tuple(
            option.route
            for option in contracts.capable_options(table, language)
            if option.route in contracts.VENDOR_SERVICES
            and not table.routes[option.route].failover_only
            and route_allowed(option.route)
        )
    except Exception as error:
        logger.warning('event=batch_vendor_overflow_vendors outcome=none exception_type=%s', type(error).__name__)
        return ()


def overflow_language(decision: RouteDecision, language: str | None) -> str | None:
    """The ``overflow_language`` stamp for an admitted unit, or None when it must stay on the GPU.

    Only a unit the served table started on the GPU by row order or price, inside the cohort (so
    never the GPU floor share, the builtin table or a legacy-on owner), and only when the table
    lists a primary vendor that can serve its language. Health is not read here: the pump checks
    it when the unit has waited. Never raises.
    """
    try:
        if decision.selected != contracts.GPU or decision.reason not in (
            VendorRouteReason.ORDERED,
            VendorRouteReason.CHEAPEST,
        ):
            return None
        table, _outcome = current_table()
        if table is contracts.BUILTIN_TABLE:
            return None  # today's routing (unset or unusable table): never stamped
        normalized = contracts.normalized_language(language)
        vendors = [
            option.route
            for option in contracts.capable_options(table, normalized)
            if option.route in contracts.VENDOR_SERVICES and not table.routes[option.route].failover_only
        ]
        return normalized[:16] if vendors else None
    except Exception:
        return None


def overflow_in_cohort(job: dict) -> bool:
    """The owner is inside the vendor-routing cohort at the current percent. Never raises."""
    try:
        percent = float((job.get('policy') or {}).get('batch_percent', 0.0))
        return vendor_routing_enabled() and _in_cohort(job['owner_id'], vendor_routing_percent(percent))
    except Exception:
        return False


def route_decision_fields(decision: RouteDecision) -> dict[str, Any]:
    """Bounded, id-free fields for logs and the job record (slice D may persist them)."""
    return {
        'selected': decision.selected,
        'reason': decision.reason.value,
        'table_version': decision.table_version,
        'failover': list(decision.failover),
    }
