"""Reconcile a terminal consumer subscription with other customers of the same owner."""

import logging
import time
from typing import Callable

import stripe
from fastapi import HTTPException

from config import prepaid_code_redeem
from config.plan_catalog import PAID_PLAN_TYPES
from config.refactor_modes import uid_digest
from database import promotion_redemptions, users as users_db
from models.stripe_subscription_write import HANDOVER_FIELD, StripeHandover, StripeSubscriptionWrite
from models.users import PlanType, Subscription, SubscriptionStatus
from utils import late_subscription_event, stripe_uid_heal, stripe as stripe_utils
from utils.stripe_handover_retry import Decision, schedule_checks
from utils.executors import db_executor, run_blocking, stripe_executor
from utils.observability import billing_ledger
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
SEARCH_SETTLE_SECONDS = 300
Project = Callable[[dict], Subscription | None]


async def redeems_trial(uid: str, previous: Subscription, customer: str | None, incoming: dict, now: int) -> bool:
    """The no-card redemption creates its own prepaid subscription before stopping the trial."""
    end = prepaid_code_redeem.prepaid_end(incoming)
    metadata = incoming.get('metadata') or {}
    promo_id = metadata.get('redeemed_promotion_code_id')
    if (
        not end
        or end <= now
        or previous.prepaid
        or not customer
        or incoming.get('customer') != customer
        or metadata.get('uid') != uid
        or metadata.get('app_id')
        or incoming.get('status') != 'active'
        or not incoming.get('id')
        or not isinstance(promo_id, str)
        or not promo_id
        or '/' in promo_id
    ):
        return False
    # The claim precedes Subscription.create. Its subscription_id can still be empty
    # when Stripe delivers the event before the create call has returned.
    receipt = await run_blocking(db_executor, promotion_redemptions.get, promo_id) or {}
    trial = receipt.get('overlapping_trial') or {}
    if (
        receipt.get('kind') != 'prepaid_no_card'
        or receipt.get('uid') != uid
        or receipt.get('subscription_id') not in ('', incoming['id'])
        or receipt.get('ends_at') != end
        or trial.get('customer') != customer
        or trial.get('id') != previous.stripe_subscription_id
        or not previous.current_period_end
        or trial.get('trial_end') != previous.current_period_end
    ):
        return False
    live = await run_blocking(stripe_executor, stripe.Subscription.retrieve, incoming['id'])
    tags = live.get('metadata') or {}
    return (
        live.get('id') == incoming['id']
        and live.get('customer') == customer
        and live.get('status') == 'active'
        and tags.get('uid') == uid
        and not tags.get('app_id')
        and tags.get('redeemed_promotion_code_id') == promo_id
        and prepaid_code_redeem.prepaid_end(live) == end
    )


def _active_paid(obj: dict, project: Project) -> Subscription | None:
    now = int(time.time())
    start = obj.get('current_period_start')
    end = obj.get('current_period_end')
    if obj.get('status') != 'active' or type(end) is not int or end <= now or type(start) is not int or start > now:
        return None
    items = (obj.get('items') or {}).get('data')
    if not items or not (items[0].get('price') or {}).get('id'):
        return None
    sub = project(obj)
    if sub and sub.plan in PAID_PLAN_TYPES and (sub.current_period_end or 0) > now:
        return sub
    return None


def _other_subscription(obj: dict, bound_id: str, customer: str) -> bool:
    sid, other = obj.get('id'), obj.get('customer')
    return bool(
        isinstance(sid, str) and sid and sid != bound_id and isinstance(other, str) and other and other != customer
    )


def _renewal_hint(uid: str, event: dict, bound_id: str, customer: str, project: Project) -> dict | None:
    """Keep only retrieval coordinates, never a cached entitlement or a webhook payload."""
    obj = event['data']['object']
    metadata = obj.get('metadata') or {}
    if (
        event['type'] == 'customer.subscription.deleted'
        or type(event.get('created')) is not int
        or metadata.get('uid') != uid
        or metadata.get('app_id')
        or not _other_subscription(obj, bound_id, customer)
        or not _active_paid(obj, project)
    ):
        return None
    return dict(id=obj['id'], customer=obj['customer'], created=event['created'])


def _hints(expected: dict | None, bound_id: str, customer: str) -> list[dict]:
    if not expected:
        return []
    matched = expected.get('bound_id') == bound_id and expected.get('bound_customer') == customer
    # A new binding must reverify every customer. No continuity evidence crosses that boundary.
    return [
        h if matched else dict(h, paid_until=0)
        for h in expected.get('candidates', [])
        if _other_subscription(h, bound_id, customer)
    ]


