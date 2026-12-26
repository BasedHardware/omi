"""Stripe SubscriptionSchedule discount preservation, phase serialization, and rollback helpers.

Owns the pure-ish Stripe wire transformations shared by ``routers.payment`` (schedule creation
and replacement during plan/interval changes) and ``utils.promotion_redemption`` (attaching a
promotion code's coupon onto a schedule-managed subscription). Upholds two invariants:
  1. Modifying or replacing a Stripe SubscriptionSchedule never silently drops active
     subscription discounts or unstarted future-phase coupons/promotion codes.
  2. Schedule phase serialization matches Stripe's ``ModifyParamsPhase`` schema (``start_date``
     on phase 0 only, full-phase ``trial_end`` normalized to ``trial=True``, mutable phase and
     item fields preserved).
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Mapping, Optional

import stripe

from utils.log_sanitizer import sanitize
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

ACTIVE_SCHEDULE_STATUSES = ('active', 'not_started')

_MUTABLE_INVOICE_SETTINGS_KEYS = ('account_tax_ids', 'days_until_due', 'issuer')


def _id_or_str(value: object) -> Optional[str]:
    if isinstance(value, Mapping):
        raw = value.get('id')
        return raw if isinstance(raw, str) and raw else None
    return value if isinstance(value, str) and value else None


def schedule_to_dict(schedule: object) -> dict:
    """Convert a Stripe SubscriptionSchedule object or test stub to a plain dict."""
    if isinstance(schedule, Mapping):
        return dict(schedule)
    to_dict = getattr(schedule, 'to_dict', None)
    if callable(to_dict):
        converted = to_dict()
        if isinstance(converted, Mapping):
            return dict(converted)
    return {
        'id': getattr(schedule, 'id', None),
        'status': getattr(schedule, 'status', None),
        'subscription': getattr(schedule, 'subscription', None),
        'current_phase': getattr(schedule, 'current_phase', None),
        'phases': getattr(schedule, 'phases', None),
        'metadata': getattr(schedule, 'metadata', None),
        'end_behavior': getattr(schedule, 'end_behavior', None),
    }


def discount_coupon_id(discount: Mapping) -> Optional[str]:
    """Return the coupon id from a Stripe Discount or schedule phase discount entry."""
    source = discount.get('source')
    coupon = discount.get('coupon') or (source.get('coupon') if isinstance(source, Mapping) else None)
    return _id_or_str(coupon)


def active_subscription_discounts(stripe_sub: Mapping, *, stripe_module=stripe) -> list[dict]:
    """Return expanded active discount dicts currently attached to ``stripe_sub``.

    Stripe's default ``Subscription.retrieve`` expands ``discount`` (when there is one)
    but leaves ``discounts`` as bare string ids. Only calls ``expand=['discounts']`` when
    a bare discount id is not already expanded, so 0- and 1-discount subscriptions pay
    zero extra Stripe round-trips.
    """
    expanded_by_id: dict[str, dict] = {}
    anonymous: list[dict] = []
    missing_ids: list[str] = []

    raw_list = stripe_sub.get('discounts')
    legacy = stripe_sub.get('discount')
    candidates = [*(raw_list if isinstance(raw_list, list) else []), *([legacy] if legacy else [])]
    for entry in candidates:
        if isinstance(entry, Mapping):
            entry_dict = dict(entry)
            discount_id = _id_or_str(entry_dict)
            if discount_id:
                expanded_by_id[discount_id] = entry_dict
            else:
                anonymous.append(entry_dict)

    if isinstance(raw_list, list):
        for entry in raw_list:
            if isinstance(entry, str) and entry and entry not in expanded_by_id:
                missing_ids.append(entry)

    if missing_ids:
        live = stripe_module.Subscription.retrieve(stripe_sub['id'], expand=['discounts'])
        live_dict = dict(live) if isinstance(live, Mapping) else live.to_dict()
        for entry in live_dict.get('discounts') or []:
            if isinstance(entry, Mapping):
                entry_dict = dict(entry)
                discount_id = _id_or_str(entry_dict)
                if discount_id:
                    expanded_by_id[discount_id] = entry_dict
                else:
                    anonymous.append(entry_dict)
            elif isinstance(entry, str) and entry and entry not in expanded_by_id:
                # Partial stub/unexpanded fallback: keep the id rather than silently dropping it.
                expanded_by_id[entry] = {'id': entry, 'end': None}

    ordered: list[dict] = []
    seen_ids: set[str] = set()
    if isinstance(raw_list, list):
        for entry in raw_list:
            discount_id = entry if isinstance(entry, str) else _id_or_str(entry)
            if discount_id and discount_id in expanded_by_id and discount_id not in seen_ids:
                ordered.append(expanded_by_id[discount_id])
                seen_ids.add(discount_id)
    for discount_id, entry_dict in expanded_by_id.items():
        if discount_id not in seen_ids:
            ordered.append(entry_dict)
            seen_ids.add(discount_id)
    ordered.extend(anonymous)
    return ordered


def phase_has_discount(phase: Mapping) -> bool:
    """Return True if a schedule phase has any phase-level or item-level discount."""
    if phase.get('coupon'):
        return True
    discounts = phase.get('discounts')
    if isinstance(discounts, list) and discounts:
        return True
    for item in phase.get('items') or []:
        if isinstance(item, Mapping):
            item_discounts = item.get('discounts')
            if isinstance(item_discounts, list) and item_discounts:
                return True
    return False


def phase_contains_coupon(phase: Mapping, coupon_id: str, *, allow_existing_discount: bool = False) -> bool:
    """Return True if ``phase`` carries ``coupon_id`` (or an unexpanded ``di_`` when allowed)."""
    if _id_or_str(phase.get('coupon')) == coupon_id:
        return True
    for entry in phase.get('discounts') or []:
        if not isinstance(entry, Mapping):
            continue
        entry_coupon = discount_coupon_id(entry)
        if entry_coupon is not None:
            if entry_coupon == coupon_id:
                return True
            continue
        entry_discount = entry.get('discount')
        if isinstance(entry_discount, Mapping):
            disc_coupon = discount_coupon_id(entry_discount)
            if disc_coupon is not None:
                if disc_coupon == coupon_id:
                    return True
                continue
        elif allow_existing_discount and isinstance(entry_discount, str) and entry_discount:
            return True
    return False


def subscription_has_coupon(subscription: Mapping, coupon_id: str) -> bool:
    """Return True if ``subscription`` carries ``coupon_id`` (never matching a known different coupon)."""
    mismatched_ids: set[str] = set()
    legacy = subscription.get('discount')
    if isinstance(legacy, Mapping):
        legacy_coupon = discount_coupon_id(legacy)
        if legacy_coupon is not None:
            if legacy_coupon == coupon_id:
                return True
            legacy_id = _id_or_str(legacy)
            if legacy_id:
                mismatched_ids.add(legacy_id)
        elif _id_or_str(legacy):
            return True

    bare_ids: list[str] = []
    for entry in subscription.get('discounts') or []:
        if isinstance(entry, Mapping):
            entry_coupon = discount_coupon_id(entry)
            if entry_coupon is not None:
                if entry_coupon == coupon_id:
                    return True
                entry_id = _id_or_str(entry)
                if entry_id:
                    mismatched_ids.add(entry_id)
                continue
            entry_discount = entry.get('discount')
            if isinstance(entry_discount, Mapping):
                disc_coupon = discount_coupon_id(entry_discount)
                if disc_coupon is not None:
                    if disc_coupon == coupon_id:
                        return True
                    disc_id = _id_or_str(entry_discount)
                    if disc_id:
                        mismatched_ids.add(disc_id)
                    continue
            if _id_or_str(entry) or (isinstance(entry_discount, str) and entry_discount):
                return True
        elif isinstance(entry, str) and entry:
            bare_ids.append(entry)
    return any(did not in mismatched_ids for did in bare_ids)


def active_schedule_phases(schedule: Mapping) -> list[dict]:
    """Return the current and future phases of ``schedule`` (omitting already-completed phases)."""
    phases = [dict(p) for p in (schedule.get('phases') or []) if isinstance(p, Mapping)]
    if not phases:
        return []
    current_phase = schedule.get('current_phase')
    current_start = current_phase.get('start_date') if isinstance(current_phase, Mapping) else None
    if isinstance(current_start, int):
        for idx, phase in enumerate(phases):
            if phase.get('start_date') == current_start:
                return phases[idx:]
        future_or_current = [
            p for p in phases if not isinstance(p.get('end_date'), int) or p['end_date'] > current_start
        ]
        if future_or_current:
            return future_or_current
    return phases


def serialize_discount_entries(entries: object, legacy_coupon: object = None) -> list[dict]:
    """Serialize Stripe schedule phase or item ``discounts`` entries into valid modify params."""
    serialized: list[dict] = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, Mapping):
            continue
        discount_id = _id_or_str(entry.get('discount'))
        promo_id = _id_or_str(entry.get('promotion_code'))
        coupon_id = discount_coupon_id(entry)
        if discount_id:
            serialized.append({'discount': discount_id})
        elif promo_id:
            serialized.append({'promotion_code': promo_id})
        elif coupon_id:
            serialized.append({'coupon': coupon_id})
    if not serialized and legacy_coupon:
        coupon_id = _id_or_str(legacy_coupon)
        if coupon_id:
            serialized.append({'coupon': coupon_id})
    return serialized


def _serialize_tax_rates(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    result: list[str] = []
    for tr in raw:
        tr_id = _id_or_str(tr)
        if tr_id:
            result.append(tr_id)
    return result


def _serialize_invoice_settings(raw: object) -> Optional[dict]:
    if not isinstance(raw, Mapping):
        return None
    cleaned: dict = {}
    for key in _MUTABLE_INVOICE_SETTINGS_KEYS:
        val = raw.get(key)
        if val is None:
            continue
        if key == 'account_tax_ids' and isinstance(val, list):
            tax_ids = [_id_or_str(x) for x in val]
            tax_ids = [x for x in tax_ids if x]
            if tax_ids:
                cleaned[key] = tax_ids
        elif key == 'issuer' and isinstance(val, Mapping):
            issuer_type = val.get('type')
            if issuer_type:
                issuer_dict: dict = {'type': issuer_type}
                account = _id_or_str(val.get('account'))
                if account:
                    issuer_dict['account'] = account
                cleaned[key] = issuer_dict
        else:
            cleaned[key] = val
    return cleaned or None


def _serialize_add_invoice_items(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    items: list[dict] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        price_id = _id_or_str(entry.get('price'))
        if not price_id:
            continue
        row: dict = {'price': price_id}
        if entry.get('quantity') is not None:
            row['quantity'] = entry['quantity']
        tax_rates = _serialize_tax_rates(entry.get('tax_rates'))
        if tax_rates:
            row['tax_rates'] = tax_rates
        discounts = serialize_discount_entries(entry.get('discounts'))
        if discounts:
            row['discounts'] = discounts
        items.append(row)
    return items


def serialize_schedule_phase(
    phase: Mapping,
    *,
    is_first: bool,
    coupon_id: Optional[str] = None,
    now: Optional[int] = None,
) -> dict:
    """Serialize a Stripe SubscriptionSchedule phase into a valid ``ModifyParamsPhase`` dict.

    Stripe requires ``start_date`` on phase 0 only (subsequent phases chain from the prior
    phase's ``end_date``), requires ``trial_end`` strictly before ``end_date`` (full-phase
    trials use ``trial=True``), and clears any omitted mutable phase/item field.
    """
    current_time = int(time.time()) if now is None else now
    items: list[dict] = []
    for item in phase.get('items') or []:
        if not isinstance(item, Mapping):
            continue
        price_id = _id_or_str(item.get('price'))
        if not price_id:
            continue
        row: dict = {'price': price_id}
        if item.get('quantity') is not None:
            row['quantity'] = item['quantity']
        tax_rates = _serialize_tax_rates(item.get('tax_rates'))
        if tax_rates:
            row['tax_rates'] = tax_rates
        if isinstance(item.get('metadata'), Mapping) and item['metadata']:
            row['metadata'] = dict(item['metadata'])
        if isinstance(item.get('billing_thresholds'), Mapping) and item['billing_thresholds']:
            row['billing_thresholds'] = dict(item['billing_thresholds'])
        item_discounts = serialize_discount_entries(item.get('discounts'))
        if item_discounts:
            row['discounts'] = item_discounts
        items.append(row)

    payload: dict = {'items': items}
    if is_first and phase.get('start_date') is not None:
        payload['start_date'] = phase['start_date']
    end_date = phase.get('end_date')
    if end_date is not None:
        payload['end_date'] = end_date
    if phase.get('currency'):
        payload['currency'] = phase['currency']
    if phase.get('collection_method'):
        payload['collection_method'] = phase['collection_method']
    if phase.get('proration_behavior'):
        payload['proration_behavior'] = phase['proration_behavior']
    if phase.get('billing_cycle_anchor'):
        payload['billing_cycle_anchor'] = phase['billing_cycle_anchor']
    default_pm = _id_or_str(phase.get('default_payment_method'))
    if default_pm:
        payload['default_payment_method'] = default_pm
    if phase.get('description'):
        payload['description'] = phase['description']
    if phase.get('application_fee_percent') is not None:
        payload['application_fee_percent'] = phase['application_fee_percent']
    on_behalf_of = _id_or_str(phase.get('on_behalf_of'))
    if on_behalf_of:
        payload['on_behalf_of'] = on_behalf_of
    if isinstance(phase.get('billing_thresholds'), Mapping) and phase['billing_thresholds']:
        payload['billing_thresholds'] = dict(phase['billing_thresholds'])
    if isinstance(phase.get('transfer_data'), Mapping) and phase['transfer_data']:
        td = dict(phase['transfer_data'])
        dest = _id_or_str(td.get('destination'))
        if dest:
            td['destination'] = dest
            payload['transfer_data'] = td
    invoice_settings = _serialize_invoice_settings(phase.get('invoice_settings'))
    if invoice_settings:
        payload['invoice_settings'] = invoice_settings
    add_invoice_items = _serialize_add_invoice_items(phase.get('add_invoice_items'))
    if add_invoice_items:
        payload['add_invoice_items'] = add_invoice_items

    trial_end = phase.get('trial_end')
    if trial_end is not None:
        if end_date is not None and trial_end == end_date:
            payload['trial'] = True
        elif not (is_first and isinstance(trial_end, int) and trial_end <= current_time):
            payload['trial_end'] = trial_end
    elif phase.get('trial') is True:
        payload['trial'] = True

    default_tax_rates = _serialize_tax_rates(phase.get('default_tax_rates'))
    if default_tax_rates:
        payload['default_tax_rates'] = default_tax_rates
    automatic_tax = phase.get('automatic_tax')
    if isinstance(automatic_tax, Mapping) and automatic_tax.get('enabled') is True:
        at_payload: dict = {'enabled': True}
        liability = automatic_tax.get('liability')
        if isinstance(liability, Mapping) and liability.get('type'):
            liab_dict: dict = {'type': liability['type']}
            account = _id_or_str(liability.get('account'))
            if account:
                liab_dict['account'] = account
            at_payload['liability'] = liab_dict
        payload['automatic_tax'] = at_payload
    if isinstance(phase.get('metadata'), Mapping) and phase['metadata']:
        payload['metadata'] = dict(phase['metadata'])

    discounts = (
        [{'coupon': coupon_id}]
        if coupon_id
        else serialize_discount_entries(phase.get('discounts'), phase.get('coupon'))
    )
    if discounts:
        payload['discounts'] = discounts
    return payload


def _is_future_phase(sched: Mapping, phase: Mapping, idx: int, phase1_start: Optional[int]) -> bool:
    if sched.get('status') == 'not_started':
        return True
    current_phase = sched.get('current_phase')
    current_start = current_phase.get('start_date') if isinstance(current_phase, Mapping) else None
    start_date = phase.get('start_date')
    return (
        (isinstance(current_start, int) and isinstance(start_date, int) and start_date > current_start)
        or (isinstance(phase1_start, int) and isinstance(start_date, int) and start_date >= phase1_start)
        or (current_start is None and idx > 0)
    )


def released_future_discounts(
    released_schedules: object,
    phase1_start: Optional[int],
    *,
    include_promotion_codes: bool = True,
) -> list[dict]:
    """Extract unstarted future-phase coupon and promotion_code discounts from released schedules.

    ``redeem_promotion_code`` (or Support) attaches a prepaid coupon directly to an upcoming
    schedule phase after deactivating the single-use promotion code, and ``upgrade-subscription``
    attaches ``promotion_code`` entries to Phase 1. Preserves both across schedule replacement.
    """
    entries: list[dict] = []
    if not isinstance(released_schedules, list):
        return entries
    seen_keys: set[tuple[str, str]] = set()
    for sched in released_schedules:
        if not isinstance(sched, Mapping):
            continue
        phases = sched.get('phases')
        if not isinstance(phases, list):
            continue
        for idx, phase in enumerate(phases):
            if not isinstance(phase, Mapping) or not _is_future_phase(sched, phase, idx, phase1_start):
                continue
            raw_entries = serialize_discount_entries(phase.get('discounts'), phase.get('coupon'))
            for item in phase.get('items') or []:
                if isinstance(item, Mapping):
                    raw_entries.extend(serialize_discount_entries(item.get('discounts')))
            for entry in raw_entries:
                if 'discount' in entry:
                    continue
                if 'promotion_code' in entry:
                    if not include_promotion_codes:
                        continue
                    key = ('promotion_code', entry['promotion_code'])
                elif 'coupon' in entry:
                    key = ('coupon', entry['coupon'])
                else:
                    continue
                if key not in seen_keys:
                    seen_keys.add(key)
                    entries.append(entry)
    return entries


def first_released_schedule_with_future_coupon(
    released_schedules: object,
    phase1_start: Optional[int],
) -> Optional[dict]:
    """Return the first released schedule carrying an unstarted coupon discount (for failure rollback)."""
    if not isinstance(released_schedules, list):
        return None
    for sched in released_schedules:
        if not isinstance(sched, Mapping):
            continue
        if released_future_discounts([sched], phase1_start, include_promotion_codes=False):
            return dict(sched)
    return None


def _record_restore_exhausted(stripe_sub_id: str, prior_schedule_id: object, detail: str) -> None:
    record_fallback(
        component='other',
        from_mode='stripe_schedule_restore',
        to_mode='manual_recovery',
        reason='unavailable',
        outcome='exhausted',
        log=logger,
    )
    logger.error(
        f"CRITICAL: Failed to restore released schedule {prior_schedule_id} carrying "
        f"unstarted coupon discounts for {stripe_sub_id}: {sanitize(detail)}"
    )


def restore_released_schedule(
    stripe_sub_id: str,
    prior_schedule: Mapping,
    *,
    existing_schedule_id: Optional[str] = None,
    stripe_module=stripe,
) -> bool:
    """Restore a released schedule carrying unstarted prepaid coupons after a replacement failure."""
    active_phases = active_schedule_phases(prior_schedule)
    serialized = [serialize_schedule_phase(phase, is_first=(idx == 0)) for idx, phase in enumerate(active_phases)]
    if not serialized or not all(phase.get('items') for phase in serialized):
        _record_restore_exhausted(stripe_sub_id, prior_schedule.get('id'), 'missing phase items for restoration')
        return False
    created_schedule_id: Optional[str] = None
    try:
        schedule_id = existing_schedule_id
        if not schedule_id:
            created = stripe_module.SubscriptionSchedule.create(from_subscription=stripe_sub_id)
            created_schedule_id = created.id
            schedule_id = created_schedule_id
        modify_kwargs: dict = {'phases': serialized}
        if isinstance(prior_schedule.get('metadata'), Mapping) and prior_schedule['metadata']:
            modify_kwargs['metadata'] = dict(prior_schedule['metadata'])
        if prior_schedule.get('end_behavior'):
            modify_kwargs['end_behavior'] = prior_schedule['end_behavior']
        stripe_module.SubscriptionSchedule.modify(schedule_id, **modify_kwargs)
        logger.warning(
            f"Restored prior subscription schedule {prior_schedule.get('id')} onto {schedule_id} "
            f"for {stripe_sub_id} after replacement failure"
        )
        return True
    except Exception as err:
        if created_schedule_id:
            try:
                stripe_module.SubscriptionSchedule.release(created_schedule_id)
            except Exception as release_err:
                logger.error(
                    f"Failed to release orphan restore schedule {created_schedule_id}: {sanitize(str(release_err))}"
                )
        _record_restore_exhausted(stripe_sub_id, prior_schedule.get('id'), str(err))
        return False


def extract_schedule_phase_discounts(
    stripe_sub: Mapping,
    released_schedules: object,
    phase1_start: int,
    *,
    include_released_future: bool = True,
    exclude_promo_id: Optional[str] = None,
    active_discounts: Optional[list[dict]] = None,
    stripe_module=stripe,
) -> tuple[list[dict], list[dict]]:
    """Build Phase 0 and Phase 1 discount lists preserving active and upcoming discounts."""
    phase0_discounts: list[dict] = []
    phase1_discounts: list[dict] = []
    phase1_coupon_ids: set[str] = set()
    phase1_promo_ids: set[str] = set()

    discounts = (
        active_discounts
        if active_discounts is not None
        else active_subscription_discounts(stripe_sub, stripe_module=stripe_module)
    )
    for discount in discounts:
        discount_id = _id_or_str(discount)
        coupon_id = discount_coupon_id(discount)
        if discount_id:
            ref: dict = {'discount': discount_id}
        elif coupon_id:
            ref = {'coupon': coupon_id}
        else:
            continue
        phase0_discounts.append(ref)
        end = discount.get('end')
        still_active_in_phase1 = end is None or (
            isinstance(end, int) and not isinstance(end, bool) and end > phase1_start
        )
        if still_active_in_phase1:
            phase1_discounts.append(dict(ref))
            if coupon_id:
                phase1_coupon_ids.add(coupon_id)

    if include_released_future:
        for entry in released_future_discounts(released_schedules, phase1_start):
            if 'coupon' in entry:
                if entry['coupon'] not in phase1_coupon_ids:
                    phase1_discounts.append(entry)
                    phase1_coupon_ids.add(entry['coupon'])
            elif 'promotion_code' in entry:
                promo_id = entry['promotion_code']
                if promo_id != exclude_promo_id and promo_id not in phase1_promo_ids:
                    phase1_discounts.append(entry)
                    phase1_promo_ids.add(promo_id)

    return phase0_discounts, phase1_discounts


def refresh_phase_discounts_after_create(
    created_schedule: object,
    stripe_sub: Mapping,
    phase0_discounts: list[dict],
    phase1_discounts: list[dict],
    released_schedules: object,
    phase1_start: int,
    *,
    include_released_future: bool = True,
    exclude_promo_id: Optional[str] = None,
    known_coupons: Optional[set[str]] = None,
    stripe_module=stripe,
) -> tuple[list[dict], list[dict]]:
    """Close the TOCTOU window between ``Subscription.retrieve`` and ``SubscriptionSchedule.create``."""
    sched_dict = schedule_to_dict(created_schedule)
    phases = sched_dict.get('phases')
    if not isinstance(phases, list) or not phases or not isinstance(phases[0], Mapping):
        return phase0_discounts, phase1_discounts
    created_phase0_entries = serialize_discount_entries(phases[0].get('discounts'), phases[0].get('coupon'))
    if not created_phase0_entries:
        return phase0_discounts, phase1_discounts
    coupons = (
        known_coupons
        if known_coupons is not None
        else {
            cid
            for d in active_subscription_discounts(stripe_sub, stripe_module=stripe_module)
            if (cid := discount_coupon_id(d))
        }
    )
    known_discount_ids = {d['discount'] for d in phase0_discounts if 'discount' in d}
    has_unseen = len(created_phase0_entries) > len(phase0_discounts) or any(
        ('coupon' in entry and entry['coupon'] not in coupons)
        or ('discount' in entry and entry['discount'] not in known_discount_ids)
        for entry in created_phase0_entries
    )
    if not has_unseen:
        return phase0_discounts, phase1_discounts
    live = stripe_module.Subscription.retrieve(stripe_sub['id'], expand=['discounts'])
    live_sub = dict(live) if isinstance(live, Mapping) else live.to_dict()
    return extract_schedule_phase_discounts(
        live_sub,
        released_schedules,
        phase1_start,
        include_released_future=include_released_future,
        exclude_promo_id=exclude_promo_id,
        stripe_module=stripe_module,
    )


def build_subscription_modify_discounts(
    stripe_sub: Mapping,
    *,
    released_future: list[dict],
    resolved_promo_id: Optional[str],
    stripe_module=stripe,
) -> Optional[list[dict]]:
    """Build ``discounts`` for ``Subscription.modify`` without dropping active subscription discounts."""
    if not released_future and not resolved_promo_id:
        return None
    combined: list[dict] = []
    seen_coupons: set[str] = set()
    seen_promos: set[str] = set()
    for discount in active_subscription_discounts(stripe_sub, stripe_module=stripe_module):
        discount_id = _id_or_str(discount)
        coupon_id = discount_coupon_id(discount)
        if discount_id:
            combined.append({'discount': discount_id})
        elif coupon_id:
            combined.append({'coupon': coupon_id})
        if coupon_id:
            seen_coupons.add(coupon_id)
    for entry in released_future:
        if 'coupon' in entry and entry['coupon'] not in seen_coupons:
            combined.append(entry)
            seen_coupons.add(entry['coupon'])
        elif 'promotion_code' in entry:
            promo_id = entry['promotion_code']
            if promo_id != resolved_promo_id and promo_id not in seen_promos:
                combined.append(entry)
                seen_promos.add(promo_id)
    if resolved_promo_id and resolved_promo_id not in seen_promos:
        combined.append({'promotion_code': resolved_promo_id})
    return combined or None


def rollback_failed_schedule_modify(
    stripe_sub_id: str,
    schedule_id: str,
    prior_schedule_with_coupon: Optional[Mapping],
    *,
    stripe_module=stripe,
) -> None:
    """Restore a released prepaid-coupon schedule onto ``schedule_id``, or release ``schedule_id``."""
    if prior_schedule_with_coupon and restore_released_schedule(
        stripe_sub_id, prior_schedule_with_coupon, existing_schedule_id=schedule_id, stripe_module=stripe_module
    ):
        return
    try:
        stripe_module.SubscriptionSchedule.release(schedule_id)
    except Exception as release_err:
        logger.error(
            f"Failed to release subscription schedule {schedule_id} after modify failure: "
            f"{sanitize(str(release_err))}"
        )


@dataclass(frozen=True)
class ReleasedScheduleContext:
    released_schedules: list[dict]
    carry_released_future: bool
    prior_coupon_schedule: Optional[dict]
    released_future_discounts: list[dict]
    interval_changes: bool


def prepare_released_schedule_context(
    stripe_sub: Mapping,
    raw_released: object,
    *,
    same_plan: bool,
    target_interval: str,
) -> ReleasedScheduleContext:
    """Summarize released prior schedules for carryover and failure rollback."""
    released_schedules = raw_released if isinstance(raw_released, list) else []
    items = (stripe_sub.get('items') or {}).get('data') or []
    current_interval = ((items[0].get('price') or {}).get('recurring') or {}).get('interval') if items else None
    carry = same_plan and not (current_interval == 'year' and target_interval == 'month')
    period_end = stripe_sub.get('current_period_end')
    prior = first_released_schedule_with_future_coupon(released_schedules, period_end)
    future = released_future_discounts(released_schedules, period_end) if carry else []
    return ReleasedScheduleContext(released_schedules, carry, prior, future, current_interval != target_interval)


def build_upgrade_schedule_phases(
    created_schedule: object,
    stripe_sub: Mapping,
    ctx: ReleasedScheduleContext,
    *,
    current_price_id: str,
    target_price_id: str,
    option_currency: Optional[str],
    resolved_promo_id: Optional[str],
    stripe_module=stripe,
) -> tuple[list[dict], list[dict]]:
    """Build ``[phase0, phase1]`` and expected ``phase1_discounts`` for an interval-change schedule."""
    period_end = stripe_sub['current_period_end']
    active_discounts = active_subscription_discounts(stripe_sub, stripe_module=stripe_module)
    known_coupons = {cid for d in active_discounts if (cid := discount_coupon_id(d))}
    phase0_discounts, phase1_existing = extract_schedule_phase_discounts(
        stripe_sub,
        ctx.released_schedules,
        period_end,
        include_released_future=ctx.carry_released_future,
        exclude_promo_id=resolved_promo_id,
        active_discounts=active_discounts,
        stripe_module=stripe_module,
    )
    phase0_discounts, phase1_existing = refresh_phase_discounts_after_create(
        created_schedule,
        stripe_sub,
        phase0_discounts,
        phase1_existing,
        ctx.released_schedules,
        period_end,
        include_released_future=ctx.carry_released_future,
        exclude_promo_id=resolved_promo_id,
        known_coupons=known_coupons,
        stripe_module=stripe_module,
    )
    phase1_discounts = [
        *phase1_existing,
        *([{'promotion_code': resolved_promo_id}] if resolved_promo_id else []),
    ]
    phases = [
        {
            'items': [{'price': current_price_id, 'quantity': 1}],
            'start_date': stripe_sub['current_period_start'],
            'end_date': period_end,
            **({'discounts': phase0_discounts} if phase0_discounts else {}),
            **({'currency': option_currency} if option_currency else {}),
        },
        {
            'items': [{'price': target_price_id}],
            # Flexible billing keeps the old anchor, so Stripe would leave a new interval uninvoiced until renewal.
            # At the same interval the charge stays a normal renewal (`subscription_cycle`), which keeps its retry grace.
            **({'billing_cycle_anchor': 'phase_start'} if ctx.interval_changes else {}),
            **({'discounts': phase1_discounts} if phase1_discounts else {}),
            **({'currency': option_currency} if option_currency else {}),
        },
    ]
    return phases, phase1_discounts


def restore_if_needed(stripe_sub_id: str, ctx: ReleasedScheduleContext, *, stripe_module=stripe) -> None:
    if ctx.prior_coupon_schedule:
        restore_released_schedule(stripe_sub_id, ctx.prior_coupon_schedule, stripe_module=stripe_module)


def verify_schedule_phase1_discounts(modified_schedule: object, expected_phase1_discounts: list[dict]) -> None:
    """Fail closed if Stripe's returned schedule dropped any expected Phase 1 discounts."""
    if not expected_phase1_discounts:
        return
    sched_dict = schedule_to_dict(modified_schedule)
    phases = sched_dict.get('phases')
    if not isinstance(phases, list) or len(phases) < 2 or not isinstance(phases[1], Mapping):
        return
    actual = serialize_discount_entries(phases[1].get('discounts'), phases[1].get('coupon'))
    if len(actual) < len(expected_phase1_discounts):
        raise RuntimeError(f"SubscriptionSchedule {sched_dict.get('id')} dropped expected Phase 1 discounts")


