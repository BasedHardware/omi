"""Closed, zero-initialized billing delivery counters. No account/event labels."""

from prometheus_client import Counter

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

PLAN_EVENT_DEFERRED = Counter(
    'omi_stripe_plan_event_deferred_total',
    'Stripe deliveries postponed with HTTP 503 until plan identity is known. Includes retries.',
)
