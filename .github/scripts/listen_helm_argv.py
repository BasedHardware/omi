"""Build the ordered Helm arguments shared by normal and weighted Listen deploys."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

TARGET = 'prod-omi-backend-listen'
SLOT_A = TARGET
SLOT_B = TARGET + '-slot-b'
SLOT_B_OVERLAY = 'backend/deploy/listen-canary-slot-b.values.yaml'


class Refused(Exception):
    """Only a fixed code may leave this module."""


def require(ok, code):
    if not ok:
        raise Refused(code)


def slot_values(root, target):
    if target == SLOT_B:
        return ['-f', str(Path(root) / SLOT_B_OVERLAY),
                '--set', 'autoscaling.enabled=true']
    return []


def helm_args(chart, values, image, project, runtime_project, overrides, environment='prod', target=None):
    """Build the ordered arguments for the dry run and upgrade."""
    require(environment in {'prod', 'dev'} and all(re.fullmatch('[a-z][a-z0-9-]+', v)
                                                  for v in (project, runtime_project)), 'project_binding')
    require(re.fullmatch(r'[0-9a-f]{7,40}|sha256:[0-9a-f]{64}', image or ''), 'image_invalid')
    require(all(isinstance(x, str) and '\n' not in x and '\0' not in x for x in overrides), 'argv_invalid')
    # Overrides are produced by the existing named env/privateEnv validator.
    require(len(overrides) % 2 == 0 and all(overrides[i] in {'--set-string', '-f'}
                                        for i in range(0, len(overrides), 2)), 'argv_invalid')
    namespace = f'{environment}-omi-backend'
    target = target or f'{environment}-omi-backend-listen'
    require(target == f'{environment}-omi-backend-listen' or (environment == 'prod' and target == SLOT_B),
            'overlay_target')
    pin = f'image.digest={image}' if image.startswith('sha256:') else f'image.tag={image}'
    slot_args = slot_values(Path(chart).parents[2], target) if target == SLOT_B else []
    source = subprocess.check_output(['git', '-C', str(Path(chart).parents[2]), 'rev-parse', '--verify', 'HEAD'],
                                     text=True).strip()
    require(re.fullmatch('[0-9a-f]{40}', source), 'chart_source_invalid')
    return ['helm', '-n', namespace, 'upgrade', '--install', target, str(chart), '-f', str(values),
            '--set', f'image.repository=gcr.io/{project}/backend', '--set', f'gcpProjectId={project}',
            '--set', f'runtimeGcpProjectId={runtime_project}', '--set-string', pin,
            *slot_args, *overrides, '--set-string', f'chartSourceCommit={source}']


def image_pin(reference, project):
    """The tag or digest of one full Listen reference in the deploy's own repository."""
    match = re.fullmatch(r'gcr\.io/([a-z][a-z0-9-]+)/backend(?::([0-9a-f]{7,40})|@(sha256:[0-9a-f]{64}))',
                         reference or '')
    require(match is not None and match.group(1) == project, 'image_invalid')
    return match.group(2) or match.group(3)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['argv'])
    p.add_argument('--root', type=Path, default=Path('.'))
    p.add_argument('--overrides-file', type=Path)
    p.add_argument('--output', type=Path)
    p.add_argument('--image-tag')
    p.add_argument('--image-reference')
    p.add_argument('--project', default='based-hardware')
    p.add_argument('--runtime-project', default='based-hardware')
    p.add_argument('--environment', default='prod')
    p.add_argument('--release')
    a = p.parse_args()
    try:
        require(a.output is not None, 'output_required')
        if a.image_reference is not None:
            # The deploy passes one full reference; helm_args sets the repository and takes the pin.
            require(a.mode == 'argv' and a.image_tag is None, 'image_invalid')
            a.image_tag = image_pin(a.image_reference, a.project)
        overrides = a.overrides_file.read_text().splitlines() if a.overrides_file else []
        if a.mode == 'argv':
            data = '\n'.join(helm_args(a.root / 'backend/charts/backend-listen',
                                      a.root / f'backend/charts/backend-listen/{a.environment}_omi_backend_listen_values.yaml',
                                      a.image_tag, a.project, a.runtime_project, overrides, a.environment, a.release)) + '\n'
        fd = os.open(a.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(data)
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError, Refused):
        # Never stringify an exception from YAML/Helm/subprocess/private data.
        print('LISTEN_HELM_ARGV_REFUSED', file=sys.stderr)
        return 3


if __name__ == '__main__':
    raise SystemExit(main())
