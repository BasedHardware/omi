"""Unit tests for private FinOps runtime configuration loading and bundle verification."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import types

import pytest

FINOPS = pathlib.Path(__file__).resolve().parents[2] / 'scripts' / 'finops'
SYNTHETIC_CONFIG = pathlib.Path(__file__).parent / 'fixtures' / 'finops' / 'synthetic_config'


def load(name: str):
    spec = importlib.util.spec_from_file_location('test_cfg_' + name, FINOPS / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def cfg(monkeypatch):
    monkeypatch.syspath_prepend(str(FINOPS))
    for var in (
        'FINOPS_CONFIG_DIR',
        'FINOPS_CONFIG_URI',
        'FINOPS_LOCK_BUCKET',
        'FINOPS_GCP_BILLING_TABLE',
        'FINOPS_GCP_PREDECESSOR_BILLING_TABLE',
    ):
        monkeypatch.delenv(var, raising=False)
    return load('finops_config')


def build_bundle(cfg, kb_sha: str = 'a' * 40) -> dict:
    files = {name: json.loads((SYNTHETIC_CONFIG / name).read_text(encoding='utf-8')) for name in cfg.REQUIRED_FILES}
    payload = {'kb_sha': kb_sha, 'files': files}
    return {'format': cfg.BUNDLE_FORMAT, 'sha256': cfg.digest(payload), 'payload': payload}


def test_resolve_requires_config_dir_and_rejects_traversal(cfg, monkeypatch):
    with pytest.raises(cfg.ConfigError, match='FINOPS_CONFIG_DIR'):
        cfg.resolve('mercury_vendor_map.json')
    monkeypatch.setenv('FINOPS_CONFIG_DIR', str(SYNTHETIC_CONFIG))
    assert cfg.resolve('mercury_vendor_map.json') == SYNTHETIC_CONFIG / 'mercury_vendor_map.json'
    with pytest.raises(cfg.ConfigError, match='invalid'):
        cfg.resolve('../secret.json')
    with pytest.raises(cfg.ConfigError, match='missing'):
        cfg.resolve('does_not_exist.json')


def test_billing_export_table_prefers_env_then_config_dir(cfg, monkeypatch):
    monkeypatch.setenv('FINOPS_CONFIG_DIR', str(SYNTHETIC_CONFIG))
    assert cfg.billing_export_table() == 'example.gcp_billing_export.gcp_billing_export_resource_v1_current'
    assert cfg.predecessor_billing_table() == 'example.gcp_billing_export.gcp_billing_export_resource_v1_predecessor'
    monkeypatch.setenv('FINOPS_GCP_BILLING_TABLE', 'override.ds.tbl')
    assert cfg.billing_export_table() == 'override.ds.tbl'


def test_unpack_bundle_verifies_integrity_and_writes_all_files(cfg, tmp_path):
    bundle = build_bundle(cfg)
    out = tmp_path / 'unpacked'
    meta = cfg.unpack_bundle(bundle, out, expected_sha256=bundle['sha256'])
    assert meta['config_sha256'] == bundle['sha256']
    assert meta['kb_sha'] == 'a' * 40
    for name in cfg.REQUIRED_FILES:
        assert (out / name).is_file()

    # Pointer sha mismatch rejected
    with pytest.raises(cfg.ConfigError, match='mismatch'):
        cfg.unpack_bundle(bundle, tmp_path / 'bad1', expected_sha256='0' * 64)

    # Tampered payload rejected
    tampered = json.loads(json.dumps(bundle))
    tampered['payload']['files']['gcp_billing.json']['billing_export_table'] = 'evil.ds.tbl'
    with pytest.raises(cfg.ConfigError, match='integrity'):
        cfg.unpack_bundle(tampered, tmp_path / 'bad2')

    # Missing required file rejected
    incomplete = json.loads(json.dumps(bundle))
    del incomplete['payload']['files']['gcp_billing.json']
    incomplete['sha256'] = cfg.digest(incomplete['payload'])
    with pytest.raises(cfg.ConfigError, match='missing required files'):
        cfg.unpack_bundle(incomplete, tmp_path / 'bad3')


def test_fetch_gcs_bundle_and_cloudrun_ensure_config(cfg, monkeypatch, tmp_path):
    bundle = build_bundle(cfg)
    sha = bundle['sha256']
    pointer = {
        'format': cfg.BUNDLE_FORMAT,
        'config_sha256': sha,
        'kb_sha': 'a' * 40,
        'object': f'config/finops/{sha}.json',
    }
    objects = {
        'config/finops/active.json': json.dumps(pointer).encode('utf-8'),
        f'config/finops/{sha}.json': json.dumps(bundle).encode('utf-8'),
    }

    class FakeBlob:
        def __init__(self, key: str):
            self.key = key

        def download_as_bytes(self) -> bytes:
            if self.key not in objects:
                raise FileNotFoundError(self.key)
            return objects[self.key]

    class FakeBucket:
        def __init__(self, name: str):
            self.name = name

        def blob(self, key: str) -> FakeBlob:
            return FakeBlob(key)

    class FakeStorageClient:
        def __init__(self, project=None):
            self.project = project

        def bucket(self, name: str) -> FakeBucket:
            assert name == 'example-finops-bucket'
            return FakeBucket(name)

    monkeypatch.setattr(cfg.storage, 'Client', FakeStorageClient)

    # setenv first so pytest restores the variable fetch_gcs_bundle sets.
    monkeypatch.setenv('FINOPS_CONFIG_DIR', '')
    monkeypatch.setenv('FINOPS_LOCK_BUCKET', 'example-finops-bucket')
    target = tmp_path / 'cfg'
    meta = cfg.fetch_gcs_bundle(target)
    assert meta['config_sha256'] == sha
    assert pathlib.Path(__import__('os').environ['FINOPS_CONFIG_DIR']) == target
    assert cfg.billing_export_table() == 'example.gcp_billing_export.gcp_billing_export_resource_v1_current'

    # cloudrun_entry.ensure_config skips fetch when FINOPS_CONFIG_DIR is already set
    entry = load('cloudrun_entry')
    assert entry.ensure_config() is None


def test_cloudrun_ensure_config_fetches_on_cloud_run_even_with_preset_dir(cfg, monkeypatch, tmp_path):
    entry = load('cloudrun_entry')
    calls = []

    def fake_fetch(target, project=None):
        calls.append((target, project))
        return {'config_sha256': 'b' * 64, 'kb_sha': 'c' * 40}

    monkeypatch.setattr(entry.finops_config, 'fetch_gcs_bundle', fake_fetch)
    monkeypatch.setenv('FINOPS_RUN_ROOT', str(tmp_path))
    monkeypatch.setenv('FINOPS_CONFIG_DIR', str(SYNTHETIC_CONFIG))
    monkeypatch.setenv('CLOUD_RUN_JOB', 'finops-unit-cost-job')
    meta = entry.ensure_config()
    assert meta['config_sha256'] == 'b' * 64
    assert calls == [(tmp_path / 'config', entry.cloudrun.PROJECT)]

    monkeypatch.delenv('CLOUD_RUN_JOB')
    assert entry.ensure_config() is None
    assert len(calls) == 1


def test_validate_bundle_rejects_unencodable_payload(cfg):
    bundle = {
        'format': cfg.BUNDLE_FORMAT,
        'sha256': '0' * 64,
        'payload': {'kb_sha': 'a' * 40, 'files': {'x': float('nan')}},
    }
    with pytest.raises(cfg.ConfigError, match='integrity'):
        cfg.validate_bundle(bundle)
