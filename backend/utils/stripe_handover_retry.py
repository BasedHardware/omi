"""Durable replay of an unresolved Stripe handover on the existing billing task queue."""

from dataclasses import dataclass
from hashlib import sha256
import logging
import os
import time
from urllib.parse import urljoin

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
import stripe

from database import stripe_checkout, users as users_db
from models.stripe_subscription_write import HANDOVER_FIELD, StripeHandover, StripeSubscriptionWrite
from models.users import Subscription
from utils import cloud_tasks, stripe as stripe_utils
from utils.executors import db_executor, run_blocking, stripe_executor
from utils.observability import billing_ledger

logger = logging.getLogger(__name__)
PATH = '/v2/internal/stripe/handover'
RULE = 'stripe_entitlement_handover'
SCHEDULE_EVENTS = ('subscription_schedule.completed', 'subscription_schedule.updated', 'subscription_schedule.canceled')


def _binding() -> tuple[str, str]:
    queue = os.getenv('SUPERWALL_FIRST_REPORT_TASKS_QUEUE', '').strip()
    url = os.getenv('SUPERWALL_FIRST_REPORT_HANDLER_URL', '').strip()
    return queue, urljoin(url, PATH) if queue and url.startswith('https://') else ''


def verify_task(request: Request) -> int:
    return cloud_tasks.verify_configured_cloud_tasks_oidc(
        request, audience=_binding()[1], invoker_sa=os.getenv('SYNC_TASKS_INVOKER_SA', ''), log_failure=False
    )


def fingerprint(uid: str, customer: str, previous: Subscription, expected: dict | None) -> str:
    # Compare the commercial term, independent of a temporary hold or a portal display edit.
    hold = (expected or {}).get('hold') or {}
    end = previous.current_period_end
    if end and end == hold.get('until') and previous.stripe_subscription_id == (expected or {}).get('bound_id'):
        end = hold['original']
    term = (
        uid,
        customer,
        previous.stripe_subscription_id,
        previous.plan.value,
        previous.status.value,
        previous.provider,
        previous.prepaid,
        previous.current_period_start,
        end,
    )
    return sha256(repr(term).encode()).hexdigest()


HOUR = 3600


class HoldCheck(BaseModel):
    """An OIDC-only alarm independent of Stripe event delivery and Stripe availability."""

    model_config = ConfigDict(extra='forbid')
    uid: str = Field(min_length=1, max_length=128, pattern='^[^/]+$')
    binding: str = Field(pattern='^[0-9a-f]{64}$')
    started: int = Field(strict=True, gt=0)
    due: int = Field(strict=True, gt=0)

    def enqueue(self) -> None:
        queue, url = _binding()
        name = 'stripe-hold-' + sha256(self.model_dump_json().encode()).hexdigest()
        cloud_tasks.enqueue_named_task(
            queue,
            url,
            name,
            self.model_dump(),
            audience=url,
            schedule_at=max(self.due, int(time.time()) + 1),
            timeout=3,
        )

    def observe(self) -> None:
        if stripe_checkout.rollout(self.uid, RULE) == 'legacy':
            return
        previous, fields = users_db.get_existing_user_subscription_and_fields(
            self.uid, ('stripe_customer_id', HANDOVER_FIELD)
        )
        customer = fields.get('stripe_customer_id')
        expected = fields.get(HANDOVER_FIELD)
        hold = (expected or {}).get('hold')
        if (
            not hold
            or not previous
            or not customer
            or not expected
            or hold.get('started') != self.started
            or hold.get('lost')
            or hold['until'] != previous.current_period_end
            or self.due not in (self.started + HOUR, hold['until'])
            or fingerprint(self.uid, customer, previous, expected) != self.binding
        ):
            return
        now = int(time.time())
        if now < self.due:
            raise HTTPException(503, 'Hold check not due')
        milestone = 'lost' if now >= hold['until'] else 'alerted'
        if hold.get(milestone):
            return
        updated = dict(expected, hold=dict(hold, **{milestone: True}))
        saved = users_db.update_user_subscription(
            self.uid,
            previous.model_dump(),
            stripe_write=StripeSubscriptionWrite(previous, None, customer, StripeHandover(expected, updated)),
        )
        if saved == 'changed':
            raise HTTPException(503, 'Hold changed during check')


