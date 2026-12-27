"""Fixtures for scripts/check_prometheus_gmp_keep.py (677ea960cc6, #26329, #25145 class)."""

import contextlib
import io
import re
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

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
            - action: labeldrop
              regex: __tmp_omi_keep
            - action: replace
              sourceLabels: [__name__]
              regex: 'omi_(batch_pipeline_.*|batch_admission_sample_window_total)'
              targetLabel: __tmp_omi_keep
              replacement: '1'
            - action: replace
              sourceLabels: [__name__]
              regex: 'omi_sync_.*'
              targetLabel: __tmp_omi_keep
              replacement: '1'
            - action: keep
              sourceLabels: [__tmp_omi_keep]
              regex: '1'
            - action: labeldrop
              regex: __tmp_omi_keep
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
    def test_all_deployed_keep_scalars_are_literal(self):
        profiles = list((BACKEND_DIR / 'deploy').glob('cloud_run_gmp_*.yaml'))
        self.assertGreaterEqual(len(profiles), 4)
        self.assertEqual([], check.profile_problems(BACKEND_DIR.parent))

    def test_profile_budget_counts_utf8_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / 'backend/deploy/cloud_run_gmp_extra.yaml'
            profile.parent.mkdir(parents=True)
            text = PROFILE + '#é'
            text += 'x' * (29491 - len(text.encode()))
            profile.write_text(text, encoding='utf-8')
            self.assertEqual([], check.profile_problems(root))
            profile.write_text(text + 'x', encoding='utf-8')
            (problem,) = check.profile_problems(root)
            self.assertIn('29492 bytes exceeds 90% budget', problem)

    def test_helper_must_be_cleared_before_and_after_matching(self):
        clear = '        - action: labeldrop\n          regex: __tmp_omi_keep\n'
        for pos in (PROFILE.index(clear), PROFILE.rindex(clear)):
            with self.assertRaisesRegex(ValueError, '__tmp_omi_keep'):
                check.profile_rules(PROFILE[:pos] + PROFILE[pos + len(clear) :])

    def test_only_the_bucket_union_can_set_the_keep_label(self):
        for change in ('replacement: 1', "replacement: '0'", "replacement: '1'\n          separator: ';'"):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'prefix bucket'):
                check.profile_rules(PROFILE.replace("replacement: '1'", change, 1))

    def _assert_rejected_keep(self, scalar):
        self._assert_rejected_profile(
            PROFILE.replace("'omi_(batch_pipeline_.*|batch_admission_sample_window_total)'", scalar)
        )

    def _assert_rejected_profile(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / 'backend/deploy/cloud_run_gmp_extra.yaml'
            profile.parent.mkdir(parents=True)
            profile.write_text(text, encoding='utf-8')
            (problem,) = check.run(root)
            self.assertIn(profile.name, problem)
            self.assertIn('github.com/goccy/go-yaml v1.11.2', problem)

    def test_double_quoted_keep_line_continuation_is_rejected(self):
        self._assert_rejected_keep('"omi_first|\\\n            omi_second"')

    def test_keep_backslash_space_is_rejected(self):
        self._assert_rejected_keep(r"'omi_first|\ omi_second'")

    def test_yaml_escaped_space_is_rejected_before_decoding(self):
        self._assert_rejected_keep(r'"omi_first|\ omi_second"')

    def test_merged_bucket_action_or_regex_cannot_hide_a_continuation(self):
        continued = '"omi_sync_\\\n            .*"'
        bucket = PROFILE.index('        - action: replace', PROFILE.index('        - action: replace') + 1)
        end = PROFILE.index('        - action: keep', bucket)
        for inherited in (False, True):
            with self.subTest(inherited=inherited):
                anchor = "bucket: &bucket {action: replace, sourceLabels: [__name__], targetLabel: __tmp_omi_keep, replacement: '1'"
                rule = '        - <<: *bucket\n'
                if inherited:
                    anchor += ', regex: ' + continued
                else:
                    rule += '          regex: ' + continued + '\n'
                self._assert_rejected_profile(anchor + '}\n' + PROFILE[:bucket] + rule + PROFILE[end:])

    def test_drop_and_labeldrop_regexes_must_be_literal(self):
        self._assert_rejected_profile(
            PROFILE.replace("'omi_batch_pipeline_noisy_seconds_(bucket|sum|count)'", r"'omi_\ noisy'")
        )
        self._assert_rejected_profile(
            PROFILE.replace('regex: __tmp_omi_keep', 'regex: "__tmp_omi_\\\n            keep"', 1)
        )

    def test_plain_conversation_search_is_kept_on_serving_profiles(self):
        for profile in ('sidecar', 'backend_integration', 'backend_sync', 'sync'):
            with self.subTest(profile=profile):
                config = BACKEND_DIR / 'deploy' / f'cloud_run_gmp_{profile}.yaml'
                rules = check.profile_rules(config.read_text(encoding='utf-8'))
                self.assertTrue(check.kept(rules, 'omi_conversation_plain_search_total'))

    def test_transcript_omissions_are_kept_on_serving_profiles(self):
        for profile in ('sidecar', 'backend_integration', 'backend_sync', 'sync'):
            with self.subTest(profile=profile):
                config = BACKEND_DIR / 'deploy' / f'cloud_run_gmp_{profile}.yaml'
                rules = check.profile_rules(config.read_text(encoding='utf-8'))
                self.assertTrue(check.kept(rules, 'omi_journey_transcript_omissions_total'))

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

    def _redundant(self, regex: str) -> list[str]:
        return check.redundant_keep_branches({'sync.yaml': [('keep', re.compile(regex))]})

    def test_finite_alternation_covered_by_wildcard_fails(self):
        # The branch #30536 added next to an existing omi_sync_.*.
        archive = 'sync_archive_(waiting_rows|oldest_seconds|overdue_rows|deleted_total)'
        for regex in (f'omi_(sync_.*|{archive})', f'(process_resident_memory_bytes|omi_({archive}|sync_.*))'):
            self.assertEqual(
                [
                    f"sync.yaml: keep branch 'omi_{archive}' is already covered by 'omi_sync_.*' — "
                    "already covered, don't edit cloud_run_gmp_*.yaml"
                ],
                self._redundant(regex),
            )

    def test_literal_covered_by_wildcard_fails(self):
        problems = self._redundant('omi_(speaker_evidence_confident_owner_total|speaker_evidence_.*)')
        self.assertEqual(1, len(problems), problems)
        self.assertIn("'omi_speaker_evidence_confident_owner_total' is already covered by 'omi_speaker", problems[0])

    def test_duplicate_or_equal_branch_is_reported_once(self):
        for regex in ('omi_(a_total|b_total|a_total)', 'omi_(sync_.*|a_total|sync_.*)', 'omi_a_(x|y)|omi_a_(y|x)'):
            self.assertEqual(1, len(self._redundant(regex)), regex)

    def test_non_redundant_branches_pass(self):
        # Partial overlap, an optional suffix the wildcard misses, a narrower wildcard and an over-cap branch.
        over_cap = '_'.join(['(a|b|c)'] * 4)
        for regex in (
            'omi_(sync_.*|syncer_total|batch_(a|b)_total)',
            'omi_a_.*|omi_[ab]_x',
            'omi_(people_.*|people(_seconds)?)',
            'omi_(sync_.*|sync_archive_.*)',
            f'omi_(z_.*|z_{over_cap})',
        ):
            self.assertEqual([], self._redundant(regex), regex)

    def _run_with_keep(self, relative_path, keep_dirs=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deploy = root / 'backend/deploy'
            file = deploy / relative_path
            file.parent.mkdir(parents=True)
            file.write_text('omi_example_total\n', encoding='utf-8')
            for path in check.SYNC_FAMILY_PROFILES:
                (root / path).write_text(PROFILE, encoding='utf-8')
            if keep_dirs is not None:
                extra = PROFILE.replace('action: drop', f'action: drop\n          keepDirs: {keep_dirs}')
                (deploy / 'cloud_run_gmp_extra.yaml').write_text(extra, encoding='utf-8')
            # This fixture has no metric definitions to compare with the production baseline.
            with patch.object(check, 'findings', return_value=[]):
                return check.run(root)

    def test_orphan_keep_file(self):
        path = 'cloud_run_gmp_sync_family.d/foo.keep'
        for dirs in (None, 'cloud_run_gmp_sync_family.d'):
            with self.subTest(keep_dirs=dirs):
                (problem,) = self._run_with_keep(path, dirs)
                self.assertIn(f'backend/deploy/{path}', problem)
                self.assertIn('no backend/deploy/cloud_run_gmp_*.yaml profile reads this file via keepDirs', problem)

    def test_referenced_keep_file(self):
        self.assertEqual(
            [], self._run_with_keep('cloud_run_gmp_sync_family.d/foo.keep', '[cloud_run_gmp_sync_family.d]')
        )

    def test_loose_keep_file(self):
        (problem,) = self._run_with_keep('orphan.keep')
        self.assertIn('backend/deploy/orphan.keep', problem)

    def test_nested_keep_file_is_not_in_referenced_directory(self):
        (problem,) = self._run_with_keep('nested/sync.d/foo.keep', '[sync.d]')
        self.assertIn('backend/deploy/nested/sync.d/foo.keep', problem)

    def test_check_flag_reports_kept_and_dropped_names(self):
        root = Path(tempfile.mkdtemp())
        for path in check.SYNC_FAMILY_PROFILES:
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(PROFILE, encoding='utf-8')
        out = io.StringIO()
        names = ['omi_sync_foo_total', 'omi_nope_total', 'omi_batch_pipeline_noisy_seconds_sum']
        with contextlib.redirect_stdout(out):
            self.assertEqual(0, check.main(['--root', str(root), '--check', *names]))
        lines = out.getvalue().splitlines()
        self.assertEqual(9, len(lines), lines)
        for path, line in zip(check.SYNC_FAMILY_PROFILES, lines):
            self.assertEqual(f"{path}: omi_sync_foo_total already covered by 'omi_sync_.*' — don't edit", line)
        self.assertTrue(all('omi_nope_total dropped (no keep branch matches)' in line for line in lines[3:6]), lines)
        self.assertTrue(all('noisy_seconds_sum dropped by drop rule' in line for line in lines[6:]), lines)


if __name__ == '__main__':
    unittest.main()
