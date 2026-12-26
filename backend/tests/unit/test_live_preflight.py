"""Hermetic operator evidence: real Git ancestry, canned cloud/GMP, no credentials."""

import copy
import http.client
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from scripts.rollout import live_preflight as lp

FIXTURES = Path(__file__).parents[1] / 'fixtures/live_preflight'


class LivePreflightTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git_env = os.environ.copy()
        local = subprocess.check_output(['git', 'rev-parse', '--local-env-vars'], text=True).split()
        for name in [*local, 'GIT_NAMESPACE']:
            self.git_env.pop(name, None)
        self.git('init', '-q', '-b', 'fixture-work')
        self.git('remote', 'add', 'origin', str(self.repo))
        self.write('backend/utils/reader.py', 'old = True\n')
        self.write(
            'backend/runtime_images.json',
            json.dumps({'services': {'backend': {'platform': 'cloud-run', 'current_image': 'backend'}}}),
        )
        self.write(
            'backend/charts/monitoring/expected-targets.prod.yaml',
            json.dumps(
                {
                    'scrape_jobs': [
                        {'name': 'cloud-run-application-metrics', 'source': 'prometheus.googleapis.com/omi_'},
                        {'name': 'batch-pipeline-worker-metrics'},
                        {'name': 'record-seal-worker-metrics'},
                    ]
                }
            ),
        )
        self.write(
            'config/feature-flags.yaml',
            json.dumps(
                {
                    'flags': [
                        {
                            'key': 'feature',
                            'ramp': {'clean_metric': 'Watch omi_example_total and omi_second_total errors'},
                        }
                    ]
                }
            ),
        )
        self.a = self.commit('before reader')
        self.write('backend/utils/reader.py', 'flag = "feature"\n')
        self.b = self.commit('introduce reader')
        self.git('update-ref', 'refs/heads/main', self.b)
        self.git('fetch', '--quiet', 'origin', 'main')
        self.serving = self.b
        self.evidence = json.loads((FIXTURES / 'evidence.json').read_text())
        self.up = self.evidence['matrix']
        self.clean = self.evidence['matrix']
        self.refresh_scrape_timestamps()
        self.ramp_series = [{'metric': {'pod': 'backend-1'}, 'values': [[time.time(), '25']]}]
        self.calls = []
        self.queries = []

    def write(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], env=self.git_env, text=True).strip()

    def commit(self, message):
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', message)
        return self.git('rev-parse', 'HEAD')

    def update(self, path, value):
        self.write(path, json.dumps(value))
        self.b = self.commit('fixture config')
        self.git('update-ref', 'refs/heads/main', self.b)
        self.serving = self.b

    def runner(self, argv, **kwargs):
        self.calls.append(argv)
        if argv[0] == 'git':
            return subprocess.run(argv, env=self.git_env, text=True, capture_output=True, check=False, **kwargs)
        if argv[:3] == ['gcloud', 'auth', 'print-access-token']:
            return subprocess.CompletedProcess(argv, 0, 'fixture-token', '')
        if argv[:4] == ['gcloud', 'run', 'services', 'describe']:
            value = self.evidence['service']
        elif argv[:4] == ['gcloud', 'run', 'revisions', 'describe']:
            value = json.loads(json.dumps(self.evidence['revision']).replace('SERVING', self.serving))
        elif argv[:4] == ['gcloud', 'run', 'jobs', 'describe']:
            value = json.loads(json.dumps(self.evidence['job']).replace('SERVING', self.serving))
        elif argv[0] == 'kubectl':
            self.assertIn('--context', argv)
            self.assertIn('get', argv)
            value = self.evidence['pods']
        else:
            self.fail('Unexpected external command: ' + repr(argv))
        if argv[1:3] in (['run', 'revisions'], ['run', 'jobs']):
            path = 'spec.containers' if argv[2] == 'revisions' else 'spec.template.spec.template.spec.containers'
            expected = (
                f'--format=json({path}[0].image,metadata.labels,'
                f'{path}[0].env.filter("name=OMI_BACKEND_RELEASE_SHA"))'
            )
            self.assertIn(expected, argv)
            # Model gcloud's projection before stdout crosses the subprocess seam.
            value = copy.deepcopy(value)
            spec = value.get('spec', {})
            if argv[2] == 'jobs':
                spec = spec.get('template', {}).get('spec', {}).get('template', {}).get('spec', {})
            for container in spec.get('containers', []):
                container['env'] = [e for e in container.get('env', []) if e.get('name') == 'OMI_BACKEND_RELEASE_SHA']
        return subprocess.CompletedProcess(argv, 0, json.dumps(value), '')

    def fetch(self, request, **kwargs):
        url = urlparse(request.full_url)
        if url.hostname == 'monitoring.googleapis.com':
            query = parse_qs(url.query)['query'][0]
            self.queries.append(query)
            if query.startswith('timestamp(up{'):
                return self.scrape_reply(raw=True)
            if query.startswith('up{'):
                return self.scrape_reply()
            if query.startswith(('omi_runtime_percent{', 'timestamp(omi_runtime_percent{')):
                return self.scrape_reply(raw=query.startswith('timestamp('), series=self.ramp_series)
            return self.clean
        if '/manifests/' in request.full_url:
            return self.evidence['manifest']
        if '/blobs/' in request.full_url:
            return self.evidence['config']
        self.fail('Unexpected HTTP call')

    def scrape_reply(self, raw=False, series=None):
        """A range reply at *now*: the evaluation stamp is fresh even when the
        reused sample is not, and only `timestamp()` names the raw stamp."""
        now = time.time()
        result = []
        for item in self.up['data']['result'] if series is None else series:
            points = item.get('values') or []
            if not points:
                continue
            stamp, value = points[-1]
            result.append(
                {
                    'metric': item.get('metric') or {},
                    'values': [[now, str(stamp) if raw else value]],
                }
            )
        return {'status': 'success', 'data': {'resultType': 'matrix', 'result': result}}

    def refresh_scrape_timestamps(self, age=0):
        now = time.time()
        for series in self.up['data']['result']:
            series['values'] = [[now - age, series['values'][-1][1]]]

    def check(self, key='feature', **kw):
        return lp.preflight(key, 25, self.repo, runner=self.runner, fetch=self.fetch, **kw)

    def test_exposure_predicate_contract_for_partial_patches_and_deletes(self):
        before = {
            'active': True,
            'rollout_percentage': 25,
            'allow_uids': ['allow'],
            'deny_uids': ['deny'],
            'percents': {'batch-pipeline': 20, 'batch-live-stt-retire': 10},
        }
        for change in (
            {},
            {'active': False},
            {'rollout_percentage': 5},
            {'allow_uids': []},
            {'deny_uids': ['deny', 'new']},
            {'percents': {'batch-pipeline': 5}},
        ):
            with self.subTest(change=change):
                self.assertFalse(lp.widens_exposure(before, change))
        for change in (
            {'rollout_percentage': 50},
            {'allow_uids': ['allow', 'new']},
            {'deny_uids': []},
            {'percents': {'batch-pipeline': 25}},
        ):
            with self.subTest(change=change):
                self.assertTrue(lp.widens_exposure(before, change))
        self.assertTrue(lp.widens_exposure(before, None))
        self.assertTrue(lp.widens_exposure({'active': False, 'rollout_percentage': 100}, None))
        self.assertTrue(lp.widens_exposure({'active': True, 'rollout_percentage': 100, 'deny_uids': ['deny']}, None))
        self.assertFalse(lp.widens_exposure({'active': True, 'rollout_percentage': 100}, None))
        self.assertTrue(lp.widens_exposure({'active': False}, {'active': True}))
        for change in (
            {'rollout_percentage': 5, 'allow_uids': ['allow', 'new']},
            {'deny_uids': [], 'active': False},
            {'percents': {'batch-pipeline': 25, 'batch-live-stt-retire': 5}},
        ):
            with self.subTest(change=change), self.assertRaisesRegex(lp.MixedWrite, 'mixed_write'):
                lp.widens_exposure(before, change)

    def test_exposure_predicate_classifies_platform_changes(self):
        classify = lp.widens_exposure
        zero = {'active': True, 'rollout_percentage': 0}
        self.assertTrue(classify(zero, {'rollout_percentage': 5, 'platforms': ['ios']}))
        full = {**zero, 'rollout_percentage': 100}
        self.assertFalse(classify(full, {'platforms': ['ios']}))
        self.assertTrue(classify({**full, 'platforms': ['ios']}, None))
        with self.assertRaises(lp.MixedWrite):
            classify({**full, 'platforms': ['ios']}, {'platforms': ['android']})
        canary = {**zero, 'allow_uids': ['allowed'], 'platforms': ['ios']}
        self.assertTrue(classify(canary, {'platforms': []}))

    def test_pass_real_git_and_first_prose_metric(self):
        ok, token, detail = self.check()
        self.assertTrue(ok)
        self.assertEqual(token, 'pass')
        self.assertEqual(detail['oldest_serving'], self.b[:7])
        self.assertEqual(detail['series'], 1)
        self.assertEqual(
            self.queries,
            [
                'up{job="cloud-run-application-metrics",service_name="backend"}',
                'timestamp(up{job="cloud-run-application-metrics",service_name="backend"})',
                'omi_example_total',
            ],
        )

    def test_fetches_new_remote_reader_before_roster_and_commit_checks(self):
        # Initially only the backend family contains the router reader.
        self.git('rm', 'backend/utils/reader.py')
        self.write('backend/routers/reader.py', 'flag = "feature"\n')
        self.update(
            'backend/runtime_images.json',
            {
                'services': {
                    'backend': {'platform': 'cloud-run', 'current_image': 'backend'},
                    'batch-pipeline-worker': {'platform': 'gke', 'current_image': 'batch-pipeline-worker'},
                }
            },
        )
        self.assertTrue(self.check()[0])
        stale = self.b
        self.write('backend/diarizer/new_reader.py', 'flag = "feature"\n')
        fresh = self.commit('new reader after operator last fetched')
        self.git('update-ref', 'refs/heads/main', fresh)
        self.assertEqual(self.git('rev-parse', 'origin/main'), stale)
        self.evidence['pods']['items'][0]['spec']['containers'][0]['image'] = (
            'gcr.io/based-hardware/batch-pipeline-worker:' + stale[:7]
        )
        self.serving = fresh
        result = self.check()
        self.assertEqual(self.git('rev-parse', 'origin/main'), fresh)
        self.assertEqual(result[1], 'not_live')
        self.assertEqual(result[2]['runtime'], 'gke/batch-pipeline-worker')
        self.assertEqual(result[2]['requires'], fresh[:7])
        self.assertTrue(any(c[0] == 'kubectl' for c in self.calls))

    def _stale_worker(self):
        """Backend serves the fresh reader; the worker family still serves the old build."""
        self.git('rm', 'backend/utils/reader.py')
        self.write('backend/routers/reader.py', 'flag = "feature"\n')
        self.update(
            'backend/runtime_images.json',
            {
                'services': {
                    'backend': {'platform': 'cloud-run', 'current_image': 'backend'},
                    'batch-pipeline-worker': {'platform': 'gke', 'current_image': 'batch-pipeline-worker'},
                }
            },
        )
        self.assertTrue(self.check()[0])
        stale = self.b
        self.write('backend/diarizer/new_reader.py', 'flag = "feature"\n')
        fresh = self.commit('new reader after operator last fetched')
        self.git('update-ref', 'refs/heads/main', fresh)
        self.evidence['pods']['items'][0]['spec']['containers'][0]['image'] = (
            'gcr.io/based-hardware/batch-pipeline-worker:' + stale[:7]
        )
        self.serving = fresh

    READERS = frozenset({'backend/routers/reader.py', 'backend/diarizer/new_reader.py'})

    def exclusion(self, runtimes, readers=READERS):
        return {'readers': readers, 'runtimes': {name: 'never evaluates' for name in runtimes}}

    def test_reviewed_roster_exclusion_skips_only_the_named_runtimes(self):
        self._stale_worker()
        self.assertEqual(self.check()[1], 'not_live')
        exclusion = self.exclusion(('batch-pipeline-worker', 'record-seal-worker'))
        output = io.StringIO()
        with patch.dict(lp.ROSTER_EXCLUSIONS, {'feature': exclusion}), redirect_stdout(output):
            ok, token, _ = self.check()
        self.assertTrue(ok, token)
        self.assertIn(
            'RAMP_PREFLIGHT NOTE roster_excluded key=feature runtime=batch-pipeline-worker', output.getvalue()
        )
        # Another key keeps the full roster.
        with patch.dict(lp.ROSTER_EXCLUSIONS, {'other': exclusion}):
            self.assertEqual(self.check()[1], 'not_live')

    def test_new_reader_voids_the_roster_exclusion(self):
        self._stale_worker()
        reviewed = self.READERS - {'backend/diarizer/new_reader.py'}
        exclusion = self.exclusion(('batch-pipeline-worker', 'record-seal-worker'), readers=reviewed)
        output = io.StringIO()
        with patch.dict(lp.ROSTER_EXCLUSIONS, {'feature': exclusion}), redirect_stdout(output):
            result = self.check()
        self.assertEqual(result[1], 'not_live')
        self.assertEqual(result[2]['runtime'], 'gke/batch-pipeline-worker')
        self.assertIn('RAMP_PREFLIGHT NOTE roster_exclusion_void key=feature reason=readers_changed', output.getvalue())

    def test_stale_roster_exclusion_fails_closed(self):
        exclusion = self.exclusion(('retired-runtime',), readers=frozenset({'backend/utils/reader.py'}))
        output = io.StringIO()
        with patch.dict(lp.ROSTER_EXCLUSIONS, {'feature': exclusion}), redirect_stdout(output):
            self.assertEqual(lp.report(self.check()), 4)
        self.assertIn('UNREAD roster_exclusion reason=stale:retired-runtime', output.getvalue())

    def test_speech_first_lid_exclusions_name_real_runtimes_and_keep_the_serving_loop(self):
        exclusion = lp.ROSTER_EXCLUSIONS['speech_first_lid']
        inventory = json.loads((Path(lp.ROOT) / 'backend/runtime_images.json').read_text())
        roster = {r['name'] for r in lp.runtime_roster(sorted(exclusion['readers']), inventory)}
        excluded = set(exclusion['runtimes'])
        self.assertLessEqual(excluded, roster)
        # The batch serving loop evaluates the rule; it must never be excluded.
        self.assertNotIn('backend-integration', excluded)
        self.assertIn('backend-integration', roster - excluded)
        # The reviewed reader set is the tree's actual set of runtime reading files.
        sites = subprocess.run(
            ['git', 'grep', '-l', '-w', '-F', 'speech_first_lid', '--', 'backend/'],
            cwd=lp.ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        self.assertEqual(lp.runtime_readers(sites), exclusion['readers'])

    def test_gate_files_naming_the_key_do_not_become_the_reader_commit(self):
        # A later gate commit that merely names the key (its own file, tests, runbook)
        # must not become the introducing reader: every runtime serving the reader passes.
        self.write('backend/scripts/rollout/gate_probe.py', 'KEY = "feature"\n')
        self.write('backend/docs/gate_probe.md', 'feature\n')
        self.write('backend/tests/unit/gate_probe.py', 'KEY = "feature"\n')
        self.write('backend/testing/pipeline_lab/README.md', 'feature\n')
        gate = self.commit('gate names the key')
        self.git('update-ref', 'refs/heads/main', gate)
        self.git('fetch', '--quiet', 'origin', 'main')
        self.assertEqual(self.git('rev-parse', 'origin/main'), gate)
        self.assertEqual(self.serving, self.b)
        ok, token, detail = self.check()
        self.assertTrue(ok, (token, detail))

    def test_fetch_failure_is_unread_and_bounded_before_any_evidence(self):
        for failure in ('exit', 'timeout', 'oserror'):
            with self.subTest(failure=failure):
                calls = []

                def runner(argv, **kwargs):
                    calls.append(argv)
                    self.assertEqual(argv[4:], ['--quiet', 'origin', 'main'])
                    self.assertGreater(kwargs['timeout'], 0)
                    self.assertLessEqual(kwargs['timeout'], 60)
                    if failure == 'timeout':
                        raise subprocess.TimeoutExpired(argv, kwargs['timeout'], stderr='private secret')
                    if failure == 'oserror':
                        raise OSError('private secret')
                    return subprocess.CompletedProcess(argv, 1, '', 'private secret')

                output = io.StringIO()
                with patch.object(self, 'runner', runner), redirect_stdout(output):
                    self.assertEqual(lp.report(self.check()), 4)
                self.assertEqual(len(calls), 1)
                self.assertEqual(output.getvalue(), 'RAMP_PREFLIGHT UNREAD origin reason=fetch_failed\n')

    def use_job(self):
        self.update(
            'backend/runtime_images.json',
            {'services': {'messaging-maintenance': {'platform': 'cloud-run-job', 'current_image': 'backend'}}},
        )
        self.evidence['job'] = {
            'spec': {
                'template': {
                    'spec': {
                        'template': {
                            'spec': {'containers': [copy.deepcopy(self.evidence['revision']['spec']['containers'][0])]}
                        }
                    }
                }
            }
        }

    def test_job_template_containment_without_scrape(self):
        self.use_job()
        container = self.evidence['job']['spec']['template']['spec']['template']['spec']['containers'][0]
        for binding in ('release_sha', 'image'):
            with self.subTest(binding=binding):
                if binding == 'release_sha':
                    container['image'] = 'gcr.io/based-hardware/backend:unbound'
                else:
                    container['env'] = []
                    container['image'] = 'gcr.io/based-hardware/backend:SERVING'
                output = io.StringIO()
                self.queries.clear()
                with redirect_stdout(output):
                    self.assertTrue(self.check()[0])
                self.assertEqual(self.queries, ['omi_example_total'])
                self.assertEqual(
                    output.getvalue(), 'RAMP_PREFLIGHT NOTE scrape_not_applicable runtime=messaging-maintenance\n'
                )
                self.serving = self.a
                self.assertEqual(self.check()[1], 'not_live')
                self.serving = self.b
        container['image'] = 'gcr.io/based-hardware/backend:unbound'
        self.assertEqual(self.check()[1], 'commit_unbound')

    def test_unknown_platform_still_refuses(self):
        self.update(
            'backend/runtime_images.json', {'services': {'other': {'platform': 'unknown', 'current_image': 'backend'}}}
        )
        self.assertEqual(self.check(), (False, 'unread', {'what': 'other', 'reason': 'platform_unknown'}))

    def test_cloud_run_projects_secrets_before_subprocess_output(self):
        secret = 'SECRET_LOOKING_VALUE_MUST_NEVER_ESCAPE'
        for platform in ('revision', 'job'):
            if platform == 'job':
                self.evidence['revision']['spec']['containers'][0]['env'] = [
                    {'name': 'OMI_BACKEND_RELEASE_SHA', 'value': 'SERVING'}
                ]
                self.use_job()
                container = self.evidence['job']['spec']['template']['spec']['template']['spec']['containers'][0]
            else:
                container = self.evidence['revision']['spec']['containers'][0]
            container['env'].append({'name': 'PRIVATE_API_KEY', 'value': secret})
            original = self.runner

            def runner(argv, **kwargs):
                response = original(argv, **kwargs)
                self.assertNotIn(secret, response.stdout)
                self.assertNotIn(secret, response.stderr)
                return response

            for malformed in (False, True):
                with self.subTest(platform=platform, malformed=malformed):
                    if malformed:
                        container['env'][0]['value'] = {'malformed': True}
                    output = io.StringIO()
                    with patch.object(self, 'runner', runner), redirect_stdout(output):
                        result = self.check()
                        self.assertEqual(lp.report(result), 4 if malformed else 0)
                    self.assertNotIn(secret, output.getvalue())
                    self.assertNotIn(secret, repr(result))

    def test_reader_newer_than_serving_refused(self):
        self.serving = self.a
        ok, token, detail = self.check()
        self.assertFalse(ok)
        self.assertEqual(token, 'not_live')
        self.assertEqual(detail['requires'], self.b[:7])
        self.assertEqual(detail['serving'], self.a[:7])
        self.assertFalse(self.queries)

    def test_key_unread_even_if_only_tests_reference_it(self):
        self.update('backend/tests/test_only.py', '"typo"')
        self.assertEqual(self.check('typo')[1], 'key_unread')
        self.assertTrue(all(c[0] == 'git' for c in self.calls))

    def test_split_traffic_proves_every_serving_arm(self):
        traffic = self.evidence['service']['status']['traffic']
        traffic[0]['percent'] = 90
        traffic.append({'percent': 10, 'revisionName': 'backend-arm-two'})
        self.assertTrue(self.check()[0])
        # The older arm is described but lacks the required commits.
        base = self.runner

        def runner(argv, **kwargs):
            if argv[:4] == ['gcloud', 'run', 'revisions', 'describe'] and argv[4] == 'backend-arm-two':
                doc = copy.deepcopy(self.evidence['revision'])
                for container in doc['spec']['containers']:
                    container['env'] = [{'name': 'OMI_BACKEND_RELEASE_SHA', 'value': self.a}]
                return subprocess.CompletedProcess(argv, 0, json.dumps(doc), '')
            return base(argv, **kwargs)

        with patch.object(self, 'runner', runner):
            result = self.check()
        self.assertEqual(result[1], 'not_live')
        self.assertEqual(result[2]['serving'], self.a[:7])
        self.assertEqual(result[2]['requires'], self.b[:7])

    def test_pl523_pl870_role_image_cutover_proves_each_serving_arm(self):
        self.write('backend/utils/rollout/runtime_percent.py', 'def write_ramp(): pass')
        self.write('backend/config/reader.py', '"utils.rollout.runtime_percent"')
        reader = self.commit('add the runtime reader')
        self.write('backend/database/rollout_cohorts.py', 'RAMP_NAMES = ("batch-pipeline",)')
        schema = self.commit('add the ramp name schema')
        self.evidence['service']['status']['traffic'] = [
            {'percent': 90, 'revisionName': 'backend-serving'},
            {'percent': 10, 'revisionName': 'backend-canary'},
        ]
        digest = 'sha256:' + 'f' * 64
        image = f'us-docker.pkg.dev/fixture/runtime/backend-api@{digest}'
        canary = {'spec': {'containers': [{'image': image, 'env': []}]}}
        run_fixture = self.runner
        fetch_fixture = self.fetch

        def runner(argv, **kwargs):
            if argv[:5] == ['gcloud', 'run', 'revisions', 'describe', 'backend-canary']:
                return subprocess.CompletedProcess(argv, 0, json.dumps(canary), '')
            return run_fixture(argv, **kwargs)

        def fetch(request, **kwargs):
            path = urlparse(request.full_url).path
            if '/manifests/' in path:
                self.assertEqual(path, f'/v2/fixture/runtime/backend-api/manifests/{digest}')
                self.assertIn('application/vnd.oci.image.manifest.v1+json', request.get_header('Accept'))
            if '/blobs/' in path:
                config_digest = self.evidence['manifest']['config']['digest']
                self.assertEqual(path, f'/v2/fixture/runtime/backend-api/blobs/{config_digest}')
            return fetch_fixture(request, **kwargs)

        with patch.object(self, 'runner', runner), patch.object(self, 'fetch', fetch):
            for current_image in ('backend', 'backend-api'):
                with self.subTest(current_image=current_image):
                    self.update(
                        'backend/runtime_images.json',
                        {
                            'services': {
                                'backend': {
                                    'platform': 'cloud-run',
                                    'image': 'backend-api',
                                    'current_image': current_image,
                                }
                            }
                        },
                    )
                    self.serving = schema
                    serving = self.evidence['revision']['spec']['containers'][0]
                    serving['image'] = f'gcr.io/based-hardware/{current_image}:unbound'
                    config = self.evidence['config']['config']
                    config['Labels'] = {'org.opencontainers.image.revision': schema}
                    ok, token, detail = self.check('batch-pipeline')
                    self.assertTrue(ok, (token, detail))
                    self.assertEqual(detail['oldest_serving'], schema[:7])
                    scrape_query = 'up{job="cloud-run-application-metrics",service_name="backend"}'
                    ramp_query = 'omi_runtime_percent{name="batch-pipeline"}'
                    self.assertEqual(
                        self.queries,
                        [scrape_query, f'timestamp({scrape_query})', ramp_query, f'timestamp({ramp_query})'],
                    )

                    self.queries.clear()
                    self.refresh_scrape_timestamps(age=1200)
                    ok, token, detail = self.check('batch-pipeline')
                    self.assertEqual((ok, token), (False, 'scrape_targets_missing'))
                    self.assertEqual((detail['expected'], detail['missing'], detail['stale']), (1, 1, 1))
                    self.assertEqual(self.queries, [scrape_query, f'timestamp({scrape_query})'])

                    self.refresh_scrape_timestamps()
                    self.queries.clear()
                    config['Labels'] = {'org.opencontainers.image.revision': reader}
                    ok, token, detail = self.check('batch-pipeline')
                    self.assertEqual((ok, token), (False, 'not_live'))
                    self.assertEqual((detail['serving'], detail['requires']), (reader[:7], schema[:7]))
                    self.assertFalse(self.queries)

                    config['Labels'] = {}
                    ok, token, detail = self.check('batch-pipeline')
                    self.assertEqual((ok, token), (False, 'commit_unbound'))
                    self.assertEqual(detail['image'], digest.removeprefix('sha256:')[:12])
                    self.assertFalse(self.queries)

    def test_traffic_arm_without_a_revision_is_unreadable(self):
        self.evidence['service']['status']['traffic'].append({'percent': 10})
        result = self.check()
        self.assertEqual(result[1], 'not_live')
        self.assertEqual(result[2]['serving'], 'unknown')
        self.assertFalse(self.queries)

    def test_out_of_scope_entry_is_not_a_scrape_gate(self):
        self.update(
            'backend/charts/monitoring/expected-targets.prod.yaml',
            {
                'scrape_jobs': [
                    {
                        'name': 'cloud-run-application-metrics',
                        'source': 'prometheus.googleapis.com/omi_',
                        'ramp_coverage': 'outside',
                        'ramp_coverage_reason': 'fixture: not routing evidence',
                    }
                ]
            },
        )
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertTrue(self.check()[0])
        self.assertIn('RAMP_PREFLIGHT NOTE scrape_out_of_scope job=cloud-run-application-metrics', output.getvalue())
        self.assertEqual(self.queries, ['omi_example_total'])

    def test_unresolved_serving_commit(self):
        self.serving = 'f' * 40
        self.assertEqual(self.check()[1], 'commit_unbound')

    def test_cloud_run_requires_each_deployed_service_and_ignores_completed_job(self):
        self.update(
            'backend/runtime_images.json',
            {
                'services': {
                    'backend': {'platform': 'cloud-run', 'current_image': 'backend'},
                    'sync': {'platform': 'cloud-run', 'current_image': 'backend', 'deployed_as': 'backend-sync'},
                }
            },
        )
        samples = {'backend': 1, 'notifications-job': 0}

        def latest(query):
            return [
                {'metric': {'service_name': name}, 'value': value, 'age': 0}
                for name, value in samples.items()
                if 'service_name=' not in query or f'service_name="{name}"' in query
            ]

        with patch.object(lp.Prover, 'metric_latest', side_effect=latest):
            samples['backend-sync'] = 1
            self.assertTrue(self.check()[0])
            samples['backend-sync'] = 0
            ok, token, detail = self.check()
            self.assertEqual((ok, token, detail['down']), (False, 'scrape_dead', 1))
            del samples['backend-sync']
            ok, token, detail = self.check()
            self.assertEqual((ok, token, detail['up']), (False, 'scrape_dead', 'absent'))

    def test_absent_cloud_run_scrape_requires_proven_zero_capacity(self):
        query = (
            'run_googleapis_com:container_instance_count{monitored_resource="cloud_run_revision",'
            'service_name="backend",location="us-central1"}'
        )
        zero = {'value': 0, 'age': 10}
        for counts, expected in [
            ([zero], 'pass'),
            ([], 'scrape_dead'),
            ([zero, {'value': 1, 'age': 10}], 'scrape_dead'),
            ([{'value': 0, 'age': 600}], 'scrape_dead'),
        ]:
            with self.subTest(counts=counts), patch.object(
                lp.Prover, 'metric_latest', side_effect=[[], counts]
            ) as latest:
                self.assertEqual(self.check()[1], expected)
                latest.assert_called_with(query)

    def test_up_zero_absent_empty_or_nan(self):
        for result, expected in [
            ([], 'scrape_dead'),
            ([{'values': [[1, '0']]}], 'scrape_dead'),
            ([{'values': []}], 'scrape_dead'),
            ([{'values': [[1, 'NaN']]}], 'unread'),
        ]:
            with self.subTest(result=result):
                self.up = {'status': 'success', 'data': {'resultType': 'matrix', 'result': result}}
                self.assertEqual(self.check()[1], expected)

    def test_stale_up_sample_refuses_scrape(self):
        # A target that stops reporting keeps its last value; age is the answer.
        self.refresh_scrape_timestamps(age=600)
        result = self.check()
        self.assertEqual(result[1], 'scrape_targets_missing')
        self.assertEqual((result[2]['expected'], result[2]['missing'], result[2]['stale']), (1, 1, 1))
        self.refresh_scrape_timestamps()
        self.assertTrue(self.check()[0])

    def test_fresh_evaluation_step_cannot_launder_an_old_raw_sample(self):
        # A range reply stamps every point with the step time and reuses the last
        # raw sample, so this fixture answers at "now" with an up=1 whose raw
        # sample is 20 minutes old. Only the raw stamp may let it testify.
        now = time.time()
        self.up['data']['result'] = [{'metric': {}, 'values': [[now - 1200, '1']]}]
        result = self.check()
        self.assertEqual(result[1], 'scrape_targets_missing')
        self.assertEqual((result[2]['expected'], result[2]['missing'], result[2]['stale']), (1, 1, 1))
        self.assertIn('timestamp(up{job="cloud-run-application-metrics",service_name="backend"})', self.queries)

    def gke_with_up_series(self, up_series):
        """batch-pipeline-worker runtime with an explicit per-pod up window."""
        self.update(
            'backend/runtime_images.json',
            {'services': {'batch-pipeline-worker': {'platform': 'gke', 'current_image': 'batch-pipeline-worker'}}},
        )
        for index, pod in enumerate(self.evidence['pods']['items']):
            pod['metadata'] = {'name': f'batch-pipeline-worker-{index}'}
            for container in pod['spec']['containers']:
                container['image'] = 'gcr.io/based-hardware/batch-pipeline-worker:' + self.serving[:7]
        self.up['data']['result'] = up_series
        self.refresh_scrape_timestamps()

    def test_stale_sample_beside_healthy_siblings_refuses(self):
        # Two live pods, two up series: one fresh, one hours old. An aggregate
        # min(up) would report 1 and hide the stale target.
        pods = self.evidence['pods']['items']
        pods.append(copy.deepcopy(pods[0]))
        self.gke_with_up_series([{'metric': {}, 'values': [[1, '1']]}])
        now = time.time()
        self.up['data']['result'] = [
            {'metric': {'pod': 'batch-pipeline-worker-0'}, 'values': [[now, '1']]},
            {'metric': {'pod': 'batch-pipeline-worker-1'}, 'values': [[now - 4000, '1']]},
        ]
        result = self.check()
        self.assertEqual(result[1], 'scrape_targets_missing')
        self.assertEqual((result[2]['expected'], result[2]['missing'], result[2]['stale']), (2, 1, 1))

    def test_missing_target_beside_healthy_siblings_refuses(self):
        # Two live pods but only one up series: the vanished target has no series
        # at all, which an aggregate cannot distinguish from a healthy job.
        pods = self.evidence['pods']['items']
        pods.append(copy.deepcopy(pods[0]))
        self.gke_with_up_series([])
        now = time.time()
        self.up['data']['result'] = [{'metric': {'pod': 'batch-pipeline-worker-0'}, 'values': [[now, '1']]}]
        result = self.check()
        self.assertEqual(result[1], 'scrape_targets_missing')
        self.assertEqual((result[2]['expected'], result[2]['missing'], result[2]['series']), (2, 1, 1))

    def test_presence_matches_pod_label_not_instance(self):
        # A GKE target's `instance` is its address, not the pod name; presence
        # must read the scrape configuration's `pod` label or a healthy scrape
        # with instance=IP:port reads as missing (F1).
        self.gke_with_up_series([])
        now = time.time()
        self.up['data']['result'] = [
            {
                'metric': {'pod': 'batch-pipeline-worker-0', 'instance': '10.44.2.7:9100'},
                'values': [[now, '1']],
            }
        ]
        result = self.check()
        self.assertTrue(result[0], result[1])
        self.assertEqual(result[2]['series'], 1)

    def pending_pod(self, name, node=None):
        """A pod the deployment created; no node means the scheduler skipped it."""
        spec = {'containers': [{'name': 'batch-pipeline-worker', 'image': 'batch-pipeline-worker'}]}
        if node:
            spec['nodeName'] = node
        return {'metadata': {'name': name}, 'spec': spec, 'status': {'phase': 'Pending'}}

    def test_unscheduled_pods_report_capacity_instead_of_missing_targets(self):
        # The deployment's replica count includes pods the scheduler cannot place;
        # they have no address and can never appear in a scrape, so counting them
        # as expected refuses the job while every running pod is covered (SCA-5183).
        pods = self.evidence['pods']['items']
        pods.extend(self.pending_pod(f'batch-pipeline-worker-pending-{index}') for index in range(5))
        self.gke_with_up_series([])
        now = time.time()
        self.up['data']['result'] = [
            {'metric': {'pod': 'batch-pipeline-worker-0'}, 'values': [[now, '1']]},
        ]
        output = io.StringIO()
        with redirect_stdout(output):
            result = self.check()
        self.assertTrue(result[0], result[1])
        self.assertIn(
            'RAMP_PREFLIGHT NOTE scrape_capacity job=batch-pipeline-worker-metrics running=1'
            ' unscheduled=5 starting=0',
            output.getvalue(),
        )

    def test_scheduled_starting_pod_reports_capacity_without_refusing(self):
        # A bound pod is not a target until it runs, but it is also not evidence
        # that a covered target vanished.
        pods = self.evidence['pods']['items']
        pods.append(self.pending_pod('batch-pipeline-worker-starting-0', node='gke-prod-node-1'))
        self.gke_with_up_series([])
        now = time.time()
        self.up['data']['result'] = [
            {'metric': {'pod': 'batch-pipeline-worker-0'}, 'values': [[now, '1']]},
        ]
        output = io.StringIO()
        with redirect_stdout(output):
            result = self.check()
        self.assertTrue(result[0], result[1])
        self.assertIn('running=1 unscheduled=0 starting=1', output.getvalue())

    def test_no_running_target_refuses_even_with_a_fresh_series(self):
        # A job keeps answering from the last series of a pod that is gone. With
        # every pod still waiting there is no running target, so no per-pod
        # coverage exists to grant and a fresh sibling series cannot stand in.
        self.evidence['pods']['items'] = [
            self.pending_pod(f'batch-pipeline-worker-pending-{index}') for index in range(3)
        ]
        self.gke_with_up_series([])
        now = time.time()
        self.up['data']['result'] = [
            {'metric': {'pod': 'batch-pipeline-worker-gone'}, 'values': [[now, '1']]},
        ]
        result = self.check()
        self.assertEqual(result[1], 'scrape_no_running_target')
        self.assertEqual((result[2]['unscheduled'], result[2]['starting'], result[2]['series']), (3, 0, 1))

    def test_only_terminating_pods_refuse_even_with_a_fresh_series(self):
        # F1: a pod on its way out contributes no target, so a runtime whose every
        # pod is terminating must not fall through to the empty-expected sample
        # check, where a departed pod's leftover series would pass the write.
        pod = self.pending_pod('batch-pipeline-worker-terminating-0')
        self.evidence['pods']['items'] = [pod]
        self.gke_with_up_series([])
        # Set after the helper, which rewrites metadata to name each fixture pod.
        pod['metadata']['deletionTimestamp'] = '2026-11-30T17:00:00Z'
        now = time.time()
        self.up['data']['result'] = [
            {'metric': {'pod': pod['metadata']['name']}, 'values': [[now, '1']]},
        ]
        result = self.check()
        self.assertEqual(result[1], 'scrape_no_running_target')
        self.assertEqual(result[2]['pods'], 1)

    def test_unknown_phase_pod_must_prove_coverage(self):
        # F2: Unknown is what Kubernetes reports when a node stops answering for a
        # pod that was serving, so it must still carry a fresh series instead of
        # being folded into capacity.
        pod = self.pending_pod('batch-pipeline-worker-unknown-0')
        pod['status']['phase'] = 'Unknown'
        self.evidence['pods']['items'] = [pod]
        self.gke_with_up_series([])
        now = time.time()
        self.up['data']['result'] = [
            {'metric': {'pod': 'batch-pipeline-worker-other'}, 'values': [[now, '1']]},
        ]
        result = self.check()
        self.assertEqual(result[1], 'scrape_targets_missing')
        self.assertEqual((result[2]['expected'], result[2]['missing']), (1, 1))

    def test_target_with_unreadable_phase_still_requires_coverage(self):
        # Only an explicit Pending/Unknown phase is capacity; a malformed pod
        # cannot excuse a vanished target.
        self.evidence['pods']['items'][0]['status'] = {}
        self.gke_with_up_series([])
        now = time.time()
        self.up['data']['result'] = [
            {'metric': {'pod': 'batch-pipeline-worker-other'}, 'values': [[now, '1']]},
        ]
        result = self.check()
        self.assertEqual(result[1], 'scrape_targets_missing')
        self.assertEqual((result[2]['expected'], result[2]['missing']), (1, 1))

    def test_metric_empty_zero_and_non_matrix(self):
        for result in ([], [{'values': [[1, '0']]}]):
            self.clean = {'status': 'success', 'data': {'resultType': 'matrix', 'result': result}}
            self.assertEqual(self.check()[1], 'metric_dead')
        self.clean = {'status': 'error'}
        self.assertEqual(self.check()[1], 'unread')

    def test_no_metric_token_notes_and_skips(self):
        self.update(
            'config/feature-flags.yaml', {'flags': [{'key': 'feature', 'ramp': {'clean_metric': 'watch errors'}}]}
        )
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertTrue(self.check()[0])
        self.assertIn('RAMP_PREFLIGHT NOTE metric_unparsed key=feature', output.getvalue())
        self.assertEqual(len(self.queries), 2)

    def test_no_ramp_only_checks_scrapes(self):
        self.update('config/feature-flags.yaml', {'flags': [{'key': 'feature'}]})
        self.assertTrue(self.check()[0])
        self.assertEqual(len(self.queries), 2)

    def test_missing_inventory_job_refused_and_overridable(self):
        self.update('backend/charts/monitoring/expected-targets.prod.yaml', {'scrape_jobs': []})
        self.assertEqual(self.check()[1:], ('scrape_unknown', {'runtime': 'backend'}))
        result = self.check(accept_not_live='Deliberate operator exception')
        self.assertEqual(result[1], 'override')
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(lp.report(result), 0)
        self.assertTrue(
            output.getvalue().startswith('RAMP_PREFLIGHT OVERRIDE key=feature reason=Deliberate operator exception')
        )

    def test_unread_transport_and_override_reason_preserved(self):
        def fail(*a, **kw):
            raise OSError('private SDK message must never print')

        with patch.object(self, 'runner', fail):
            result = self.check()
            self.assertEqual(result[1], 'unread')
            self.assertEqual(lp.report(result), 4)
            result = self.check(accept_not_live='Deliberate operator exception')
            self.assertTrue(result[0])
            self.assertEqual(result[2]['reason'], 'Deliberate operator exception')
        with self.assertRaises(ValueError):
            self.check(accept_not_live='too short')
        self.assertEqual(
            lp.override_reason('gate_pass', 'Deliberate operator exception'),
            'gate_pass accept_not_live:Deliberate operator exception',
        )

    def test_truncated_http_response_is_unread(self):
        def truncated(*args, **kwargs):
            raise http.client.IncompleteRead(b'fixture', 10)

        with patch.object(self, 'fetch', truncated):
            result = self.check()
        self.assertEqual(result, (False, 'unread', {'what': 'prometheus', 'reason': 'transport_failed'}))

    def test_digest_tree_binding_and_unlabelled_digest(self):
        self.update(
            'backend/runtime_images.json',
            {'services': {'batch-pipeline-worker': {'platform': 'gke', 'current_image': 'batch-pipeline-worker'}}},
        )
        self.evidence['config']['config']['Labels']['omi.release.tree'] = self.git('rev-parse', 'HEAD^{tree}')
        self.assertTrue(self.check()[0])
        self.evidence['config']['config']['Labels'] = {}
        self.assertEqual(self.check()[1], 'commit_unbound')

    def test_all_gke_replicas_must_contain_required_commit(self):
        self.update(
            'backend/runtime_images.json',
            {'services': {'batch-pipeline-worker': {'platform': 'gke', 'current_image': 'batch-pipeline-worker'}}},
        )
        pods = self.evidence['pods']['items']
        pods[0]['spec']['containers'][0]['image'] = 'gcr.io/based-hardware/batch-pipeline-worker:' + self.b[:7]
        old = copy.deepcopy(pods[0])
        old['spec']['containers'][0]['image'] = 'gcr.io/based-hardware/batch-pipeline-worker:' + self.a[:7]
        pods.append(old)
        self.assertEqual(self.check()[1], 'not_live')
        self.evidence['pods']['items'] = []
        self.assertEqual(self.check()[1], 'not_live')

    def test_cloud_run_image_tag_and_revision_label_fallback(self):
        container = self.evidence['revision']['spec']['containers'][0]
        container['env'] = []
        self.assertTrue(self.check()[0])
        container['image'] = 'gcr.io/based-hardware/backend:unbound'
        self.evidence['revision']['metadata']['labels']['commit-sha'] = self.b
        self.assertTrue(self.check()[0])
        self.evidence['revision']['metadata']['labels']['commit-sha'] = self.a
        self.assertEqual(self.check()[1], 'not_live')

    def add_ramp_reader_and_name_schema(self):
        self.write('backend/config/reader.py', '"utils.rollout.runtime_percent"')
        self.write('backend/utils/rollout/runtime_percent.py', 'def write_ramp(): pass')
        self.write('backend/database/rollout_cohorts.py', 'RAMP_NAMES = ("batch-pipeline",)')
        self.b = self.commit('ramp reader and name schema')
        self.git('update-ref', 'refs/heads/main', self.b)
        self.serving = self.b

    def test_ramp_reader_and_name_schema_are_both_bound(self):
        self.add_ramp_reader_and_name_schema()
        self.serving = self.a
        self.assertEqual(self.check('batch-pipeline')[1], 'not_live')
        self.serving = self.b
        self.assertTrue(self.check('batch-pipeline')[0])
        self.assertIn('omi_runtime_percent{name="batch-pipeline"}', self.queries)

    def test_ramp_fresh_zero_gauge_passes(self):
        self.add_ramp_reader_and_name_schema()
        self.ramp_series[0]['values'] = [[time.time(), '0']]
        ok, token, detail = self.check('batch-pipeline')
        self.assertTrue(ok, (token, detail))
        self.assertEqual(detail['series'], 1)

    def test_ramp_missing_gauge_refuses(self):
        self.add_ramp_reader_and_name_schema()
        self.ramp_series = []
        self.assertEqual(self.check('batch-pipeline')[:2], (False, 'metric_dead'))

    def test_ramp_stale_zero_gauge_refuses(self):
        self.add_ramp_reader_and_name_schema()
        self.ramp_series[0]['values'] = [[time.time() - lp.SCRAPE_STALE_SECONDS - 1, '0']]
        self.assertEqual(self.check('batch-pipeline')[:2], (False, 'metric_dead'))

    def test_deadline_and_malformed_payload_are_unread(self):
        self.assertEqual(self.check(deadline_min=0)[1], 'unread')
        self.evidence['revision'] = {'spec': {}}
        self.assertEqual(self.check()[1], 'unread')

    def test_refusal_and_pass_line_exit_codes(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.serving = self.a
            self.assertEqual(lp.report(self.check()), 3)
            self.serving = self.b
            self.assertEqual(lp.report(self.check()), 0)
        self.assertIn('RAMP_PREFLIGHT REFUSE not_live key=feature runtime=cloud-run/backend', output.getvalue())
        self.assertIn('RAMP_PREFLIGHT PASS key=feature runtimes=1', output.getvalue())

    def test_registry_row_addition_binds_newer_commit(self):
        self.update('config/feature-flags.yaml', {'flags': []})
        previous = self.b
        self.write('config/feature-flags.yaml', json.dumps({'flags': [{'key': 'feature'}]}, separators=(',', ':')))
        self.b = self.commit('add registry row to existing file')
        self.git('update-ref', 'refs/heads/main', self.b)
        self.serving = previous
        result = self.check()
        self.assertEqual(result[1], 'not_live')
        self.assertEqual(result[2]['requires'], self.b[:7])

    def test_parallel_reader_and_registry_commits_must_both_be_live(self):
        self.git('checkout', '-q', '-b', 'parallel-base', self.a)
        self.write('config/feature-flags.yaml', json.dumps({'flags': [{'key': 'other'}]}, separators=(',', ':')))
        base = self.commit('base without reader or registry row')
        self.git('checkout', '-q', '-b', 'reader-source')
        self.write('backend/utils/reader.py', 'flag = "feature"\n')
        reader = self.commit('introduce reader on one branch')
        self.git('checkout', '-q', '-b', 'registry-source', base)
        self.write('config/feature-flags.yaml', json.dumps({'flags': [{'key': 'feature'}]}, separators=(',', ':')))
        registry = self.commit('introduce registry on parallel branch')
        self.git(
            '-c',
            'user.name=Fixture',
            '-c',
            'user.email=fixture@example.invalid',
            'merge',
            '--no-ff',
            '-q',
            '-m',
            'join reader and registry',
            'reader-source',
        )
        self.b = self.git('rev-parse', 'HEAD')
        self.git('update-ref', 'refs/heads/main', self.b)
        self.serving = reader
        result = self.check()
        self.assertEqual(result[1], 'not_live')
        self.assertEqual(result[2]['requires'], registry[:7])
        self.serving = self.b
        self.assertTrue(self.check()[0])

    def test_registry_request_advertises_oci_media_types(self):
        seen = {}

        def fetch(request, **kwargs):
            seen['accept'] = request.get_header('Accept')
            return {'ok': True}

        prover = lp.Prover(self.repo, 'origin/main', 'project', 'region', 5, self.runner, fetch)
        prover.access_token = 'fixture-token'
        self.assertEqual(prover.request('https://gcr.io/v2/repo/manifests/sha256:0', registry=True), {'ok': True})
        for media in (
            'application/vnd.docker.distribution.manifest.v2+json',
            'application/vnd.oci.image.manifest.v1+json',
            'application/vnd.oci.image.index.v1+json',
        ):
            self.assertIn(media, seen['accept'])

    def test_registry_refusal_keeps_its_http_status(self):
        def refuse(request, **kwargs):
            raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, None)

        prover = lp.Prover(self.repo, 'origin/main', 'project', 'region', 5, self.runner, refuse)
        prover.access_token = 'fixture-token'
        with self.assertRaises(lp.Unread) as raised:
            prover.request('https://gcr.io/v2/repo/manifests/sha256:0', registry=True)
        self.assertEqual((raised.exception.what, raised.exception.reason), ('image', 'http_404'))

    def test_timeout_is_named_not_command_failed(self):
        def slow(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, kwargs['timeout'])

        prover = lp.Prover(self.repo, 'origin/main', 'project', 'region', 5, slow, self.fetch)
        with self.assertRaises(lp.Unread) as raised:
            prover.command(['git', 'log', '-1'])
        self.assertEqual((raised.exception.what, raised.exception.reason), ('git', 'timeout'))
        with self.assertRaises(lp.Unread) as raised:
            prover.ancestor(self.a, self.b)
        self.assertEqual((raised.exception.what, raised.exception.reason), ('git', 'timeout'))

    def test_gke_release_env_binds_promoted_digest(self):
        self.update(
            'backend/runtime_images.json',
            {'services': {'batch-pipeline-worker': {'platform': 'gke', 'current_image': 'batch-pipeline-worker'}}},
        )
        container = self.evidence['pods']['items'][0]['spec']['containers'][0]
        container['image'] = 'gcr.io/based-hardware/batch-pipeline-worker@sha256:' + 'f' * 64
        self.evidence['config']['config']['Labels'] = {}
        self.assertEqual(self.check()[1], 'commit_unbound')
        container['env'] = [{'name': 'OMI_BACKEND_RELEASE_SHA', 'value': self.b}]
        self.assertTrue(self.check()[0])
        container['env'] = [{'name': 'OMI_BACKEND_RELEASE_SHA', 'value': self.a}]
        self.assertEqual(self.check()[1], 'not_live')

    def test_promoted_digest_binds_through_build_provenance(self):
        self.update(
            'backend/runtime_images.json',
            {'services': {'batch-pipeline-worker': {'platform': 'gke', 'current_image': 'batch-pipeline-worker'}}},
        )
        container = self.evidence['pods']['items'][0]['spec']['containers'][0]
        platform = 'sha256:' + 'a' * 64
        attestation = 'sha256:' + 'b' * 64
        statement_digest = 'sha256:' + 'c' * 64
        container['image'] = 'gcr.io/based-hardware/batch-pipeline-worker@sha256:' + 'f' * 64
        container['env'] = []
        self.evidence['config']['config']['Labels'] = {}
        index = {
            'manifests': [
                {'digest': platform, 'platform': {'os': 'linux', 'architecture': 'amd64'}},
                {
                    'digest': attestation,
                    'platform': {'os': 'unknown', 'architecture': 'unknown'},
                    'annotations': {
                        'vnd.docker.reference.type': 'attestation-manifest',
                        'vnd.docker.reference.digest': platform,
                    },
                },
            ]
        }

        original = self.fetch
        provenance = {'revision': self.b}

        def fetch(request, **kwargs):
            url = request.full_url
            if f'/manifests/{platform}' in url:
                return self.evidence['manifest']
            if f'/manifests/{attestation}' in url:
                return {'layers': [{'mediaType': 'application/vnd.in-toto+json', 'digest': statement_digest}]}
            if f'/blobs/{statement_digest}' in url:
                return {
                    'subject': [{'name': 'batch-pipeline-worker', 'digest': {'sha256': platform.split(':', 1)[1]}}],
                    'predicate': {
                        'runDetails': {
                            'metadata': {
                                'buildkit_metadata': {
                                    'vcs': {
                                        'source': 'https://github.com/BasedHardware/omi',
                                        'revision': provenance['revision'],
                                    }
                                }
                            }
                        }
                    },
                }
            if '/blobs/' in url:
                return self.evidence['config']
            if '/manifests/' in url:
                return index
            return original(request, **kwargs)

        with patch.object(self, 'fetch', fetch):
            self.assertTrue(self.check()[0])
        provenance['revision'] = self.a
        with patch.object(self, 'fetch', fetch):
            self.assertEqual(self.check()[1], 'not_live')

    def test_provenance_binds_the_selected_platform_attestation_only(self):
        # A multi-arch index carries one attestation per platform. The sibling
        # platform's statement is not evidence about the image this runtime
        # serves, so its revision must never bind.
        self.update(
            'backend/runtime_images.json',
            {'services': {'batch-pipeline-worker': {'platform': 'gke', 'current_image': 'batch-pipeline-worker'}}},
        )
        container = self.evidence['pods']['items'][0]['spec']['containers'][0]
        amd64 = 'sha256:' + 'a' * 64
        arm64 = 'sha256:' + 'd' * 64
        amd_attestation = 'sha256:' + 'b' * 64
        arm_attestation = 'sha256:' + 'e' * 64
        amd_statement = 'sha256:' + 'c' * 64
        arm_statement = 'sha256:' + '9' * 64
        container['image'] = 'gcr.io/based-hardware/batch-pipeline-worker@sha256:' + 'f' * 64
        container['env'] = []
        self.evidence['config']['config']['Labels'] = {}
        attestation_entry = lambda digest, described: {
            'digest': digest,
            'platform': {'os': 'unknown', 'architecture': 'unknown'},
            'annotations': {
                'vnd.docker.reference.type': 'attestation-manifest',
                'vnd.docker.reference.digest': described,
            },
        }
        state = {
            'index': {
                'manifests': [
                    {'digest': amd64, 'platform': {'os': 'linux', 'architecture': 'amd64'}},
                    {'digest': arm64, 'platform': {'os': 'linux', 'architecture': 'arm64'}},
                    attestation_entry(amd_attestation, amd64),
                    attestation_entry(arm_attestation, arm64),
                ]
            },
            'statements': {
                amd_statement: amd64,
                arm_statement: arm64,
            },
            'revisions': {amd64: self.b, arm64: self.a},
        }

        def statement(subject, revision):
            return {
                'subject': [{'name': 'batch-pipeline-worker', 'digest': {'sha256': subject.split(':', 1)[1]}}],
                'predicate': {'runDetails': {'metadata': {'buildkit_metadata': {'vcs': {'revision': revision}}}}},
            }

        original = self.fetch

        def fetch(request, **kwargs):
            url = request.full_url
            if f'/manifests/{amd64}' in url:
                return self.evidence['manifest']
            if f'/manifests/{arm64}' in url:
                return {'config': {'digest': 'sha256:' + '7' * 64}}
            if f'/manifests/{amd_attestation}' in url:
                return {'layers': [{'mediaType': 'application/vnd.in-toto+json', 'digest': amd_statement}]}
            if f'/manifests/{arm_attestation}' in url:
                return {'layers': [{'mediaType': 'application/vnd.in-toto+json', 'digest': arm_statement}]}
            if f'/blobs/{amd_statement}' in url:
                subject = state['statements'][amd_statement]
                return statement(subject, state['revisions'][subject])
            if f'/blobs/{arm_statement}' in url:
                subject = state['statements'][arm_statement]
                return statement(subject, state['revisions'][subject])
            if '/blobs/' in url:
                return self.evidence['config']
            if '/manifests/' in url:
                return state['index']
            return original(request, **kwargs)

        with patch.object(self, 'fetch', fetch):
            self.assertTrue(self.check()[0])

        # Only the sibling platform's provenance exists: refuse instead of binding it.
        state['index']['manifests'] = [
            entry for entry in state['index']['manifests'] if entry['digest'] != amd_attestation
        ]
        with patch.object(self, 'fetch', fetch):
            self.assertEqual(self.check()[1], 'commit_unbound')

        # The selected platform's own statement, but naming another digest: refuse.
        state['index']['manifests'].append(attestation_entry(amd_attestation, amd64))
        state['statements'][amd_statement] = arm64
        with patch.object(self, 'fetch', fetch):
            self.assertEqual(self.check()[1], 'commit_unbound')

    def test_scrape_entry_matcher_is_queried_instead_of_its_name(self):
        self.update(
            'backend/charts/monitoring/expected-targets.prod.yaml',
            {
                'scrape_jobs': [
                    {
                        'name': 'cloud-run-application-metrics',
                        'source': 'prometheus.googleapis.com/omi_',
                        'job_matcher': 'job=~"omi-cloud-run-application-metrics"',
                    }
                ]
            },
        )
        self.assertTrue(self.check()[0])
        self.assertEqual(self.queries[0], 'up{job=~"omi-cloud-run-application-metrics",service_name="backend"}')

    def test_reviewed_scope_follows_installed_consumers(self):
        inventory = json.loads((Path(lp.ROOT) / 'backend/runtime_images.json').read_text())

        def names(*paths, **kwargs):
            return {r['name'] for r in lp.runtime_roster(list(paths), inventory, **kwargs)}

        self.assertEqual(names('backend/llm_gateway/main.py'), {'llm-gateway'})
        self.assertEqual(names('backend/pusher/main.py'), {'pusher'})
        self.assertEqual(names('backend/scripts/record_seal_worker.py'), {'record-seal-worker'})
        self.assertEqual(names('backend/parakeet/main.py'), set())
        self.assertEqual(names('backend/scripts/verify_pusher_cohost_env_diff.py'), set())
        self.assertIn('backend', names('backend/scripts/no_contract.py'))
        self.assertEqual(names('backend/edge/src/main.rs', image_paths=True), set())
        self.assertNotIn('listen-edge', names('backend/utils/stt/assets/silero_vad.onnx', image_paths=True))
        inventory['services']['listen-edge']['installed'] = True
        self.assertEqual(names('backend/edge/src/main.rs', image_paths=True), {'listen-edge'})
        self.assertEqual(names('backend/edge/src/main.rs'), set())
        self.assertNotIn('llm-gateway', names('backend/routers/users.py'))
        self.assertIn('llm-gateway', names('backend/routers/users.py', legacy=True))
        shared = names('backend/omi_logging.py')
        self.assertLessEqual({'backend', 'llm-gateway', 'pusher', 'record-seal-worker'}, shared)
        self.assertNotIn('parakeet', shared)
        for unknown in ('backend/pusher_extra/new.py', 'backend/new.py'):
            self.assertLessEqual({'backend', 'llm-gateway', 'pusher', 'record-seal-worker'}, names(unknown))
        inventory['derived_services']['record-seal-worker']['source_paths'] = []
        with self.assertRaises(ValueError):
            names('backend/pusher/main.py')

    def test_runtime_roster_fixture(self):
        inventory = json.loads((FIXTURES / 'roster.json').read_text())
        self.assertNotIn('record-seal-worker', inventory['services'])
        names = lambda path: {r['name'] for r in lp.runtime_roster([path], inventory)}
        self.assertEqual(
            names('backend/utils/reader.py'),
            {'backend', 'backend-listen', 'pusher', 'batch-pipeline-worker', 'record-seal-worker'},
        )
        self.assertEqual(names('backend/diarizer/reader.py'), {'batch-pipeline-worker', 'record-seal-worker'})
        self.assertEqual(names('backend/routers/reader.py'), {'backend', 'backend-listen', 'pusher'})
        self.assertEqual(names('backend/tests/test_reader.py'), set())
        inventory['services']['backend']['current_image'] = 'backend-api'
        inventory['services']['pusher']['current_image'] = 'backend-pusher'
        self.assertIn('backend', names('backend/utils/reader.py'))
        self.assertIn('pusher', names('backend/utils/reader.py'))


if __name__ == '__main__':
    unittest.main()
