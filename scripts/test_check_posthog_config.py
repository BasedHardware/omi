#!/usr/bin/env python3
"""Fixture tests for scripts/check_posthog_config.py (stdlib unittest)."""
import contextlib
from copy import deepcopy
import datetime as dt
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_posthog_config as check  # noqa: E402

TODAY = dt.date(2026, 11, 23)
WAIVER = {'by': 'David Zhang', 'date': '2026-11-23', 'reason': 'until collector alerts replace PostHog', 'expires': '2026-12-07'}


def passing():
    return {
        'project_id': 1,
        'budget': {
            'monthly_usd': 700,
            'days_per_month': 30,
            'tiers': {
                'events': [[1000000, 0], [2000000, 0.00005], [None, 0.0000343]],
                'identified_events': [[1000000, 0], [2000000, 0.000198], [None, 0.0000697]],
                'feature_flag_requests': [[1000000, 0], [2000000, 0.0001], [None, 0.000045]],
            },
            'warehouse_usd_per_row': 0.0000059,
        },
        'feature_flags': {'measured_requests_per_day': 0},
        'functions': [
            {'id': 'keep', 'name': 'Keep-list', 'execution_order': 5, 'enabled': True, 'kind': 'keep_list', 'pct': 2,
             'events': ['Memory Created', 'Capture Wedge Detected']},
            {'id': 'wedge', 'name': 'Wedge 10%', 'execution_order': 9, 'enabled': True, 'kind': 'sample', 'pct': 10, 'randomSampling': False,
             'events': ['Capture Wedge Detected']},
            {'id': 'drop', 'name': 'Drop', 'execution_order': 7, 'enabled': True, 'kind': 'drop', 'pct': 0, 'randomSampling': False,
             'events': ['wal_transcript_coverage']},
            {'id': 'geo', 'name': 'GeoIP', 'execution_order': 1, 'enabled': True, 'kind': 'unmanaged'},
        ],
        'warehouse': {'schemas': [
            {'source_id': 's', 'schema_id': 'raw', 'name': 'raw', 'should_sync': False, 'sync_type': 'full_refresh',
             'est_rows_per_run': 31000000, 'runs_per_month': 4.3, 'reader': ['x']},
        ]},
        'events': {
            'Memory Created': {'est_events_per_day': 1000, 'identified': True, 'purpose': 'product', 'reader': ['ins1']},
            'Capture Wedge Detected': {'est_events_per_day': 20000, 'identified': True, 'purpose': 'debug',
                                       'reader': ['grafana:device-signals'], 'waiver': dict(WAIVER)},
            'Device Connected': {'est_events_per_day': 40000, 'identified': True},
        },
    }


def errors(doc, today=TODAY):
    return check.validate(doc, today)


