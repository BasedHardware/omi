"""Count deletion markers that closed an answer because they don't say what became of the words."""

from prometheus_client import Counter

UNCLEAR = Counter(
    'omi_unclear_merge_markers_total',
    'Checks for readers outside the account that a broken or contradicting deletion marker stopped.',
    ('why',),
)
for _why in ('broken', 'two_places', 'circle'):
    UNCLEAR.labels(why=_why)
