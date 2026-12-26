from datetime import datetime, timezone
import unittest

from scripts.listen_canary_preflight import summarize, window_counts


def sample(minute, count):
    start = datetime(2026, 11, 29, tzinfo=timezone.utc).timestamp()
    return [int(start + minute * 60), str(count)]


def payload(points):
    return {'status': 'success', 'data': {'resultType': 'matrix', 'result': [{'metric': {}, 'values': points}]}}


class TestListenCanaryPreflight(unittest.TestCase):
    def test_summary_pools_all_aligned_windows(self):
        points = [sample(13 * 60, 2500), sample(13 * 60 + 30, 11_000)]
        start, end = points[0][0], points[-1][0]
        counts = window_counts(payload(points), start, end, 1800)
        summary = summarize({}, counts, start, end, 1800)
        self.assertEqual(summary['nominal_candidate_median'], 675)

    def test_missing_windows_are_reported_and_cannot_support_precision_estimate(self):
        points = [sample(13 * 60, 100), sample(14 * 60, 200)]
        start, end = points[0][0], points[-1][0]
        counts = window_counts(payload(points), start, end, 1800)
        summary = summarize({}, counts, start, end, 1800)
        self.assertEqual(summary['expected_windows'], 3)
        self.assertEqual(summary['denominator_windows'], 2)
        self.assertEqual(summary['numerator_windows'], 0)
        self.assertIsNone(summary['paired_failure_rate'])
        self.assertIsNone(summary['precision_diagnostic'])

    def test_precision_uses_the_pooled_rate_and_unequal_split(self):
        start = sample(12 * 60 + 30, 0)[0]
        end = start + 3600
        total = {start: 100, start + 1800: 100, end: 200}
        bad = {start: 10, start + 1800: 14, end: 24}
        result = summarize(bad, total, start, end, 1800)['precision_diagnostic']
        self.assertAlmostEqual(result['window_p99_above_pooled_rate'], 0.02)
        self.assertAlmostEqual(result['best_99pct_half_width_at_nominal_split'], 0.178, places=3)
        self.assertEqual(result['equal_per_arm_floor_for_delta'], 2858)
