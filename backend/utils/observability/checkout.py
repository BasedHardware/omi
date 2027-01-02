"""Bounded checkout observations. No request fields, Stripe IDs or user labels."""

from contextvars import ContextVar
from functools import wraps
from time import monotonic, time
from typing import Any, Callable

from fastapi import HTTPException
from prometheus_client import Counter, Histogram

ATTEMPTS = Counter('omi_subscription_checkout_total', 'Checkout handler results', ['lane', 'outcome'])
DURATION = Histogram(
    'omi_subscription_checkout_seconds',
    'Checkout endpoint handler wall time including price and provider checks',
    ['lane'],
    buckets=(0.1, 0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3, 3.5, 4, 5, 6, 8, 10, 15, 30, 60),
)
UNCERTAIN = Counter('omi_checkout_expiry_unconfirmed_total', 'Previous checkout not confirmed closed', ['lane'])
PAYMENTS = Counter(
    'omi_checkout_completion_total', 'Completed subscription checkout webhooks', ['lane', 'payment', 'receipt']
)
PLAN_CHECKS = Counter(
    'omi_checkout_plan_check_total', 'Later searches for a second plan after a checkout-time failure', ['result']
)
for _result in ('clear', 'duplicate', 'unavailable'):
    PLAN_CHECKS.labels(_result)
_state: ContextVar[dict[str, str] | None] = ContextVar('checkout_observation', default=None)


def request_start() -> float:
    state = _state.get()
    return float(state['started']) if state is not None else time()


def mark(lane: str, outcome: str) -> None:
    state = _state.get()
    if state is not None:
        state.update(lane=lane, outcome=outcome)


def measure(handler: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(handler)
    def measured(*args: Any, **kwargs: Any) -> Any:
        state = {'lane': 'admission', 'outcome': 'error', 'started': str(time())}
        token = _state.set(state)
        started = monotonic()
        try:
            response = handler(*args, **kwargs)
            if state['lane'] == 'admission':
                state['outcome'] = 'refused' if getattr(response, 'status_code', 200) >= 400 else 'existing'
            return response
        except HTTPException as error:
            if error.status_code < 500 and state['outcome'] == 'error':
                state['outcome'] = 'refused'
            raise
        finally:
            _state.reset(token)
            DURATION.labels(state['lane']).observe(monotonic() - started)
            ATTEMPTS.labels(state['lane'], state['outcome']).inc()

    return measured


def completion(event: dict, *, deduplicated: bool) -> None:
    if event.get('type') != 'checkout.session.completed':
        return
    session = event['data']['object']
    meta = session.get('metadata') or {}
    if session.get('mode') != 'subscription' or meta.get('app_id') or not session.get('subscription'):
        return
    lane = meta.get('omi_guard_lane')
    lane = lane if lane in ('qa', 'canary', 'all') else 'legacy'
    amount = session.get('amount_total')
    if session.get('payment_status') == 'paid' and isinstance(amount, int) and amount > 0:
        payment = 'paid'
    elif session.get('payment_status') == 'no_payment_required':
        payment = 'no_charge'
    else:
        return
    PAYMENTS.labels(lane, payment, 'ledger' if deduplicated else 'delivery').inc()
