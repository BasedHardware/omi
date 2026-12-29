"""Closed, zero-initialized billing delivery counters. No account/event labels."""

import logging
import time

from prometheus_client import Counter, Gauge, Histogram

OUTCOMES = (
    'claimed',
    'duplicate',
    'busy',
    'acknowledged',
    'retryable_skip',
    'out_of_order',
    'claim_error',
    'finish_error',
    'handler_error',
    'unprotected',
    'observe_error',
)
LEDGER = Counter('omi_billing_webhook_ledger_total', 'Durable billing delivery ledger outcomes.', ['outcome'])
for outcome in OUTCOMES:
    LEDGER.labels(outcome=outcome)


def record_outcome(outcome: str) -> None:
    if outcome not in OUTCOMES:
        raise ValueError('unknown billing ledger outcome')
    LEDGER.labels(outcome=outcome).inc()


# Guard decisions count attempts, including redeliveries, independently of ledger mode.
BINDING_DECISIONS = Counter(
    'omi_stripe_binding_guard_total',
    'Stripe subscription binding decisions. Retry counts only guard-generated HTTP 503 responses.',
    ['result', 'reason'],
)
BINDING_KEPT = BINDING_DECISIONS.labels(result='kept_active', reason='none')
BINDING_EMPTY = BINDING_DECISIONS.labels(result='retry', reason='empty')
BINDING_UNAVAILABLE = BINDING_DECISIONS.labels(result='retry', reason='unavailable')
BINDING_CHANGED = BINDING_DECISIONS.labels(result='retry', reason='changed')


HANDOVER_OUTCOMES = (
    'disabled',
    'ignored',
    'remembered',
    'adopted',
    'ended',
    'retained',
    'queued',
    'retry',
    'enqueue_error',
    'error',
)
HANDOVER = Counter('omi_stripe_handover_total', 'Stripe handover decisions.', ['source', 'outcome'])
HANDOVER_SECONDS = Histogram(
    'omi_stripe_handover_seconds',
    'Stripe handover decision latency.',
    ['source'],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60),
)
for source in ('webhook', 'task'):
    HANDOVER_SECONDS.labels(source)
    for outcome in HANDOVER_OUTCOMES:
        HANDOVER.labels(source, outcome)


def record_handover(source: str, outcome: str, elapsed: float) -> None:
    if source not in ('webhook', 'task') or outcome not in HANDOVER_OUTCOMES:
        raise ValueError('unknown handover decision')
    HANDOVER.labels(source, outcome).inc()
    HANDOVER_SECONDS.labels(source).observe(elapsed)


HOLD_EVENTS = Counter('omi_stripe_handover_holds_total', 'Committed handover holds and their milestones.', ['outcome'])
HOLD_ALERT = Gauge(
    'omi_stripe_handover_alert_timestamp_seconds',
    'Most recent overdue, lost or unmonitored handover hold.',
    ['reason'],
)
for key in ('started', 'overdue', 'lost', 'recovered'):
    HOLD_EVENTS.labels(key)
for key in ('overdue', 'lost', 'enqueue_error'):
    HOLD_ALERT.labels(key)


def hold_alert(reason: str) -> None:
    if reason not in ('overdue', 'lost', 'enqueue_error'):
        raise ValueError('unknown handover alert')
    HOLD_ALERT.labels(reason).set(time.time())
    logging.getLogger(__name__).error('stripe_handover_hold reason=%s', reason)


def hold_committed(before: dict | None, after: dict | None, *, paid: bool) -> None:
    """Count only transitions won by the transaction, never provider or Firestore attempts."""
    old, new = (before or {}).get('hold') or {}, (after or {}).get('hold') or {}
    if not old:
        if new:
            HOLD_EVENTS.labels('started').inc()
        return
    if old.get('lost'):
        return
    if new.get('lost') or (not new and (not paid or old['until'] <= time.time())):
        HOLD_EVENTS.labels('lost').inc()
        hold_alert('lost')
    elif not new:
        HOLD_EVENTS.labels('recovered').inc()
    elif new.get('alerted') and not old.get('alerted'):
        HOLD_EVENTS.labels('overdue').inc()
        hold_alert('overdue')
