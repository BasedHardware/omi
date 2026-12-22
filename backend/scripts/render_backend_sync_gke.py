#!/usr/bin/env python3
"""Render backend-sync's GKE chart values from the sources its Cloud Run deploy uses.

No setting is copied here. Values come from the composed runtime manifest, the ops file, the GMP
keep-list, and objects the GKE charts already maintain. A setting with no source stops the render;
supply it from the serving revision through the shell. Prints names only, never values.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / 'backend') not in sys.path:
    sys.path.insert(0, str(ROOT / 'backend'))

from scripts.render_backend_runtime_env import (  # noqa: E402
    DEFAULT_MANIFEST,
    KEY_CREDENTIAL_ENV_NAMES,
    bind_backend_sync_lease,
)
from scripts.runtime_env_compat import normalize_runtime_manifest  # noqa: E402

SERVICE = 'backend-sync'
BACKEND = ROOT / 'backend'
OPS = BACKEND / 'deploy/ops/prod.yaml'
LIVE_ONLY = BACKEND / 'deploy/ops/live_only.yaml'
GMP = BACKEND / 'deploy/cloud_run_gmp_backend_sync.yaml'
ESO_VALUES = BACKEND / 'charts/backend-secrets/prod_omi_backend_secrets_values.yaml'
LISTEN_VALUES = BACKEND / 'charts/backend-listen/prod_omi_backend_listen_values.yaml'
EXTRA_SECRET_NAME = 'prod-omi-backend-sync-secrets'
# Cloud Run only: GKE's collector scrapes /metrics on the app port.
NOT_ON_GKE = frozenset({'PROMETHEUS_SIDECAR_PORT'})
# The GKE charts already carry the in-cluster address; the manifest default is a dead placeholder.
FROM_LISTEN = frozenset({'OMI_LLM_GATEWAY_URL'})


def _load(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding='utf-8'))
    if not isinstance(loaded, dict):
        raise ValueError(f'{path} must contain a YAML mapping')
    return loaded


def render(release_sha: str, image: dict[str, str], environ: Mapping[str, str]) -> dict[str, Any]:
    prod = normalize_runtime_manifest(_load(DEFAULT_MANIFEST))['environments']['prod']
    prod = bind_backend_sync_lease(prod, 'prod', environ)
    service = prod['cloud_run']['services'][SERVICE]
    config_map = prod['gke']['config_map']
    ops = _load(OPS)['cloud_run'][SERVICE]
    eso_values = _load(ESO_VALUES)['externalSecret']
    synced = {item['secretKey']: item for item in eso_values['secretKeys']}
    listen = {item['name']: item['value'] for item in _load(LISTEN_VALUES)['env'] if 'value' in item}

    env: dict[str, dict[str, Any]] = {}
    extra_secrets: list[dict[str, str]] = []
    missing: list[str] = []

    def literal(name: str, value: str) -> None:
        env[name] = {'name': name, 'value': value}

    def from_config_map(name: str, key: str) -> None:
        env[name] = {'name': name, 'valueFrom': {'configMapKeyRef': {'name': config_map['name'], 'key': key}}}

    def from_secret(name: str, secret: str, key: str) -> None:
        env[name] = {'name': name, 'valueFrom': {'secretKeyRef': {'name': secret, 'key': key}}}

    for name, entry in service['env'].items():
        source = entry.get('env_var')
        if 'value' in entry:
            literal(name, str(entry['value']))
        elif source is None:
            missing.append(name)
        elif environ.get(source):
            literal(name, environ[source])
        elif name in FROM_LISTEN and name in listen:
            literal(name, str(listen[name]))
        elif source in config_map['entries']:
            from_config_map(name, source)
        elif 'default' in entry and name not in FROM_LISTEN:
            literal(name, str(entry['default']))
        elif not entry.get('provisional'):
            missing.append(source)

    for name, entry in service['secrets'].items():
        remote, version = entry['secret'], str(entry.get('version', 'latest'))
        shared = synced.get(name)
        if shared and shared['remoteKey'] == remote and str(shared.get('version', 'latest')) == version:
            from_secret(name, eso_values['targetSecretName'], name)
        elif name in config_map['entries']:
            from_config_map(name, name)
        else:
            extra = {'secretKey': name, 'remoteKey': remote}
            if version != 'latest':
                extra['version'] = version
            extra_secrets.append(extra)
            from_secret(name, EXTRA_SECRET_NAME, name)

    for name, value in ops['env'].items():
        literal(name, str(value))

    for name, services in _load(LIVE_ONLY)['prod']['manifest'].items():
        if SERVICE not in services or name in env:
            continue
        if environ.get(name):
            literal(name, environ[name])
        elif name in synced:
            from_secret(name, eso_values['targetSecretName'], name)
        elif name in config_map['entries']:
            from_config_map(name, name)
        # A cohort list may differ per service, so listen's is never borrowed.
        elif name in listen and not name.endswith(('_UID_ALLOWLIST', '_UIDS')):
            literal(name, str(listen[name]))
        else:
            missing.append(name)

    if missing:
        raise ValueError('no source for: ' + ', '.join(sorted(set(missing))))
    for name in (*NOT_ON_GKE, *KEY_CREDENTIAL_ENV_NAMES):
        env.pop(name, None)

    env_list = [env[name] for name in sorted(env)]
    digest = hashlib.sha256(json.dumps([env_list, image], sort_keys=True).encode()).hexdigest()[:8]
    return {
        'image': image,
        'releaseSha': release_sha,
        'revisionName': f'{SERVICE}-gke-{release_sha[:12]}-{digest}',
        'memory': ops['memory'],
        'env': env_list,
        'extraSecrets': extra_secrets,
        'metricRelabeling': _load(GMP)['spec']['endpoints'][0]['metricRelabeling'],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release-sha', required=True)
    image = parser.add_mutually_exclusive_group(required=True)
    image.add_argument('--image-tag')
    image.add_argument('--image-digest')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    identity = {'tag': args.image_tag} if args.image_tag else {'digest': args.image_digest}
    try:
        values = render(args.release_sha, identity, os.environ)
    except ValueError as error:
        print(f'render refused: {error}', file=sys.stderr)
        return 1
    # Rendered env can carry private cohort lists: readable by the operator only.
    descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
        yaml.safe_dump(values, handle, sort_keys=False, width=10000)
    print(f"rendered {len(values['env'])} env entries, {len(values['extraSecrets'])} extra secrets to {args.output}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
