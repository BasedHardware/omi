"""One account with a declined yearly charge, for the automatic move to monthly (utils/auto_monthly.py).

Real store on fakeredis, real rules and runner; Stripe, the flag rule, the user document and the push
transport are fakes that record what was asked of them.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import fakeredis
import stripe

import database.auto_monthly as store
import database.notifications as notification_db
import database.redis_db as redis_db
import database.users as users_db
import utils.auto_monthly as am
import utils.auto_monthly_push as push
import utils.monthly_switch as ms
import utils.monthly_switch_plan as plan
from models.users import PlanType, Subscription
from utils import notification_dispatch, omi_flags

UID = 'fixture-user'
DAY = 86400
HOUR = 3600
# 2026-12-10 20:00 UTC: noon in Los Angeles.
NOW = int(datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc).timestamp())
PRO_YEARLY = 'price_1TuIap1F8wnoWYvwHWq0EvNU'
PRO_MONTHLY = 'price_1TuIa81F8wnoWYvw0iX0j5M8'
YEARLY_AMOUNT, MONTHLY_AMOUNT = 26991, 2999
DEFINITIONS = [
    {'plan_type': PlanType.unlimited_v2, 'monthly_price_id': PRO_MONTHLY, 'annual_price_id': PRO_YEARLY},
    {'plan_type': PlanType.operator, 'monthly_price_id': 'price_om', 'annual_price_id': 'price_oy'},
]
SOFT_ERROR = {'code': 'card_declined', 'decline_code': 'insufficient_funds'}
CARD = 'pm_card_on_file'


class Obj(dict):
    def to_dict(self):
        return dict(self)


def subscription(**over: Any) -> Dict[str, Any]:
    """A yearly Omi Pro subscription whose renewal was declined."""
    sub = {
        'id': 'sub_1',
        'customer': 'cus_1',
        'status': 'past_due',
        'currency': 'usd',
        'cancel_at_period_end': False,
        'cancel_at': None,
        'schedule': None,
        'pending_update': None,
        'discount': None,
        'discounts': [],
        'pause_collection': None,
        'collection_method': 'charge_automatically',
        'default_payment_method': CARD,
        'trial_start': None,
        'trial_end': None,
        'start_date': NOW - 367 * DAY,
        'current_period_start': NOW - 2 * DAY,
        'current_period_end': NOW + 363 * DAY,
        'latest_invoice': 'in_yearly',
        'metadata': {'uid': UID},
        'items': {
            'data': [
                {
                    'id': 'si_1',
                    'quantity': 1,
                    'price': {
                        'id': PRO_YEARLY,
                        'currency': 'usd',
                        'unit_amount': YEARLY_AMOUNT,
                        'recurring': {'interval': 'year', 'interval_count': 1},
                    },
                }
            ]
        },
    }
    sub.update(over)
    return sub


def trial_subscription(**over: Any) -> Dict[str, Any]:
    """The same plan when the declined charge is the first one after a free trial."""
    return subscription(
        trial_start=NOW - 5 * DAY,
        trial_end=NOW - 2 * DAY,
        start_date=NOW - 5 * DAY,
        current_period_start=NOW - 2 * DAY,
        **over,
    )


def invoice(attempts: int = 1, error: Optional[Dict[str, Any]] = SOFT_ERROR, **over: Any) -> Dict[str, Any]:
    data = {
        'id': 'in_yearly',
        'customer': 'cus_1',
        'subscription': 'sub_1',
        'status': 'open',
        'attempted': True,
        'attempt_count': attempts,
        'auto_advance': True,
        'billing_reason': 'subscription_cycle',
        'currency': 'usd',
        'amount_remaining': YEARLY_AMOUNT,
        'amount_paid': 0,
        'discounts': [],
        'total_discount_amounts': [],
        'metadata': {},
        'payment_intent': {'id': 'pi_1', 'last_payment_error': error},
        'next_payment_attempt': NOW + 2 * DAY,
    }
    data.update(over)
    return data


class World:
    def __init__(self, monkeypatch, *, after_attempt: Any = 5, arm: Optional[str] = am.AUTO_MONTHLY) -> None:
        self.monkeypatch = monkeypatch
        self.redis = fakeredis.FakeRedis()
        monkeypatch.setattr(redis_db, 'r', self.redis)
        monkeypatch.setattr(ms, '_plan_definitions', lambda: DEFINITIONS)

        def release(key: str, token: str) -> None:
            # redis_db's release script is bound to the real client; this is the same compare-and-delete.
            if self.redis.get(key) == token.encode():
                self.redis.delete(key)

        monkeypatch.setattr(redis_db, 'release_token_lock', release)

        # --- the flag rule and the account document ---
        self.rule: Optional[omi_flags.Resolved] = omi_flags.Resolved(
            True, None, json.dumps({'after_attempt': after_attempt})
        )
        self.rule_active = True
        self.resolved_keys: List[str] = []
        self.paywall_tests: Dict[str, Any] = {}
        if arm is not None:
            self.paywall_tests[am.STORED_FIELD] = {'arm': arm}
        self.paywall_reads = 0
        self.stored_arms: List[Dict[str, Any]] = []
        self.stored_subscription_id: Optional[str] = 'sub_1'
        self.time_zone: Optional[str] = 'America/Los_Angeles'

        def resolve(key: str, uid: str):
            self.resolved_keys.append(key)
            return self.rule if key == am.KEY else omi_flags.Resolved(True)

        def snapshot():
            rules = {am.KEY: omi_flags.FlagRule(key=am.KEY, active=self.rule_active)} if self.rule is not None else {}
            return omi_flags.Snapshot(version=1, rules=rules)

        def read_arms(uid: str, **_kwargs: Any) -> dict:
            self.paywall_reads += 1
            return dict(self.paywall_tests)

        def write_arm(uid: str, test: str, record: dict, **_kwargs: Any) -> None:
            self.stored_arms.append({test: record})
            self.paywall_tests[test] = record

        monkeypatch.setattr(omi_flags, 'resolve', resolve)
        monkeypatch.setattr(omi_flags, 'snapshot', snapshot)
        monkeypatch.setattr(users_db, 'get_onboarding_paywall_test_arms', read_arms)
        monkeypatch.setattr(users_db, 'set_paywall_test_arm', write_arm)
        monkeypatch.setattr(
            users_db,
            'get_user_subscription',
            lambda uid, **_k: Subscription(stripe_subscription_id=self.stored_subscription_id),
        )
        monkeypatch.setattr(notification_db, 'get_user_time_zone', lambda uid: self.time_zone)

        # --- pushes and events ---
        self.devices = 1
        self.pushes: List[notification_dispatch.NotificationIntent] = []
        self.events: List[Dict[str, Any]] = []

        def dispatch(intent):
            self.pushes.append(intent)
            return notification_dispatch.NotificationDispatchOutcome(
                status=notification_dispatch.NotificationDispatchStatus.DISPATCHED, delivered=self.devices
            )

        monkeypatch.setattr(push, 'dispatch_notification', dispatch)
        monkeypatch.setattr(
            push,
            'emit_product_event',
            lambda uid, event, properties: self.events.append({'event': event, **properties}),
        )

        # --- Stripe ---
        self.calls: List[tuple] = []
        self.sub = subscription()
        self.invoices: Dict[str, Dict[str, Any]] = {'in_yearly': invoice()}
        self.customer = {'id': 'cus_1', 'invoice_settings': {'default_payment_method': CARD}, 'default_source': None}
        self.monthly_price = {
            'id': PRO_MONTHLY,
            'active': True,
            'currency': 'usd',
            'unit_amount': MONTHLY_AMOUNT,
            'recurring': {'interval': 'month', 'interval_count': 1},
        }
        self.preview_amount = MONTHLY_AMOUNT
        self.decline: Optional[str] = None  # decline_code of the monthly charge
        self.modify_error: Optional[Exception] = None  # raised by Subscription.modify ...
        self.modify_lands = False  # ... after applying the change
        self.landed_status = 'active'
        self.pause_errors: List[Optional[Exception]] = []  # raised by the next Invoice.modify calls
        self.pause_sees: Optional[Dict[str, Any]] = None  # what the invoice became before the pause landed
        self.void_error: Optional[Exception] = None
        self.read_error: Optional[Exception] = None
        monkeypatch.setattr(stripe.Subscription, 'retrieve', self._retrieve_sub)
        monkeypatch.setattr(stripe.Subscription, 'modify', self._modify_sub)
        monkeypatch.setattr(stripe.Invoice, 'retrieve', self._retrieve_invoice)
        monkeypatch.setattr(stripe.Invoice, 'modify', self._modify_invoice)
        monkeypatch.setattr(stripe.Invoice, 'create_preview', self._preview)
        monkeypatch.setattr(stripe.Invoice, 'void_invoice', self._void)
        monkeypatch.setattr(stripe.Price, 'retrieve', self._price)
        monkeypatch.setattr(stripe.Customer, 'retrieve', self._customer)
        # The move's pause, charge and resume go through monthly_switch.bounded_stripe(): the same fakes.
        bounded = SimpleNamespace(
            invoices=SimpleNamespace(update=lambda invoice_id, params: self._modify_invoice(invoice_id, **params)),
            subscriptions=SimpleNamespace(
                update=lambda sub_id, params, options=None: self._modify_sub(sub_id, **params, **(options or {}))
            ),
        )
        monkeypatch.setattr(ms, 'bounded_stripe', lambda: bounded)
        # The plan record written after a paid move (utils/monthly_switch_plan.py).
        self.stored_plans: List[tuple] = []
        self.store_error: Optional[Exception] = None

        def store_plan(uid, price_id, previous, updated):
            if self.store_error:
                raise self.store_error
            self.stored_plans.append((uid, price_id, updated.get('status')))

        monkeypatch.setattr(plan, 'store', store_plan)

    # --- Stripe fakes ---

    def _retrieve_sub(self, sub_id, **_k):
        self.calls.append(('read_subscription', sub_id))
        if self.read_error:
            raise self.read_error
        return Obj(self.sub)

    def _retrieve_invoice(self, invoice_id, **params):
        self.calls.append(('read_invoice', invoice_id))
        return Obj(self.invoices[invoice_id])

    def _price(self, price_id, **_k):
        self.calls.append(('read_price', price_id))
        return Obj(self.monthly_price)

    def _customer(self, customer_id, **_k):
        self.calls.append(('read_customer', customer_id))
        return Obj(self.customer)

    def _preview(self, **params):
        self.calls.append(('preview', params['subscription_details']))
        return {'currency': 'usd', 'amount_due': self.preview_amount, 'discounts': [], 'total_discount_amounts': []}

    def _modify_invoice(self, invoice_id, **params):
        self.calls.append(
            ('pause' if params['auto_advance'] is False else 'resume', invoice_id, params.get('metadata'))
        )
        if self.pause_errors:
            error = self.pause_errors.pop(0)
            if error:
                raise error
        current = dict(self.invoices[invoice_id])
        if self.pause_sees:
            current.update(self.pause_sees)
        current['auto_advance'] = params['auto_advance']
        if params.get('metadata'):
            current['metadata'] = {**current.get('metadata', {}), **params['metadata']}
        self.invoices[invoice_id] = current
        return Obj(current)

    def _land(self, params):
        item = dict(self.sub['items']['data'][0], price=dict(self.monthly_price))
        self.sub = dict(
            self.sub,
            status=self.landed_status,
            items={'data': [item]},
            metadata={**self.sub['metadata'], **params['metadata']},
            latest_invoice='in_monthly',
        )
        self.invoices['in_monthly'] = {'id': 'in_monthly', 'status': 'paid', 'charge': {'id': 'ch_monthly'}}

    def _modify_sub(self, sub_id, **params):
        self.calls.append(('charge_monthly', params))
        if self.decline:
            raise stripe.error.CardError(
                'Your card was declined.',
                None,
                'card_declined',
                json_body={'error': {'code': 'card_declined', 'decline_code': self.decline}},
            )
        if self.modify_error:
            if self.modify_lands:
                self._land(params)
            raise self.modify_error
        self._land(params)
        return Obj(self.sub)

    def _void(self, invoice_id, **params):
        self.calls.append(('void', invoice_id, params.get('idempotency_key')))
        if self.void_error:
            raise self.void_error
        self.invoices[invoice_id] = dict(self.invoices[invoice_id], status='void')
        return Obj(self.invoices[invoice_id])

    # --- helpers ---

    def writes(self) -> List[str]:
        """Names of the Stripe calls that change something, in order."""
        return [call[0] for call in self.calls if call[0] in ('pause', 'resume', 'charge_monthly', 'void')]

    def fail_attempt(
        self, attempts: int, error: Optional[Dict[str, Any]] = SOFT_ERROR, at: Optional[int] = None
    ) -> Dict[str, Any]:
        """Stripe's automatic attempt number ``attempts`` just failed; returns the event's invoice.

        With ``at``, the time of the failure, Stripe's next attempt is planned two days later.
        """
        self.invoices['in_yearly'] = dict(
            self.invoices['in_yearly'],
            attempt_count=attempts,
            payment_intent={'id': 'pi_1', 'last_payment_error': error, 'latest_charge': f'ch_attempt_{attempts}'},
        )
        if at is not None:
            self.invoices['in_yearly']['next_payment_attempt'] = at + 2 * DAY
        return dict(self.invoices['in_yearly'])

    def customer_try_fails(self) -> Dict[str, Any]:
        """The customer pays the invoice by hand and is declined: a new charge, the same attempt count."""
        current = self.invoices['in_yearly']
        intent = dict(current['payment_intent'], latest_charge='ch_customer_try')
        self.invoices['in_yearly'] = dict(current, payment_intent=intent)
        return dict(self.invoices['in_yearly'])

    def record(self) -> Dict[str, str]:
        return store.record(UID, 'in_yearly')

    def accepted_notice(self, at: int, attempts: int = 4) -> None:
        """A notice planned and accepted by one device at ``at``."""
        fields, why = am.plan_notice(UID, self.sub, self.fail_attempt(attempts), am.Settings(attempts + 1), now=at)
        assert why == 'planned', why
        assert store.accept_notice(UID, 'in_yearly', at, 1, at + push.NOTICE_LEAD_SECONDS)
