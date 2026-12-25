"""Historical series retain their finite boundaries when their measurable tail grows."""

from prometheus_client import CollectorRegistry

from utils.batch_pipeline.capture_latency import CAPTURE_TO_TEXT
from utils.batch_pipeline.metrics import QueueMetrics
from utils.conversations.summary_delivery import CLOSED_LATENCY, LATENCY
from utils.sync.capture_end import _seal_to_accept


def test_stage_histograms_keep_original_buckets_and_measure_long_waits():
    day = 86400
    cases = (
        (CAPTURE_TO_TEXT, (5, 10, 20, 30, 60, 120, 300, 600, 1800, 3600, 21600, day), 30),
        (CLOSED_LATENCY, (30, 60, 120, 180, 300, 600, 1800, 3600, 14400), 7),
        (LATENCY, (30, 60, 120, 300, 600, 1800, 3600, 14400, 43200), 7),
        (
            _seal_to_accept(),
            (5, 10, 30, 60, 120, 300, 600, 1800, 3600, 7200, 14400, 21600, 43200, day, 3 * day, 7 * day),
            60,
        ),
        (QueueMetrics(CollectorRegistry()).owner_wait, (1, 10, 30, 60, 300, 3600, 43200, day, 7 * day), 60),
    )
    for histogram, original, days in cases:
        assert tuple(histogram._upper_bounds[: len(original)]) == original
        assert histogram._upper_bounds[-2:] == [days * day, float('inf')]
