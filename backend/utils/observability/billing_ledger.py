"""Closed, zero-initialized billing delivery counters. No account/event labels."""

from prometheus_client import Counter, Histogram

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
