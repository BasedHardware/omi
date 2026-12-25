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
        self.assertEqual(guard.stopped_controls(candidate, current, ['backend-sync'], {}), [])
        self.assertEqual(
            guard.stopped_controls(candidate, current, ['backend'], {}),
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
            failures = guard.stopped_controls(candidate, current, ['backend'], {})
            self.assertIn('backend future_lever candidate=5 origin/main=absent', failures)
            self.assertEqual(len(failures), 1 if old == 'true' else 2)
        self.assertEqual(guard.stopped_controls(current, candidate, ['backend'], {}), [])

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
        defaults = {'surfaces': {'code/defaults': {'explicit': {'bpp_owner_memo': 100}}}}
        (self.repo / guard.LEVER_MANIFEST).write_text(json.dumps(defaults))
        self.git('add', guard.MANIFEST, guard.LEVER_MANIFEST)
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

    def test_main_zero_overrides_inherited_positive_candidate(self):
        self.git('update-ref', 'refs/remotes/origin/main', self.commit(services(bpp_owner_memo=0)))
        result = self.run_check(self.current)
        self.assertEqual(result.returncode, 1)
        self.assertIn('backend bpp_owner_memo candidate=100 (code default) origin/main=0', result.stderr)

    def test_workflow_rejects_before_approval_and_rechecks_after_final_wait(self):
        jobs = yaml.safe_load(WORKFLOW.read_text())['jobs']
        boundary = jobs['validate-production-boundary']
        self.assertNotIn('environment', boundary)
        self.assertEqual(boundary['permissions'], {'contents': 'read'})
        checkout, guard_step = boundary['steps'][-2:]
        pin = '0714c5198be8f0183c8fd7dd3810d53c91af17a4'
        for step in (checkout, guard_step):
            self.assertEqual(
                step['if'],
                "inputs.environment == 'prod' && inputs.mode == 'deploy' && steps.boundary.outputs.integration_only != 'true' "
                + f"&& inputs.release_sha != '{pin}'",
            )
            self.assertFalse(step.get('continue-on-error'))
        self.assertEqual(checkout['with']['ref'], '${{ github.workflow_sha }}')
        self.assertEqual(guard_step['env']['DEPLOY_SHA'], '${{ github.event.inputs.release_sha }}')
        self.assertEqual(
            guard_step['env']['CLOUD_RUN_SERVICE'], "${{ github.event.inputs.cloud_run_service || 'all' }}"
        )
        # The two read-only checks run side by side; every later job needs both.
        self.assertNotIn('needs', jobs['firestore_readiness'])
        for name, job in jobs.items():
            if 'firestore_readiness' in job.get('needs', []):
                self.assertIn('validate-production-boundary', job['needs'], name)
        deploy = jobs['deploy']
        self.assertIn('environment', deploy)
        dispatch, recheck, composite = deploy['steps'][:3]
        self.assertEqual(dispatch['with']['ref'], '${{ github.workflow_sha }}')
        self.assertEqual(
            recheck['if'],
            "inputs.environment == 'prod' && needs.validate-production-boundary.outputs.integration_only != 'true' "
            + f"&& needs.firestore_readiness.outputs.admitted_sha != '{pin}'",
        )
        self.assertEqual(recheck['env']['DEPLOY_SHA'], '${{ needs.firestore_readiness.outputs.admitted_sha }}')
        self.assertEqual(recheck['env']['CLOUD_RUN_SERVICE'], guard_step['env']['CLOUD_RUN_SERVICE'])
        self.assertEqual(recheck['run'], guard_step['run'])
        self.assertFalse(recheck.get('continue-on-error'))
        self.assertEqual(composite['uses'], './.github/actions/deploy-backend-stack')
        self.assertIn(
            f"needs.firestore_readiness.outputs.admitted_sha == '{pin}'", composite['with']['integration_canary']
        )
        self.assertIn(
            "needs.validate-production-boundary.outputs.integration_only == 'true'",
            composite['with']['integration_canary'],
        )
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
        # A stop lands after the initial check but before the deploy job.
        self.git('update-ref', 'refs/heads/main', self.old)
        env = dict(
            os.environ, DEPLOY_SHA=self.old, CLOUD_RUN_SERVICE='backend-sync', GITHUB_STEP_SUMMARY=str(self.summary)
        )
        first = subprocess.run(['bash', '-c', guard_step['run']], cwd=runner, capture_output=True, text=True, env=env)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.git('update-ref', 'refs/heads/main', self.current)
        result = subprocess.run(
            ['bash', '-c', recheck['run']],
            cwd=runner,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('backend-sync bpp_late_erasure_execute candidate=10', result.stderr)
        self.assertNotIn('backend bpp_late_erasure_execute', result.stderr)


if __name__ == '__main__':
    unittest.main()
