"""Read the effective worker count from an exact backend-sync revision."""

import argparse
import json
import re
from pathlib import Path
import sys

# Production invokes the immutable workflow copy with Python's isolated mode.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from serving_has import app_container


def worker_count(revision, expected_revision):
    metadata = revision['metadata']
    if metadata['name'] != expected_revision or metadata['labels']['serving.knative.dev/service'] != 'backend-sync':
        raise ValueError('Unexpected sync revision')
    settings = [item for item in app_container(revision).get('env', []) if item['name'] == 'OMI_BACKEND_SYNC_WORKERS']
    if not settings:
        return '1'
    if len(settings) != 1 or set(settings[0]) != {'name', 'value'} or settings[0]['value'] not in ('1', '2'):
        raise ValueError('Ambiguous or unsupported sync worker count')
    return settings[0]['value']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('revision')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--deployment-max', type=int)
    mode.add_argument('--expected-max', type=int)
    args = parser.parse_args()
    revision = json.load(sys.stdin)
    workers = worker_count(revision, args.revision)
    cap = revision['metadata'].get('annotations', {}).get('autoscaling.knative.dev/maxScale')
    if cap is not None and (not isinstance(cap, str) or not re.fullmatch(r'[1-9][0-9]{0,2}', cap)):
        raise ValueError('Invalid sync revision maxScale')
    if args.deployment_max is not None:
        if not 1 <= args.deployment_max <= 500:
            raise ValueError('Invalid resolved sync maxScale')
        maximum = min(args.deployment_max, int(cap)) if cap is not None else args.deployment_max
        print(f'assignment=OMI_BACKEND_SYNC_WORKERS={workers}')
        print(f'count={workers}')
        print(f'revision_max={maximum}')
    else:
        if args.expected_max is not None and cap != str(args.expected_max):
            raise ValueError('Sync revision maxScale mismatch')
        print(workers)
