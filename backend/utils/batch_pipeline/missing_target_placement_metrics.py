"""The missing-target placement counter, on its own so the title step can count without the placement module."""

from prometheus_client import Counter

PLACEMENTS = Counter(
    'omi_batch_pipeline_missing_target_placement_total',
    'Held or holding units whose never-persisted live target was dropped for recorded-time placement',
    ['path', 'outcome'],
)
