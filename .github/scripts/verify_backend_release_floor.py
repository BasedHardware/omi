#!/usr/bin/env python3
"""Reject backend releases below the floor published on origin/main."""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date

FLOOR_FILE = 'origin/main:backend/deploy/release_floor.json'
STAMP = 'OMI_BACKEND_RELEASE_SHA'


def is_sha(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{40}', value) and value != '0' * 40


def read_floor(workerd=False):
    try:
        raw = subprocess.check_output(['git', 'show', FLOOR_FILE], stderr=subprocess.PIPE)
        config = json.loads(raw)
        if workerd and isinstance(config, dict):
            config = config.get('workerd')
        if not (
            isinstance(config, dict)
            and is_sha(config.get('floor'))
            and isinstance(config.get('reason'), str)
            and config['reason'].strip()
            and isinstance(config.get('since'), str)
            and date.fromisoformat(config['since']).isoformat() == config['since']
        ):
            raise ValueError('invalid floor metadata')
        return config['floor']
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        service = 'workerd' if workerd else 'backend'
        raise ValueError(f'Cannot read a valid {service} release floor from {FLOOR_FILE}.') from exc


def revision_sha(revision, project, region):
    try:
        raw = subprocess.check_output(
            [
                'gcloud',
                'run',
                'revisions',
                'describe',
                revision,
                '--project',
                project,
                '--region',
                region,
                '--format=json',
            ]
        )
        containers = json.loads(raw)['spec']['containers']
        stamps = [
            entry.get('value')
            for container in containers
            for entry in container.get('env', [])
            if entry.get('name') == STAMP
        ]
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f'Cannot read release stamp from revision {revision}.') from exc
    if len(stamps) != 1 or not is_sha(stamps[0]):
        raise ValueError(f'Revision {revision} must have exactly one valid {STAMP} stamp.')
    return stamps[0]


def stored_image(revision):
    import yaml

    if not re.fullmatch(r'[1-9][0-9]*', revision):
        raise ValueError('Expected a positive Helm revision.')
    release = os.environ['RELEASE']
    manifest = subprocess.check_output(
        ['helm', '-n', os.environ['NAMESPACE'], 'get', 'manifest', release, '--revision', revision]
    )
    try:
        deployment, = (
            doc for doc in yaml.safe_load_all(manifest)
            if doc and doc['kind'] == 'Deployment' and doc['metadata']['name'] == release
        )
        container, = deployment['spec']['template']['spec']['containers']
        return container['image']
    except (yaml.YAMLError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f'Cannot identify one image in {release} revision {revision}.') from exc


def check_workerd_image(image):
    if not isinstance(image, str) or not re.fullmatch(r'gcr[.]io/based-hardware/workerd@sha256:[0-9a-f]{64}', image):
        raise ValueError('Expected a digest-pinned production workerd image.')


def workerd_sha(image):
    check_workerd_image(image)
    return subprocess.check_output(
        ['docker', 'buildx', 'imagetools', 'inspect', image, '--format',
         '{{ index .Image.Config.Labels "org.opencontainers.image.revision" }}'], text=True
    ).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--sha')
    target.add_argument('--revision')
    target.add_argument('--workerd-sha')
    target.add_argument('--workerd-image')
    target.add_argument('--workerd-revision')
    target.add_argument('--record-workerd-restore')
    target.add_argument('--workerd-restore', nargs=3, metavar=('REVISION', 'IMAGE', 'SHA'))
    parser.add_argument('--project')
    parser.add_argument('--region')
    args = parser.parse_args()
    if args.revision and (not args.project or not args.region):
        parser.error('--revision requires --project and --region')
    workerd = args.sha is None and args.revision is None
    service = 'Workerd' if workerd else 'Backend'
    floor = sha = None
    try:
        floor = read_floor(workerd)
        if args.record_workerd_restore is not None:
            image = stored_image(args.record_workerd_restore)
            live = subprocess.check_output(
                ['kubectl', '-n', os.environ['NAMESPACE'], 'get', 'deployment/' + os.environ['RELEASE'],
                 '-o', 'jsonpath={.spec.template.spec.containers[0].image}'], text=True
            ).strip()
            if live != image:
                raise ValueError('The running image does not match the Helm revision.')
            sha = workerd_sha(image)
        elif args.workerd_restore is not None:
            revision, image, sha = args.workerd_restore
            check_workerd_image(image)
            if stored_image(revision) != image:
                raise ValueError('The restore image does not match the image recorded before install.')
        elif args.workerd_revision is not None:
            sha = workerd_sha(stored_image(args.workerd_revision))
        elif args.workerd_image is not None:
            sha = workerd_sha(args.workerd_image)
        elif args.revision is not None:
            sha = revision_sha(args.revision, args.project, args.region)
        else:
            sha = args.workerd_sha if workerd else args.sha
        if not is_sha(sha):
            raise ValueError(f'{service} release SHA must be a nonzero, lowercase, full commit SHA.')
        object_type = subprocess.check_output(['git', 'cat-file', '-t', sha], stderr=subprocess.PIPE, text=True)
        if object_type.strip() != 'commit':
            raise ValueError(f'{service} release {sha} is not a commit.')
        ancestry = subprocess.run(['git', 'merge-base', '--is-ancestor', floor, sha]).returncode
        if args.record_workerd_restore is not None:
            if ancestry == 1:
                warning = (f'Running workerd {sha} is below floor {floor}. Install may proceed, '
                           'but automatic restore is unavailable. Fix forward if the install fails.')
                print(f'::warning::{warning}')
                with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as summary:
                    print(f'- **Warning:** {warning}', file=summary)
            elif ancestry != 0:
                raise ValueError('Cannot establish ancestry for the running image.')
            with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
                print(f'restore_image={image}\nrestore_sha={sha}', file=output)
        elif ancestry:
            if workerd:
                raise ValueError('Deploy a fix on top of the workerd floor.')
            raise ValueError(
                f'Backend release {sha} does not satisfy release floor {floor}. '
                'For purge recovery, deploy a floor-qualified release with '
                'CONVERSATION_BATCH_PURGE_COALESCING_ENABLED=false.'
            )
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError) as exc:
        message = f'ERROR: {service} release floor rejected the target. {exc}'
        if workerd and floor:
            target_sha = sha if is_sha(sha) else 'unknown (unreadable identity)'
            message = f'ERROR: Workerd release {target_sha} refused by floor {floor}. {exc}'
        print(message, file=sys.stderr)
        if path := os.getenv('GITHUB_STEP_SUMMARY'):
            with open(path, 'a', encoding='utf-8') as summary:
                print(f'\n    {message}', file=summary)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
