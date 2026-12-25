#!/usr/bin/env python3
"""Refuse an install after a failed one that left anything half changed.

Every field the serving revision's manifest sets must still be live. The Deployment's env is left out: hand-set switches
live there, and the install compares the queue settings itself.
"""

import json
import sys

import yaml


def changed(want, live, path=''):
    """Paths the manifest sets that are not live. Fields the cluster filled in are ignored."""
    if isinstance(want, dict) and want and isinstance(live, dict):
        return [p for key, value in want.items() for p in changed(value, live.get(key), f'{path}.{key}')]
    if isinstance(want, list) and want and isinstance(live, list) and len(want) == len(live):
        return [p for i, (a, b) in enumerate(zip(want, live)) for p in changed(a, b, f'{path}[{i}]')]
    return [] if want == live or (not want and not live) else [path]


def main(manifest_path, live_path):
    with open(manifest_path) as manifest, open(live_path) as live_file:
        wanted = [document for document in yaml.safe_load_all(manifest) if document]
        found = json.load(live_file)
    found = {(item['kind'], item['metadata']['name']): item for item in found.get('items', [found])}
    problems = [] if wanted else ['the manifest is empty']
    for document in wanted:
        key = (document['kind'], document['metadata']['name'])
        for container in document['spec']['template']['spec']['containers'] if key[0] == 'Deployment' else []:
            container.pop('env', None)
        problems += [f'{"/".join(key)}{path}' for path in changed(document, found.get(key))]
    for problem in problems:
        print(f'::error::A failed install left this changed: {problem}', file=sys.stderr)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
