"""Exercise release floor admission with a real Git history."""

import json
import os
from pathlib import Path
from unittest.mock import patch
import shlex
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().with_name('verify_backend_release_floor.py')
WORKFLOW = SCRIPT.parents[1] / 'workflows/gcp_backend.yml'


class VerifyBackendReleaseFloorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.git('init', '-q')
        self.git('config', 'user.email', 'test@example.com')
        self.git('config', 'user.name', 'Floor test')
        self.old = self.commit()
        self.floor = self.commit()
        self.workerd = self.commit()
        self.config = self.repo / 'backend/deploy/release_floor.json'
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps(dict(
            floor=self.floor, reason='Purge safety', since='2026-11-18',
            workerd=dict(floor=self.workerd, reason='Publication', since='2026-12-27'),
        )))
        self.git('add', '.')
        self.release = self.commit()
        self.git('update-ref', 'refs/remotes/origin/main', self.release)
        self.git('checkout', '--detach', self.old)
        self.git('remote', 'add', 'origin', str(self.repo))
        self.git('update-ref', 'refs/heads/main', self.release)
        scripts = self.repo / '.github/scripts'
        scripts.mkdir(parents=True)
        (scripts / SCRIPT.name).symlink_to(SCRIPT)

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.repo, stderr=subprocess.PIPE, text=True).strip()

    def commit(self):
        self.git('commit', '--allow-empty', '-qm', 'Fixture')
        return self.git('rev-parse', 'HEAD')

    def check_sha(self, sha):
        return subprocess.run(
            [sys.executable, str(SCRIPT), '--sha', sha], cwd=self.repo, capture_output=True, text=True
        )

    def test_floor_and_descendant_are_admitted_using_origin_main(self):
        self.assertEqual(self.check_sha(self.floor).returncode, 0)
        self.assertEqual(self.check_sha(self.release).returncode, 0)

    def test_pre_floor_is_refused(self):
        summary = self.repo / 'summary'
        with patch.dict(os.environ, GITHUB_STEP_SUMMARY=str(summary)):
            result = self.check_sha(self.old)
        self.assertIn(result.stderr.strip(), summary.read_text())
        self.assertEqual(result.returncode, 1)
        self.assertIn('does not satisfy release floor', result.stderr)

    def test_missing_policy_is_refused(self):
        self.git('update-ref', 'refs/remotes/origin/main', self.floor)
        self.assertIn('Cannot read a valid backend release floor', self.check_sha(self.floor).stderr)

    def test_malformed_policy_is_refused(self):
        for content in ('{', '{}', '{"floor":"HEAD"}'):
            with self.subTest(content=content):
                self.config.parent.mkdir(parents=True, exist_ok=True)
                self.config.write_text(content)
                self.git('add', '.')
                self.git('update-ref', 'refs/remotes/origin/main', self.commit())
                self.assertIn('Cannot read a valid backend release floor', self.check_sha(self.floor).stderr)

    def workerd_step(self, name, **env):
        import yaml

        steps = yaml.safe_load(WORKFLOW.read_text())['jobs']['workerd-helm']['steps']
        step = next(step for step in steps if step['name'] == name)
        checkout = next(step for step in steps if step.get('with', {}).get('path') == 'ledger-control')
        self.assertEqual(checkout['with']['fetch-depth'], 0)
        self.assertEqual(checkout['with']['ref'], '${{ github.workflow_sha }}')
        if name == 'Verify workerd install floor':
            self.assertEqual(step['if'], "env.ACTION == 'install'")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'ledger-control').symlink_to(self.repo)
        for tool, body in {
            'docker': """
                test "$4" = "$EXPECTED_IMAGE" || exit 2
                case "$6" in *org.opencontainers.image.revision*) ;; *) exit 2 ;; esac
                echo "$LABEL"
                exit "$STATUS"
            """,
            'helm': """
                case "$*" in
                  "-n prod get manifest $RELEASE --revision 53") echo "$MANIFEST" ;;
                  "-n prod rollback $RELEASE 53 "*) touch "$WRITTEN" ;;
                  *) exit 2 ;;
                esac
            """,
            'kubectl': 'test "$3" = rollout',
        }.items():
            path = self.repo / tool
            path.write_text('#!/bin/sh\n' + body)
            path.chmod(0o755)
        repository = 'gcr.io/based-hardware/workerd'
        digest = 'sha256:' + 'a' * 64
        release = env.get('RELEASE', 'prod-omi-batchshadow')
        stored = f'{repository}@sha256:' + 'b' * 64
        container = {'image': env.pop('image', stored)}
        manifest = {'kind': 'Deployment', 'metadata': {'name': release},
                    'spec': {'template': {'spec': {'containers': [container]}}}}
        self.written = self.repo / 'written'
        self.written.unlink(missing_ok=True)
        self.summary = self.repo / 'summary'
        self.summary.unlink(missing_ok=True)
        return subprocess.run(
            ['bash', '-e', '-c', step['run']], cwd=root / step.get('working-directory', '.'),
            env={**os.environ, 'PATH': f"{self.repo}{os.pathsep}{os.environ['PATH']}", 'RUNNER_TEMP': str(self.repo),
                 'GITHUB_STEP_SUMMARY': str(self.summary), 'WRITTEN': str(self.written), 'REPOSITORY': repository,
                 'EXPECTED_IMAGE': f'{repository}@{digest}' if name == 'Verify workerd install floor' else container['image'],
                 'WORKERD_DIGEST': digest, 'ADMITTED_SHA': self.release, 'LABEL': self.workerd, 'STATUS': '0',
                 'NAMESPACE': 'prod', 'RELEASE': release, 'REVISION': '53', 'MANIFEST': json.dumps(manifest), **env},
            capture_output=True, text=True,
        )

    def test_workerd_install_checks_source_and_reused_image(self):
        for source, label in ((self.floor, self.release), (self.release, self.floor),
                              (self.workerd, self.workerd), (self.release, self.release)):
            with self.subTest(source=source, label=label):
                result = self.workerd_step('Verify workerd install floor', ADMITTED_SHA=source, LABEL=label)
                if self.floor in (source, label):
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(self.floor, self.summary.read_text())
                    self.assertIn(self.workerd, self.summary.read_text())
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_workerd_restore_checks_stored_image_before_any_write(self):
        for step in ('Roll back to requested revision', 'Restore prior revision after a failed install'):
            for label in (self.floor, self.workerd, self.release):
                with self.subTest(step=step, label=label):
                    result = self.workerd_step(step, LABEL=label)
                    self.assertEqual(result.returncode, int(label == self.floor), result.stderr)
                    self.assertEqual(self.written.exists(), label != self.floor)
                    if label == self.floor:
                        self.assertIn(self.floor, self.summary.read_text())
                        self.assertIn(self.workerd, self.summary.read_text())

    def test_missing_workerd_policy_does_not_use_python_floor(self):
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text(json.dumps(dict(floor=self.floor, reason='Python', since='2026-11-18')))
        self.git('add', str(self.config))
        self.git('update-ref', 'refs/remotes/origin/main', self.commit())
        self.assertEqual(self.check_sha(self.floor).returncode, 0)
        result = self.workerd_step('Verify workerd install floor')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Cannot read a valid workerd release floor', result.stderr)

    def test_unreadable_workerd_identity_refuses(self):
        for failure in ({'LABEL': ''}, {'LABEL': 'HEAD'}, {'STATUS': '1'}, {'MANIFEST': '{}'},
                        {'image': 'gcr.io/based-hardware/workerd:latest'}):
            with self.subTest(failure=failure):
                result = self.workerd_step('Roll back to requested revision', RELEASE='prod-omi-workerd', **failure)
                self.assertEqual(result.returncode, 1)
                self.assertFalse(self.written.exists())
                self.assertIn(self.workerd, self.summary.read_text())

    def check_revision(self, env_entries):
        revision = {'spec': {'containers': [{'env': env_entries}]}}
        gcloud = self.repo / 'gcloud'
        gcloud.write_text(f"#!/bin/sh\nprintf '%s\\n' {shlex.quote(json.dumps(revision))}\n")
        gcloud.chmod(0o755)
        return subprocess.run(
            [sys.executable, str(SCRIPT), '--revision', 'backend-retained', '--project', 'test', '--region', 'test'],
            cwd=self.repo,
            env={**os.environ, 'PATH': f"{self.repo}{os.pathsep}{os.environ['PATH']}"},
            capture_output=True,
            text=True,
        )

    def test_revision_stamp_at_floor_is_admitted(self):
        self.assertEqual(self.check_revision([{'name': 'OMI_BACKEND_RELEASE_SHA', 'value': self.floor}]).returncode, 0)

    def test_unstamped_revision_is_refused(self):
        result = self.check_revision([])
        self.assertEqual(result.returncode, 1)
        self.assertIn('must have exactly one valid OMI_BACKEND_RELEASE_SHA stamp', result.stderr)

    def admit_source(self, sha, mode):
        workflow = WORKFLOW.read_text()
        step = workflow.split('- name: Verify exact admitted main source', 1)[1].split('\n      - name:', 1)[0]
        run = '\n'.join(line[10:] for line in step.split('run: |\n', 1)[1].splitlines())
        output = self.repo / 'outputs'
        return subprocess.run(
            ['bash', '-e', '-c', run],
            cwd=self.repo,
            env={
                **os.environ,
                'DEPLOY_SHA': sha,
                'WORKFLOW_MODE': mode,
                'SKIP_PROOF': 'true',
                'BREAK_GLASS_CONFIRM': 'deploy-without-proof',
                'BREAK_GLASS_REASON': 'Fixture',
                'GITHUB_OUTPUT': str(output),
                'GITHUB_STEP_SUMMARY': str(self.repo / 'summary'),
            },
            capture_output=True,
            text=True,
        )

    def test_break_glass_cannot_admit_pre_floor(self):
        result = self.admit_source(self.old, 'deploy')
        self.assertEqual(result.returncode, 1)
        self.assertIn('does not satisfy release floor', result.stderr)
        self.assertFalse((self.repo / 'outputs').exists())

    def test_pushd_requires_workerd_floor_only_when_running_the_image(self):
        for mode in ('pushd-install', 'pushd-serve', 'pushd-mirror', 'pushd-mirror-stop'):
            with self.subTest(mode=mode):
                result = self.admit_source(self.floor, mode)
                self.assertEqual(result.returncode, 1)
                self.assertIn(self.workerd, result.stderr)
        for mode in ('pushd-python', 'pushd-rollback', 'deploy', 'workerd-image-only', 'workerd-rollback'):
            with self.subTest(mode=mode):
                result = self.admit_source(self.floor, mode)
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
