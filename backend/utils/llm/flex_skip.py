"""One counter for every Standard dispatch on a Flex-eligible lane, by the reason Flex did not serve it.

The backend counts a call it sends without a Flex budget. The gateway counts a call that arrived with
a budget and still went to Standard. A call is never counted by both, so the series sum across services.
"""

from prometheus_client import Counter

from utils.observability.reasons import FlexSkipReason, ReasonFamily, reason_label

LANES = frozenset(
    {
        'omi:auto:memory-l1',
        'omi:auto:memories',
        'omi:auto:memory-l2',
        'omi:auto:conv-structure',
        'omi:auto:conv-action-items',
        'omi:auto:conv-app-result',
        'omi:auto:conversation-v3-outline',
        'omi:auto:conversation-v3-summary',
    }
)
SKIPS = Counter(
    'omi_flex_skip_total',
    'Standard dispatches on Flex-eligible lanes by the reason Flex did not serve them',
    ['lane_id', 'reason'],
)


def record(lane_id: str, reason: FlexSkipReason) -> None:
    if lane_id in LANES:
        SKIPS.labels(lane_id=lane_id, reason=reason_label(ReasonFamily.FLEX_SKIP, reason, FlexSkipReason)).inc()


def record_feature(feature: str, reason: FlexSkipReason) -> None:
    record('omi:auto:' + feature.replace('_', '-'), reason)