def _customer_matches(uid: str, customer_id: str) -> bool:
    # Some older customer objects lack metadata. A conflicting owner always vetoes the subscription.
    customer = stripe.Customer.retrieve(customer_id)
    tags = customer.get('metadata') or {}
    return (
        customer.get('id') == customer_id
        and not customer.get('deleted')
        and tags.get('uid', uid) == uid
        and not tags.get('app_id')
    )


def _verified_handover(uid: str, hint: dict, project: Project) -> tuple[Subscription, dict] | None:
    candidate = stripe_uid_heal.verified_candidate(uid, hint['id'], hint['customer'])
    if candidate is not None:
        live = candidate.to_dict()
        sub = _active_paid(live, project)
        if sub and _customer_matches(uid, hint['customer']):
            return sub, live
    return None


def _paid_until(live: dict, sub: Subscription, previous: Subscription) -> int:
    """Require a settled payment for at least the tier we would retain."""
    if sub.plan != previous.plan and (previous.plan, sub.plan) != (PlanType.plus, PlanType.unlimited_v2):
        return 0
    invoice = live.get('latest_invoice')
    if isinstance(invoice, str):
        invoice = stripe.Invoice.retrieve(invoice, expand=['charge'])
        if invoice.get('id') != live['latest_invoice']:
            return 0
    if (
        not invoice
        or not invoice.get('id')
        or invoice.get('status') != 'paid'
        or invoice.get('paid') is not True
        or type(invoice.get('amount_paid')) is not int
        or invoice['amount_paid'] <= 0
        or invoice.get('amount_remaining') != 0
        or invoice.get('post_payment_credit_notes_amount', 0) != 0
        or invoice.get('subscription') != live['id']
        or invoice.get('customer') != live['customer']
    ):
        return 0
    charge = invoice.get('charge')
    if isinstance(charge, str):
        charge = stripe.Charge.retrieve(charge)
        if charge.get('id') != invoice['charge']:
            return 0
    if (
        not charge
        or not charge.get('id')
        or charge.get('customer') != live['customer']
        or charge.get('paid') is not True
        or charge.get('captured') is not True
        or charge.get('invoice') != invoice['id']
        or charge.get('amount_captured') != invoice['amount_paid']
        or not invoice.get('currency')
        or charge.get('currency') != invoice['currency']
        or charge.get('refunded') is not False
        or charge.get('disputed') is not False
        or charge.get('amount_refunded') != 0
    ):
        return 0
    return min(live['current_period_end'], sub.current_period_end or 0)


async def _save(uid: str, previous: Subscription, customer: str, update: StripeHandover) -> bool:
    saved = await run_blocking(
        db_executor,
        users_db.update_user_subscription,
        uid,
        previous.model_dump(),
        stripe_write=StripeSubscriptionWrite(previous, None, customer, update),
    )
    if saved == 'changed':
        billing_ledger.BINDING_CHANGED.inc()
        raise HTTPException(503, 'Subscription changed during reconciliation')
    return saved == 'applied'


async def _revoke(
    uid: str,
    event: dict,
    previous: Subscription,
    customer: str,
    expected: dict | None,
    hints: list[dict],
    old: dict | None,
    *,
    observe: bool,
) -> bool:
    obj = event['data']['object']
    if (
        old
        and expected
        and obj.get('customer') == old['customer']
        and (
            obj.get('status') in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES
            or obj.get('status') in ('past_due', 'paused', 'unpaid', 'incomplete')
        )
        and event['created'] >= old['created']
        and old.get('paid_until')
    ):
        # A known loss of paid status removes continuity evidence even if Stripe later becomes unavailable.
        revised = [dict(h, paid_until=0, created=event['created']) if h == old else h for h in hints]
        hold = expected.get('hold') or {}
        restore = hold.get('original') if previous.current_period_end == hold.get('until') else None
        state: dict = dict(expected, candidates=revised)
        if restore:
            state['hold'] = dict(hold, until=restore, lost=restore <= time.time())
        saved = await _save(uid, previous, customer, StripeHandover(expected, state, restore))
        if saved and restore and observe and not state['hold']['lost']:
            await run_blocking(db_executor, schedule_checks, uid, previous, customer, state)
        return True
    return False


