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

SCHEDULE_DECISIONS = Counter(
    'omi_stripe_schedule_guard_total',
    'Stripe schedule deliveries skipped to protect the current subscription.',
    ['result'],
)
SCHEDULE_KEPT = SCHEDULE_DECISIONS.labels(result='kept_active_schedule')
SCHEDULE_MISMATCH = SCHEDULE_DECISIONS.labels(result='schedule_mismatch')


def record_outcome(outcome: str) -> None:
    if outcome not in OUTCOMES:
        raise ValueError('unknown billing ledger outcome')
    LEDGER.labels(outcome=outcome).inc()
