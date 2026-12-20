#!/usr/bin/env python3
"""Compare the pinned Helm baseline and dispatch ConfigMap without applying either."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys

import yaml

from pusher_release_receipt import (
    _canonical_sha256,
    config_fingerprint,
    pod_template_semantic_difference,
    pod_template_semantic_projection,
)

NAMESPACE = 'prod-omi-backend'
RELEASE = 'prod-omi-pusher'
CONFIG = 'prod-omi-backend-config'
MONITORS = (RELEASE, f'{RELEASE}-bulk')


def read(label: str, *command: str) -> str:
    result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        # Helm, kubectl, and YAML diagnostics may contain captured values.
        raise ValueError(label)
    return result.stdout


def live_json(resource: str, name: str) -> dict:
    return json.loads(
        read(f'live {resource} read failed', 'kubectl', '-n', NAMESPACE, 'get', resource, name, '-o', 'json')
    )


def compare_keys(stored: dict, live: dict) -> dict:
    return {
        'stored_only': sorted(stored.keys() - live.keys()),
        'live_only': sorted(live.keys() - stored.keys()),
        'changed': sorted(key for key in stored.keys() & live.keys() if stored[key] != live[key]),
    }


def environments(projection: dict) -> dict:
    return {item['name']: item for item in projection['container']['env']}


def compare(revision: str) -> dict:
    if not re.fullmatch(r'[1-9][0-9]{0,8}', revision) or os.environ.get('ENVIRONMENT') != 'prod':
        raise ValueError('expected an explicit Helm revision and prod configuration')
    stored_yaml = read(
        'stored Helm manifest read failed',
        'helm',
        '-n',
        NAMESPACE,
        'get',
        'manifest',
        RELEASE,
        '--revision',
        revision,
    )
    stored = {
        (document['kind'], document['metadata']['name']): document
        for document in yaml.safe_load_all(stored_yaml)
        if document
    }
    deployment = live_json('deployment', RELEASE)
    stored_template = pod_template_semantic_projection(stored['Deployment', RELEASE]['spec']['template'])
    live_template = pod_template_semantic_projection(deployment['spec']['template'])
    monitors = {}
    for name in MONITORS:
        stored_spec = stored['PodMonitoring', name]['spec']
        live_spec = live_json('podmonitoring', name)['spec']
        monitors[name] = {
            'stored_spec_sha256': _canonical_sha256(stored_spec),
            'live_spec_sha256': _canonical_sha256(live_spec),
            **compare_keys(stored_spec, live_spec),
        }

    config_live = live_json('configmap', CONFIG)
    config_dispatch = json.loads(
        read('dispatch ConfigMap render failed', 'backend/scripts/deploy-backend-config.sh', '--render-only')
    )
    return {
        'helm_revision': int(revision),
        'workflow_sha': os.environ.get('GITHUB_WORKFLOW_SHA'),
        'stored_manifest_sha256': 'sha256:' + hashlib.sha256(stored_yaml.encode()).hexdigest(),
        'deployment_revision': deployment['metadata']['annotations']['deployment.kubernetes.io/revision'],
        'deployment_generation': deployment['metadata']['generation'],
        'pod_template': {
            'stored_sha256': _canonical_sha256(stored_template),
            'live_sha256': _canonical_sha256(live_template),
            'env': compare_keys(environments(stored_template), environments(live_template)),
            'semantic_difference': pod_template_semantic_difference(stored_template, live_template),
        },
        'pod_monitoring': monitors,
        'config_map': {
            'live_resource_version': config_live['metadata']['resourceVersion'],
            'dispatch_sha256': config_fingerprint(config_dispatch, expected_name=CONFIG),
            'live_sha256': config_fingerprint(config_live, expected_name=CONFIG),
            **compare_keys(config_dispatch.get('data', {}), config_live.get('data', {})),
        },
    }


def main() -> int:
    try:
        evidence = compare(os.environ.get('HELM_REVISION', ''))
    except (KeyError, StopIteration, TypeError, OSError, ValueError, subprocess.SubprocessError, yaml.YAMLError):
        print('Pusher baseline comparison failed before producing evidence.', file=sys.stderr)
        return 1
    print(json.dumps(evidence, sort_keys=True))
    config = evidence['config_map']
    template = evidence['pod_template']
    return int(
        config['dispatch_sha256'] != config['live_sha256']
        or template['stored_sha256'] != template['live_sha256']
        or any(
            monitor['stored_spec_sha256'] != monitor['live_spec_sha256']
            for monitor in evidence['pod_monitoring'].values()
        )
    )


if __name__ == '__main__':
    sys.exit(main())
