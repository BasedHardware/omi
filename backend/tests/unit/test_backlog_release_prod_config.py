"""Production enables the single fenced backlog heartbeat writer only on backend-integration."""

import os
from pathlib import Path

import pytest
import yaml

from config.batch_pipeline_backlog_release import PREFIX, WriterConfig
from utils.batch_pipeline.backlog_release import OPEN_VERSION, Gate

ROOT = Path(__file__).resolve().parents[3]
LEGACY = 'BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED'
LIVE_ONLY_OWNER_KEYS = 'BATCH_PIPELINE_BACKLOG_RELEASE_OWNER_KEYS'
EXPECTED_INTEGRATION_KEYS = {
    'BATCH_PIPELINE_BACKLOG_RELEASE_WRITER',
    'BATCH_PIPELINE_BACKLOG_RELEASE_STATE',
    'BATCH_PIPELINE_BACKLOG_RELEASE_RATE_PER_HOUR',
    'BATCH_PIPELINE_BACKLOG_RELEASE_REACH_SECONDS',
    'BATCH_PIPELINE_BACKLOG_RELEASE_MODE',
}


def _manifest():
    return yaml.load((ROOT / 'backend/deploy/runtime_env.yaml').read_text(), Loader=yaml.CSafeLoader)


def _walk_env_keys(node, found):
    if isinstance(node, dict):
        for key, child in node.items():
            # Cloud Run maps keys by name; Helm values list {name, value} rows.
            name = child if key == 'name' else key
            if isinstance(name, str) and (name.startswith(PREFIX) or name == LEGACY):
                found.add(name)
            _walk_env_keys(child, found)
    elif isinstance(node, list):
        for child in node:
            _walk_env_keys(child, found)


def test_prod_manifest_scopes_backlog_release_writer_to_integration_only(monkeypatch):
    prod = _manifest()['environments']['prod']
    services = prod['cloud_run']['services']

    # backend-integration is the single active serving authority.
    for name in ('backend-integration',):
        env = services[name]['env']
        found = {key for key in env if key.startswith(PREFIX) or key == LEGACY}
        assert found == EXPECTED_INTEGRATION_KEYS, (name, sorted(found))
        assert env['BATCH_PIPELINE_BACKLOG_RELEASE_WRITER']['value'] == 'enabled'
        # Closed, and an opened gate would still name its accounts and stay slow.
        assert env['BATCH_PIPELINE_BACKLOG_RELEASE_STATE']['value'] == 'closed'
        assert env['BATCH_PIPELINE_BACKLOG_RELEASE_MODE']['value'] == 'allowlist_only'
        assert env['BATCH_PIPELINE_BACKLOG_RELEASE_REACH_SECONDS']['value'] == '0'
        assert int(env['BATCH_PIPELINE_BACKLOG_RELEASE_RATE_PER_HOUR']['value']) <= 100
        assert LIVE_ONLY_OWNER_KEYS not in env

    # Private owner digests stay out of runtime_env.yaml and are carried by name in live_only.yaml.
    live_only = yaml.load((ROOT / 'backend/deploy/ops/live_only.yaml').read_text(), Loader=yaml.CSafeLoader)
    assert live_only['prod']['manifest'].get(LIVE_ONLY_OWNER_KEYS) == ['backend-integration']

    # Every other prod surface (other Cloud Run services, jobs, GKE) keeps all backlog keys unset.
    other_prod = {
        'cloud_run': {
            **{k: v for k, v in prod['cloud_run'].items() if k != 'services'},
            'services': {k: v for k, v in services.items() if k != 'backend-integration'},
        },
        **{k: v for k, v in prod.items() if k != 'cloud_run'},
    }
    stray = set()
    _walk_env_keys(other_prod, stray)
    assert not stray, sorted(stray)

    for key in list(os.environ):
        if key.startswith(PREFIX):
            monkeypatch.delenv(key)
    config = WriterConfig.from_env()
    assert config.enabled is False
    assert config.state == 'closed'
    assert config.rate_per_hour == 0
    assert not config.owner_keys


def test_prod_gate_releases_nothing_until_release_sets_owner_keys_live(monkeypatch):
    """The committed prod values with a missing or empty owner list must refuse every owner."""
    env = _manifest()['environments']['prod']['cloud_run']['services']['backend-integration']['env']
    for key in list(os.environ):
        if key.startswith(PREFIX):
            monkeypatch.delenv(key)
    for key in EXPECTED_INTEGRATION_KEYS:
        monkeypatch.setenv(key, env[key]['value'])
    job = {'owner_key': '0' * 64, 'capture_at': 0.0, 'duration_seconds': 1.0}

    for owner_keys, expected in ((None, 'allowlist'), ('', 'allowlist'), (job['owner_key'], None)):
        if owner_keys is not None:
            monkeypatch.setenv(LIVE_ONLY_OWNER_KEYS, owner_keys)
        config = WriterConfig.from_env().validate()
        gate = Gate(
            state='open',
            rate_per_hour=config.rate_per_hour,
            reach_seconds=config.reach_seconds,
            window=0,
            tokens_used=0,
            updated_at=1000.0,
            schema_version=OPEN_VERSION,
            mode=config.mode,
            owner_keys=config.owner_keys,
        )
        assert gate.refusal(job['owner_key'], 1000.0) == expected


def test_open_writer_accepts_ten_named_owners_but_rejects_eleven():
    keys = tuple(f'{i:064x}' for i in range(11))
    WriterConfig(enabled=True, state='open', owner_keys=keys[:10]).validate()
    with pytest.raises(ValueError, match='invalid backlog heartbeat configuration'):
        WriterConfig(enabled=True, state='open', owner_keys=keys).validate()


def test_prod_charts_leave_backlog_release_settings_unset():
    for chart in (ROOT / 'backend/charts').glob('*/prod_*_values.yaml'):
        chart_keys = set()
        _walk_env_keys(yaml.load(chart.read_text(), Loader=yaml.CSafeLoader), chart_keys)
        assert not chart_keys, (chart.name, sorted(chart_keys))