def schedule_checks(uid: str, previous: Subscription, customer: str, state: dict) -> None:
    hold = state['hold']
    started = hold['started']
    # The snapshot predates this write and may contain an older, longer hold.
    original = previous.model_copy(update={'current_period_end': hold['original']})
    binding = fingerprint(uid, customer, original, None)
    due_times = [hold['until']]
    if started + HOUR < hold['until'] and not hold.get('alerted'):
        due_times.insert(0, started + HOUR)
    failed = False
    for due in due_times:
        try:
            HoldCheck(uid=uid, binding=binding, started=started, due=due).enqueue()
        except Exception:
            # A failed hour check must not prevent scheduling the expiry (or vice versa).
            failed = True
    if failed:
        billing_ledger.hold_alert('enqueue_error')
        raise HTTPException(503, 'Hold check unavailable')


class Retry(BaseModel):
    model_config = ConfigDict(extra='forbid')
    uid: str = Field(min_length=1, max_length=128, pattern='^[^/]+$')
    event: str = Field(min_length=1, max_length=255, pattern='^[A-Za-z0-9_-]+$')
    binding: str = Field(pattern='^[0-9a-f]{64}$')

    def enqueue(self, when: int) -> None:
        queue, url = _binding()
        task_id = 'stripe-handover-' + sha256(self.model_dump_json().encode()).hexdigest()
        cloud_tasks.enqueue_named_task(
            queue, url, task_id, self.model_dump(), audience=url, schedule_at=when, timeout=3
        )

    def _read_event(self, customer: str, bound_id: str) -> dict | None:
        event = stripe.Event.retrieve(self.event).to_dict_recursive()
        if event.get('id') != self.event or event.get('type') not in (
            'customer.subscription.deleted',
            'customer.subscription.updated',
            'customer.subscription.created',
            *SCHEDULE_EVENTS,
        ):
            return None
        obj = event['data']['object']
        metadata = obj.get('metadata') or {}
        if metadata.get('uid') != self.uid or metadata.get('app_id'):
            return None
        if event['type'] in SCHEDULE_EVENTS:
            # The schedule adapter re-reads the bound subscription on every delivery.
            if (
                obj.get('subscription') == bound_id
                and obj.get('customer') in (None, customer)
                and obj.get('status') in ('completed', 'canceled')
            ):
                return event
            return None
        if obj.get('id') == bound_id:
            # A task must never replay an old cancellation over a renewed or transferred subscription.
            live = stripe.Subscription.retrieve(bound_id)
            tags = live.get('metadata') or {}
            if (
                obj.get('customer') != customer
                or obj.get('status') not in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES
                or live.get('id') != bound_id
                or live.get('customer') != customer
                or tags.get('uid') != self.uid
                or tags.get('app_id')
                or live.get('status') not in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES
            ):
                return None
        elif obj.get('customer') == customer or obj.get('status') != 'active':
            return None
        return event

    async def load(self) -> dict | None:
        if await run_blocking(db_executor, stripe_checkout.rollout, self.uid, RULE) == 'legacy':
            return None
        previous, fields = await run_blocking(
            db_executor,
            users_db.get_existing_user_subscription_and_fields,
            self.uid,
            ('stripe_customer_id', HANDOVER_FIELD),
        )
        customer = fields.get('stripe_customer_id')
        if not previous or not previous.stripe_subscription_id or not customer:
            return None
        if fingerprint(self.uid, customer, previous, fields.get(HANDOVER_FIELD)) != self.binding:
            return None
        return await run_blocking(stripe_executor, self._read_event, customer, previous.stripe_subscription_id)


@dataclass
class Decision:
    retry: Retry | None = None
    outcome: str = 'disabled'
    wake: Retry | None = None

    async def defer(self, created: int, settle_seconds: int) -> None:
        self.outcome = 'retry'
        if self.retry or not self.wake:
            return  # Cloud Tasks already owns this delivery.
        try:
            await run_blocking(db_executor, self.wake.enqueue, max(int(time.time()) + 30, created + settle_seconds))
            self.outcome = 'queued'
        except Exception as exc:
            self.outcome = 'enqueue_error'
            logger.warning('Stripe handover enqueue failed (%s)', type(exc).__name__)
            raise HTTPException(503, 'Replacement retry unavailable') from None

    def observe(self, started: float) -> None:
        billing_ledger.record_handover('task' if self.retry else 'webhook', self.outcome, time.monotonic() - started)
