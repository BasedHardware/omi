"""Exercise Step 0 image selection with a fake Cloud Run CLI."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / '.github/scripts/run_go_batch_step0.sh'
LEGACY = 'gcr.io/based-hardware/backend'
ARTIFACT = 'us-docker.pkg.dev/based-hardware/gcr.io/backend'
DIGEST = '@sha256:' + 'a' * 64


class Step0ImageTest(unittest.TestCase):
    def run_step0(self, direction, images, percentages=(100,)):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            mock = directory / 'gcloud'
            mock.write_text(
                '#!/usr/bin/env bash\n'
                'case "$2 $3" in\n'
                '  "services describe") cat "$FIXTURES/service.json";;\n'
                '  "revisions describe") cat "$FIXTURES/revision.json";;\n'
                '  "jobs deploy") printf "%s\\n" "$@" > "$FIXTURES/job";;\n'
                '  *) exit 99;;\n'
                'esac\n'
            )
            mock.chmod(0o755)
            traffic = [
                {'percent': percent, 'revisionName': f'backend-sync-test-{index}'}
                for index, percent in enumerate(percentages)
            ]
            (directory / 'service.json').write_text(json.dumps({'status': {'traffic': traffic}}))
            url = 'https://workerd-intake.internal.omi.me'
            env = [
                {'name': name, 'value': value}
                for name, value in {
                    'OMI_ENV_STAGE': 'prod',
                    'FIRESTORE_DATABASE_ID': 'test',
                    'GO_BATCH_WORKERD_URL': url,
                    'GO_BATCH_WORKERD_AUDIENCE': url,
                }.items()
            ]
            for name, secret in (
                ('GO_BATCH_SESSION_EDGE_KEY', 'go-batch-session-edge-key'),
                ('GO_BATCH_SESSION_UID_ALLOWLIST', 'go-batch-session-uid-allowlist'),
            ):
                env.append({'name': name, 'valueFrom': {'secretKeyRef': {'name': secret, 'key': '1'}}})
            revision = {
                'spec': {
                    'serviceAccountName': 'backend-runtime@based-hardware.iam.gserviceaccount.com',
                    'containers': [{'image': image, 'env': env} for image in images],
                },
                'metadata': {
                    'annotations': {
                        'run.googleapis.com/network-interfaces': json.dumps(
                            [{'network': 'test', 'subnetwork': 'test'}]
                        ),
                        'run.googleapis.com/vpc-access-egress': 'private-ranges-only',
                    }
                },
            }
            (directory / 'revision.json').write_text(json.dumps(revision))
            result = subprocess.run(
                ['bash', str(SCRIPT), direction, 'based-hardware', 'us-central1'],
                cwd=ROOT,
                env={**os.environ, 'PATH': f'{tmp}:{os.environ["PATH"]}', 'FIXTURES': tmp},
                capture_output=True,
                text=True,
                timeout=10,
            )
            job = directory / 'job'
            return result, job.read_text().splitlines() if job.exists() else []

    def test_selects_immutable_backend_image_with_sidecar(self):
        for direction in ('handoff', 'handback'):
            for repository in (LEGACY, ARTIFACT):
                with self.subTest(direction=direction, repository=repository):
                    image = repository + DIGEST
                    result, job = self.run_step0(direction, [ARTIFACT + '-metrics' + DIGEST, image])
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(f'--image={image}', job)

    def test_refuses_other_paths_tags_and_ambiguous_matches(self):
        for images in (
            [ARTIFACT.replace('/gcr.io/', '/other/') + DIGEST],
            [ARTIFACT + ':latest'],
            [LEGACY + DIGEST, ARTIFACT + DIGEST],
        ):
            with self.subTest(images=images):
                result, job = self.run_step0('handoff', images)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(job)

    def test_split_traffic_refuses_both_directions(self):
        for direction in ('handoff', 'handback'):
            with self.subTest(direction=direction):
                result, job = self.run_step0(direction, [ARTIFACT + DIGEST], (90, 10))
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(job)


if __name__ == '__main__':
    unittest.main()