class CheckPostHogConfig(unittest.TestCase):
    def assertOneError(self, doc, fragment, today=TODAY):
        found = errors(doc, today)
        self.assertEqual(len(found), 1, found)
        self.assertIn(fragment, found[0])

    def test_passing_fixture(self):
        self.assertEqual(errors(passing()), [])

    def test_repository_config_uses_standing_ceiling_after_old_expiry(self):
        doc = json.loads((check.ROOT / check.SOURCE).read_text())
        self.assertEqual(doc['budget']['monthly_usd'], 700)
        self.assertEqual(doc['budget']['target_monthly_usd'], 500)
        self.assertNotIn('waiver', doc['budget'])
        for day in (dt.date(2026, 12, 7), dt.date(2027, 2, 1)):
            self.assertEqual(errors(doc, today=day), [])
        # Desired state: the raw MCP stream is off; the MCP Daily Activity rollup replaces it.
        self.assertEqual(check.effective(doc, 'MCP Tool Use Succeeded')[0], 0)
        self.assertEqual(check.effective(doc, 'MCP Daily Activity')[0], 100)

    def test_diagnostic_screen_counts_have_full_coverage(self):
        doc = json.loads((check.ROOT / check.SOURCE).read_text())
        self.assertEqual(check.effective(doc, 'Diagnostics Opened')[0], 100)

    def test_onboarding_store_funnel_has_full_coverage(self):
        doc = json.loads((check.ROOT / check.SOURCE).read_text())
        reader = 'contracts/analytics/consumers/onboarding-activation-funnel.sql'
        query = (check.ROOT / reader).read_text()
        for name in ('Onboarding Waiting Room', 'Onboarding Device Choice', 'Onboarding Order Shown', 'Omi Shop Opened'):
            with self.subTest(event=name):
                self.assertEqual(check.effective(doc, name)[0], 100)
                self.assertIn(reader, doc['events'][name]['reader'])
                self.assertIn(f"'{name}'", query)

    def test_home_discovery_actions_have_the_same_coverage_as_assignment(self):
        doc = json.loads((check.ROOT / check.SOURCE).read_text())
        self.assertEqual(check.effective(doc, '$feature_flag_called')[0], 100)
        for card in ('Agent', 'Mac', 'Tasks'):
            for action in ('Shown', 'Tapped', 'Dismissed'):
                name = f'Home {card} Card {action}'
                with self.subTest(event=name):
                    self.assertEqual(check.effective(doc, name)[0], 100)

    def test_managed_sampler_declares_boolean_enablement(self):
        doc = passing()
        del doc['functions'][1]['enabled']
        self.assertOneError(doc, 'wedge: enabled must be a boolean')

    def test_sample_function_declares_a_boolean_mode(self):
        doc = passing()
        doc['functions'][1]['randomSampling'] = 'false'
        self.assertOneError(doc, 'wedge: randomSampling must be a boolean')

    def test_private_count_must_be_a_group_average(self):
        doc = passing()
        doc['measured'] = {'private_counts': {'averages': [100, 5000]}}
        doc['events']['Memory Created']['est_events_per_day'] = 100
        self.assertEqual(errors(doc), [])  # Device Connected keeps its own technical count
        doc['events']['Memory Created']['est_events_per_day'] = 1000
        self.assertOneError(doc, 'Memory Created: est_events_per_day would publish a company metric')
        doc['events']['Memory Created']['est_events_per_day'] = 5000
        doc['events']['Billing Subscription Started'] = {'est_events_per_day': 7, 'identified': True}
        self.assertOneError(doc, 'use the group average 100, or 5000')

    def test_negative_estimate(self):
        doc = passing()
        doc['events']['Device Connected']['est_events_per_day'] = -40000
        self.assertOneError(doc, 'Device Connected: est_events_per_day must be a non-negative integer')
        doc = passing()
        doc['events']['Device Connected']['est_events_per_day'] = True
        self.assertOneError(doc, 'Device Connected: est_events_per_day must be a non-negative integer')

    def test_kept_event_without_estimate(self):
        doc = passing()
        del doc['events']['Memory Created']['est_events_per_day']
        self.assertOneError(doc, 'without a measured est_events_per_day')

    def test_new_keep_list_event_without_entry(self):
        doc = passing()
        doc['functions'][0]['events'].append('Brand New Event')
        self.assertOneError(doc, 'Brand New Event: kept at 100% without a measured est_events_per_day')

    def test_new_active_event_without_config_row_fails_even_when_config_is_unchanged(self):
        doc = passing()
        old_event = {'wire_name': 'Legacy Event', 'status': 'active'}
        prior_registry = {'events': [old_event]}
        registry = {'events': [
            old_event,
            {'wire_name': 'Retired Event', 'status': 'deprecated'},
            {'wire_name': 'Memory Created', 'status': 'active'},
            {'wire_name': 'Brand New Event', 'status': 'active'},
        ]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / check.SOURCE
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(doc))
            (root / check.EVENT_REGISTRY).write_text(json.dumps(registry))
            with (patch.object(check, 'ROOT', root),
                  patch.object(check, 'merge_base', return_value='base'),
                  patch.object(check, 'base_doc', side_effect=[doc, prior_registry]),
                  contextlib.redirect_stdout(io.StringIO())):
                found = check.run(path, 'base', TODAY)
        self.assertEqual(found, [f'Brand New Event: active typed event needs an events row in {check.SOURCE}'])

    def test_kept_event_without_reader(self):
        doc = passing()
        del doc['events']['Memory Created']['reader']
        self.assertOneError(doc, 'kept at 100% with no reader')

    def test_protected_event_coverage_across_all_sampling_stages(self):
        prior = passing()
        name = 'Memory Created'
        prior['events'][name]['preserve_coverage'] = True
        sampled = deepcopy(prior)
        sampled['functions'][0]['events'].remove(name)
        self.assertIn('100% to 2%', check.protected_coverage_errors(prior, sampled)[0])
        self.assertEqual(check.protected_coverage_errors(sampled, prior), [])
        dropped = deepcopy(prior)
        dropped['functions'][2]['events'].append(name)
        self.assertIn('100% to 0%', check.protected_coverage_errors(prior, dropped)[0])
        self.assertIn('2% to 0%', check.protected_coverage_errors(sampled, dropped)[0])

    def test_removing_protection_or_the_event_row_is_reported(self):
        prior = passing()
        name = 'Memory Created'
        prior['events'][name]['preserve_coverage'] = True
        doc = deepcopy(prior)
        del doc['events'][name]['preserve_coverage']
        self.assertIn('preserve_coverage was removed', check.protected_coverage_errors(prior, doc)[0])
        del doc['events'][name]
        self.assertIn('preserve_coverage was removed', check.protected_coverage_errors(prior, doc)[0])

    def test_debug_purpose_above_ceiling_without_waiver(self):
        doc = passing()
        del doc['events']['Capture Wedge Detected']['waiver']
        self.assertOneError(doc, 'debug event kept at 10%')

    def run_on_pr(self, doc, changed, today=TODAY, hog=None):
        """check.run against doc as its own merge base, on a PR that changed `changed`."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / check.SOURCE
            path.parent.mkdir(parents=True)
            if hog is not None:
                (root / 'keep.hog').write_text(hog)
            path.write_text(json.dumps(doc))
            (root / check.EVENT_REGISTRY).write_text(json.dumps({'events': []}))
            out = io.StringIO()
            with (patch.object(check, 'ROOT', root),
                  patch.object(check, 'merge_base', return_value='base'),
                  patch.object(check, 'base_doc', side_effect=[deepcopy(doc), {'events': []}]),
                  patch.object(check, 'changed_paths', return_value=changed),
                  patch.object(check, 'hog_source_errors', side_effect=lambda d, p, h=check.hog_source_errors: h(d, p, root=root)),
                  contextlib.redirect_stdout(out)):
                found = check.run(path, 'base', today)
        return found, out.getvalue()

    def test_expired_waiver_fails_only_posthog_owned_prs(self):
        doc = passing()
        expired = dt.date(2026, 12, 8)
        self.assertEqual(errors(doc, today=expired), [])
        found, out = self.run_on_pr(doc, ['app/lib/main.dart'], today=expired)
        self.assertEqual(found, [])
        self.assertIn('warning: Capture Wedge Detected: waiver signed by David Zhang expired 2026-12-07', out)
        for owned in (check.SOURCE, 'contracts/analytics/posthog/keep-list.hog',
                      'scripts/check_posthog_config.py', 'scripts/posthog/apply.py'):
            found, _ = self.run_on_pr(doc, ['app/lib/main.dart', owned], today=expired)
            self.assertEqual(len(found), 1, owned)
            self.assertIn('Capture Wedge Detected: waiver signed by David Zhang expired', found[0])
        found, _ = self.run_on_pr(doc, None, today=expired)
        self.assertEqual(len(found), 1)

    def test_unexpired_or_missing_waiver_is_unaffected_by_paths(self):
        doc = passing()
        self.assertEqual(self.run_on_pr(doc, ['app/lib/main.dart'])[0], [])
        del doc['events']['Capture Wedge Detected']['waiver']
        found, _ = self.run_on_pr(doc, ['app/lib/main.dart'])
        self.assertEqual(len(found), 1)
        self.assertIn('debug event kept at 10%', found[0])

    def test_budget_sdk_capture_and_hog_digest_fail_every_pr(self):
        unrelated = ['app/lib/main.dart']
        doc = passing()
        doc['events']['Memory Created']['est_events_per_day'] = 2_000_000
        found, _ = self.run_on_pr(doc, unrelated)
        self.assertEqual(len(found), 1)
        self.assertIn('exceeds budget.monthly_usd $700', found[0])
        with patch.object(check, 'raw_capture_errors', return_value=['app/lib/x.dart:1: call PostHog through the approved adapter']):
            found, _ = self.run_on_pr(passing(), unrelated)
        self.assertEqual(found, ['app/lib/x.dart:1: call PostHog through the approved adapter'])
        doc = passing()
        doc['functions'][1].update(hog_file='keep.hog', hog_sha256='0' * 64, hog_cost_basis='measured')
        found, _ = self.run_on_pr(doc, unrelated, hog="(acc / maxAcc) <= (inputs.percentage / 100)\n"
                                                      "tagged.properties['omi_sample_pct'] := inputs.percentage\n")
        self.assertTrue(any('hog_sha256 differs' in f for f in found), found)

    def test_waiver_not_signed_by_david(self):
        doc = passing()
        doc['events']['Capture Wedge Detected']['waiver']['by'] = 'An Agent'
        self.assertOneError(doc, 'signed by David Zhang')

    def test_debug_named_product_event(self):
        doc = passing()
        doc['functions'][0]['events'].append('Phone Battery Sample')
        doc['events']['Phone Battery Sample'] = {'est_events_per_day': 9000, 'identified': True, 'purpose': 'product', 'reader': ['route.ts']}
        self.assertOneError(doc, 'Phone Battery Sample: debug-named event kept at 100%')

    def test_debug_event_at_two_percent_is_allowed(self):
        doc = passing()
        doc['functions'][1]['pct'] = 2
        del doc['events']['Capture Wedge Detected']['waiver']
        self.assertEqual(errors(doc), [])

    def test_debug_name_tokens(self):
        for name in ('Recording Upload Failed', 'authenticated_request_401', 'fallback_triggered',
                     'Mobile Device Health Daily', 'Phone Battery Sample', 'wal_transcript_coverage'):
            self.assertTrue(check.debug_name(name), name)
        for name in ('Daily Summary Detail Viewed', 'Memory Created', 'Diagnostics Opened', 'Sample Rate Changed'):
            self.assertFalse(check.debug_name(name), name)

    def test_budget_exceeded(self):
        doc = passing()
        doc['events']['Memory Created']['est_events_per_day'] = 2_000_000
        self.assertOneError(doc, 'exceeds budget.monthly_usd $700')

    def test_budget_boundary_is_inclusive_and_independent_of_date(self):
        doc = passing()
        doc['events']['Capture Wedge Detected']['waiver']['expires'] = '2027-03-31'
        later = dt.date(2027, 2, 1)
        with patch.object(check, 'estimate', return_value={'total': 700}):
            self.assertEqual(errors(doc), [])
            self.assertEqual(errors(doc, today=later), [])
        with patch.object(check, 'estimate', return_value={'total': 700.01}):
            self.assertOneError(doc, 'estimated $700.01/mo exceeds budget.monthly_usd $700', today=later)

    def test_planned_savings_are_priced_separately(self):
        doc = passing()
        doc['events']['Memory Created']['est_events_per_day'] = 400_000
        doc['feature_flags']['measured_requests_per_day'] = 100_000
        doc['budget']['planned'] = [{'id': 'p', 'saving': {'events_per_day': {'Memory Created': 300_000},
                                                            'feature_flag_requests': 'all'}}]
        now, later = check.estimate(doc), check.estimate(doc, with_planned=True)
        self.assertAlmostEqual(later['events_per_month'], now['events_per_month'] - 9_000_000)
        self.assertEqual(later['flags'], 0)
        self.assertGreater(now['flags'], 0)
        self.assertIn('exceeds budget.monthly_usd', errors(doc)[0])

    def test_flags_are_priced_from_the_measured_daily_rate(self):
        doc = passing()
        doc['feature_flags']['measured_requests_per_day'] = 100_000  # 3M/month: 1M free, 1M at $0.0001, 1M at $0.000045
        cost = check.estimate(doc)
        self.assertAlmostEqual(cost['flags'], 145.0)
        self.assertEqual(cost['flag_requests_per_month'], 3_000_000)
        self.assertEqual(check.estimate(doc, flags_per_day=0)['flags'], 0)

    def test_flag_measurement_is_required(self):
        for bad in (None, -1, 1.5, True):
            doc = passing()
            doc['feature_flags']['measured_requests_per_day'] = bad
            self.assertTrue(any('feature_flags.measured_requests_per_day' in e for e in errors(doc)), bad)

    def test_warehouse_sync_frequency_is_known_and_priced(self):
        doc = passing()
        schema = doc['warehouse']['schemas'][0]
        schema.update(should_sync=True, est_rows_per_run=35605, sync_frequency='7day', runs_per_month=4.3)
        self.assertEqual(errors(doc), [])
        weekly = check.estimate(doc)['warehouse_rows_per_month']
        schema.update(sync_frequency='24hour', runs_per_month=30)
        self.assertEqual(errors(doc), [])
        self.assertAlmostEqual(check.estimate(doc)['warehouse_rows_per_month'] - weekly, 35605 * 25.7, places=0)
        schema['runs_per_month'] = 4.3
        self.assertOneError(doc, 'runs_per_month must be 30 for sync_frequency 24hour')
        schema.update(sync_frequency='weekly')
        self.assertOneError(doc, "sync_frequency 'weekly' is not one of")

    def test_warehouse_full_refresh_over_one_million_rows(self):
        doc = passing()
        doc['warehouse']['schemas'][0]['should_sync'] = True
        doc['budget']['monthly_usd'] = 100000
        self.assertOneError(doc, 'full_refresh re-bills 31,000,000 rows')

    def test_later_stage_must_not_loosen_tag(self):
        doc = passing()
        doc['functions'].append({'id': 'uploads', 'name': 'Uploads 0.5%', 'execution_order': 3, 'enabled': True,
                                 'kind': 'sample', 'pct': 0.5, 'randomSampling': False, 'events': ['Recording Upload Started']})
        doc['events']['Recording Upload Started'] = {'est_events_per_day': 1000, 'identified': True}
        self.assertOneError(doc, 'omi_sample_pct would read 2 but the event is kept at 0.5%')

    def test_tiered_estimate(self):
        tiers = passing()['budget']['tiers']['events']
        self.assertEqual(check.tiered(900_000, tiers), 0)
        self.assertAlmostEqual(check.tiered(3_000_000, tiers), 50 + 34.3)
        doc = passing()
        cost = check.estimate(doc)
        # 1000 + 20000 * 10% + 40000 * 2% = 3800/day = 114k/month, inside the free tier.
        self.assertAlmostEqual(cost['events_per_month'], 114000)
        self.assertEqual(cost['total'], 0)

    def test_unrelated_diff_fails_closed(self):
        doc = passing()
        del doc['events']['Memory Created']['reader']
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'posthog.json'
            path.write_text(json.dumps(doc))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(len(check.run(path, None, TODAY)), 1)
            text = out.getvalue()
        self.assertIn('PostHog estimate: $0/mo (base $0/mo, delta $+0)', text)
        self.assertNotIn('warning', text)

    def test_target_is_the_fail_line_below_the_standing_ceiling(self):
        doc = passing()
        doc['budget']['target_monthly_usd'] = 500
        with patch.object(check, 'estimate', return_value={'total': 500}):
            self.assertEqual(errors(doc), [])
        with patch.object(check, 'estimate', return_value={'total': 500.01}):
            self.assertOneError(doc, 'exceeds budget.target_monthly_usd $500')

    def test_warehouse_rows_are_priced_by_tier_when_declared(self):
        doc = passing()
        doc['budget']['tiers']['warehouse_rows'] = [[1_000_000, 0], [None, 0.000015]]
        doc['warehouse']['unmanaged'] = {'est_rows_per_month': 3_000_000}
        self.assertAlmostEqual(check.estimate(doc)['warehouse'], 30.0)

    def test_an_event_is_never_both_kept_and_dropped(self):
        doc = passing()
        doc['functions'][2]['events'].append('Memory Created')
        self.assertOneError(doc, 'Memory Created: both kept and dropped (drop)')
        doc = passing()
        doc['functions'][0]['events'].append('$pageview')
        doc['events']['$pageview'] = {'est_events_per_day': 10, 'identified': False, 'purpose': 'product', 'reader': ['x']}
        self.assertOneError(doc, '$pageview: listed in the keep list but dropped by the keep-list Hog source')

    def test_no_name_shape_auto_keep(self):
        doc = passing()
        for name in ('Onboarding Experiment Retry Failed', 'Paywall Opened', '$exception'):
            self.assertEqual(check.effective(doc, name)[0], 2, name)
        self.assertEqual(check.effective(doc, '$identify')[0], 100)
        self.assertEqual(check.effective(doc, '$autocapture')[0], 0)

    def test_adding_to_the_keep_list_needs_davids_waiver(self):
        prior = passing()
        doc = deepcopy(prior)
        doc['functions'][0]['events'].append('Device Connected')
        doc['events']['Device Connected'].update(purpose='product', reader=['ins2'])
        found = check.new_keep_errors(prior, doc, TODAY)
        self.assertEqual(len(found), 1)
        self.assertIn('Device Connected: added to the keep list (100%) needs', found[0])
        doc['events']['Device Connected']['waiver'] = dict(WAIVER)
        self.assertEqual(check.new_keep_errors(prior, doc, TODAY), [])
        # The approval does not expire: a calendar date never reds a merged keep entry.
        del doc['events']['Device Connected']['waiver']['expires']
        self.assertEqual(check.new_keep_errors(prior, doc, dt.date(2030, 1, 1)), [])
        doc['events']['Device Connected']['waiver']['by'] = 'An Agent'
        self.assertEqual(len(check.new_keep_errors(prior, doc, TODAY)), 1)
        doc['events']['Device Connected']['waiver']['by'] = 'David Zhang'
        del doc['events']['Device Connected']['reader']
        self.assertEqual(len(check.new_keep_errors(prior, doc, TODAY)), 1)
        self.assertEqual(check.new_keep_errors(doc, doc, TODAY), [])

    def test_raw_sdk_capture_outside_the_adapters_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {
                'app/lib/services/bad.dart': "Posthog().capture(eventName: 'X');\n",
                'app/lib/utils/analytics/adapters/posthog_adapter.dart': "Posthog().capture(eventName: 'X');\n",
                'backend/routers/bad.py': "posthog.capture('u', 'X')\n",
                'backend/tests/unit/test_x.py': "posthog.capture('u', 'X')\n",
                'desktop/macos/Desktop/Sources/Other.swift': 'PostHogSDK.shared.capture("X")\n',
                'web/app/src/lib/analytics/posthog.ts': "posthog.capture('X')\n",
                'web/app/src/x.test.ts': "posthog.capture('X')\n",
            }
            for rel, text in files.items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text)
            subprocess.run(['git', 'init', '-q'], cwd=root, check=True)
            subprocess.run(['git', 'add', '.'], cwd=root, check=True)
            found = check.raw_capture_errors(root)
        self.assertEqual(sorted(e.split(':', 1)[0] for e in found),
                         ['app/lib/services/bad.dart', 'backend/routers/bad.py', 'desktop/macos/Desktop/Sources/Other.swift'])

    def test_repository_has_no_raw_sdk_capture_outside_the_adapters(self):
        self.assertEqual(check.raw_capture_errors(), [])

if __name__ == '__main__':
    unittest.main()
