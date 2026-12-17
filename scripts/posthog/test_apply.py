#!/usr/bin/env python3
"""Fixture tests for scripts/posthog/apply.py diff and patch logic. No network."""
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import apply  # noqa: E402
import check_posthog_config as contract  # noqa: E402

CONFIG = {
    'project_id': 302298,
    'functions': [
        {'id': 'geo', 'name': 'GeoIP', 'execution_order': 1, 'enabled': True, 'kind': 'unmanaged'},
        {'id': 'keep', 'name': 'Keep-list', 'execution_order': 5, 'enabled': True, 'kind': 'keep_list', 'pct': 2,
         'events': ['Memory Created', 'App Launched']},
        {'id': 'wedge', 'name': 'Wedge 10%', 'execution_order': 9, 'enabled': True, 'kind': 'sample', 'pct': 10, 'randomSampling': False,
         'events': ['Capture Wedge Detected', 'Local WAL Stuck']},
    ],
    'warehouse': {'schemas': [
        {'source_id': 'src', 'schema_id': 'raw', 'name': 'raw_export', 'should_sync': False, 'sync_type': 'full_refresh'},
        {'source_id': 'src', 'schema_id': None, 'status': 'pending', 'name': 'gcp_cost_daily', 'should_sync': True},
    ]},
}


def live_fn(fid, name, **inputs):
    return {'id': fid, 'name': name, 'type': 'transformation', 'enabled': True,
            'inputs': {k: {'order': i, 'value': v, 'bytecode': ['_H']} for i, (k, v) in enumerate(inputs.items())}}


def in_sync():
    functions = {
        'keep': live_fn('keep', 'Keep-list', keep=['App Launched', 'Memory Created'], percentage=2),
        'wedge': live_fn('wedge', 'Wedge 10%', percentage=10, randomSampling=False,
                         triggeringEvents='Capture Wedge Detected, Local WAL Stuck'),
    }
    listing = [{'id': 'geo', 'name': 'GeoIP'}, {'id': 'keep', 'name': 'Keep-list'}, {'id': 'wedge', 'name': 'Wedge 10%'}]
    schemas = {'raw': {'id': 'raw', 'should_sync': False}}
    return functions, listing, schemas


