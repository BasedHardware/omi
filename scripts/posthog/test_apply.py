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

    def test_hog_diff_and_patch_preserve_dynamic_canary_builds(self):
        config = copy.deepcopy(CONFIG)
        functions, listing, schemas = in_sync()
        wedge = functions['wedge']
        canaries = {'order': 3, 'value': 'ios:1700,android:1710', 'bytecode': ['_H']}
        wedge['inputs']['canaryBuilds'] = canaries
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(apply, 'ROOT', Path(tmp)):
            source = "return event"
            (Path(tmp) / 'sampling.hog').write_text(source)
            config['functions'][-1]['hog_file'] = 'sampling.hog'
            wedge['hog'] = source
            self.assertEqual(apply.diff(config, functions, listing, schemas), [])

            # Whitespace is compared verbatim. A source-only update never sends inputs.
            wedge['hog'] += '\n'
            changes = apply.diff(config, functions, listing, schemas)
            self.assertEqual(changes, [{'target': 'wedge', 'field': 'hog', 'live': source + '\n', 'desired': source}])
            self.assertEqual(apply.patch_bodies(config, functions, changes), {('fn', 'wedge'): {'hog': source}})

            wedge['inputs']['percentage']['value'] = 100
            body = apply.patch_bodies(config, functions, apply.diff(config, functions, listing, schemas))[('fn', 'wedge')]
            self.assertEqual(body['hog'], source)
            self.assertEqual(body['inputs']['percentage']['value'], 10)
            self.assertEqual(body['inputs']['canaryBuilds'], canaries)

    def test_live_canary_samplers_use_os_name_fallback(self):
        ids = {
            '01a147fe-0748-0000-6dd2-c23e39cf9a3a',
            '01a1727c-015e-0000-4cf8-a02a1c045fba',
        }
        functions = {fn['id']: fn for fn in json.loads(apply.SOURCE.read_text())['functions']}
        for fid in ids:
            with self.subTest(fid=fid):
                self.assertNotEqual(functions[fid]['kind'], 'unmanaged')
                hog = (apply.ROOT / functions[fid]['hog_file']).read_text()
                self.assertRegex(hog, r"let osBuild := [^\n]*event\.properties\['\$os'\] \?\? event\.properties\['\$os_name'\] \?\? ''")

        wal_hog = (apply.ROOT / functions['01a14997-d076-0000-366b-5533e678e2c9']['hog_file']).read_text()
        self.assertNotIn('canaryBuilds', wal_hog)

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
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keep_hog = root / 'keep-list.hog'
            markers_literal = ', '.join(f"'{m}'" for m in (*contract.HOG_MARKERS, 'recording'))
            keep_hog.write_text(
                f"let markers := [{markers_literal}]\n"
                "if ((name == 'Device Session Ended' or name == 'Recording Started') and not empty(trim(inputs.canaryBuilds))) {\n"
                "  return event\n}\n"
                "if ((acc / maxAcc) <= (inputs.percentage / 100)) {\n"
                "  tagged.properties['omi_sample_pct'] := inputs.percentage\n"
                "  return tagged\n}\n"
            )
            doc = {
                'functions': [{
                    'id': 'keep',
                    'kind': 'keep_list',
                    'enabled': True,
                    'execution_order': 1,
                    'pct': 2,
                    'events': [],
                    'hog_file': 'keep-list.hog',
                    'hog_sha256': hashlib.sha256(keep_hog.read_bytes()).hexdigest(),
                    'hog_cost_basis': 'Added recording marker',
                    'hog_canary_exempt': True,
                    'hog_canary_events': ['Device Session Ended', 'Recording Started'],
                }],
            }
            # effective() reads markers directly from keep-list.hog so 'Recording Foo' becomes 100%
            self.assertEqual(contract.effective(doc, 'Recording Foo', root=root)[0], 100.0)
            # And hog_source_errors() rejects the drift against HOG_MARKERS
            errors = contract.hog_source_errors(doc, None, root=root)
            self.assertTrue(any('differ from HOG_MARKERS' in e for e in errors), errors)

            # Undeclared canaryBuilds on a sample function is rejected
            sample_hog = root / 'wal.hog'
            sample_hog.write_text(
                "if (not empty(trim(inputs.canaryBuilds))) { return event }\n"
                "keep := (acc / maxAcc) <= (inputs.percentage / 100)\n"
                "tagged.properties['omi_sample_pct'] := inputs.percentage\n"
            )
            sample_doc = {'functions': [{
                'id': 'wal',
                'kind': 'sample',
                'hog_file': 'wal.hog',
                'hog_sha256': hashlib.sha256(sample_hog.read_bytes()).hexdigest(),
                'hog_cost_basis': 'Attempted canary bypass',
            }]}
            sample_errors = contract.hog_source_errors(sample_doc, None, root=root)
            self.assertTrue(any('without hog_canary_exempt=true' in e for e in sample_errors), sample_errors)

    def test_apply_refreshes_dynamic_canary_builds_before_patching_inputs(self):
        config = copy.deepcopy(CONFIG)
        config['functions'][-1]['hog_file'] = 'sampling.hog'
        functions, listing, schemas = in_sync()
        wedge = functions['wedge']
        wedge['hog'] = 'return null'
        wedge['inputs']['percentage']['value'] = 100
        wedge['inputs']['canaryBuilds'] = {'value': 'ios:1700'}
        latest = copy.deepcopy(wedge)
        latest['inputs']['canaryBuilds'] = {'value': 'ios:1701,android:1710'}
        reconciled = copy.deepcopy(functions)
        reconciled['wedge'] = copy.deepcopy(latest)
        reconciled['wedge']['hog'] = 'return event'
        reconciled['wedge']['inputs']['percentage']['value'] = 10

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
            path = '/api/projects/302298/hog_functions/wedge/'
            client.return_value.get.assert_called_once_with(path)
            client.return_value.patch.assert_called_once()
            target, body = client.return_value.patch.call_args.args
            self.assertEqual(target, path)
            self.assertEqual(body['hog'], 'return event')
            self.assertEqual(body['inputs']['canaryBuilds'], latest['inputs']['canaryBuilds'])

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
