"""Read the effective worker count from an exact backend-sync revision."""

import argparse
import json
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
    args = parser.parse_args()
    print(worker_count(json.load(sys.stdin), args.revision))
