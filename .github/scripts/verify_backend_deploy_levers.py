#!/usr/bin/env python3
"""Refuse forward prod Cloud Run deploys that undo a stop on origin/main."""

import argparse
import json
import os
import re
import subprocess
import sys

import yaml

MANIFEST = 'backend/deploy/runtime_env.yaml'
LEVER_MANIFEST = 'backend/deploy/firestore_read_levers_manifest.json'
SERVICES = ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration')
LEVERS = 'FIRESTORE_READ_LEVERS'


def unique_mapping(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


class ManifestLoader(getattr(yaml, 'CSafeLoader', yaml.SafeLoader)):
    """Reject ambiguous YAML instead of silently accepting the last definition."""

    def construct_mapping(self, node, deep=False):
        return unique_mapping(self.construct_pairs(node, deep=deep))


def git(*args):
    # Blobless checkouts can lose a pack mid-transfer. Retry the read once,
    # never a failed policy decision or an invalid manifest.
    try:
        return subprocess.check_output(['git', *args], stderr=subprocess.PIPE, text=True).strip()
    except subprocess.CalledProcessError:
        return subprocess.check_output(['git', *args], stderr=subprocess.PIPE, text=True).strip()


def read_services(sha):
    manifest = yaml.load(git('show', f'{sha}:{MANIFEST}'), Loader=ManifestLoader)
    if manifest['schema_version'] != 2:
        raise ValueError('unknown runtime env schema')
    return manifest['environments']['prod']['cloud_run']['services']


def validate_percentages(levers):
    if not isinstance(levers, dict) or any(
        not re.fullmatch(r'[a-z][a-z0-9_]*', name) or type(percent) is not int or not 0 <= percent <= 100
        for name, percent in levers.items()
    ):
        raise ValueError('invalid lever percentages')


def read_defaults(sha):
    # The checked-in generator records that revision's code defaults. Never
    # execute a candidate's Python to resolve an omitted percentage.
    manifest = json.loads(git('show', f'{sha}:{LEVER_MANIFEST}'), object_pairs_hook=unique_mapping)
    defaults = manifest['surfaces']['code/defaults']['explicit']
    validate_percentages(defaults)
    return defaults


def controls(services, service):
    env = services[service]['env']
    if not isinstance(env, dict) or not env:
        raise ValueError('missing service env')
    raw = env[LEVERS]['value'] if LEVERS in env else '{}'
    levers = json.loads(raw, object_pairs_hook=unique_mapping)
    validate_percentages(levers)

    switches = {}
    for name, entry in env.items():
        if name.endswith('_KILL_SWITCH'):
            value = entry['value'].lower()
            if not re.fullmatch(r'[A-Z][A-Z0-9_]*', name) or value not in ('true', 'false'):
                raise ValueError('invalid kill switch')
            switches[name] = value
    return levers, switches


def stopped_controls(candidate, current, targets, defaults):
    failures = []
    for service in targets:
        before, old_switches = controls(candidate, service)
        now, switches = controls(current, service)
        for key, percent in before.items():
            if percent > 0 and not now.get(key, 0):
                failures.append(f"{service} {key} candidate={percent} origin/main={now.get(key, 'absent')}")
        for key, percent in now.items():
            if percent == 0 and key not in before and defaults.get(key, 0) > 0:
                failures.append(f'{service} {key} candidate={defaults[key]} (code default) origin/main=0')
        for key, value in switches.items():
            if value == 'true' and old_switches.get(key) != 'true':
                failures.append(f"{service} {key} candidate={old_switches.get(key, 'absent')} origin/main=true")
    return failures


def refuse(message):
    print(message, file=sys.stderr)
    if path := os.getenv('GITHUB_STEP_SUMMARY'):
        with open(path, 'a', encoding='utf-8') as summary:
            print(f'\n```\n{message}\n```', file=summary)
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sha', required=True)
    parser.add_argument('--service', default='all')
    args = parser.parse_args()
    if not re.fullmatch(r'[0-9a-f]{40}', args.sha) or args.sha == '0' * 40:
        return refuse('Prod deploy refused. Set release_sha to a full lowercase commit SHA from main.')
    if args.service not in ('', 'all', *SERVICES):
        return refuse('Prod deploy refused. Select a supported Cloud Run service or all.')
    targets = SERVICES if args.service in ('', 'all') else (args.service,)
    try:
        main_sha = git('rev-parse', '--verify', 'refs/remotes/origin/main^{commit}')
        failures = stopped_controls(read_services(args.sha), read_services(main_sha), targets, read_defaults(args.sha))
    except (OSError, subprocess.CalledProcessError, yaml.YAMLError, ValueError, TypeError, KeyError, AttributeError):
        return refuse(
            f'Prod deploy refused. Cannot verify {MANIFEST} for {args.sha} and origin/main. '
            'Check both Git refs, prod service env, the read lever manifest and kill switches.'
        )
    if failures:
        return refuse(
            'Prod deploy refused. This release_sha would re-enable a stopped lever.\n'
            'origin/main removed or zeroed a lever or activated a kill switch.\n'
            + '\n'.join(failures)
            + f'\nRe-dispatch with release_sha={main_sha} (origin/main) or an eligible main commit '
            'that includes the stop.'
        )
    return 0


if __name__ == '__main__':
    sys.exit(main())