async def other_customer_event(
    uid: str,
    event: dict,
    previous: Subscription,
    customer: str,
    expected: dict | None,
    keep: bool,
    project: Project,
    decision: Decision,
) -> dict | None:
    """Keep each observed customer. A later event for C must not hide B."""
    bound_id = previous.stripe_subscription_id
    if not bound_id:
        return None
    hints = _hints(expected, bound_id, customer)
    obj = event['data']['object']
    old = next((h for h in hints if h['id'] == obj.get('id')), None)
    if await _revoke(uid, event, previous, customer, expected, hints, old, observe=True):
        return None
    hint = _renewal_hint(uid, event, bound_id, customer, project)
    if not hint:
        return None
    if old and (
        old['customer'] != hint['customer']
        or (keep and old.get('owner') == uid_digest(uid) and old['created'] >= hint['created'])
    ):
        return None
    try:
        verified = await run_blocking(stripe_executor, _verified_handover, uid, hint, project)
        if not verified:
            return None
        if not keep:
            return verified[1]
        hint['paid_until'] = await run_blocking(stripe_executor, _paid_until, verified[1], verified[0], previous)
        hint['owner'] = uid_digest(uid)
        hint['plan'] = previous.plan.value
    except (stripe.StripeError, TimeoutError):
        # The signed coordinates can be checked at cancellation, even if the renewal retry is delayed.
        # They carry no paid evidence until Stripe confirms both subscription and invoice.
        if not old:
            pending = dict(expected or {}, bound_id=bound_id, bound_customer=customer, candidates=[*hints, hint])
            await _save(uid, previous, customer, StripeHandover(expected, pending))
        raise HTTPException(503, 'Checking renewed subscription') from None
    state = dict(bound_id=bound_id, bound_customer=customer, candidates=[h for h in hints if h != old] + [hint])
    if expected and expected.get('bound_id') == bound_id and expected.get('hold') and hints:
        state['hold'] = expected['hold']
    await _save(uid, previous, customer, StripeHandover(expected, state))
    decision.outcome = 'remembered'
    return None


class Pending(HTTPException):
    def __init__(self, paid_until: int):
        super().__init__(503, 'Checking replacement subscription')
        self.paid_until = paid_until


HOLD_SECONDS = 24 * 3600


async def preserve_after_rollback(uid: str, event: dict, current: Subscription | None, fields: dict) -> bool:
    """Finish an existing paid hold at its original deadline without starting new work."""
    expected = fields.get(HANDOVER_FIELD)
    hold = (expected or {}).get('hold')
    customer = fields.get('stripe_customer_id')
    now = int(time.time())
    if (
        not hold
        or hold.get('lost')
        or not current
        or current.provider
        or not current.stripe_subscription_id
        or current.status != SubscriptionStatus.active
        or current.plan not in PAID_PLAN_TYPES
        or not customer
        or not current.current_period_end
        or current.current_period_end != hold.get('until')
        or not (hold['started'] <= now < hold['until'] <= hold['deadline'] <= hold['started'] + HOLD_SECONDS)
    ):
        return False
    hints = _hints(expected, current.stripe_subscription_id, customer)
    if not any(
        h.get('owner') == uid_digest(uid)
        and h.get('plan') == current.plan.value
        and h.get('paid_until', 0) >= hold['until']
        for h in hints
    ):
        return False
    if event['type'].startswith('subscription_schedule.'):
        return True
    obj = event['data']['object']
    if obj.get('id') == current.stripe_subscription_id:
        return (
            obj.get('status') not in late_subscription_event.LIVE_PAID_STATUSES or event['created'] <= hold['created']
        )
    # A newer loss of the other payer's coverage still invalidates the original proof.
    old = next((h for h in hints if h['id'] == obj.get('id')), None)
    return await _revoke(uid, event, current, customer, expected, hints, old, observe=False)


async def retain_during_retry(
    uid: str,
    event: dict,
    previous: Subscription,
    customer: str,
    expected: dict | None,
    paid_until: int,
) -> None:
    """Never change a plan on unavailable evidence. A repeat attempt cannot slide the deadline."""
    obj = event['data']['object']
    if (
        not expected
        or not previous.current_period_end
        or previous.status != SubscriptionStatus.active
        or previous.plan not in PAID_PLAN_TYPES
        or previous.provider
        or previous.stripe_subscription_id != obj.get('id')
        or (obj.get('metadata') or {}).get('uid') != uid
        or (obj.get('metadata') or {}).get('app_id')
    ):
        return
    now = int(time.time())
    hold = expected.get('hold') or {}
    original = hold.get('original', previous.current_period_end)
    if hold and (previous.current_period_end != hold.get('until') or hold.get('lost')):
        return
    deadline = hold.get('deadline', now + HOLD_SECONDS)
    until = min(deadline, paid_until, hold.get('until', deadline))
    end = max(original, until) if until > now else original
    if not hold and end <= original:
        return
    state = dict(
        expected,
        hold=dict(
            hold,
            original=original,
            started=hold.get('started', now),
            deadline=deadline,
            until=end,
            created=hold.get('created', event['created']),
            lost=end <= now,
        ),
    )
    if state != expected:
        if not await _save(uid, previous, customer, StripeHandover(expected, state, end)):
            return
    if end > now:
        # Re-enqueue by deterministic name on redelivery to repair a partial enqueue.
        await run_blocking(db_executor, schedule_checks, uid, previous, customer, state)


