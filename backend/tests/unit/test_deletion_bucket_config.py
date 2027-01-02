"""Every bucket the account wipe reads is classified, and production declares each required one."""

import importlib.util
import os
from pathlib import Path
import sys

import pytest
import yaml

from config import deletion_buckets as contract
from utils.other import storage
from utils.retrieval.frame_request_storage import frame_request_owner_targets

BACKEND = Path(__file__).resolve().parents[2]
WIPE_SERVICE = 'backend-sync'  # ACCOUNT_DELETION_HANDLER_URL; the OIDC handler is the only wipe executor
RECORDINGS_ROUTE_SERVICE = 'backend'  # DELETE /v1/users/store-recording-permission
REQUIRED = [(WIPE_SERVICE, name) for name in contract.REQUIRED_DELETION_BUCKETS] + [
    (RECORDINGS_ROUTE_SERVICE, contract.RECORDINGS_BUCKET)
]


def _load_yaml(path):
    with open(BACKEND / path, encoding='utf-8') as handle:
        return yaml.safe_load(handle)


def test_every_bucket_the_wipe_targets_is_classified(monkeypatch):
    """Name every bucket after its own setting, then ask the wipe where it looks."""
    getenv = os.getenv
    monkeypatch.setattr(os, 'getenv', lambda key, default=None: key if 'BUCKET' in key else getenv(key, default))
    # storage.py also reads settings at import, so run a private copy of it under the patched lookup.
    spec = importlib.util.spec_from_file_location('deletion_bucket_probe', storage.__file__)
    probe = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, probe)
    spec.loader.exec_module(probe)

    targets = [name for name, _ in probe.owner_storage_targets('uid1') + frame_request_owner_targets('uid1')]
    assert {*targets, probe.conversation_recordings_bucket()} == {
        *contract.REQUIRED_DELETION_BUCKETS,
        *contract.OPTIONAL_DELETION_BUCKETS,
    }


@pytest.mark.parametrize('service, name', REQUIRED)
def test_production_declares_every_required_bucket(service, name):
    manifest = _load_yaml('deploy/runtime_env.yaml')
    entry = manifest['environments']['prod']['cloud_run']['services'][service]['env'].get(name)
    if entry is not None:
        assert (entry.get('value') or '').strip(), f'{service}/{name} is declared without a bucket'
        return
    live_only = _load_yaml('deploy/ops/live_only.yaml')
    assert service in live_only['prod']['manifest'].get(name, []), f'{service} does not declare {name}'


def test_the_owner_purge_empties_configured_buckets_before_it_refuses(monkeypatch):
    for name in (*contract.REQUIRED_DELETION_BUCKETS, *contract.OPTIONAL_DELETION_BUCKETS, 'OMI_DEPLOYMENT'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv('PROVIDER_MODE', raising=False)
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    for name in contract.OWNER_STORAGE_BUCKETS:
        if name != 'BUCKET_OMIGLASS':
            monkeypatch.setenv(name, name.lower())
    monkeypatch.setattr(storage, 'omiglass_bucket', None)
    monkeypatch.setattr(storage, 'owner_storage_targets', lambda uid: [('chat', (f'{uid}/',)), (None, (f'{uid}/',))])
    monkeypatch.setattr(storage, '_get_storage_client', lambda: type('C', (), {'bucket': lambda _self, name: name})())
    purged = []
    monkeypatch.setattr(storage, '_delete_owner_bucket_prefix', lambda bucket, *_a, **_k: purged.append(bucket) or 1)

    with pytest.raises(contract.DeletionBucketNotConfigured) as refused:
        storage.delete_all_user_storage_objects('uid1', before_page=lambda: None)
    assert refused.value.names == ('BUCKET_OMIGLASS',)
    assert purged == ['chat']

    monkeypatch.setenv('BUCKET_OMIGLASS', 'glass')
    assert storage.delete_all_user_storage_objects('uid1', before_page=lambda: None) == 1
