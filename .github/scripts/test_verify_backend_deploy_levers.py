"""Exercise the production guard against disposable Git refs and real workflow steps."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

import verify_backend_deploy_levers as guard

SCRIPT = Path(guard.__file__).resolve()
WORKFLOW = SCRIPT.parents[1] / 'workflows/gcp_backend.yml'


def services(**levers):
    return {name: {'env': {guard.LEVERS: {'value': json.dumps(levers)}}} for name in guard.SERVICES}


class StoppedControlsTest(unittest.TestCase):
    def test_only_stops_block_and_only_on_their_service(self):
        candidate = services(ramped=100, disabled=0, removed=10, zeroed=2)
        current = services(ramped=1, added=100, zeroed=0)
        current['backend-sync'] = candidate['backend-sync']
        self.assertEqual(guard.stopped_controls(candidate, current, ['backend-sync']), [])
        self.assertEqual(
            guard.stopped_controls(candidate, current, ['backend']),
            ['backend removed candidate=10 origin/main=absent', 'backend zeroed candidate=2 origin/main=0'],
        )

    def test_whole_map_removal_and_active_kill_switch(self):
        switch = 'TRANSCRIPTION_SHADOW_KILL_SWITCH'
        candidate = services(future_lever=5)
        current = {'backend': {'env': {switch: {'value': 'true'}}}}
        for old in ('false', 'absent', 'true'):
            if old == 'absent':
                candidate['backend']['env'].pop(switch)
            else:
                candidate['backend']['env'][switch] = {'value': old}
            failures = guard.stopped_controls(candidate, current, ['backend'])
            self.assertIn('backend future_lever candidate=5 origin/main=absent', failures)
            self.assertEqual(len(failures), 1 if old == 'true' else 2)
        self.assertEqual(guard.stopped_controls(current, candidate, ['backend']), [])

    def test_invalid_percentages_and_ambiguous_keys_fail_closed(self):
        for raw in (
            '{',
            '[]',
            'null',
            '{"x":true}',
            '{"x":1.2}',
            '{"x":"10"}',
            '{"x":101}',
            '{"x":-1}',
            '{"x":10,"x":0}',
            '{"bad\\nname":10}',
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                guard.controls({'backend': {'env': {guard.LEVERS: {'value': raw}}}}, 'backend')
        with self.assertRaises(ValueError):
            yaml.load('env: {}\nenv: {}', Loader=guard.ManifestLoader)
        with self.assertRaises(ValueError):
            guard.controls({'backend': {'env': {'TEST_KILL_SWITCH': {'value': 'maybe'}}}}, 'backend')


class DeployGuardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.summary = self.repo / 'summary'
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Lever fixture')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'commit.gpgsign', 'false')
        self.old = self.commit(services(bpp_late_erasure_execute=10))
        self.current = self.commit(services(other=100))
        self.git('update-ref', 'refs/remotes/origin/main', self.current)

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.repo, text=True, stderr=subprocess.PIPE).strip()

    def commit(self, targets):
        path = self.repo / guard.MANIFEST
        path.parent.mkdir(parents=True, exist_ok=True)
        prod = {'cloud_run': {'services': targets}}
        path.write_text(yaml.safe_dump({'schema_version': 2, 'environments': {'prod': prod}}))
        self.git('add', guard.MANIFEST)
        self.git('commit', '-qm', 'Fixture')
        return self.git('rev-parse', 'HEAD')

    def run_check(self, sha, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), '--sha', sha, *args],
            cwd=self.repo,
            text=True,
            capture_output=True,
            env=dict(os.environ, GITHUB_STEP_SUMMARY=str(self.summary)),
        )

    def test_uses_git_not_working_tree_and_reports_all_stops(self):
        (self.repo / guard.MANIFEST).write_text('unrelated edits')
        self.summary.write_text('Prior evidence\n')
        result = self.run_check(self.old)
        self.assertEqual(result.returncode, 1)
        self.assertIn('re-enable a stopped lever', result.stderr)
        self.assertIn(f'release_sha={self.current}', result.stderr)
        for service in guard.SERVICES:
            self.assertIn(f'{service} bpp_late_erasure_execute candidate=10 origin/main=absent', result.stderr)
        self.assertTrue(self.summary.read_text().startswith('Prior evidence\n'))
        self.assertIn(result.stderr, self.summary.read_text())
        self.assertEqual(self.run_check(self.current, '--service', 'all').returncode, 0)

    def test_unreadable_or_malformed_inputs_refuse_without_dumping_data(self):
        invalid = services()
        invalid['backend']['env'][guard.LEVERS]['value'] = 'private response'
        malformed = self.commit(invalid)
        for sha in ('HEAD', '0' * 40, 'f' * 40, malformed, self.commit({})):
            with self.subTest(sha=sha):
                result = self.run_check(sha)
                self.assertEqual(result.returncode, 1)
                self.assertNotIn('private response', result.stderr)
                self.assertIn(result.stderr, self.summary.read_text())
        self.assertEqual(self.run_check(self.current, '--service', 'unknown').returncode, 1)
        self.git('update-ref', 'refs/remotes/origin/main', malformed)
        self.assertEqual(self.run_check(self.current).returncode, 1)
        self.git('update-ref', '-d', 'refs/remotes/origin/main')
        self.assertEqual(self.run_check(self.current).returncode, 1)

    def test_workflow_rejects_before_approval_and_rechecks_before_bypass(self):
        jobs = yaml.safe_load(WORKFLOW.read_text())['jobs']
        boundary = jobs['validate-production-boundary']
        self.assertNotIn('environment', boundary)
        self.assertEqual(boundary['permissions'], {'contents': 'read'})
        checkout, guard_step = boundary['steps'][-2:]
        for step in (checkout, guard_step):
            self.assertEqual(step['if'], "inputs.environment == 'prod' && inputs.mode == 'deploy'")
            self.assertFalse(step.get('continue-on-error'))
        self.assertEqual(checkout['with']['ref'], '${{ github.workflow_sha }}')
        self.assertEqual(guard_step['env']['DEPLOY_SHA'], '${{ github.event.inputs.release_sha }}')
        self.assertEqual(
            guard_step['env']['CLOUD_RUN_SERVICE'], "${{ github.event.inputs.cloud_run_service || 'all' }}"
        )
        readiness = jobs['firestore_readiness']
        self.assertEqual(readiness['needs'], 'validate-production-boundary')
        admission = next(step for step in readiness['steps'] if step.get('id') == 'admitted_source')
        script = admission['run']
        self.assertLess(script.index('git fetch --no-tags origin'), script.index(SCRIPT.name))
        self.assertLess(script.index(SCRIPT.name), script.index('if [[ "${SKIP_PROOF:-false}" == "true" ]]; then'))
        self.assertEqual(admission['env']['CLOUD_RUN_SERVICE'], guard_step['env']['CLOUD_RUN_SERVICE'])
        self.assertEqual(admission['env']['WORKFLOW_CONTROL_SHA'], '${{ github.workflow_sha }}')
        self.assertIn('git show "$WORKFLOW_CONTROL_SHA:.github/scripts/verify_backend_deploy_levers.py"', script)
        self.assertIn('python3 - --sha "$DEPLOY_SHA" --service "$CLOUD_RUN_SERVICE"', script)
        for job in ('repair-traffic', 'recover-bound-split'):
            self.assertNotIn(SCRIPT.name, str(jobs[job]))

        # Mirror the runner's sparse checkout. Only the trusted script is present.
        self.git('config', 'uploadpack.allowFilter', 'true')
        runner = self.repo / 'runner'
        target = runner / '.github/scripts' / SCRIPT.name
        target.parent.mkdir(parents=True)
        target.write_bytes(SCRIPT.read_bytes())
        self.git('-C', str(runner), 'init', '-q')
        self.git('-C', str(runner), 'remote', 'add', 'origin', self.repo.as_uri())
        result = subprocess.run(
            ['bash', '-c', guard_step['run']],
            cwd=runner,
            capture_output=True,
            text=True,
            env=dict(
                os.environ, DEPLOY_SHA=self.old, CLOUD_RUN_SERVICE='backend-sync', GITHUB_STEP_SUMMARY=str(self.summary)
            ),
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('backend-sync bpp_late_erasure_execute candidate=10', result.stderr)
        self.assertNotIn('backend bpp_late_erasure_execute', result.stderr)


if __name__ == '__main__':
    unittest.main()
