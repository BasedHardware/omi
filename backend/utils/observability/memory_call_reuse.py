"""Aggregate reuse checks before provider retries or persistence."""

from utils.observability import memory_receipts
from prometheus_client import Counter

SKIPPED = Counter(
    'omi_memory_model_calls_skipped_total',
    'Memory model invocations avoided by reuse, before provider retries.',
    ['lane', 'reason'],
)
DECISIONS = Counter(
    'omi_memory_model_reuse_decisions_total',
    'One outcome per voice checkpoint check, profile merge decision or reached L2 split half.',
    ['lane', 'outcome'],
)

# A labelled Counter exports no samples until its first labels() call. Seed
# the fixed series so even an idle worker can distinguish zero from absent.
_SKIPS = {
    'memory-l1': SKIPPED.labels('memory-l1', 'translations_added'),
    'memories': SKIPPED.labels('memories', 'identical_profile'),
    'memory-l2': SKIPPED.labels('memory-l2', 'validated_partition'),
}
_OUTCOMES = {
    'memory-l1': ('no_checkpoint', 'exact_checkpoint', 'no_translation', 'input_changed', 'compatible_reuse'),
    'memories': ('no_history', 'edited_or_multiple', 'different_profile', 'ineligible_format'),
    'memory-l2': ('capacity', 'schema', 'json', 'empty'),
}
for _lane, _outcomes in _OUTCOMES.items():
    for _outcome in (*_outcomes, 'disabled', 'reused'):
        DECISIONS.labels(_lane, _outcome)


def record(lane: str, outcome: str) -> None:
    memory_receipts.decision(lane, outcome)
    DECISIONS.labels(lane, outcome).inc()
    if outcome in ('reused', 'compatible_reuse'):
        _SKIPS[lane].inc()