def _search(
    uid: str,
    ended_id: str | None,
    now: int,
    project: Project,
    handover: StripeHandover | None,
    customer: str | None = None,
):
    for candidate in stripe_uid_heal.verified_candidates(uid, ended_id, customer=customer):
        live = candidate.to_dict()
        # Search must not rebind a rejected hint to a different customer.
        if (
            handover
            and handover.expected
            and any(
                h['id'] == live.get('id') and h['customer'] != live.get('customer')
                for h in handover.expected.get('candidates', [])
            )
        ):
            continue
        sub = _active_paid(live, project) if handover else project(live)
        if sub and sub.plan in PAID_PLAN_TYPES and (sub.current_period_end or 0) > now:
            if not handover or _customer_matches(uid, live['customer']):
                return sub, live
    return None


def replacement(
    uid: str,
    event: dict,
    now: int,
    losing_access: bool,
    project: Project,
    handover: StripeHandover | None = None,
    retain_plan: PlanType | None = None,
) -> tuple[Subscription, dict] | None:
    """Only a completed customer lookup can establish absence for an opted-in binding."""
    ended = event['data']['object']
    ended_id = ended['id']
    hints = _hints(handover.expected, ended_id, ended['customer']) if handover else []
    incomplete = False
    paid_until = 0
    if handover:
        customers = dict.fromkeys([ended['customer'], *(h['customer'] for h in hints)])
        for customer in customers:
            try:
                # Preserve the existing stale-event shield for a still-live listed subscription.
                bound = customer == ended['customer'] and late_subscription_event.guard_enabled()
                result = _search(uid, None if bound else ended_id, now, project, handover, customer)
            except (stripe.StripeError, TimeoutError):
                incomplete = True
            else:
                if result:
                    return result
        for hint in hints:
            try:
                direct = _verified_handover(uid, hint, project)
            except (stripe.StripeError, TimeoutError):
                incomplete = True
                if retain_plan and hint.get('owner') == uid_digest(uid) and hint.get('plan') == retain_plan.value:
                    paid_until = max(paid_until, hint.get('paid_until', 0))
            else:
                if direct:
                    return direct
    created = event.get('created')
    settling = isinstance(created, int) and -60 <= now - created < SEARCH_SETTLE_SECONDS
    unavailable = False
    for _ in range(1 if settling or not losing_access else 2):
        try:
            result = _search(uid, ended_id, now, project, handover)
        except (stripe.StripeError, TimeoutError) as exc:
            if isinstance(exc, TimeoutError) and not handover:
                raise
            unavailable = True
            logger.warning('Stripe replacement search failed (%s)', type(exc).__name__)
        else:
            unavailable = False
            if result:
                return result
    if incomplete or (handover and unavailable) or (settling and losing_access):
        unavailable = unavailable or incomplete
        (billing_ledger.BINDING_UNAVAILABLE if unavailable else billing_ledger.BINDING_EMPTY).inc()
        logger.info('stripe_binding_guard result=retry reason=%s', 'unavailable' if unavailable else 'empty')
        raise Pending(paid_until)
    if losing_access:
        logger.info("stripe_binding_guard result=no_replacement reason=%s", "unavailable" if unavailable else "empty")
    if unavailable:
        record_fallback(
            component='other',
            from_mode='stripe_uid_heal',
            to_mode='skip_search',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
    return None


async def resolve(
    uid: str,
    event: dict,
    now: int,
    losing_access: bool,
    project: Project,
    handover: StripeHandover | None,
    previous: Subscription | None,
    customer: str | None,
) -> tuple[Subscription, dict] | None:
    """Subscription and schedule events must make the same decision at expiry."""
    try:
        return await run_blocking(
            stripe_executor,
            replacement,
            uid,
            event,
            now,
            losing_access,
            project,
            handover,
            previous.plan if previous else None,
        )
    except Pending as pending:
        if handover and previous and customer:
            await retain_during_retry(uid, event, previous, customer, handover.expected, pending.paid_until)
        raise
