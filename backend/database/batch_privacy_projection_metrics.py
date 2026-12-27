"""Shared Prometheus registration for projection shadow comparisons."""

from prometheus_client import Counter

SHADOW = Counter(
    'omi_batch_pipeline_tokenless_shadow_total',
    'Tokenless versus live authority',
    ['site', 'outcome'],
)
