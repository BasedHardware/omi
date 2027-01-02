"""Production enables the single fenced backlog heartbeat writer only on backend-integration."""

import os
from pathlib import Path

import yaml

from config.batch_pipeline_backlog_release import PREFIX, WriterConfig
from scripts.check_cloud_run_env_drift import LIVE_MANAGED_ENV_ALLOWLIST
from utils.batch_pipeline.backlog_release import CLOSED_VERSION, Gate

ROOT = Path(__file__).resolve().parents[3]
LEGACY = 'BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED'
# The gate controls are set live, so a deploy neither closes nor reopens the gate.
LIVE_ONLY_KEYS = tuple(PREFIX + name for name in ('STATE', 'RATE_PER_HOUR', 'MODE', 'OWNER_KEYS'))
EXPECTED_INTEGRATION_KEYS = {PREFIX + 'WRITER', PREFIX + 'REACH_SECONDS'}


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
        assert env['BATCH_PIPELINE_BACKLOG_RELEASE_REACH_SECONDS']['value'] == '0'

    # The controls stay out of runtime_env.yaml and are carried by name in live_only.yaml.
    live_only = yaml.load((ROOT / 'backend/deploy/ops/live_only.yaml').read_text(), Loader=yaml.CSafeLoader)
    for key in LIVE_ONLY_KEYS:
        assert live_only['prod']['manifest'].get(key) == ['backend-integration'], key
        assert key in LIVE_MANAGED_ENV_ALLOWLIST['backend-integration'], key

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


def test_prod_source_alone_publishes_a_closed_gate(monkeypatch):
    """A fresh revision without the live settings releases nothing."""
    env = _manifest()['environments']['prod']['cloud_run']['services']['backend-integration']['env']
    for key in list(os.environ):
        if key.startswith(PREFIX):
            monkeypatch.delenv(key)
    for key in EXPECTED_INTEGRATION_KEYS:
        monkeypatch.setenv(key, env[key]['value'])
    config = WriterConfig.from_env()
    assert config.enabled is True
    assert (config.state, config.rate_per_hour, config.mode, config.owner_keys) == ('closed', 0, 'allowlist_only', ())
    gate = Gate(
        state=config.state,
        rate_per_hour=config.rate_per_hour,
        reach_seconds=config.reach_seconds,
        window=0,
        tokens_used=0,
        updated_at=1000.0,
        schema_version=CLOSED_VERSION,
        mode=config.mode,
        owner_keys=config.owner_keys,
    )
    assert gate.refusal('0' * 64, 1000.0) == 'closed'


def test_prod_charts_leave_backlog_release_settings_unset():
    for chart in (ROOT / 'backend/charts').glob('*/prod_*_values.yaml'):
        chart_keys = set()
        _walk_env_keys(yaml.load(chart.read_text(), Loader=yaml.CSafeLoader), chart_keys)
        assert not chart_keys, (chart.name, sorted(chart_keys))
