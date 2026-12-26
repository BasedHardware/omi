"""Fixtures for scripts/check_prometheus_gmp_keep.py (677ea960cc6, #26329, #25145 class)."""

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from scripts import check_prometheus_gmp_keep as check  # noqa: E402

PROFILE = textwrap.dedent("""
    apiVersion: monitoring.googleapis.com/v1beta
    kind: RunMonitoring
    spec:
      endpoints:
        - port: 9090
          metricRelabeling:
            - action: keep
              sourceLabels:
                - __name__
              regex: 'omi_(batch_pipeline_.*|sync_.*|batch_admission_sample_window_total)'
            - action: drop
              sourceLabels: [__name__]
              regex: 'omi_batch_pipeline_noisy_seconds_(bucket|sum|count)'
    """)
# Pre-fix tree f3bd102d065: the vocabulary counter sat outside the integration keep regex.
PRE_FIX_VOCABULARY = """
from prometheus_client import Counter
VOCABULARY = Counter('omi_batch_admission_vocabulary_total', 'Phrase-boost vocabularies', ['outcome'])
"""
FIXED_VOCABULARY = PRE_FIX_VOCABULARY.replace('omi_batch_admission_', 'omi_batch_pipeline_admission_')
PATH = 'backend/utils/batch_pipeline/admission_vocabulary.py'


def _profiles():
    return {'cloud_run_gmp_backend_integration.yaml': check.profile_rules(PROFILE)}


def _metrics(source: str):
    found, unresolved = check.metrics(textwrap.dedent(source), PATH, BACKEND_DIR.parent)
    return found, unresolved


class PrometheusGmpKeepTest(unittest.TestCase):
    def test_pre_fix_vocabulary_counter_fails(self):
        found, unresolved = _metrics(PRE_FIX_VOCABULARY)
        self.assertEqual([], unresolved)
        problems = check.findings(found, _profiles(), baseline=frozenset())
        self.assertEqual(1, len(problems), problems)
        self.assertIn("Counter 'omi_batch_admission_vocabulary_total' is dropped by every sync-family", problems[0])

    def test_fixed_vocabulary_counter_passes(self):
        found, _ = _metrics(FIXED_VOCABULARY)
        self.assertEqual([], check.findings(found, _profiles(), baseline=frozenset()))

    def test_drop_rule_after_keep_drops_histogram_series(self):
        found, _ = _metrics(
            "from prometheus_client import Histogram\nH = Histogram('omi_batch_pipeline_noisy_seconds', 'd')\n"
        )
        problems = check.findings(found, _profiles(), baseline=frozenset())
        self.assertEqual(1, len(problems), problems)

    def test_counter_total_suffix_and_gauge_names(self):
        rules = check.profile_rules(PROFILE)
        self.assertEqual(('omi_sync_x_total',), check.Metric(PATH, 1, 'Counter', 'omi_sync_x').series())
        self.assertTrue(check.kept(rules, 'omi_sync_x_total'))
        self.assertFalse(check.kept(rules, 'sync_x_total'))

    def test_folds_prefixes_fstrings_wrappers_and_aliases(self):
        source = """
        from prometheus_client import Counter as Metric, Gauge
        from collections import Counter
        PREFIX = 'omi_batch_pipeline_overlap'

        def _counter(name, doc):
            return Metric(name, doc)

        class Observer:
            def __init__(self):
                prefix = 'omi_sync_packing_'
                self.a = Metric(prefix + 'samples_total', 'd')
                self.b = Gauge(f'{PREFIX}_register', 'd')

                def gauge(suffix):
                    return Gauge('omi_sync_seal_' + suffix, 'd')

                self.c = gauge('backlog')

        WRAPPED = _counter('omi_sync_wrapped_total', 'd')
        NOT_A_METRIC = Counter('x' for _ in ())
        """
        found, unresolved = _metrics(source)
        self.assertEqual([], unresolved)
        self.assertEqual(
            sorted(
                [
                    'omi_sync_packing_samples_total',
                    'omi_batch_pipeline_overlap_register',
                    'omi_sync_seal_backlog',
                    'omi_sync_wrapped_total',
                ]
            ),
            sorted(metric.name for metric in found),
        )

    def test_unresolvable_name_is_reported(self):
        source = (
            "from prometheus_client import Counter\n"
            "def make(n):\n    return Counter(n.upper(), 'd')\n"
            "A = make('omi_sync_a')\n"
            "B = Counter(name_for('b'), 'd')\n"
        )
        _, unresolved = _metrics(source)
        self.assertEqual(2, len(unresolved), unresolved)
        self.assertTrue(any(':4: Counter name cannot be resolved' in line for line in unresolved), unresolved)

    def test_baseline_entry_that_is_now_kept_is_stale(self):
        found, _ = _metrics(FIXED_VOCABULARY)
        problems = check.findings(
            found, _profiles(), baseline=frozenset({'omi_batch_pipeline_admission_vocabulary_total'})
        )
        self.assertEqual(1, len(problems), problems)
        self.assertIn('is now kept; remove it', problems[0])

    def test_subclasses_metric_families_loops_and_factory_classes(self):
        # Panel F2 shapes from utils/batch_pipeline/metrics.py, fresh_guard.py and
        # utils/lifecycle_metrics.PhaseMetrics: none may be skipped.
        root = Path(tempfile.mkdtemp())
        (root / 'backend/utils').mkdir(parents=True)
        (root / 'backend/utils/phase.py').write_text(
            textwrap.dedent("""
                from prometheus_client import Gauge

                class PhaseMetrics:
                    def __init__(self, prefix, labels, *, gauge_factory=Gauge):
                        self.count = gauge_factory(prefix + '_count', 'd', labels)
                        self.observed = gauge_factory(prefix + '_observed_at_seconds', 'd')
                """),
            encoding='utf-8',
        )
        source = """
        from prometheus_client import Gauge
        from prometheus_client.core import GaugeMetricFamily
        from utils.phase import PhaseMetrics

        PREFIX = 'omi_sync_fresh_'
        METRICS = {'ratio': 'd', 'age_seconds': 'd'}

        class _FreshGauge(Gauge):
            pass

        class Collector:
            def describe(self):
                for name, text in METRICS.items():
                    yield GaugeMetricFamily(PREFIX + name, text)

            def collect(self):
                values = {'age_seconds': 1}
                values['ratio'] = 0.5
                values.update(extra_total=2)
                for name, value in values.items():
                    yield GaugeMetricFamily(PREFIX + name, 'd', value=value)

        SUB = _FreshGauge('omi_sync_sub', 'd')
        LIVE = tuple(_FreshGauge(f'omi_sync_live_{suffix}', text) for suffix, text in (('units', 'd'), ('age', 'd')))
        PHASE = PhaseMetrics('omi_sync_phase', ['state'])
        """
        found, unresolved = check.metrics(textwrap.dedent(source), PATH, root)
        self.assertEqual([], unresolved)
        self.assertEqual(
            {
                'omi_sync_fresh_ratio',
                'omi_sync_fresh_age_seconds',
                'omi_sync_fresh_extra_total',
                'omi_sync_sub',
                'omi_sync_live_units',
                'omi_sync_live_age',
                'omi_sync_phase_count',
                'omi_sync_phase_observed_at_seconds',
            },
            {metric.name for metric in found},
        )
        self.assertEqual({'Gauge'}, {metric.kind for metric in found})


if __name__ == '__main__':
    unittest.main()
