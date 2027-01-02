"""Count AI profile synthesis outcomes without account or source labels."""

from prometheus_client import Counter

SOURCE_FENCE_RETRY_EXHAUSTED = Counter(
    'omi_ai_profile_source_fence_retry_exhausted_total',
    'Independent AI profile refreshes that exhausted the source-fence retry budget.',
)

INSUFFICIENT_CREDITS = Counter(
    'omi_ai_profile_synthesis_insufficient_credits_total',
    'AI user profile model calls refused because the provider allowance could not fund the bounded request.',
)
