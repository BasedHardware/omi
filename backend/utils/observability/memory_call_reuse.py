"""Count omitted model invocations, irrespective of subsequent persistence."""

from prometheus_client import Counter

SKIPPED = Counter(
    'omi_memory_model_calls_skipped_total',
    'Memory model invocations avoided by reuse, before provider retries.',
    ['lane', 'reason'],
)
