"""Bind a named backend-sync deploy to the instance limit of an exact admitted revision."""

import argparse
import json
import re
import sys


def revision_max(revision, expected_revision):
    """Return the revision's maxScale annotation, or None when it has none."""
    metadata = revision['metadata']
    if metadata['name'] != expected_revision or metadata['labels']['serving.knative.dev/service'] != 'backend-sync':
        raise ValueError('Unexpected sync revision')
    cap = metadata.get('annotations', {}).get('autoscaling.knative.dev/maxScale')
    if cap is not None and (not isinstance(cap, str) or not re.fullmatch(r'[1-9][0-9]{0,2}', cap)):
        raise ValueError('Invalid sync revision maxScale')
    return cap


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('revision')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--deployment-max', type=int)
    mode.add_argument('--expected-max', type=int)
    args = parser.parse_args()
    cap = revision_max(json.load(sys.stdin), args.revision)
    if args.deployment_max is not None:
        if not 1 <= args.deployment_max <= 500:
            raise ValueError('Invalid resolved sync maxScale')
        maximum = min(args.deployment_max, int(cap)) if cap is not None else args.deployment_max
        print(f'revision_max={maximum}')
    elif cap != str(args.expected_max):
        raise ValueError('Sync revision maxScale mismatch')