class ApplyDiff(unittest.TestCase):
    def test_in_sync_has_no_diff(self):
        self.assertEqual(apply.diff(CONFIG, *in_sync()), [])

    def test_list_order_and_spacing_are_not_drift(self):
        functions, listing, schemas = in_sync()
        functions['wedge']['inputs']['triggeringEvents']['value'] = 'Local WAL Stuck,Capture Wedge Detected'
        self.assertEqual(apply.diff(CONFIG, functions, listing, schemas), [])

    def test_detects_each_kind_of_drift(self):
        functions, listing, schemas = in_sync()
        functions['keep']['inputs']['keep']['value'].append('Debug Thing')
        functions['wedge']['inputs']['percentage']['value'] = 100
        functions['wedge']['name'] = 'Wedge 100% (agent edit)'
        functions['keep']['enabled'] = False
        functions['keep']['execution_order'] = 5
        listing.append({'id': 'rogue', 'name': 'Sample X at 100%'})
        schemas['raw']['should_sync'] = True
        changes = apply.diff(CONFIG, functions, listing, schemas)
        fields = sorted((c['target'], c['field']) for c in changes)
        self.assertEqual(fields, [('keep', 'enabled'), ('keep', 'inputs.keep'), ('raw', 'should_sync'), ('rogue', 'untracked'),
                                  ('wedge', 'inputs.percentage'), ('wedge', 'name')])
        text = '\n'.join(apply.describe(c) for c in changes)
        self.assertIn("keep inputs.keep: -1 ['Debug Thing'] +0 []", text)
        self.assertIn('wedge inputs.percentage: 100 -> 10', text)
        self.assertIn('untracked live transformation', text)
        bodies = apply.patch_bodies(CONFIG, functions, changes)
        self.assertNotIn('enabled', bodies[('fn', 'keep')])

    def test_missing_function_and_schema(self):
        functions, listing, schemas = in_sync()
        del functions['wedge']
        del schemas['raw']
        fields = sorted((c['target'], c['field']) for c in apply.diff(CONFIG, functions, listing, schemas))
        self.assertEqual(fields, [('raw_export', 'exists'), ('wedge', 'exists')])

    def test_patch_bodies_send_only_changed_fields_and_keep_other_inputs(self):
        functions, listing, schemas = in_sync()
        functions['wedge']['inputs']['percentage']['value'] = 100
        functions['wedge']['inputs']['triggeringEvents']['value'] = 'Capture Wedge Detected'
        schemas['raw']['should_sync'] = True
        bodies = apply.patch_bodies(CONFIG, functions, apply.diff(CONFIG, functions, listing, schemas))
        self.assertEqual(bodies[('fn', 'wedge')], {'inputs': {
            'percentage': {'order': 0, 'value': 10},
            'randomSampling': {'order': 1, 'value': False, 'bytecode': ['_H']},
            'triggeringEvents': {'order': 2, 'value': 'Capture Wedge Detected,Local WAL Stuck'}}})
        self.assertEqual(bodies[('schema', 'raw')], {'should_sync': False})
        self.assertNotIn(('fn', 'keep'), bodies)

    def test_sync_frequency_is_managed_only_where_the_file_pins_it(self):
        functions, listing, schemas = in_sync()
        schemas['raw']['sync_frequency'] = '24hour'
        self.assertEqual(apply.diff(CONFIG, functions, listing, schemas), [])
        config = copy.deepcopy(CONFIG)
        config['warehouse']['schemas'][0]['sync_frequency'] = '7day'
        changes = apply.diff(config, functions, listing, schemas)
        self.assertEqual([(c['target'], c['field'], c['live'], c['desired']) for c in changes],
                         [('raw', 'sync_frequency', '24hour', '7day')])
        self.assertIn("raw sync_frequency: '24hour' -> '7day'", apply.describe(changes[0]))
        schemas['raw']['should_sync'] = True
        bodies = apply.patch_bodies(config, functions, apply.diff(config, functions, listing, schemas))
        self.assertEqual(bodies[('schema', 'raw')], {'should_sync': False, 'sync_frequency': '7day'})

    def test_repository_ad_creatives_sync_weekly(self):
        doc = json.loads(apply.SOURCE.read_text())
        creatives = [s for s in doc['warehouse']['schemas'] if s['name'].endswith('ad_creatives')]
        self.assertEqual(len(creatives), 4)
        for schema in creatives:
            self.assertTrue(schema['should_sync'])
            self.assertEqual((schema['sync_frequency'], schema['runs_per_month']), ('7day', 4.3))

    def test_hog_diff_and_patch_preserve_dynamic_canary_builds(self):
        config = copy.deepcopy(CONFIG)
        functions, listing, schemas = in_sync()
        keep = functions['keep']
        canaries = {'order': 3, 'value': 'ios:1700,android:1710', 'bytecode': ['_H']}
        keep['inputs']['canaryBuilds'] = canaries
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(apply, 'ROOT', Path(tmp)):
            source = "return event"
            (Path(tmp) / 'keep.hog').write_text(source)
            config['functions'][1].update(hog_file='keep.hog', hog_canary_exempt=True)
            keep['hog'] = source
            self.assertEqual(apply.diff(config, functions, listing, schemas), [])

            # Whitespace is compared verbatim. A source-only update never sends inputs.
            keep['hog'] += '\n'
            changes = apply.diff(config, functions, listing, schemas)
            self.assertEqual(changes, [{'target': 'keep', 'field': 'hog', 'live': source + '\n', 'desired': source}])
            self.assertEqual(apply.patch_bodies(config, functions, changes), {('fn', 'keep'): {'hog': source}})

            keep['inputs']['percentage']['value'] = 100
            body = apply.patch_bodies(config, functions, apply.diff(config, functions, listing, schemas))[('fn', 'keep')]
            self.assertEqual(body['hog'], source)
            self.assertEqual(body['inputs']['percentage']['value'], 2)
            self.assertEqual(body['inputs']['canaryBuilds'], canaries)

    def test_illegal_live_canary_builds_are_drift_cleared_to_empty(self):
        config = copy.deepcopy(CONFIG)
        config['functions'][1]['hog_canary_exempt'] = True
        cases = [
            ('keep', 'ios:1700,ios:1701,android:1710,android:1711', False),
            ('keep', 'ios:1700,ios:1701,ios:1702', True),
            ('keep', '1700', True),
            ('keep', 'ios:1700,web:5', True),
            ('keep', '', False),
            ('wedge', 'ios:1700', True),
            ('wedge', '', False),
        ]
        for target, value, drift in cases:
            with self.subTest(target=target, value=value):
                functions, listing, schemas = in_sync()
                functions[target]['inputs']['canaryBuilds'] = {'order': 9, 'value': value}
                changes = apply.diff(config, functions, listing, schemas)
                expected = [{'target': target, 'field': 'inputs.canaryBuilds', 'live': value, 'desired': ''}] if drift else []
                self.assertEqual(changes, expected)
                if drift:
                    body = apply.patch_bodies(config, functions, changes)[('fn', target)]
                    self.assertEqual(body['inputs']['canaryBuilds'], {'order': 9, 'value': ''})

    def test_only_the_keep_list_sampler_reads_canary_builds(self):
        functions = {fn['id']: fn for fn in json.loads(apply.SOURCE.read_text())['functions']}
        keep = functions['01a147fe-0748-0000-6dd2-c23e39cf9a3a']
        self.assertIs(keep['hog_canary_exempt'], True)
        hog = (apply.ROOT / keep['hog_file']).read_text()
        self.assertRegex(hog, r"let osBuild := [^\n]*event\.properties\['\$os'\] \?\? event\.properties\['\$os_name'\] \?\? ''")
        self.assertIn(contract.HOG_CANARY_CAP, hog)
        for fid in ('01a1727c-015e-0000-4cf8-a02a1c045fba', '01a14997-d076-0000-366b-5533e678e2c9'):
            with self.subTest(fid=fid):
                self.assertNotIn('hog_canary_exempt', functions[fid])
                self.assertNotIn('inputs.canaryBuilds', (apply.ROOT / functions[fid]['hog_file']).read_text())

    def test_hog_source_changes_need_updated_digest_and_cost_basis(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'sampler.hog'
            source.write_bytes(b'return event')
            prior = {'functions': [{
                'id': 'test',
                'hog_file': source.name,
                'hog_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                'hog_cost_basis': 'Initial live readback',
            }]}
            config = copy.deepcopy(prior)
            self.assertEqual(contract.hog_source_errors(config, prior, root=root), [])

            source.write_bytes(b'return null')
            errors = contract.hog_source_errors(config, prior, root=root)
            self.assertTrue(any('hog_sha256 differs' in error for error in errors))

            config['functions'][0]['hog_sha256'] = hashlib.sha256(source.read_bytes()).hexdigest()
            self.assertEqual(contract.hog_source_errors(config, prior, root=root), ['test: update hog_cost_basis for the new Hog source'])

            config['functions'][0]['hog_cost_basis'] = 'Reviewed the drop and updated the affected event estimates'
            self.assertEqual(contract.hog_source_errors(config, prior, root=root), [])

    def test_hog_source_semantics_enforced_in_estimate_and_validation(self):
        gate = ("if ((acc / maxAcc) <= (inputs.percentage / 100)) {\n"
                "  tagged.properties['omi_sample_pct'] := inputs.percentage\n  return tagged\n}\n")
        system = ("let systemDrop := ['$autocapture', '$pageview', '$pageleave', '$rageclick']\n"
                  "let systemKeep := ['$identify', '$set', '$feature_flag_called']\n")
        canary = ("if ((name == 'Device Session Ended' or name == 'Recording Started') and not empty(trim(inputs.canaryBuilds))) {\n"
                  "  if (legal and iosCount <= 2 and androidCount <= 2) { return event }\n}\n")

        def keep_errors(root, text):
            (root / 'keep-list.hog').write_text(text)
            doc = {'functions': [{
                'id': 'keep', 'kind': 'keep_list', 'enabled': True, 'execution_order': 1, 'pct': 2, 'events': [],
                'hog_file': 'keep-list.hog', 'hog_sha256': hashlib.sha256(text.encode()).hexdigest(),
                'hog_cost_basis': 'fixture', 'hog_canary_exempt': True,
                'hog_canary_events': ['Device Session Ended', 'Recording Started'],
            }]}
            return contract.hog_source_errors(doc, None, root=root)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(keep_errors(root, system + canary + gate), [])
            # No name-shape auto-keep and no edits to the system lists without the checker.
            errors = keep_errors(root, system + "let markers := ['onboard']\n" + canary + gate)
            self.assertTrue(any('name prefix or substring' in e for e in errors), errors)
            errors = keep_errors(root, system.replace("'$pageview', ", '') + canary + gate)
            self.assertTrue(any('let systemDrop' in e for e in errors), errors)
            # The canary must be capped inside the Hog.
            errors = keep_errors(root, system + canary.replace('iosCount <= 2 and androidCount <= 2', 'true') + gate)
            self.assertTrue(any('above 2 ios:' in e for e in errors), errors)

            # Model: system drops are 0%, system keeps 100%, anything else unlisted 2%.
            doc = {'functions': [{'id': 'keep', 'kind': 'keep_list', 'enabled': True, 'execution_order': 1,
                                  'pct': 2, 'events': ['Listed']}]}
            self.assertEqual(contract.effective(doc, '$pageview')[0], 0)
            self.assertEqual(contract.effective(doc, '$identify')[0], 100)
            self.assertEqual(contract.effective(doc, 'Listed')[0], 100)
            self.assertEqual(contract.effective(doc, 'Onboarding Experiment Retry')[0], 2)
            self.assertEqual(contract.effective(doc, '$exception')[0], 2)

            # canaryBuilds on a sampler other than the keep list is rejected, declared or not.
            sample_hog = root / 'wal.hog'
            sample_hog.write_text("if (not empty(trim(inputs.canaryBuilds))) { return event }\n" + gate)
            sample_doc = {'functions': [{
                'id': 'wal', 'kind': 'sample', 'hog_file': 'wal.hog', 'hog_canary_exempt': True,
                'hog_sha256': hashlib.sha256(sample_hog.read_bytes()).hexdigest(), 'hog_cost_basis': 'Attempted canary bypass',
            }]}
            sample_errors = contract.hog_source_errors(sample_doc, None, root=root)
            self.assertTrue(any('only the keep-list denominators' in e for e in sample_errors), sample_errors)

    def run_apply_with_latest_canary(self, latest_canary):
        config = copy.deepcopy(CONFIG)
        config['functions'][1].update(hog_file='sampling.hog', hog_canary_exempt=True)
        functions, listing, schemas = in_sync()
        keep = functions['keep']
        keep['hog'] = 'return null'
        keep['inputs']['percentage']['value'] = 100
        keep['inputs']['canaryBuilds'] = {'value': 'ios:1700'}
        latest = copy.deepcopy(keep)
        latest['inputs']['canaryBuilds'] = {'value': latest_canary}
        reconciled = copy.deepcopy(functions)
        reconciled['keep'] = copy.deepcopy(latest)
        reconciled['keep']['hog'] = 'return event'
        reconciled['keep']['inputs']['percentage']['value'] = 2
        if not apply.canary_legal(latest_canary, True):
            reconciled['keep']['inputs']['canaryBuilds'] = {'value': ''}

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / 'posthog.json'
            config_path.write_text(json.dumps(config))
            (Path(tmp) / 'sampling.hog').write_text('return event')
            with mock.patch.dict(os.environ, {'POSTHOG_PERSONAL_API_KEY': 'fixture'}), \
                    mock.patch.object(apply, 'ROOT', Path(tmp)), \
                    mock.patch.object(apply, 'Client') as client, \
                    mock.patch.object(apply, 'fetch', side_effect=[(functions, listing, schemas), (reconciled, listing, schemas)]), \
                    contextlib.redirect_stdout(io.StringIO()):
                client.return_value.get.return_value = latest
                self.assertEqual(apply.main(['apply', '--config', str(config_path), '--snapshot-dir', tmp]), 0)
            path = '/api/projects/302298/hog_functions/keep/'
            client.return_value.get.assert_called_once_with(path)
            client.return_value.patch.assert_called_once()
            target, body = client.return_value.patch.call_args.args
            self.assertEqual(target, path)
            self.assertEqual(body['hog'], 'return event')
            return body

    def test_apply_refreshes_dynamic_canary_builds_before_patching_inputs(self):
        body = self.run_apply_with_latest_canary('ios:1701,android:1710')
        self.assertEqual(body['inputs']['canaryBuilds'], {'value': 'ios:1701,android:1710'})

    def test_apply_clears_a_canary_list_that_grew_past_the_cap_since_the_plan(self):
        body = self.run_apply_with_latest_canary('ios:1701,ios:1702,ios:1703')
        self.assertEqual(body['inputs']['canaryBuilds'], {'value': ''})

    def test_apply_snapshots_before_patching_and_never_prints_key(self):
        functions, listing, schemas = in_sync()
        functions['wedge']['inputs']['percentage']['value'] = 100
        fixed = (functions, listing, schemas)
        calls = []

        class Fake:
            def __init__(self, *args):
                pass

            def patch(self, path, body):
                calls.append((path, body))

        def fake_fetch(_client, _config):
            if calls:
                live = json.loads(json.dumps(functions))
                live['wedge']['inputs']['percentage']['value'] = 10
                return live, listing, schemas
            return fixed

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'posthog.json'
            config.write_text(json.dumps(CONFIG))
            out = io.StringIO()
            with mock.patch.dict(os.environ, {'POSTHOG_PERSONAL_API_KEY': 'phx_secret_value'}), \
                    mock.patch.object(apply, 'Client', Fake), mock.patch.object(apply, 'fetch', fake_fetch), \
                    contextlib.redirect_stdout(out):
                code = apply.main(['apply', '--config', str(config), '--snapshot-dir', tmp])
            snaps = list(Path(tmp).glob('posthog-before-*/hog_function-wedge.json'))
            self.assertEqual(len(snaps), 1)
            self.assertEqual(json.loads(snaps[0].read_text())['inputs']['percentage']['value'], 100)
        self.assertEqual(code, 0)
        self.assertEqual([c[0] for c in calls], ['/api/projects/302298/hog_functions/wedge/'])
        self.assertNotIn('phx_secret_value', out.getvalue())
        self.assertIn('note: warehouse gcp_cost_daily is pending; not applied', out.getvalue())

    def test_drift_exit_code(self):
        functions, listing, schemas = in_sync()
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'posthog.json'
            config.write_text(json.dumps(CONFIG))
            for live_pct, expected in ((10, 0), (100, 1)):
                functions['wedge']['inputs']['percentage']['value'] = live_pct
                with mock.patch.dict(os.environ, {'POSTHOG_PERSONAL_API_KEY': 'k'}), \
                        mock.patch.object(apply, 'fetch', lambda *_: (functions, listing, schemas)), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(apply.main(['drift', '--config', str(config)]), expected)

    def test_drift_detects_switch_to_per_event_sampling(self):
        functions, listing, schemas = in_sync()
        functions['wedge']['inputs']['randomSampling']['value'] = True
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'posthog.json'
            config.write_text(json.dumps(CONFIG))
            out = io.StringIO()
            with mock.patch.dict(os.environ, {'POSTHOG_PERSONAL_API_KEY': 'fixture'}), \
                    mock.patch.object(apply, 'fetch', return_value=(functions, listing, schemas)), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(apply.main(['drift', '--config', str(config)]), 1)
            self.assertIn('wedge inputs.randomSampling: True -> False', out.getvalue())

    def test_apply_blocks_all_writes_on_missing_or_wrong_sampler_enablement(self):
        for state in ('disabled', 'unknown', 'missing'):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as tmp:
                functions, listing, schemas = in_sync()
                if state == 'disabled':
                    functions['keep']['enabled'] = False
                elif state == 'unknown':
                    del functions['keep']['enabled']
                else:
                    del functions['keep']
                # Other eligible changes must not be applied before the operator resolves the gate.
                functions['wedge']['inputs']['percentage']['value'] = 100
                schemas['raw']['should_sync'] = True
                config = Path(tmp) / 'posthog.json'
                config.write_text(json.dumps(CONFIG))
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.dict(os.environ, {'POSTHOG_PERSONAL_API_KEY': 'fixture'}), \
                        mock.patch.object(apply, 'Client') as client, \
                        mock.patch.object(apply, 'fetch', return_value=(functions, listing, schemas)), \
                        contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(apply.main(['apply', '--config', str(config), '--snapshot-dir', tmp]), 1)
                client.return_value.patch.assert_not_called()
                self.assertIn('apply blocked before PATCH', err.getvalue())
                self.assertEqual(len(list(Path(tmp).glob('posthog-before-*/hog_function-wedge.json'))), 1)
                if state == 'missing':
                    self.assertIn('keep exists: None', out.getvalue())
                else:
                    self.assertIn('keep enabled:', out.getvalue())
                    self.assertIn('manual release gate', out.getvalue())

    def test_apply_requires_snapshot_dir_and_key(self):
        with mock.patch.dict(os.environ, {'POSTHOG_PERSONAL_API_KEY': 'k'}), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(apply.main(['apply']), 2)
        with mock.patch.dict(os.environ, {}, clear=True), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(apply.main(['plan']), 2)


if __name__ == '__main__':
    unittest.main()