def release_attached_schedules(stripe_sub: Mapping, *, stripe_module=stripe) -> list[dict]:
    """Detach any active/not-started SubscriptionSchedule from ``stripe_sub`` and return their dicts."""
    released: list[dict] = []
    customer_id = stripe_sub.get('customer')
    sub_id = stripe_sub.get('id')
    if not customer_id or not sub_id:
        return released
    try:
        schedules = stripe_module.SubscriptionSchedule.list(customer=customer_id, limit=10)
    except Exception as e:
        logger.error(f"Error listing subscription schedules before plan change: {sanitize(str(e))}")
        return released
    for schedule in schedules.data:
        if schedule.status in ACTIVE_SCHEDULE_STATUSES and getattr(schedule, 'subscription', None) == sub_id:
            try:
                stripe_module.SubscriptionSchedule.release(schedule.id)
                released.append(schedule_to_dict(schedule))
                logger.info(f"Released subscription schedule {schedule.id} for {sub_id} before plan change")
            except Exception as e:
                logger.error(f"Error releasing subscription schedule {schedule.id}: {sanitize(str(e))}")
    return released


def has_existing_discount(stripe_sub: Mapping, *, stripe_module=stripe) -> bool:
    """Return True if ``stripe_sub`` or a schedule attached to it already carries a discount.

    Mirrors the redemption endpoint's one-discount rule. Reads only; a failed schedule list raises
    so a caller adding a new promotion code fails closed.
    """
    if stripe_sub.get('discounts') or stripe_sub.get('discount'):
        return True
    customer_id = stripe_sub.get('customer')
    sub_id = stripe_sub.get('id')
    if not customer_id or not sub_id:
        return False
    schedules = stripe_module.SubscriptionSchedule.list(customer=customer_id, limit=10)
    for schedule in schedules.data:
        if schedule.status in ACTIVE_SCHEDULE_STATUSES and getattr(schedule, 'subscription', None) == sub_id:
            if any(phase_has_discount(p) for p in active_schedule_phases(schedule_to_dict(schedule))):
                return True
    return False
