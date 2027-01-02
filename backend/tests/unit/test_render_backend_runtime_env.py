"""Renderer for backend Cloud Run runtime env."""

import json
import os
import shutil
import subprocess
import sys

import yaml
import runpy
from copy import deepcopy
from pathlib import Path

import pytest
from datetime import datetime, timezone
from config.firestore_read_levers import lever_percent
from config.plan_catalog import (
    LADDER_V1_PRICE_BINDINGS,
    RECOGNIZED_STRIPE_PRICE_PLAN_TYPES,
    resolve_subscription_entitlements,
)

_SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'render_backend_runtime_env.py'
_MODULE = runpy.run_path(str(_SCRIPT), run_name='render_backend_runtime_env')
_MANIFEST = _MODULE['_load_yaml'](_MODULE['DEFAULT_MANIFEST'])


@pytest.fixture(autouse=True)
def _reuse_parsed_repo_manifest(monkeypatch, tmp_path):
    # runpy's returned mapping is distinct from the function's globals.
    monkeypatch.setitem(_MODULE['main'].__globals__, '_load_yaml', lambda _path: _MANIFEST)
    output_path = tmp_path / 'github-output'
    output_path.touch()
    monkeypatch.setenv('GITHUB_OUTPUT', str(output_path))
    # Full-state renderer tests need deploy-time values for every declared job.
    for env_config in _MANIFEST['environments'].values():
        for job in (env_config.get('cloud_run', {}).get('jobs') or {}).values():
            for raw_entry in (job.get('env') or {}).values():
                if isinstance(raw_entry, dict) and isinstance(raw_entry.get('env_var'), str):
                    monkeypatch.setenv(raw_entry['env_var'], str(raw_entry.get('default', 'rendered-value')))


def _read_workflow_outputs() -> str:
    return Path(os.environ['GITHUB_OUTPUT']).read_text(encoding='utf-8')


def test_workflow_outputs_are_not_written_to_stdout(capsys):
    _MODULE['_emit_output']('private_value', 'not-for-logs')

    assert capsys.readouterr().out == ''
    assert 'private_value<<' in _read_workflow_outputs()
    assert 'not-for-logs' in _read_workflow_outputs()


def _job_env_block(out: str, job_prefix: str) -> str:
    start = out.index(f'\n{job_prefix}_env_vars<<') + 1
    end = out.index(f'\n{job_prefix}_secrets<<', start) + 1
    return out[start:end]


def _job_secret_lines(out: str, job_prefix: str) -> set[str]:
    marker = f'__BACKEND_RUNTIME_ENV_{job_prefix}_secrets__'
    start = out.index(f'{job_prefix}_secrets<<{marker}')
    start = out.index('\n', start) + 1
    end = out.index(marker, start)
    return set(out[start:end].splitlines())


def test_required_env_var_missing_raises(monkeypatch):
    monkeypatch.delenv('SOME_REQUIRED_URL', raising=False)
    with pytest.raises(ValueError, match='requires'):
        _MODULE['_render_env_vars']({'REQUIRED': {'env_var': 'SOME_REQUIRED_URL'}})


def test_provisional_env_var_missing_is_omitted(monkeypatch):
    monkeypatch.delenv('OMI_LLM_GATEWAY_URL', raising=False)
    rendered = _MODULE['_render_env_vars'](
        {
            'OMI_LLM_GATEWAY_URL': {'env_var': 'OMI_LLM_GATEWAY_URL', 'provisional': True},
            'MEMORY_MODE': {'value': 'canonical'},
        }
    )
    assert rendered == 'MEMORY_MODE=canonical'


def test_provisional_env_var_present_is_rendered(monkeypatch):
    monkeypatch.setenv('OMI_LLM_GATEWAY_URL', 'http://10.0.0.1')
    rendered = _MODULE['_render_env_vars'](
        {'OMI_LLM_GATEWAY_URL': {'env_var': 'OMI_LLM_GATEWAY_URL', 'provisional': True}}
    )
    assert rendered == 'OMI_LLM_GATEWAY_URL=http://10.0.0.1'


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        ('modulate-velma-2,parakeet', r'modulate-velma-2\,parakeet'),
        (r'C:\models', r'C:\\models'),
        ('first\nsecond', 'first\\\nsecond'),
        ('first\rsecond', 'first\\\rsecond'),
        ('first\u2028second', 'first\\\u2028second'),
        ('first\u2029second', 'first\\\u2029second'),
    ],
)
def test_render_env_vars_escapes_deploy_cloudrun_separators(value, expected):
    rendered = _MODULE['_render_env_vars']({'VALUE': {'value': value}})

    assert rendered == f'VALUE={expected}'


def test_state_output_preserves_yaml_boolean_like_strings(tmp_path, monkeypatch):
    env_config = {
        'cloud_run': {
            'network': {'flags': {'--vpc-egress': 'private-ranges-only'}},
            'services': {
                'backend': {
                    'env': {
                        'FEATURE_OFF': {'value': 'off'},
                        'FEATURE_ON': {'value': 'on'},
                        'FEATURE_YES': {'value': 'yes'},
                        'FEATURE_NO': {'value': 'no'},
                    },
                    'secrets': {},
                }
            },
        }
    }
    state_path = tmp_path / 'runtime-env-state.json'
    monkeypatch.setitem(_MODULE['main'].__globals__, '_load_yaml', lambda _path: {'environments': {'dev': env_config}})
    monkeypatch.setattr(
        'sys.argv',
        ['render_backend_runtime_env.py', '--env', 'dev', '--state-output', str(state_path)],
    )

    assert _MODULE['main']() == 0

    state = json.loads(state_path.read_text(encoding='utf-8'))
    rendered_env = {entry['name']: entry['value'] for entry in state['services']['backend']['env']}

    assert rendered_env == {
        'FEATURE_OFF': 'off',
        'FEATURE_ON': 'on',
        'FEATURE_YES': 'yes',
        'FEATURE_NO': 'no',
    }
    assert all(isinstance(value, str) for value in rendered_env.values())
    output = _read_workflow_outputs()
    assert 'FEATURE_OFF=off' in output
    assert 'FEATURE_ON=on' in output


def test_network_flags_still_required(monkeypatch):
    monkeypatch.delenv('CLOUD_RUN_VPC_NETWORK', raising=False)
    with pytest.raises(ValueError, match='requires'):
        _MODULE['_render_flags']({'--network': {'env_var': 'CLOUD_RUN_VPC_NETWORK'}})


def test_manual_merge_switch_is_open_on_the_three_production_http_services():
    from config.refactor_modes import default_on

    key = 'MANUAL_CONVERSATION_MERGE_ENABLED'
    endpoints = {'backend', 'backend-sync', 'backend-integration'}
    for stage in ('dev', 'prod'):
        services = _MANIFEST['environments'][stage]['cloud_run']['services']
        assert endpoints <= services.keys()
        for name, service in services.items():
            env = service['env']
            explicit = stage == 'prod' and name in endpoints
            assert (key in env) == explicit
            binding = {key: env[key]} if key in env else {}
            rendered = dict(_MODULE['_parse_deploy_cloud_run_env_vars'](_MODULE['_render_env_vars'](binding)))
            assert rendered == ({key: 'true'} if explicit else {})
            assert default_on(key, environ=rendered)


def test_prod_record_token_lease_shadow_is_scoped_and_reversible(monkeypatch):
    mode = 'RECORD_TOKEN_LEASE_MODE'
    epoch = 'RECORD_TOKEN_LEASE_DEPLOYED_AT'
    percent = 'RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT'
    duration = 'RECORD_TOKEN_LEASE_SECONDS'
    for name in (mode, epoch, percent, duration):
        monkeypatch.delenv(name, raising=False)
    overrides = {'BACKEND_SYNC_' + mode: 'shadow', 'BACKEND_SYNC_' + epoch: '1795662310'}
    original = _MANIFEST['environments']['prod']
    bind = _MODULE['bind_backend_sync_lease']

    with pytest.raises(ValueError, match='requires both'):
        bind(original, 'prod', {'BACKEND_SYNC_' + mode: 'shadow'})

    def render(config):
        return {
            name: dict(_MODULE['_parse_deploy_cloud_run_env_vars'](_MODULE['_render_env_vars'](service['env'])))
            for name, service in config['cloud_run']['services'].items()
        }

    for service in original['cloud_run']['services'].values():
        for entry in service['env'].values():
            if 'env_var' in entry and 'default' not in entry:
                monkeypatch.setenv(entry['env_var'], 'fixture-value')

    before = render(original)
    after = render(bind(original, 'prod', overrides))
    expected = deepcopy(before)
    for service in ('backend', 'backend-sync'):
        assert {name: before[service][name] for name in (mode, epoch, percent, duration)} == {
            mode: 'off',
            epoch: '0',
            percent: '0',
            duration: '3600',
        }
        expected[service].update({mode: 'shadow', epoch: '1795662310'})
    assert after == expected
    assert render(bind(original, 'prod', {})) == before
    development = _MANIFEST['environments']['dev']
    assert bind(development, 'dev', overrides) is development


def test_selected_job_renders_only_shared_network_and_named_job_outputs(monkeypatch):
    monkeypatch.setenv('CLOUD_RUN_VPC_NETWORK', 'omi-dev-vpc-1')
    monkeypatch.setenv('CLOUD_RUN_VPC_SUBNET', 'omi-dev-subnet-1')
    monkeypatch.setenv('X_OAUTH_CLIENT_ID', 'x-client-id')
    monkeypatch.setenv('X_OAUTH_REDIRECT_URI', 'https://api.example/v1/x/callback')
    monkeypatch.setenv('RAPID_API_HOST', 'twitter-api.example')
    monkeypatch.setattr(
        'sys.argv',
        ['render_backend_runtime_env.py', '--env', 'dev', '--job', 'x-connector-sync-job'],
    )

    assert _MODULE['main']() == 0

    output = _read_workflow_outputs()
    assert 'cloud_run_flags<<' in output
    assert 'x_connector_sync_job_flags<<' in output
    assert 'x_connector_sync_job_env_vars<<' in output
    assert 'backend_env_vars<<' not in output
    assert 'notifications_job_env_vars<<' not in output


def test_prod_notifications_job_renders_recap_bindings(monkeypatch):
    monkeypatch.setenv('CLOUD_RUN_VPC_NETWORK', 'omi-prod-vpc')
    monkeypatch.setenv('CLOUD_RUN_VPC_SUBNET', 'omi-prod-subnet')
    monkeypatch.setenv('OMI_LLM_GATEWAY_URL', 'http://gateway.example')
    monkeypatch.setattr('sys.argv', ['render_backend_runtime_env.py', '--env', 'prod', '--job', 'notifications-job'])

    assert _MODULE['main']() == 0

    output = _read_workflow_outputs()
    env_lines = _job_env_block(output, 'notifications_job').splitlines()
    secrets = {
        'GOOGLE_MAPS_API_KEY',
        'LANGCHAIN_API_KEY',
        'REDIS_DB_PASSWORD',
    }
    assert {f'{name}={name}:latest' for name in secrets} <= set(_job_secret_lines(output, 'notifications_job'))
    assert secrets.isdisjoint(line.partition('=')[0] for line in env_lines)
    assert {
        'REDIS_DB_HOST=redis-13151.c1.us-central1-2.gce.redns.redis-cloud.com',
        'REDIS_DB_PORT=13151',
        'LANGCHAIN_ENDPOINT=https://api.smith.langchain.com',
        'LANGCHAIN_PROJECT=production',
        'LANGCHAIN_TRACING_V2=false',
    } <= set(env_lines)


def test_selected_job_rejects_unknown_name_without_emitting_partial_output(monkeypatch):
    monkeypatch.setattr('sys.argv', ['render_backend_runtime_env.py', '--env', 'dev', '--job', 'unknown-job'])

    with pytest.raises(ValueError, match='unknown Cloud Run job'):
        _MODULE['main']()

    assert _read_workflow_outputs() == ''


def test_render_dev_emits_x_connector_sync_job_outputs(monkeypatch):
    monkeypatch.setenv('CLOUD_RUN_VPC_NETWORK', 'omi-dev-vpc-1')
    monkeypatch.setenv('CLOUD_RUN_VPC_SUBNET', 'omi-dev-subnet-1')
    monkeypatch.setenv('X_OAUTH_CLIENT_ID', 'x-client-id')
    monkeypatch.setenv('X_OAUTH_REDIRECT_URI', 'https://api.example/v1/x/callback')
    monkeypatch.setenv('RAPID_API_HOST', 'twitter-api.example')
    monkeypatch.setattr('sys.argv', ['render_backend_runtime_env.py', '--env', 'dev', '--job', 'x-connector-sync-job'])

    assert _MODULE['main']() == 0
    output = _read_workflow_outputs()
    assert 'X_OAUTH_CLIENT_ID=x-client-id' in output
    assert 'X_OAUTH_REDIRECT_URI=https://api.example/v1/x/callback' in output
    assert 'RAPID_API_HOST=twitter-api.example' in output
    assert 'X_OAUTH_CLIENT_SECRET=X_OAUTH_CLIENT_SECRET:latest' in output
    assert 'RAPID_API_KEY=RAPID_API_KEY:latest' in output
    assert '--service-account=dev-backend-runtime@based-hardware-dev.iam.gserviceaccount.com' in output
    assert 'notifications_job_env_vars<<' not in output


@pytest.mark.parametrize('env', ['dev', 'prod'])
def test_x_connector_sync_job_pins_its_task_timeout(env):
    """The job must pin a task timeout rather than inherit Cloud Run's 600s default.

    Every other Cloud Run job in this manifest pins one. An unpinned job deploys at the
    platform default, and #12530 is what that costs: the notifications job was SIGKILLed
    mid-batch at 600s, users past the kill point were never reached on any run, and the
    pipeline looked healthy throughout. X sync walks a registry at ~1.5s per user plus
    fetch and extraction, so it has the same shape of exposure.

    Pinned at 3600s, matching the other long-running registry walkers.
    """
    jobs = _MANIFEST['environments'][env]['cloud_run']['jobs']
    assert jobs['x-connector-sync-job']['flags']['--task-timeout'] == '3600s'


@pytest.mark.parametrize('env', ['dev', 'prod'])
def test_every_cloud_run_job_pins_a_task_timeout(env):
    """No job may rely on the platform default.

    Asserting only the new job would let the next one repeat the omission — this PR's own
    job was added without a timeout precisely because nothing required one.
    """
    jobs = _MANIFEST['environments'][env]['cloud_run']['jobs']
    unpinned = sorted(name for name, spec in jobs.items() if not (spec.get('flags') or {}).get('--task-timeout'))
    assert unpinned == [], f'Cloud Run jobs without an explicit --task-timeout: {unpinned}'


@pytest.mark.parametrize('env', ['dev', 'prod'])
def test_retired_daily_sweep_runtime_is_absent(env):
    jobs = _MANIFEST['environments'][env]['cloud_run']['jobs']
    retired_names = {
        'MEMORY_DAILY_MEMORY_SWEEP_ENABLED',
        'MEMORY_DAILY_MEMORY_SWEEP_KILL_SWITCH',
        'MEMORY_DAILY_MEMORY_SWEEP_MODEL_ENABLED',
        'MEMORY_DAILY_MEMORY_SWEEP_MODEL_NAME',
        'MEMORY_DAILY_MEMORY_SWEEP_MAX_MODEL_CANDIDATES',
        'MEMORY_DAILY_MEMORY_SWEEP_MAX_MODEL_COST_USD',
        'MEMORY_DAILY_MEMORY_SWEEP_COHORT_ENABLED',
        'MEMORY_DAILY_MEMORY_SWEEP_COHORT_NAME',
        'MEMORY_DAILY_MEMORY_SWEEP_COHORT_FLAG',
        'MEMORY_DAILY_MEMORY_SWEEP_COHORT_TIMEOUT_SECONDS',
        'MEMORY_DAILY_MEMORY_SWEEP_TIMEZONE_RECONCILIATION_ENABLED',
        'MEMORY_DAILY_MEMORY_SWEEP_STAGGER_SECONDS',
        'POSTHOG_HOST',
    }
    for spec in jobs.values():
        assert retired_names.isdisjoint(spec.get('env', {}))
    assert 'daily-memory-sweep-job' not in jobs
    assert 'memory-maintenance-job' not in jobs


def _contains_uid_outside_approved_allowlists(node, uid: str) -> bool:
    approved_allowlists = {'AUDIO_ARCHIVE_UID_ALLOWLIST'}
    if isinstance(node, dict):
        for key, value in node.items():
            if key in approved_allowlists:
                continue
            if _contains_uid_outside_approved_allowlists(value, uid):
                return True
        return False
    if isinstance(node, list):
        return any(_contains_uid_outside_approved_allowlists(item, uid) for item in node)
    return node == uid


def test_dev_runtime_manifest_contains_no_removed_first_user_or_capture_admission():
    # Product/runtime surfaces must contain no first-user or capture admission
    # lists. Only explicitly reviewed operational allowlists remain approved.
    assert not _contains_uid_outside_approved_allowlists(
        _MANIFEST['environments']['dev'],
        'vi7SA9ckQCe4ccobWNxlbdcNdC23',
    )

    cloud_run = _MANIFEST['environments']['dev']['cloud_run']
    services = cloud_run['services']
    for service in services.values():
        env = service.get('env', {})
        if 'OMI_PARITY_PACK_CAPTURE' in env:
            assert env['OMI_PARITY_PACK_CAPTURE']['value'] == '0'
            assert env['OMI_PARITY_PACK_ALLOWED_PRINCIPALS']['value'] == ''

    notifications_job = cloud_run['jobs']['notifications-job']
    notifications_env = notifications_job['env']
    forbidden_notifications_vars = {
        'MEMORY_ENABLED',
        'MEMORY_MODE',
        'MEMORY_ENABLED_USERS',
        'MEMORY_V3_GET_ENABLED',
        'MEMORY_CANONICAL_MAINTENANCE_ENABLED',
        'MEMORY_CANONICAL_CONSOLIDATION_ENABLED',
        'MEMORY_TYPESENSE_COLLECTION',
        'TYPESENSE_HOST',
        'TYPESENSE_HOST_PORT',
        'TYPESENSE_API_KEY',
        'X_OAUTH_CLIENT_ID',
        'X_OAUTH_REDIRECT_URI',
        'RAPID_API_HOST',
    }
    assert forbidden_notifications_vars.isdisjoint(notifications_env)
    assert notifications_env['PINECONE_INDEX_NAME']['value'] == 'memories-backend-dev'
    assert notifications_env['OMI_BACKGROUND_FLEX_CAPABLE']['value'] == 'true'
    assert notifications_env['OMI_LLM_GATEWAY_URL']['env_var'] == 'OMI_LLM_GATEWAY_URL'
    assert notifications_env['OMI_CUSTOMER_DATA_PROJECT']['value'] == 'based-hardware'
    assert set(notifications_job['secrets']) == {
        'ENCRYPTION_SECRET',
        'OPENAI_API_KEY',
        'PINECONE_API_KEY',
        'OMI_LLM_GATEWAY_SERVICE_TOKEN',
    }

    x_sync_job = cloud_run['jobs']['x-connector-sync-job']
    x_sync_env = x_sync_job['env']
    assert x_sync_env['PINECONE_INDEX_NAME']['value'] == 'memories-backend-dev'
    assert x_sync_env['OMI_BACKGROUND_FLEX_CAPABLE']['value'] == 'true'
    assert x_sync_env['OMI_LLM_GATEWAY_URL']['env_var'] == 'OMI_LLM_GATEWAY_URL'
    assert set(x_sync_job['secrets']) >= {
        'ENCRYPTION_SECRET',
        'OPENAI_API_KEY',
        'PINECONE_API_KEY',
        'OMI_LLM_GATEWAY_SERVICE_TOKEN',
        'X_OAUTH_CLIENT_SECRET',
        'RAPID_API_KEY',
    }
    assert 'SERVICE_ACCOUNT_JSON' not in x_sync_job['secrets']
    assert 'GOOGLE_APPLICATION_CREDENTIALS' not in x_sync_job['secrets']
    assert x_sync_job['flags']['--service-account'] == (
        'dev-backend-runtime@based-hardware-dev.iam.gserviceaccount.com'
    )
    assert notifications_job['flags']['--memory'] == '2Gi'
    assert notifications_job['flags']['--task-timeout'] == '3600s'


def test_x_connector_deploy_uses_verified_gateway_endpoint_and_vpc_flags():
    workflow = (_SCRIPT.parents[2] / '.github/workflows/gcp_x_connector_sync_job.yml').read_text(encoding='utf-8')

    assert 'Verify LLM Gateway serving data plane' in workflow
    assert 'OMI_LLM_GATEWAY_URL: ${{ steps.gateway-serving.outputs.gateway_url }}' in workflow
    assert '${{ steps.runtime-env.outputs.cloud_run_flags }}' in workflow
    assert '--lane omi:auto:x-memory-extraction-flex' in workflow


def test_render_prod_emits_memory_maintenance_job_cron_on(monkeypatch):
    monkeypatch.setenv('CLOUD_RUN_VPC_NETWORK', 'omi-prod-vpc')
    monkeypatch.setenv('CLOUD_RUN_VPC_SUBNET', 'omi-prod-subnet')
    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'fake-google-client-id')
    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'dg-nova-3')
    monkeypatch.setenv('MCP_OAUTH_CLAUDE_CLIENT_ID', 'fake-claude-client-id')
    monkeypatch.setenv('MCP_OAUTH_CLAUDE_CLIENT_NAME', 'Claude')
    monkeypatch.setenv('MCP_OAUTH_CLAUDE_REDIRECT_URIS', 'https://claude.example/callback')
    monkeypatch.setenv(
        'ACCOUNT_DELETION_HANDLER_URL', 'https://backend-sync.example.com/v1/users/account-deletion-wipes/run'
    )
    monkeypatch.setenv(
        'LISTEN_FINALIZATION_TASKS_HANDLER_URL',
        'https://backend-sync.example.com/v1/conversation-finalization-jobs/run',
    )
    monkeypatch.setenv('LISTEN_FINALIZATION_TASKS_INVOKER_SA', 'invoker@project.iam.gserviceaccount.com')
    monkeypatch.setenv('SYNC_TASKS_HANDLER_URL', 'https://backend-sync.example.com/v2/sync-jobs/run')
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'invoker@project.iam.gserviceaccount.com')
    monkeypatch.setenv('X_OAUTH_CLIENT_ID', 'fake-x-client-id')
    monkeypatch.setenv('X_OAUTH_REDIRECT_URI', 'https://api.example/v1/x/callback')
    monkeypatch.setenv('RAPID_API_HOST', 'twitter-api.example')
    monkeypatch.setattr('sys.argv', ['render_backend_runtime_env.py', '--env', 'prod'])
    rc = _MODULE['main']()
    assert rc == 0
    out = _read_workflow_outputs()
    assert 'DESKTOP_PREVIEW_PUBLISH_KEY=DESKTOP_PREVIEW_PUBLISH_KEY:latest' in _job_secret_lines(out, 'backend')
    assert 'GOOGLE_MAPS_API_KEY=GOOGLE_MAPS_API_KEY:latest' in _job_secret_lines(out, 'backend_sync')

    notifications_env = _job_env_block(out, 'notifications_job')
    assert 'MEMORY_CANONICAL_MAINTENANCE_ENABLED' not in notifications_env
    assert 'memory_maintenance_job_env_vars<<' not in out


def test_render_prod_gateway_callers_inject_verified_endpoint(monkeypatch):
    monkeypatch.setenv('CLOUD_RUN_VPC_NETWORK', 'omi-prod-vpc')
    monkeypatch.setenv('CLOUD_RUN_VPC_SUBNET', 'omi-prod-subnet')
    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'fake-google-client-id')
    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'dg-nova-3')
    monkeypatch.setenv('MCP_OAUTH_CLAUDE_CLIENT_ID', 'fake-claude-client-id')
    monkeypatch.setenv('MCP_OAUTH_CLAUDE_CLIENT_NAME', 'Claude')
    monkeypatch.setenv('MCP_OAUTH_CLAUDE_REDIRECT_URIS', 'https://claude.example/callback')
    monkeypatch.setenv(
        'ACCOUNT_DELETION_HANDLER_URL', 'https://backend-sync.example.com/v1/users/account-deletion-wipes/run'
    )
    monkeypatch.setenv(
        'LISTEN_FINALIZATION_TASKS_HANDLER_URL',
        'https://backend-sync.example.com/v1/conversation-finalization-jobs/run',
    )
    monkeypatch.setenv('LISTEN_FINALIZATION_TASKS_INVOKER_SA', 'invoker@project.iam.gserviceaccount.com')
    monkeypatch.setenv('SYNC_TASKS_HANDLER_URL', 'https://backend-sync.example.com/v2/sync-jobs/run')
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'invoker@project.iam.gserviceaccount.com')
    monkeypatch.setenv('OMI_LLM_GATEWAY_URL', 'http://172.16.160.108')
    monkeypatch.setenv('X_OAUTH_CLIENT_ID', 'fake-x-client-id')
    monkeypatch.setenv('X_OAUTH_REDIRECT_URI', 'https://api.example/v1/x/callback')
    monkeypatch.setenv('RAPID_API_HOST', 'twitter-api.example')
    monkeypatch.setattr('sys.argv', ['render_backend_runtime_env.py', '--env', 'prod'])

    assert _MODULE['main']() == 0
    output = _read_workflow_outputs()

    for service in ('backend', 'backend_sync', 'backend_sync_backfill', 'backend_integration'):
        service_env = _job_env_block(output, service)
        assert 'OMI_LLM_GATEWAY_FEATURE_MODE=gateway' in service_env
        assert 'OMI_LLM_CHAT_AGENT_ROUTE=gateway' in service_env
        assert 'OMI_LLM_GATEWAY_URL=http://172.16.160.108' in service_env
        assert 'OMI_LLM_GATEWAY_URL=http://127.0.0.1:9' not in service_env


def test_render_prod_requires_vpc_env_vars_before_job_outputs(monkeypatch):
    """Prod network flags are env_var-backed; missing VPC vars abort render before job outputs.

    gcp_backend.yml-style workflows must pass CLOUD_RUN_VPC_* like the render requires, or
    prod workflow_dispatch fails before any job env/secrets are emitted.
    """
    monkeypatch.delenv('CLOUD_RUN_VPC_NETWORK', raising=False)
    monkeypatch.delenv('CLOUD_RUN_VPC_SUBNET', raising=False)
    monkeypatch.setattr('sys.argv', ['render_backend_runtime_env.py', '--env', 'prod'])
    with pytest.raises(ValueError, match='CLOUD_RUN_VPC'):
        _MODULE['main']()


def test_notifications_job_workflow_passes_vpc_vars_and_checkout_sha():
    workflow = Path(__file__).resolve().parents[3] / '.github/workflows/gcp_notifications_job.yml'
    text = workflow.read_text(encoding='utf-8')
    assert 'CLOUD_RUN_VPC_NETWORK: ${{ vars.CLOUD_RUN_VPC_NETWORK }}' in text
    assert 'CLOUD_RUN_VPC_SUBNET: ${{ vars.CLOUD_RUN_VPC_SUBNET }}' in text
    assert 'git rev-parse --short=7 HEAD' in text
    assert 'short_sha=${GITHUB_SHA::7}' not in text
    assert 'render_backend_runtime_env.py --env ${{ vars.ENV }} --job notifications-job' in text
    assert '${{ steps.runtime-env.outputs.notifications_job_flags }}' in text
    assert 'env_vars_update_strategy: overwrite' not in text
    assert 'secrets_update_strategy: overwrite' not in text
    assert (
        '--remove-env-vars=MEMORY_MODE,MEMORY_ENABLED_USERS,MEMORY_V3_GET_ENABLED,'
        'MEMORY_CANONICAL_MAINTENANCE_ENABLED,'
        'MEMORY_CANONICAL_CONSOLIDATION_ENABLED,MEMORY_CANONICAL_PROMOTION_CRON_ENABLED,'
        'MEMORY_CANONICAL_PROMOTION_CRON_INTERVAL_HOURS,MEMORY_CANONICAL_PROMOTION_FAST_TRACK_ENABLED,'
        'MEMORY_TYPESENSE_COLLECTION,TYPESENSE_HOST,'
        'TYPESENSE_HOST_PORT,TYPESENSE_API_KEY'
    ) in text


def test_backend_service_deploys_remove_retired_canonical_memory_env_vars():
    from scripts.runtime_env_memory_contract import RETIRED_CANONICAL_MEMORY_ENV

    retired = ','.join(
        name
        for name in (
            'MEMORY_ENABLED_USERS',
            'MEMORY_CANONICAL_PROMOTION_CRON_ENABLED',
            'MEMORY_CANONICAL_PROMOTION_CRON_INTERVAL_HOURS',
            'MEMORY_CANONICAL_PROMOTION_FAST_TRACK_ENABLED',
        )
        if name in RETIRED_CANONICAL_MEMORY_ENV
    )
    assert set(retired.split(',')) == set(RETIRED_CANONICAL_MEMORY_ENV)
    workflow_root = Path(__file__).resolve().parents[3] / '.github/workflows'
    deploy_action = Path(__file__).resolve().parents[3] / '.github/actions/deploy-backend-stack/action.yml'
    deploy_action_text = deploy_action.read_text(encoding='utf-8')
    for workflow_name in ('gcp_backend.yml', 'gcp_backend_auto_dev.yml'):
        text = (workflow_root / workflow_name).read_text(encoding='utf-8')
        if './.github/actions/deploy-backend-stack' in text:
            text += '\n' + deploy_action_text
        assert text.count(f'--remove-env-vars={retired}') == 1
        assert text.count(f'--remove-env-vars=HOSTED_PUSHER_API_URL,{retired}') == 2

    action = Path(__file__).resolve().parents[3] / '.github/actions/sync-backfill-lifecycle/action.yml'
    action_text = action.read_text(encoding='utf-8')
    assert f'REMOVE_ENV_VARS: HOSTED_PUSHER_API_URL,{retired}' in action_text
    assert f'--remove-env-vars=HOSTED_PUSHER_API_URL,{retired}' in action_text


def _deploy_backend_stack_step_flags(step_id: str) -> str:
    action = Path(__file__).resolve().parents[3] / '.github/actions/deploy-backend-stack/action.yml'
    text = action.read_text(encoding='utf-8')
    marker = f'id: {step_id}\n'
    start = text.index(marker)
    flags_key = text.index('flags: >-', start)
    env_key = text.index('env_vars:', flags_key)
    return text[flags_key:env_key]


def test_backend_integration_deploy_pins_mcp_serving_capacity():
    # Live prod backend-integration was maxScale=25, minScale=1, concurrency=300
    # on 1 CPU. ChatGPT openai-mcp POSTs then 503 with "no available instance"
    # because I/O-bound MCP work does not trip CPU scale-out. Pin scale-out
    # here only; do not copy onto backend.
    # backend-sync DOES carry --cpu=2 (#21668): its 6-8Gi memory requires >=2
    # CPU on Cloud Run, and 1-CPU deploys of 8Gi are rejected outright.
    # 2026-10-24 costcut mirror: backend now pins its OWN live shape (prod-scoped
    # margin-20 4Gi/2 CPU/20/3/100) instead of inheriting it; --cpu=2
    # is legitimate there for the same #21668 pairing, but every
    # integration-specific flag below still must not leak onto it.
    integration_flags = _deploy_backend_stack_step_flags('deploy-backend-integration')
    backend_flags = _deploy_backend_stack_step_flags('deploy-backend')
    sync_flags = _deploy_backend_stack_step_flags('deploy-backend-sync')
    # 2026-10-24 right-sizing: prod integration stays warm; the dev project idles at 0.
    integration_min = "--min-instances=${{ inputs.runtime_env == 'prod' && '3' || '0' }}"
    # 2026-11-01 packing: enrichment (/v2/enrichment/run) holds LLM-bound requests at ~27% CPU,
    # so concurrency 40 scaled integration 3 -> 8.3 instances. 80 per instance with 64 postprocess
    # threads (prod overlay) and ops-owned memory packs them; 80 x 35 also widens MCP's slot ceiling. Dev keeps
    # 40/2Gi with the default 24 threads.
    for flag in (
        "--memory=${{ inputs.runtime_env == 'prod' && steps.ops-memory.outputs.backend_integration || '2Gi' }}",
        "--concurrency=${{ inputs.runtime_env == 'prod' && '80' || '40' }}",
        integration_min,
        # 2026-11-20: the cap is live-resolved (prod fresh-service default 35) so a capacity
        # revision's cap survives the next train; test_cloud_run_live_caps.py runs the resolver.
        '--max-instances=${{ steps.live-integration-max-scale.outputs.max_scale }}',
        '--no-cpu-throttling',
    ):
        assert flag in integration_flags, flag
        assert flag not in backend_flags, flag
        # backend-sync owns its own scale-out cap (see test_sync_two_lane.py);
        # its value may legitimately equal integration's, so only the other
        # integration-specific flags must stay off it.
        if not flag.startswith('--max-instances='):
            assert flag not in sync_flags, flag
    assert '--cpu=2' in integration_flags
    assert '--cpu=2' in sync_flags
    # Backend's own prod shape (dev branch empty: dev keeps inheriting).
    assert (
        "${{ inputs.runtime_env == 'prod' && '--cpu=2 --concurrency=20"
        " --min-instances=3 --max-instances=100' || '' }}"
    ) in backend_flags
    assert "format('--memory={0}', steps.ops-memory.outputs.backend)" in backend_flags
    assert 'steps.ops-memory.outputs.backend_sync || inputs.backend_sync_memory' in sync_flags


VERTEX_PT_CONTRACT = 'Company-paid Gemini text and vision generation may use only the active model'


@pytest.mark.parametrize(
    ('env', 'project', 'gemini_secret'),
    [
        ('dev', 'based-hardware-dev', 'GEMINI_API_KEY'),
        ('prod', 'based-hardware', 'DESKTOP_GEMINI_API_KEY'),
    ],
)
def test_desktop_backend_compose_pins_vertex_pt(env, project, gemini_secret):
    desktop = _MANIFEST['environments'][env]['desktop_backend']
    rendered = _MODULE['_render_env_vars'](desktop['env'])
    assert 'USE_VERTEX_AI=true' in rendered, VERTEX_PT_CONTRACT
    assert f'GOOGLE_CLOUD_PROJECT={project}' in rendered, VERTEX_PT_CONTRACT
    assert 'GCP_LOCATION=us-central1' in rendered, VERTEX_PT_CONTRACT
    assert 'PROMETHEUS_SIDECAR_PORT=9090' in rendered
    expected_secrets = (
        f'GEMINI_API_KEY={gemini_secret}:latest\n'
        'METRICS_SECRET=METRICS_SECRET:latest\n'
        'POSTHOG_PROJECT_API_KEY=POSTHOG_PROJECT_API_KEY:latest'
    )
    assert _MODULE['_render_secrets'](desktop['secrets']) == expected_secrets
    docs = Path(__file__).resolve().parents[2] / 'docs' / 'vertex-pt-flash.md'
    assert VERTEX_PT_CONTRACT in docs.read_text(encoding='utf-8')


def test_state_output_carries_cloud_run_jobs(tmp_path, monkeypatch):
    env_config = {
        'cloud_run': {
            'network': {'flags': {'--vpc-egress': 'private-ranges-only'}},
            'services': {'backend': {'env': {'OMI_ENV_STAGE': {'value': 'dev'}}, 'secrets': {}}},
            'jobs': {
                'notifications-job': {
                    'flags': {'--task-timeout': '3600s'},
                    'env': {'OMI_ENV_STAGE': {'value': 'dev'}},
                    'secrets': {'OPENAI_API_KEY': {'secret': 'OPENAI_API_KEY', 'version': 'latest'}},
                }
            },
        }
    }
    state_path = tmp_path / 'runtime-env-state.json'
    monkeypatch.setitem(_MODULE['main'].__globals__, '_load_yaml', lambda _path: {'environments': {'dev': env_config}})
    monkeypatch.setattr(
        'sys.argv',
        ['render_backend_runtime_env.py', '--env', 'dev', '--state-output', str(state_path)],
    )

    assert _MODULE['main']() == 0

    state = json.loads(state_path.read_text(encoding='utf-8'))

    assert state['jobs'] == {
        'notifications-job': {
            'env': [
                {'name': 'OMI_ENV_STAGE', 'value': 'dev'},
                {
                    'name': 'OPENAI_API_KEY',
                    'valueFrom': {'secretKeyRef': {'name': 'OPENAI_API_KEY', 'key': 'latest'}},
                },
            ],
            'flags': {'--task-timeout': '3600s'},
        }
    }


@pytest.mark.parametrize('env', ['dev', 'prod'])
def test_state_output_covers_every_declared_job(env, monkeypatch):
    monkeypatch.setenv('CLOUD_RUN_VPC_NETWORK', 'omi-vpc-1')
    monkeypatch.setenv('CLOUD_RUN_VPC_SUBNET', 'omi-subnet-1')
    env_config = _MANIFEST['environments'][env]
    cloud_run = env_config['cloud_run']

    # Services need the deploy workflow's environment; the job contract does not.
    state = _MODULE['_render_cloud_run_state']({'cloud_run': {**cloud_run, 'services': {}}})

    assert set(state['jobs']) == set(cloud_run['jobs'])


_REPO_ROOT = Path(__file__).resolve().parents[3]
_DESKTOP_WORKFLOWS = {
    'dev': _REPO_ROOT / '.github/workflows/desktop_backend_auto_dev.yml',
    'prod': _REPO_ROOT / '.github/workflows/desktop_backend_prod.yml',
}


@pytest.mark.parametrize('env_name', ('dev', 'prod'))
def test_desktop_state_output_is_shaped_for_the_sidecar_guard(env_name, tmp_path):
    """attach_cloud_run_gmp_sidecar.py reads state['services'][service]['env']."""
    out = tmp_path / 'state.json'
    env_config = _MODULE['_as_config_dict'](_MANIFEST['environments'][env_name])
    state = _MODULE['_render_desktop_backend_state'](env_config)
    out.write_text(json.dumps(state), encoding='utf-8')

    entries = state['services']['desktop-backend']['env']
    assert entries, 'an empty expectation would make the sidecar guard a no-op'
    for entry in entries:
        assert isinstance(entry['name'], str) and isinstance(entry['value'], str)

    # Round-trip through the consumer so the two stay compatible by construction.
    attach = runpy.run_path(
        str(_REPO_ROOT / 'backend/scripts/attach_cloud_run_gmp_sidecar.py'),
        run_name='attach_cloud_run_gmp_sidecar',
    )
    expected = attach['_expected_literal_env'](out, service_name='desktop-backend')
    assert expected == {entry['name']: entry['value'] for entry in entries}


@pytest.mark.parametrize('env_name', ('dev', 'prod'))
def test_desktop_manifest_env_matches_what_the_workflow_deploys(env_name):
    """The guard is only meaningful while both sources agree.

    desktop-backend still sets most of its env inline in its deploy workflow, so
    the manifest owns a subset. If a manifest value drifts from the deployed one,
    the sidecar attach fails the deploy rather than the value silently differing —
    catch that here instead, at review time.
    """
    env_config = _MODULE['_as_config_dict'](_MANIFEST['environments'][env_name])
    state = _MODULE['_render_desktop_backend_state'](env_config)
    workflow = _DESKTOP_WORKFLOWS[env_name].read_text(encoding='utf-8')

    workflow_config = yaml.safe_load(workflow)
    deploy_env = next(
        step['with']['env_vars']
        for job in workflow_config['jobs'].values()
        for step in job['steps']
        if step.get('uses', '').startswith('google-github-actions/deploy-cloudrun@')
    )
    assert deploy_env.splitlines().count('${{ steps.desktop-expected-env.outputs.conversations_v3_env_vars }}') == 1
    for key in _MODULE['DESKTOP_CONVERSATIONS_V3_ENV_NAMES']:
        assert not any(line.startswith(f'{key}=') for line in deploy_env.splitlines())
        assert env_config['desktop_backend']['env'].get(key) == env_config['cloud_run']['services']['backend'][
            'env'
        ].get(key)
    # SCA-6184: the database setting reaches desktop-backend only through the manifest pass-through.
    assert deploy_env.splitlines().count('${{ steps.desktop-expected-env.outputs.firestore_database_env_vars }}') == 1
    for key in _MODULE['DESKTOP_FIRESTORE_DATABASE_ENV_NAMES']:
        assert f'{key}=' not in workflow

    literal_project = {'dev': 'based-hardware-dev', 'prod': 'based-hardware'}[env_name]
    for entry in state['services']['desktop-backend']['env']:
        name, value = entry['name'], entry['value']
        if name in {row['env_var'] for row in LADDER_V1_PRICE_BINDINGS.values()}:
            assert '${{ steps.desktop-expected-env.outputs.ladder_price_env_vars }}' in workflow
            assert f'{name}: ${{{{ vars.{name} }}}}' in workflow
            continue
        if name in _MODULE['FIRESTORE_READ_RUNTIME_ENV_NAMES']:
            assert '${{ steps.desktop-expected-env.outputs.firestore_read_env_vars }}' in workflow
            continue
        if name in _MODULE['DESKTOP_CONVERSATIONS_V3_ENV_NAMES'] + _MODULE['DESKTOP_FIRESTORE_DATABASE_ENV_NAMES']:
            continue
        if value == literal_project:
            # Supplied to the workflow as ${{ vars.GCP_PROJECT_ID }}.
            assert f'{name}=${{{{ vars.GCP_PROJECT_ID }}}}' in workflow, name
            continue
        assert f'{name}={value}' in workflow, f'{env_name}: {name}={value} is not what the workflow deploys'


def test_desktop_lever_output_tracks_manifest_value_and_escapes_deploy_delimiters(monkeypatch, tmp_path, capsys):
    env_config = deepcopy(_MANIFEST['environments']['dev'])
    env_config['desktop_backend']['env']['FIRESTORE_READ_LEVERS']['value'] = '{"queue_age":true,"subscription":true}'
    env_config['desktop_backend']['env']['CONVERSATIONS_V3_STAGE']['value'] = 'beta'
    env_config['desktop_backend']['env']['CONVERSATIONS_V3_FIRST_APP_BUILD']['value'] = '123'
    monkeypatch.setitem(_MODULE['main'].__globals__, '_load_yaml', lambda _path: {'environments': {'dev': env_config}})
    state = tmp_path / 'state.json'
    monkeypatch.setattr('sys.argv', [str(_SCRIPT), '--env', 'dev', '--desktop-state-output', str(state)])

    assert _MODULE['main']() == 0

    output = _read_workflow_outputs()
    assert 'FIRESTORE_READ_LEVERS={"queue_age":true\\,"subscription":true}\n' in output
    assert '\n__BACKEND_RUNTIME_ENV_firestore_read_env_vars__\n' in output
    assert 'CONVERSATIONS_V3_STAGE=beta\n' in output
    assert 'CONVERSATIONS_V3_FIRST_APP_BUILD=123\n' in output


@pytest.mark.parametrize(
    'env_name,name', (('prod', 'FIRESTORE_DATABASE_ID'), ('dev', 'OMI_FIRESTORE_DATA_PLANE_DATABASE_ID'))
)
def test_desktop_firestore_database_output_passes_the_manifest_value_through(monkeypatch, tmp_path, env_name, name):
    """SCA-6184: desktop-backend gets its Firestore database from the manifest, only under its environment's name."""
    state = tmp_path / 'state.json'
    monkeypatch.setattr('sys.argv', [str(_SCRIPT), '--env', env_name, '--desktop-state-output', str(state)])
    assert _MODULE['main']() == 0
    delimiter = '__BACKEND_RUNTIME_ENV_firestore_database_env_vars__'
    assert f'firestore_database_env_vars<<{delimiter}\n{name}=omi-uc1\n{delimiter}\n' in _read_workflow_outputs()
    entries = json.loads(state.read_text())['services']['desktop-backend']['env']
    assert {'name': name, 'value': 'omi-uc1'} in entries
    other = set(_MODULE['DESKTOP_FIRESTORE_DATABASE_ENV_NAMES']) - {name}
    assert not other & set(_MANIFEST['environments'][env_name]['desktop_backend']['env'])


def test_staged_desktop_production_controls_render_without_runtime_checkout(tmp_path):
    """Exercise the workflow's actual local staging commands and import closure."""
    repo = _SCRIPT.parents[2]
    workflow = yaml.safe_load((repo / '.github/workflows/desktop_backend_prod.yml').read_text())
    staging = next(
        step
        for job in workflow['jobs'].values()
        for step in job.get('steps', [])
        if step.get('name') == 'Stage immutable desktop backend controls'
    )
    source = tmp_path / '.workflow-source'
    # Copy only the paths that the staging commands name. Never copy credentials
    # or the working checkout; the shell operates solely inside this temp tree.
    for line in staging['run'].splitlines():
        if line.strip().startswith('cp .workflow-source/'):
            relative = line.strip().split()[1].removeprefix('.workflow-source/')
            target = source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(repo / relative, target)
    runner_temp = tmp_path / 'runner'
    runner_temp.mkdir()
    environment = {**os.environ, 'RUNNER_TEMP': str(runner_temp), 'GITHUB_ENV': str(tmp_path / 'github-env')}
    subprocess.run(['bash', '-c', staging['run']], cwd=tmp_path, env=environment, check=True)
    controls = runner_temp / 'desktop-backend-deploy-controls'
    state = tmp_path / 'state.json'
    renderer_output = tmp_path / 'renderer-github-output'
    result = subprocess.run(
        [
            sys.executable,
            '-I',
            str(controls / 'backend/scripts/render_backend_runtime_env.py'),
            '--env',
            'prod',
            '--desktop-state-output',
            str(state),
        ],
        cwd=tmp_path,
        env={**os.environ, 'GITHUB_OUTPUT': str(renderer_output)},
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout == ''
    workflow_outputs = renderer_output.read_text(encoding='utf-8')
    assert (
        'firestore_read_env_vars<<__BACKEND_RUNTIME_ENV_firestore_read_env_vars__\nFIRESTORE_READ_LEVERS={"action_items_page":100\\,"action_items_ttl120":100\\,"backfill_task_reads":100\\,"bpp_decision_cache":0\\,"bpp_generation_memo":100\\,"candidates_page":100\\,"canonical_statuses_dedupe":100\\,"conversation_list_cursor":100\\,"deletion_marker_cache":100\\,"finjob_candidate_queries":100\\,"historical_scan_memo":100\\,"ledger_purge_coalesce":100\\,"lifecycle_record_pending_head":5\\,"mcp_conversation_cards_cache":100\\,"memory_list_index_window":100\\,"people_scan_dedupe":100\\,"privacy_checks_shadow":0\\,"privacy_ttl60":0\\,"queue_age_sample_budget":100\\,"request_read_dedupe":100\\,"serving_config_cache":100\\,"singleton_loops":100\\,"subscription_cache":100\\,"sync_snapshot_resolve_cache":100\\,"usage_month_cache":0\\,"usage_month_total":0}\n'
        in workflow_outputs
    )
    prod_env = _MANIFEST['environments']['prod']['cloud_run']['services']['backend']['env']
    expected_v3 = ''.join(
        f"{name}={prod_env[name]['value']}\n" for name in _MODULE['DESKTOP_CONVERSATIONS_V3_ENV_NAMES']
    )
    assert (
        'conversations_v3_env_vars<<__BACKEND_RUNTIME_ENV_conversations_v3_env_vars__\n'
        + expected_v3
        + '__BACKEND_RUNTIME_ENV_conversations_v3_env_vars__\n'
    ) in workflow_outputs
    entries = json.loads(state.read_text())['services']['desktop-backend']['env']
    assert {'name': 'CLIENT_SUMMARIES_AT_CAP_ENABLED', 'value': 'true'} in entries


def test_phase_a_keeps_cloud_run_credentials_and_isolates_gke_v2_redis():
    prod = _MANIFEST['environments']['prod']
    gke = [prod['llm_gateway'], prod['gke']['backend-listen'], prod['gke']['pusher']]
    run = list(prod['cloud_run']['services'].values())
    for host in gke + run + [prod['desktop_backend']]:
        assert host['env']['MENTOR_PIPELINE']['value'] == 'cohort'
        assert not any(k.startswith('COMMITMENT_FOLLOWUP_TASKS_') for k in host['env'])
    for host in gke:
        assert host['env']['PROACTIVITY_REDIS_PORT']['value'] == '13151'
    for host in gke:
        assert host['env']['PROACTIVITY_REDIS_HOST']['config_map'] == {
            'name': 'prod-omi-backend-config',
            'key': 'REDIS_DB_HOST',
        }
        assert host['env']['PROACTIVITY_REDIS_PASSWORD']['secret'] == {
            'name': 'prod-omi-backend-secrets',
            'key': 'REDIS_DB_PASSWORD',
        }
    for host in run + [prod['desktop_backend']]:
        for block in ('env', 'secrets'):
            assert not any(key.startswith('PROACTIVITY_REDIS_') for key in host[block])
    for host in run:
        assert 'POSTHOG_PROJECT_API_KEY' not in host['secrets']
        assert 'POSTHOG_API_KEY' not in host['secrets']
    # Desktop's existing normal Redis mounts remain owned by its workflow,
    # rather than introducing extra refs in the manifest's rendered subset.
    desktop = prod['desktop_backend']
    for key in ('HOST', 'PORT', 'PASSWORD'):
        assert f'REDIS_DB_{key}' not in desktop['env']
        assert f'REDIS_DB_{key}' not in desktop['secrets']
    # Gateway reservation state shares the same Redis binding as backend-listen.
    chart = yaml.safe_load((_REPO_ROOT / 'backend/charts/llm-gateway/prod_omi_llm_gateway_values.yaml').read_text())
    env = {row['name']: row for row in chart['env']}
    assert env['REDIS_DB_HOST']['valueFrom']['configMapKeyRef'] == {
        'name': 'prod-omi-backend-config',
        'key': 'REDIS_DB_HOST',
    }
    assert env['REDIS_DB_PORT']['value'] == '13151'
    assert env['REDIS_DB_PASSWORD']['valueFrom']['secretKeyRef'] == {
        'name': 'prod-omi-backend-secrets',
        'key': 'REDIS_DB_PASSWORD',
    }


_LIVE_RECAP_COHORT = 'CONVERSATIONS_V3_LIVE_RECAP_COHORT'


def _assert_cloud_run_live_recap_cohort_scope(manifest):
    for env_name, env in manifest['environments'].items():
        cloud_run = env.get('cloud_run') or {}
        for kind in ('services', 'jobs'):
            for name, spec in (cloud_run.get(kind) or {}).items():
                workload = (env_name, kind, name)
                assert _LIVE_RECAP_COHORT not in (spec.get('env') or {}), workload
                if workload == ('prod', 'services', 'backend'):
                    continue
                for entry in _MODULE['_render_secret_entries'](spec.get('secrets') or {}):
                    resource = entry['valueFrom']['secretKeyRef']['name'].rsplit('/', 1)[-1]
                    assert _LIVE_RECAP_COHORT not in (entry['name'], resource), workload


def test_cloud_run_live_recap_cohort_is_backend_only():
    _assert_cloud_run_live_recap_cohort_scope(_MANIFEST)


@pytest.mark.parametrize('env_name', ['dev', 'prod'])
@pytest.mark.parametrize(
    ('section', 'key', 'entry'),
    [
        ('env', _LIVE_RECAP_COHORT, {'value': 'fixture-cohort'}),
        ('secrets', 'COHORT_ALIAS', {'secret': _LIVE_RECAP_COHORT, 'version': '1'}),
        ('secrets', 'COHORT_ALIAS', {'secret': f'projects/example/secrets/{_LIVE_RECAP_COHORT}', 'version': '1'}),
    ],
    ids=['literal-env', 'aliased-secret', 'aliased-qualified-secret'],
)
def test_cloud_run_live_recap_cohort_rejects_job_bindings(monkeypatch, env_name, section, key, entry):
    job = _MANIFEST['environments'][env_name]['cloud_run']['jobs']['notifications-job']
    monkeypatch.setitem(job[section], key, entry)

    with pytest.raises(AssertionError, match=rf"\('{env_name}', 'jobs', 'notifications-job'\)"):
        _assert_cloud_run_live_recap_cohort_scope(_MANIFEST)


def test_prod_cloud_run_secret_refs_match_approved_bindings():
    # Base mounts, prod-only dream salt and backend-only messaging provider credentials.
    # Preserve resource, env alias and version: aliases can introduce startup dependencies.
    # Lead 2026-11-02 17:42Z approved the existing Soniox key on all four roles
    # for live GPU retirement, using the existing shared runtime identity.
    # The independent language-recovery gate remains integration-only.
    common = {
        'GOOGLE_CLIENT_SECRET',
        'ENCRYPTION_SECRET',
        'MODULATE_API_KEY',
        'OMI_LLM_GATEWAY_SERVICE_TOKEN',
        'SONIOX_API_KEY',
        # Task export renews Google Tasks and Asana sign-ins on every role that can export a task.
        'GOOGLE_TASKS_CLIENT_ID',
        'GOOGLE_TASKS_CLIENT_SECRET',
        'ASANA_CLIENT_ID',
        'ASANA_CLIENT_SECRET',
    }
    # Plugin Transport v2 backend issuer secrets (David, 2026-12-07: wire v2 Ed25519 keys + registry).
    plugin_transport = {
        'OMI_PLUGIN_SIGNER_JSON',
        'OMI_PLUGIN_VERIFY_KEYS',
        'OMI_PLUGIN_TRANSPORT_JSON',
    }
    service_baseline = {
        'backend': common
        | plugin_transport
        | {
            'METRICS_SECRET',
            'LIFECYCLE_EMAIL_SIGNING_SECRET',
            'MEMORY_V3_CURSOR_SECRET',
            'DESKTOP_PREVIEW_PUBLISH_KEY',
            'BETA_PROMOTION_TOKEN',
            'MCP_OAUTH_CLIENTS_JSON',
            'SCREEN_FRAME_SIGNING_SECRET',
            'DREAM_AGENT_FEEDBACK_SALT',
            'TELEGRAM_BOT_TOKEN',
            'TELEGRAM_WEBHOOK_SECRET',
            'LINQ_API_KEY',
            'LINQ_WEBHOOK_SECRET',
            # Keiki iMessage/WhatsApp signing secrets (David, 2026-10-30: build the Keiki integration).
            'KEIKI_IMESSAGE_SIGNING_SECRET',
            'KEIKI_WHATSAPP_SIGNING_SECRET',
            # Google Play Billing account-id HMAC key (purchase binding; backend serves the Play routes).
            'PLAY_ACCOUNT_ID_HMAC_KEY',
            # SCA-9589 Shopify prepaid grants: webhook HMAC secret and the shared Resend key for the claim email
            # (David, 2026-12-17: backend-runtime secretAccessor on both).
            'SHOPIFY_WEBHOOK_SECRET',
        },
        'backend-sync': common
        | plugin_transport
        | {'GOOGLE_MAPS_API_KEY', 'DREAM_AGENT_FEEDBACK_SALT', 'TYPESENSE_HOST', 'TYPESENSE_API_KEY'},
        'backend-sync-backfill': common | plugin_transport,
        # Hosted MCP runs here; get_memories pages through MemoryService.read_page, which signs its cursor.
        'backend-integration': common | plugin_transport | {'POSTHOG_EVENTS_API_KEY', 'MEMORY_V3_CURSOR_SECRET'},
    }
    job_baseline = {
        'notifications-job': {
            'OMI_LLM_GATEWAY_SERVICE_TOKEN',
            'OPENAI_API_KEY',
            'ENCRYPTION_SECRET',
            'GOOGLE_MAPS_API_KEY',
            'LANGCHAIN_API_KEY',
            'PINECONE_API_KEY',
            'REDIS_DB_PASSWORD',
        },
        'x-connector-sync-job': {
            'OMI_LLM_GATEWAY_SERVICE_TOKEN',
            'OPENAI_API_KEY',
            'ENCRYPTION_SECRET',
            'PINECONE_API_KEY',
            'X_OAUTH_CLIENT_SECRET',
            'RAPID_API_KEY',
            'REDIS_DB_PASSWORD',
        },
        'frame-request-retention-job': {'POSTHOG_PROJECT_API_KEY', 'SERVICE_ACCOUNT_JSON'},
        'day3-reengagement-email-job': {
            'ENCRYPTION_SECRET',
            'POSTHOG_PROJECT_API_KEY',
            'RESEND_API_KEY',
            'LIFECYCLE_EMAIL_SIGNING_SECRET',
        },
    }
    # Version-pinned, single-role bindings. David 2026-11-20 (SCA-3063): the internal TestFlight
    # live-recap cohort mounts version 1 on the conversation API role only; other roles must not bind it.
    # Nik 2026-12-01 (#26771): the settle-older owner list (his own owner tag only) mounts version 1 on every
    # builder runner.
    settle_older = ('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', 'CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', '1')
    # David 2026-12-09 (#27655, SCA-2918): the locked-closure owner list mounts one version on every closure loader;
    # version 3 is version 2 plus one watch-high parked owner (David 2026-12-15, SCA-9095); version 4 is version 3
    # plus Support's parked account (Chief of Staff 2026-12-15 after #28497 24h clean check).
    locked_owners = ('CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS', 'CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS', '4')
    recovery_dsn = ('GO_QUEUE_ERASE_RECOVERY_DATABASE_URL', 'GO_QUEUE_ERASE_RECOVERY_DATABASE_URL', '2')
    # SCA-4373: Step 0 mounts both versioned secrets on the four managed API/sync roles.
    batch_step0 = {
        ('GO_BATCH_SESSION_EDGE_KEY', 'go-batch-session-edge-key', '1'),
        ('GO_BATCH_SESSION_UID_ALLOWLIST', 'go-batch-session-uid-allowlist', '1'),
    }
    # #28052: the Superwall custom store events key, version 1, on the roles that report Stripe lifecycle
    # events (the API webhook, the first-report task handler); the projection pump inherits it from integration.
    superwall_key = ('SUPERWALL_CUSTOM_STORE_API_KEY', 'SUPERWALL_CUSTOM_STORE_API_KEY', '1')
    # #28412 parked language pilot (Chief of Staff acting for Nik, 2026-12-17): one owner uid, version 1, on the
    # recovery role only.
    parked_language_owners = (
        'BATCH_PIPELINE_PARKED_LANGUAGE_RECOVERY_OWNERS',
        'BATCH_PIPELINE_PARKED_LANGUAGE_RECOVERY_OWNERS',
        '1',
    )
    pinned = {
        ('services', 'backend'): {
            (_LIVE_RECAP_COHORT, _LIVE_RECAP_COHORT, '1'),
            # SCA-9589: the shared Resend key under a grant-only name (David, 2026-12-17).
            ('SHOPIFY_GRANT_RESEND_API_KEY', 'RESEND_API_KEY', 'latest'),
            settle_older,
            locked_owners,
            recovery_dsn,
            superwall_key,
        }
        | batch_step0,
        ('services', 'backend-sync'): {
            settle_older,
            locked_owners,
            recovery_dsn,
            ('RECORD_WAL_RETAIN_ORIGINAL_OWNER_KEY', 'RECORD_WAL_ROLLOVER_S1_OWNER_KEY', '2'),
            ('RECORD_WAL_ROLLOVER_S1_OWNER_KEY', 'RECORD_WAL_ROLLOVER_S1_OWNER_KEY', '2'),
            # Erases deleted accounts from PostHog; only the service that runs the wipe holds it.
            ('POSTHOG_PERSON_ERASE_API_KEY', 'POSTHOG_PERSON_ERASE_API_KEY', '1'),
        }
        | batch_step0,
        ('services', 'backend-sync-backfill'): {settle_older, locked_owners, recovery_dsn} | batch_step0,
        ('services', 'backend-integration'): {
            settle_older,
            locked_owners,
            recovery_dsn,
            superwall_key,
            parked_language_owners,
        }
        | batch_step0,
        ('services', 'backend-projection-pump'): {settle_older, locked_owners, superwall_key},
    }
    prod = _MANIFEST['environments']['prod']
    for kind, baseline in (('services', service_baseline), ('jobs', job_baseline)):
        workloads = prod['cloud_run'][kind]
        assert set(baseline) == set(workloads), f'baseline must name exactly the prod Cloud Run {kind}'
        for workload, names in baseline.items():
            refs = _MODULE['_render_secret_entries'](workloads[workload].get('secrets') or {})
            assert {
                (entry['name'], entry['valueFrom']['secretKeyRef']['name'], entry['valueFrom']['secretKeyRef']['key'])
                for entry in refs
            } == {(name, name, 'latest') for name in names} | pinned.get((kind, workload), set()), (kind, workload)
    backend_env = prod['cloud_run']['services']['backend']['env']
    token = backend_env['PROACTIVITY_V2_POSTHOG_TOKEN']['value']
    assert token.startswith('phc_')
    assert backend_env['POSTHOG_BILLING_API_KEY'] == {'value': token, 'category': 'telemetry'}
    assert backend_env['POSTHOG_HOST'] == {'value': 'https://us.posthog.com', 'category': 'telemetry'}
    assert _MODULE['_render_env_entries']({'POSTHOG_BILLING_API_KEY': backend_env['POSTHOG_BILLING_API_KEY']}) == [
        {'name': 'POSTHOG_BILLING_API_KEY', 'value': token}
    ]
    for service_name, service in prod['cloud_run']['services'].items():
        if service_name == 'backend':
            continue
        assert 'POSTHOG_BILLING_API_KEY' not in service.get('env', {})
        assert 'POSTHOG_BILLING_API_KEY' not in service.get('secrets', {})
    desktop = _MODULE['_render_secret_entries'](prod['desktop_backend']['secrets'])
    assert {
        (entry['name'], entry['valueFrom']['secretKeyRef']['name'], entry['valueFrom']['secretKeyRef']['key'])
        for entry in desktop
    } == {
        ('GEMINI_API_KEY', 'DESKTOP_GEMINI_API_KEY', 'latest'),
        ('METRICS_SECRET', 'METRICS_SECRET', 'latest'),
        ('POSTHOG_PROJECT_API_KEY', 'POSTHOG_PROJECT_API_KEY', 'latest'),
    }


def test_integration_enrichment_renderer_targets_fresh_sync_handler(monkeypatch):
    handler = 'https://fresh.invalid/v2/sync-jobs/run'
    monkeypatch.setenv('SYNC_TASKS_HANDLER_URL', handler)
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'invoker@example.invalid')
    entries = _MANIFEST['environments']['prod']['cloud_run']['services']['backend-integration']['env']
    selected = {
        name: entries[name]
        for name in (
            'SYNC_TASKS_QUEUE',
            'SYNC_TASKS_HANDLER_URL',
            'SYNC_TASKS_OIDC_AUDIENCE',
            'SYNC_TASKS_INVOKER_SA',
        )
    }
    rendered = _MODULE['_render_env_vars'](selected)
    assert 'SYNC_TASKS_QUEUE=sync-jobs' in rendered
    assert f'SYNC_TASKS_HANDLER_URL={handler}' in rendered
    assert f'SYNC_TASKS_OIDC_AUDIENCE={handler}' in rendered
    assert 'SYNC_TASKS_INVOKER_SA=invoker@example.invalid' in rendered


@pytest.mark.parametrize('env_name', ['dev', 'prod'])
@pytest.mark.parametrize('bound', [False, True])
def test_rendered_price_bindings_preserve_versioned_screen_capability(monkeypatch, tmp_path, capsys, env_name, bound):
    monkeypatch.setenv('SCREEN_VECTOR_STRIPE_READ_SECRET', 'fixture-subscription-reader')
    bindings = list(LADDER_V1_PRICE_BINDINGS.values())
    for index, row in enumerate(bindings):
        if bound:
            monkeypatch.setenv(row['env_var'], f'price_render_fixture_{index}')
        else:
            monkeypatch.delenv(row['env_var'], raising=False)
    state_path = tmp_path / 'desktop-state.json'
    monkeypatch.setattr('sys.argv', [str(_SCRIPT), '--env', env_name, '--desktop-state-output', str(state_path)])
    assert _MODULE['main']() == 0
    output = _read_workflow_outputs()
    marker = '__BACKEND_RUNTIME_ENV_ladder_price_env_vars__'
    deployed = dict(line.split('=', 1) for line in output.split(marker)[1].strip().splitlines() if line)
    expected_state = {
        entry['name']: entry['value']
        for entry in json.loads(state_path.read_text())['services']['desktop-backend']['env']
    }
    backend_entries = _MANIFEST['environments'][env_name]['cloud_run']['services']['backend']['env']
    backend_workflow = (
        _REPO_ROOT / '.github/workflows' / ('gcp_backend_auto_dev.yml' if env_name == 'dev' else 'gcp_backend.yml')
    )
    workflow_text = backend_workflow.read_text()
    # Environment-scoped price refs must be read after the deployment job selects its environment.
    workflow = yaml.safe_load(workflow_text)
    deploy_job = workflow['jobs']['deploy']
    assert deploy_job.get('environment')
    deploy_steps = [
        step for step in deploy_job['steps'] if step.get('uses') == './.github/actions/deploy-backend-stack'
    ]
    assert len(deploy_steps) == 1
    for index, row in enumerate(bindings):
        key = row['env_var']
        expected = f'price_render_fixture_{index}' if bound else ''
        if bound:
            assert deployed[key] == expected_state[key] == expected
            assert _MODULE['_render_env_vars']({key: backend_entries[key]}) == f'{key}={expected}'
        else:
            assert key not in deployed and key not in expected_state
            assert _MODULE['_render_env_vars']({key: backend_entries[key]}) == ''
        assert f'{key}: ${{{{ vars.{key} }}}}' in workflow_text
        assert key not in workflow.get('env', {})
        assert deploy_steps[0]['env'][key] == '${{ vars.' + key + ' }}'
        if bound:
            subscription = {
                'plan': row['plan_id'],
                'current_price_id': expected,
                'current_period_end': datetime.now(timezone.utc).timestamp() + 3600,
            }
            assert resolve_subscription_entitlements(subscription, deployed)['capabilities'][
                'cloud_screen_vectors'
            ] is (row['plan_id'] != 'plus')
    assert set(deployed) == ({row['env_var'] for row in bindings} if bound else set())
    for price, plan in RECOGNIZED_STRIPE_PRICE_PLAN_TYPES.items():
        subscription = {
            'plan': plan.value,
            'current_price_id': price,
            'current_period_end': datetime.now(timezone.utc).timestamp() + 3600,
        }
        assert resolve_subscription_entitlements(subscription, deployed)['capabilities']['cloud_screen_vectors'] is True


@pytest.mark.parametrize('environment', ['dev', 'prod'])
@pytest.mark.parametrize('reference', [None, 'fixture-reader', 'projects/fixture-project/secrets/fixture-reader'])
def test_desktop_mixed_prices_require_only_optional_restricted_read_reference(
    monkeypatch, tmp_path, capsys, environment, reference
):
    for binding in LADDER_V1_PRICE_BINDINGS.values():
        monkeypatch.delenv(binding['env_var'], raising=False)
    if reference is None:
        monkeypatch.delenv('SCREEN_VECTOR_STRIPE_READ_SECRET', raising=False)
    else:
        monkeypatch.setenv('SCREEN_VECTOR_STRIPE_READ_SECRET', reference)
    # Explicitly supplied references are mounted even when incoming prices are
    # omitted: the effective service can retain previously configured prices.
    config = _MANIFEST['environments'][environment]
    optional = _MODULE['_render_desktop_backend_state'](config)['services']['desktop-backend']['secrets']
    assert bool(optional) is (reference is not None)
    monkeypatch.setenv('LADDER_V1_PLUS_MONTH_PRICE_ID', 'price_future_fixture')
    path = tmp_path / 'state.json'
    monkeypatch.setattr('sys.argv', [str(_SCRIPT), '--env', environment, '--desktop-state-output', str(path)])
    if reference is None:
        with pytest.raises(ValueError, match='require SCREEN_VECTOR_STRIPE_READ_SECRET'):
            _MODULE['main']()
        assert not path.exists() and capsys.readouterr().out == ''
    else:
        assert _MODULE['main']() == 0
        state = json.loads(path.read_text())['services']['desktop-backend']
        assert state['secrets'] == [
            {
                'name': 'SCREEN_VECTOR_STRIPE_API_KEY',
                'valueFrom': {'secretKeyRef': {'name': reference, 'key': 'latest'}},
            }
        ]
        output = _read_workflow_outputs()
        assert reference not in output
        assert 'screen_vector_stripe_secret' not in output
        assert '\nSTRIPE_API_KEY=' not in output
        assert all(entry['name'] != 'SCREEN_VECTOR_STRIPE_READ_SECRET' for entry in state['env'])
    workflow = yaml.safe_load(_DESKTOP_WORKFLOWS[environment].read_text())
    render = next(
        (job, step)
        for job in workflow['jobs'].values()
        for step in job.get('steps', [])
        if step.get('id') == 'desktop-expected-env'
    )
    assert render[0].get('environment')
    assert (
        render[1]['env']['SCREEN_VECTOR_STRIPE_READ_SECRET'] == '${{ vars.DESKTOP_SCREEN_VECTOR_STRIPE_READ_SECRET }}'
    )
    assert 'SCREEN_VECTOR_STRIPE_READ_SECRET' not in workflow.get('env', {})
    deploy = next(
        step
        for job in workflow['jobs'].values()
        for step in job.get('steps', [])
        if step.get('id') == 'deploy-candidate'
    )
    steps = render[0]['steps']
    assert steps.index(render[1]) < steps.index(deploy)
    assert not render[1].get('continue-on-error')
    assert not deploy.get('if')  # Default success() keeps invalid metadata from reaching deployment.
    assert (
        "${{ vars.DESKTOP_SCREEN_VECTOR_STRIPE_READ_SECRET && "
        "format('SCREEN_VECTOR_STRIPE_API_KEY={0}:latest', vars.DESKTOP_SCREEN_VECTOR_STRIPE_READ_SECRET) || '' }}"
    ) in deploy['with']['secrets']
    assert '\nSTRIPE_API_KEY=' not in deploy['with']['secrets']


@pytest.mark.parametrize(
    'reference',
    [
        'bad:latest',
        'a,b=payload',
        'bad\nSTRIPE_API_KEY=payload',
        '../bad',
        'projects/a/secrets/name/versions/1',
        'sk_live_fixture',
        'rk_live_fixture',
    ],
)
def test_dynamic_secret_reference_rejects_injection_and_credential_payload_shapes(monkeypatch, reference):
    monkeypatch.setenv('SCREEN_VECTOR_STRIPE_READ_SECRET', reference)
    with pytest.raises(ValueError, match='invalid resource reference') as error:
        _MODULE['_render_secret_entries'](
            {
                'SCREEN_VECTOR_STRIPE_API_KEY': {
                    'env_var': 'SCREEN_VECTOR_STRIPE_READ_SECRET',
                    'default': '',
                    'version': 'latest',
                }
            }
        )
    assert reference not in str(error.value)


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_cloud_run_omitted_price_updates_preserve_existing_identity(monkeypatch, environment):
    keys = [row['env_var'] for row in LADDER_V1_PRICE_BINDINGS.values()]
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv('SCREEN_VECTOR_STRIPE_READ_SECRET', raising=False)
    config = _MANIFEST['environments'][environment]
    # Pin the actual owning deployment actions' merge contract rather than
    # modeling an update independently of the checked-in caller.
    desktop_workflow = yaml.safe_load(_DESKTOP_WORKFLOWS[environment].read_text())
    stack = yaml.safe_load((_REPO_ROOT / '.github/actions/deploy-backend-stack/action.yml').read_text())
    deploys = [step for step in stack['runs']['steps'] if step.get('id') == 'deploy-backend']
    deploys += [
        step
        for job in desktop_workflow['jobs'].values()
        for step in job.get('steps', [])
        if step.get('id') == 'deploy-candidate'
    ]
    assert len(deploys) == 2
    for deploy in deploys:
        assert deploy['uses'] == 'google-github-actions/deploy-cloudrun@2028e2d7d30a78c6910e0632e48dd561b064884d'
        assert deploy['with'].get('env_vars_update_strategy', 'merge') == 'merge'
        assert all(key not in deploy['with'].get('flags', '') for key in keys)
    from scripts.attach_cloud_run_gmp_sidecar import _validate_expected_literal_env

    prior = {key: f'price_existing_fixture_{index}' for index, key in enumerate(keys)}
    for entries in [config['cloud_run']['services']['backend']['env'], config['desktop_backend']['env']]:
        price_entries = {key: entries[key] for key in keys}
        updates = _MODULE['_render_env_vars'](price_entries)
        expected = _MODULE['_render_env_entries'](price_entries)
        assert updates == '' and expected == []
        # deploy-cloudrun merges only supplied env assignments; omitted names
        # remain operator-owned, including when sidecar guard rewrites the export.
        effective = dict(prior)
        effective.update(dict(line.split('=', 1) for line in updates.splitlines()))
        assert effective == prior
        exported = {
            'spec': {
                'template': {
                    'spec': {
                        'containers': [
                            {
                                'name': 'ingress',
                                'env': [{'name': key, 'value': value} for key, value in effective.items()],
                            }
                        ]
                    }
                }
            }
        }
        _validate_expected_literal_env(exported, expected={}, ingress_container_name='ingress', phase='before')
        assert {e['name']: e['value'] for e in exported['spec']['template']['spec']['containers'][0]['env']} == prior
        monkeypatch.setenv(keys[0], 'price_explicit_fixture')
        updates = _MODULE['_render_env_vars'](price_entries)
        effective.update(dict(line.split('=', 1) for line in updates.splitlines()))
        assert effective == dict(prior, **{keys[0]: 'price_explicit_fixture'})
        assert _MODULE['_render_env_entries'](price_entries) == [{'name': keys[0], 'value': 'price_explicit_fixture'}]
        monkeypatch.delenv(keys[0])


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_desktop_operator_price_realm_is_explicit_and_separate_from_main(monkeypatch, environment):
    workflow = yaml.safe_load(_DESKTOP_WORKFLOWS[environment].read_text())
    render_job, render = next(
        (job, step)
        for job in workflow['jobs'].values()
        for step in job.get('steps', [])
        if step.get('id') == 'desktop-expected-env'
    )
    assert render_job.get('environment')
    config = _MANIFEST['environments'][environment]
    monkeypatch.setenv('SCREEN_VECTOR_STRIPE_READ_SECRET', 'fixture-desktop-customer-reader')
    main = {}
    desktop = {}
    for index, binding in enumerate(LADDER_V1_PRICE_BINDINGS.values()):
        key = binding['env_var']
        assert render['env'][key] == '${{ vars.DESKTOP_' + key + ' }}'
        assert key not in workflow.get('env', {})
        assert '${{ vars.' + key + ' }}' not in _DESKTOP_WORKFLOWS[environment].read_text()
        main[key] = f'price_main_plane_{index}'
        desktop[key] = f'price_desktop_customer_plane_{index}'
        monkeypatch.setenv(key, main[key])
    main_env = {
        e['name']: e['value']
        for e in _MODULE['_render_env_entries'](
            {key: config['cloud_run']['services']['backend']['env'][key] for key in main}
        )
    }
    for key, value in desktop.items():
        monkeypatch.setenv(key, value)
    desktop_env = {
        e['name']: e['value']
        for e in _MODULE['_render_desktop_backend_state'](config)['services']['desktop-backend']['env']
        if e['name'] in desktop
    }
    assert main_env == main and desktop_env == desktop
    for index, binding in enumerate(LADDER_V1_PRICE_BINDINGS.values()):
        for values, price in [(main_env, main[binding['env_var']]), (desktop_env, desktop[binding['env_var']])]:
            subscription = {
                'plan': binding['plan_id'],
                'current_price_id': price,
                'current_period_end': datetime.now(timezone.utc).timestamp() + 3600,
            }
            assert resolve_subscription_entitlements(subscription, values)['capabilities']['cloud_screen_vectors'] is (
                binding['plan_id'] != 'plus'
            )


@pytest.mark.parametrize('descriptor', ['literal', 'dynamic'])
@pytest.mark.parametrize(
    'candidate',
    [
        'sk_live_fixture_not_real',
        'rk_live_fixture_not_real',
        'bad\nSTRIPE_API_KEY=fixture',
        'bad:latest',
        '../fixture',
        '{"private_key":"fixture"}',
    ],
)
def test_invalid_resource_never_reaches_cli_state_or_workflow_output(
    monkeypatch, tmp_path, capsys, descriptor, candidate
):
    config = deepcopy(_MANIFEST['environments']['dev'])
    entry = (
        {'secret': candidate}
        if descriptor == 'literal'
        else {'env_var': 'SCREEN_VECTOR_STRIPE_READ_SECRET', 'default': ''}
    )
    monkeypatch.setenv('SCREEN_VECTOR_STRIPE_READ_SECRET', candidate)
    config['desktop_backend']['secrets']['SCREEN_VECTOR_STRIPE_API_KEY'] = entry
    monkeypatch.setitem(_MODULE['main'].__globals__, '_load_yaml', lambda _path: {'environments': {'dev': config}})
    output_path = Path(os.environ['GITHUB_OUTPUT'])
    output_path.write_text('existing_output=retained\n')
    state_path = tmp_path / 'state.json'
    monkeypatch.setattr('sys.argv', [str(_SCRIPT), '--env', 'dev', '--desktop-state-output', str(state_path)])
    with pytest.raises(ValueError, match='invalid resource reference') as error:
        _MODULE['main']()
    assert candidate not in str(error.value)
    assert not state_path.exists()
    assert output_path.read_text() == 'existing_output=retained\n'
    assert capsys.readouterr() == ('', '')


@pytest.mark.parametrize('descriptor', ['literal', 'dynamic'])
@pytest.mark.parametrize('resource_name', ['fixture-reader', 'projects/fixture-project/secrets/fixture-reader'])
def test_cli_emits_only_resource_metadata_never_runtime_credential_value(
    monkeypatch, tmp_path, capsys, descriptor, resource_name
):
    config = deepcopy(_MANIFEST['environments']['dev'])
    entry = (
        {'secret': resource_name}
        if descriptor == 'literal'
        else {'env_var': 'SCREEN_VECTOR_STRIPE_READ_SECRET', 'default': ''}
    )
    config['desktop_backend']['secrets']['SCREEN_VECTOR_STRIPE_API_KEY'] = entry
    monkeypatch.setitem(_MODULE['main'].__globals__, '_load_yaml', lambda _path: {'environments': {'dev': config}})
    fixture_credential = 'sk_live_fixture_not_real'
    monkeypatch.setenv('SCREEN_VECTOR_STRIPE_API_KEY', fixture_credential)
    monkeypatch.setenv('SCREEN_VECTOR_STRIPE_READ_SECRET', resource_name)
    state_path = tmp_path / 'state.json'
    monkeypatch.setattr('sys.argv', [str(_SCRIPT), '--env', 'dev', '--desktop-state-output', str(state_path)])
    assert _MODULE['main']() == 0
    state = json.loads(state_path.read_text())['services']['desktop-backend']
    assert state['secrets'] == [
        {
            'name': 'SCREEN_VECTOR_STRIPE_API_KEY',
            'valueFrom': {'secretKeyRef': {'name': resource_name, 'key': 'latest'}},
        }
    ]
    output = _read_workflow_outputs()
    assert resource_name not in output
    assert 'screen_vector_stripe_secret' not in output
    assert fixture_credential not in output + state_path.read_text()
    assert capsys.readouterr() == ('', '')


# Ops keys the lead re-set by hand after every Cloud Run train until the prod overlay carried them.
_TRAIN_DRIFT_KEYS = {
    'backend': ('BATCH_PIPELINE_SPEECH_EMPTY_MULTILINGUAL_ENABLED', 'MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD'),
    'backend-sync': ('BATCH_PIPELINE_SPEECH_EMPTY_MULTILINGUAL_ENABLED', 'SUMMARY_DEBT_REPAIR_ENABLED'),
    'backend-sync-backfill': ('BATCH_PIPELINE_SPEECH_EMPTY_MULTILINGUAL_ENABLED',),
    'backend-integration': ('BATCH_PIPELINE_RECOVERY_ALL_ADMITTED', 'BATCH_PIPELINE_SPEECH_EMPTY_MULTILINGUAL_ENABLED'),
}


def _set_workflow_bound_env(monkeypatch, env_config):
    for workload in (
        *(env_config['cloud_run'].get('services') or {}).values(),
        *(env_config['cloud_run'].get('jobs') or {}).values(),
    ):
        for raw_entry in (workload.get('env') or {}).values():
            if isinstance(raw_entry, dict) and isinstance(raw_entry.get('env_var'), str):
                monkeypatch.setenv(raw_entry['env_var'], str(raw_entry.get('default') or 'rendered-value'))


@pytest.mark.parametrize('env', ['dev', 'prod'])
def test_every_manifest_env_key_renders_for_every_cloud_run_workload(env, monkeypatch):
    env_config = _MANIFEST['environments'][env]
    _set_workflow_bound_env(monkeypatch, env_config)
    for kind in ('services', 'jobs'):
        for name, config in (env_config['cloud_run'].get(kind) or {}).items():
            rendered = _MODULE['_render_env_vars'](config.get('env', {}))
            if kind == 'services':
                removed = _MODULE['_action_removed_env_names'](name) | set(config.get('forbidden_env', []))
            else:
                removed = _MODULE['_job_removed_env_names'](config)
            _MODULE['assert_manifest_env_renders'](f'{kind} {name}', config, rendered, removed)
            assert len(_MODULE['_parse_deploy_cloud_run_env_vars'](rendered)) == len(config.get('env', {}))


def test_train_drift_keys_render_on_their_prod_services(monkeypatch):
    env_config = _MANIFEST['environments']['prod']
    _set_workflow_bound_env(monkeypatch, env_config)
    for service, keys in _TRAIN_DRIFT_KEYS.items():
        services = env_config['cloud_run']['services']
        names = {
            name
            for name, _ in _MODULE['_parse_deploy_cloud_run_env_vars'](
                _MODULE['_render_env_vars'](services[service]['env'])
            )
        }
        assert set(keys) <= names, service


def test_render_assertion_round_trips_deploy_cloudrun_escapes():
    config = {
        'env': {
            'LIST': {'value': 'modulate-velma-2,parakeet'},
            'PATH_LIKE': {'value': r'C:\models'},
            'MULTILINE': {'value': 'first\nsecond'},
            'EMPTY': {'value': ''},
        }
    }
    rendered = _MODULE['_render_env_vars'](config['env'])
    assert _MODULE['_parse_deploy_cloud_run_env_vars'](rendered) == [
        ('LIST', 'modulate-velma-2,parakeet'),
        ('PATH_LIKE', r'C:\models'),
        ('MULTILINE', 'first\nsecond'),
        ('EMPTY', ''),
    ]
    _MODULE['assert_manifest_env_renders']('service fixture', config, rendered, set())


def test_render_assertion_fails_when_a_manifest_key_does_not_land():
    config = {'env': {'KEEP': {'value': 'true'}, 'OPS_KEY': {'value': 'true'}}}
    with pytest.raises(ValueError, match='missing from the rendered env: OPS_KEY'):
        _MODULE['assert_manifest_env_renders']('service fixture', config, 'KEEP=true', set())
    with pytest.raises(ValueError, match='rendered value differs from the manifest: OPS_KEY'):
        _MODULE['assert_manifest_env_renders']('service fixture', config, 'KEEP=true\nOPS_KEY=false', set())
    with pytest.raises(ValueError, match='rendered more than once: KEEP'):
        _MODULE['assert_manifest_env_renders']('service fixture', config, 'KEEP=true\nOPS_KEY=true\nKEEP=true', set())
    with pytest.raises(ValueError, match='not in the manifest: STRAY'):
        _MODULE['assert_manifest_env_renders']('service fixture', config, 'KEEP=true\nOPS_KEY=true\nSTRAY=1', set())


def test_render_assertion_fails_when_the_deploy_also_removes_a_manifest_key():
    retired = _MODULE['RETIRED_ENV_NAMES'][0]
    config = {'env': {retired: {'value': 'true'}}}
    rendered = _MODULE['_render_env_vars'](config['env'])
    with pytest.raises(ValueError, match=f'also removed by the deploy: {retired}'):
        _MODULE['assert_manifest_env_renders'](
            'service backend', config, rendered, _MODULE['_action_removed_env_names']('backend')
        )


def test_job_removal_set_includes_its_rendered_remove_env_vars_flag():
    job = {
        'flags': {'--remove-env-vars': 'HOSTED_PUSHER_API_URL,MEMORY_MODE', '--task-timeout': '900s'},
        'forbidden_env': ['OLD_KEY'],
        'env': {'MEMORY_MODE': {'value': 'off'}},
    }
    assert _MODULE['_job_removed_env_names'](job) == {'HOSTED_PUSHER_API_URL', 'MEMORY_MODE', 'OLD_KEY'}
    with pytest.raises(ValueError, match='also removed by the deploy: MEMORY_MODE'):
        _MODULE['assert_manifest_env_renders'](
            'job fixture', job, _MODULE['_render_env_vars'](job['env']), _MODULE['_job_removed_env_names'](job)
        )


def test_render_assertion_allows_the_documented_provisional_omission(monkeypatch):
    monkeypatch.delenv('OMI_LLM_GATEWAY_URL', raising=False)
    config = {'env': {'OMI_LLM_GATEWAY_URL': {'env_var': 'OMI_LLM_GATEWAY_URL', 'provisional': True}}}
    _MODULE['assert_manifest_env_renders']('service fixture', config, _MODULE['_render_env_vars'](config['env']), set())


def test_full_render_refuses_to_emit_when_a_service_key_would_be_removed(monkeypatch):
    manifest = deepcopy(_MANIFEST)
    backend = manifest['environments']['prod']['cloud_run']['services']['backend']
    backend['env'][_MODULE['RETIRED_ENV_NAMES'][0]] = {'value': 'true'}
    monkeypatch.setitem(_MODULE['main'].__globals__, '_load_yaml', lambda _path: manifest)
    monkeypatch.setenv('CLOUD_RUN_VPC_NETWORK', 'omi-prod-vpc')
    monkeypatch.setenv('CLOUD_RUN_VPC_SUBNET', 'omi-prod-subnet')
    _set_workflow_bound_env(monkeypatch, manifest['environments']['prod'])
    monkeypatch.setattr('sys.argv', ['render_backend_runtime_env.py', '--env', 'prod'])
    with pytest.raises(ValueError, match='Cloud Run service backend env does not render every manifest key'):
        _MODULE['main']()
    assert _read_workflow_outputs() == ''


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_firestore_cut_switches_preserve_operator_next_roll_policy(environment):
    services = _MANIFEST['environments'][environment]['cloud_run']['services']
    for name, service in services.items():
        env = service['env']
        retired = {'BATCH_PROJECTION_FINISH_BACKOFF_ENABLED', 'BATCH_HELD_POLL_SKIP_ENABLED'}
        assert not retired.intersection(env)
        assert not retired.intersection(service.get('secrets', {}))
        assert retired.intersection(service.get('forbidden_env', [])) == (retired if environment == 'prod' else set())
        if environment == 'prod' and name in ('backend-sync', 'backend-integration'):
            assert env['BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED'] == {'value': 'false', 'category': 'ops_kill'}
        else:
            assert 'BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED' not in env


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_firestore_train_preserves_monthly_reader_scope_and_cloud_run_overrides(environment, monkeypatch):
    """A base edit must neither enable unqualified readers nor miss CR overrides."""
    config = _MANIFEST['environments'][environment]
    cloud_run = config['cloud_run']['services']
    assert set(cloud_run) == {'backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'}
    expected = {
        'action_items_page': 100,
        'action_items_ttl120': 100,
        'backfill_task_reads': 100,
        'bpp_decision_cache': 0,
        'bpp_generation_memo': 100,
        'candidates_page': 100,
        'canonical_statuses_dedupe': 100,
        'conversation_list_cursor': 100,
        'deletion_marker_cache': 100,
        'finjob_candidate_queries': 100,
        'historical_scan_memo': 100,
        'ledger_purge_coalesce': 100,
        'lifecycle_record_pending_head': 5,
        'mcp_conversation_cards_cache': 100,
        'memory_list_index_window': 100,
        'people_scan_dedupe': 100,
        'privacy_checks_shadow': 0,
        'privacy_ttl60': 0,
        'queue_age_sample_budget': 100,
        'request_read_dedupe': 100,
        'serving_config_cache': 100,
        'singleton_loops': 100,
        'subscription_cache': 100,
        'sync_snapshot_resolve_cache': 100,
        'usage_month_cache': 0,
        'usage_month_total': 0,
    }
    hosts = [(f'gke/{name}', config['gke'][name]['env']) for name in ('backend-listen', 'pusher')]
    hosts += [('desktop', config['desktop_backend']['env'])]
    hosts += [(f'cloud_run/{name}', host['env']) for name, host in cloud_run.items()]
    hosts += [(f'job/{name}', host['env']) for name, host in config['cloud_run']['jobs'].items()]
    for name, env in hosts:
        assert 'FIRESTORE_READ_LEVERS' in env, name
        enabled = environment == 'prod' and name.startswith('cloud_run/')
        literal = env['FIRESTORE_READ_LEVERS']
        assert set(literal) == {'value', 'category'}, name
        # All non-Cloud-Run hosts (including listen/pusher) retain the guard literal.
        wanted = {**expected}
        # Ruling ec191a row 3 pins the live Cloud Run literals without widening other hosts.
        # SCA-2173 / SCA-2222 Train 1: the prod read train carries the same five lever values
        # on backend-integration, backend-sync and backend — monthly readers on
        # (usage_month_cache/total=100), pending head 100, timeliness leader 100 (fleet
        # sampler election and capped backlog counts on).
        # O2b admits only the three API roles; backfill remains excluded (O4).
        # The full literal preserves the existing monthly/lifecycle scope.
        # backend-sync-backfill keeps its other ec191a row 3 pins.
        if enabled:
            wanted.update(
                bpp_decision_cache=0,
                privacy_checks_shadow=0,
                privacy_negative_lookup_cache=0,
                privacy_ttl60=0,
                bpp_owner_memo_enforce=100,
            )
            if name == 'cloud_run/backend-sync-backfill':
                wanted.update(batch_timeliness_leader=0, bpp_owner_memo_enforce=0, privacy_checks_shadow=10)
            else:
                wanted.update(
                    usage_month_cache=100,
                    usage_month_total=100,
                    lifecycle_record_pending_head=100,
                    batch_timeliness_leader=100,
                )
            if name in {'cloud_run/backend', 'cloud_run/backend-integration'}:
                # SCA-6364: count-verified list bookmarks serve on the list-serving API roles; shadow off.
                wanted.update(conversation_list_bookmark=100, conversation_list_bookmark_shadow=0)
        if environment == 'prod' and (enabled or name == 'gke/backend-listen'):
            assert env['BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS']['value'] == 'account_deleted', name
        assert json.loads(literal['value']) == wanted, name
        monkeypatch.setenv('FIRESTORE_READ_LEVERS', literal['value'])
        # SCA-1750: prod listen/pusher read the same monthly doc as the Cloud Run billing
        # gate (allowance watch), so they share its epoch while their levers stay 0.
        epoch_aligned = enabled or (environment == 'prod' and name in {'gke/backend-listen', 'gke/pusher'})
        epoch = 'c2fs_20261026_r1' if epoch_aligned else 'v1'
        assert env['FSR_USAGE_MONTH_TOTAL_EPOCH']['value'] == epoch, name
        if name.startswith('cloud_run/'):
            rendered = {
                entry['name']: entry.get('value')
                for entry in _MODULE['_render_env_entries'](
                    {key: env[key] for key in ('FIRESTORE_READ_LEVERS', 'FSR_USAGE_MONTH_TOTAL_EPOCH')}
                )
            }
            assert rendered['FIRESTORE_READ_LEVERS'] == literal['value'], name
            assert json.loads(rendered['FIRESTORE_READ_LEVERS']) == wanted, name
            assert rendered['FSR_USAGE_MONTH_TOTAL_EPOCH'] == epoch, name
    for chart in ('backend-listen', 'pusher'):
        values_path = _SCRIPT.parents[1] / 'charts' / chart / f'{environment}_omi_{chart.replace("-", "_")}_values.yaml'
        values = yaml.safe_load(values_path.read_text())
        chart_env = {entry['name']: entry.get('value') for entry in values['env']}
        if environment == 'prod' and chart == 'backend-listen':
            assert chart_env['BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS'] == 'account_deleted'
        assert json.loads(chart_env['FIRESTORE_READ_LEVERS']) == expected
        monkeypatch.setenv('FIRESTORE_READ_LEVERS', chart_env['FIRESTORE_READ_LEVERS'])
        assert chart_env['FSR_USAGE_MONTH_TOTAL_EPOCH'] == ('c2fs_20261026_r1' if environment == 'prod' else 'v1')


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_episode_switches_render_on_every_composition_host(environment):
    keys = (
        'EPISODE_COMPOSER_DEFAULT_CONTEXT_ENABLED',
        'HOME_SETTLED_EMPTY_WIRE_ENABLED',
        'CONVERSATION_NOTES_SCALED_DETAIL_ENABLED',
    )
    expected = {key: 'true' for key in keys}
    config = _MANIFEST['environments'][environment]
    for name in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'):
        env = config['cloud_run']['services'][name]['env']
        for key in keys:
            assert env[key] == {'value': expected[key], 'category': 'ops_kill'}
            assert _MODULE['_render_env_entries']({key: env[key]}) == [{'name': key, 'value': expected[key]}]
            # An operator override must survive the renderer rather than fall back to code defaults.
            assert _MODULE['_render_env_entries']({key: {'value': 'false', 'category': 'ops_kill'}}) == [
                {'name': key, 'value': 'false'}
            ]
    for chart in ('backend-listen', 'pusher'):
        for key in keys:
            assert config['gke'][chart]['env'][key] == {'value': expected[key], 'category': 'ops_kill'}
        chart_dir = _SCRIPT.parents[1] / 'charts' / chart
        values = chart_dir / f'{environment}_omi_{chart.replace("-", "_")}_values.yaml'
        result = subprocess.run(
            [
                'helm',
                'template',
                f'{environment}-{chart}',
                str(chart_dir),
                '-f',
                str(values),
                '--set-string',
                'image.digest=sha256:' + 'a' * 64,
                '--set',
                'image.tag=',
                '--set',
                'image.pullPolicy=IfNotPresent',
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
        entries = [
            entry
            for container in deployment['spec']['template']['spec']['containers']
            for entry in container.get('env', [])
            if entry['name'] in keys
        ]
        assert sorted(entries, key=lambda entry: entry['name']) == [
            {'name': key, 'value': expected[key]} for key in sorted(keys)
        ]


@pytest.mark.parametrize('environment', ['dev', 'prod'])
@pytest.mark.parametrize('chart', ['backend-listen', 'batch-pipeline-worker'])
@pytest.mark.parametrize('mode', ['staged', 'disabled', 'qualified'])
def test_post_seal_switches_reach_rendered_pods_and_can_be_disabled(environment, chart, mode, tmp_path):
    chart_dir = _SCRIPT.parents[1] / 'charts' / chart
    stem = 'batch-pipeline-worker' if chart == 'batch-pipeline-worker' else 'backend_listen'
    values = chart_dir / f'{environment}_omi_{stem}_values.yaml'
    flags = [
        'RECORD_FRESH_MERGE_ENABLED',
        'RECORD_NOTES_EAGER_ENABLED',
        'RECORD_FOLLOWUP_WAKE_ENABLED',
        'RECORD_SEAL_WAKE_PRESERVED_ENABLED',
    ]
    command = [
        'helm',
        'template',
        f'{environment}-{chart}',
        str(chart_dir),
        '-f',
        str(values),
        '--set-string',
        'image.digest=sha256:' + 'a' * 64,
        '--set',
        'image.tag=',
        '--set',
        'image.pullPolicy=IfNotPresent',
    ]
    if chart == 'batch-pipeline-worker':
        command += ['--set', 'enabled=true']
        command += ['--namespace', f'{environment}-omi-backend']
        if mode != 'staged':
            for key in flags:
                command += ['--set', f'worker.{key}={str(mode == "qualified").lower()}']
    elif mode != 'staged':
        source = yaml.safe_load(values.read_text())
        for entry in source['env']:
            if entry['name'] in flags:
                entry['value'] = str(mode == 'qualified').lower()
        override = tmp_path / 'disabled.yaml'
        override.write_text(yaml.safe_dump({'env': source['env']}))
        command += ['-f', str(override)]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    deployments = [doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment']
    assert deployments
    for deployment in deployments:
        if (
            chart == 'batch-pipeline-worker'
            and deployment['spec']['template']['metadata']['labels'].get('app.kubernetes.io/name')
            != 'batch-pipeline-worker'
        ):
            continue  # Repair/sweeper children do not execute these paths.
        containers = deployment['spec']['template']['spec']['containers']
        env = {e['name']: e.get('value') for c in containers for e in c.get('env', [])}
        if chart == 'batch-pipeline-worker':
            if environment == 'prod' and mode == 'staged':
                # Preserve the live omission and let the runtime default stay off.
                assert not (set(flags) & env.keys())
                continue
            assert set(flags) & env.keys() == {'RECORD_FRESH_MERGE_ENABLED'}
            assert env['RECORD_FRESH_MERGE_ENABLED'] == ('true' if mode == 'qualified' else 'false')
            continue
        for key in flags:
            expected = (
                'false'
                if mode == 'disabled'
                or (mode == 'staged' and key in {'RECORD_FRESH_MERGE_ENABLED', 'RECORD_NOTES_EAGER_ENABLED'})
                else 'true'
            )
            assert env[key] == expected


@pytest.mark.parametrize('environment', ['dev', 'prod'])
@pytest.mark.parametrize('chart', ['pusher', 'backend-listen'])
def test_quality_push_switch_is_present_in_rendered_gke_pod(environment, chart):
    chart_dir = _SCRIPT.parents[1] / 'charts' / chart
    values = chart_dir / f'{environment}_omi_{chart.replace("-", "_")}_values.yaml'
    result = subprocess.run(
        [
            'helm',
            'template',
            f'{environment}-{chart}',
            str(chart_dir),
            '-f',
            str(values),
            '--set-string',
            'image.digest=sha256:' + 'a' * 64,
            '--set',
            'image.tag=',
            '--set',
            'image.pullPolicy=IfNotPresent',
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    deployments = [doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment']
    assert len(deployments) == 1
    containers = deployments[0]['spec']['template']['spec']['containers']
    expected = {
        'HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED': 'true',
        'HOME_TRANSCRIPTION_MAX_AGE_SECONDS': '86400',
    }
    if chart == 'pusher':
        expected['PUSHER_RECORD_SEAL_PENDING_RETRY_BOUND_ENABLED'] = 'true'
        expected['PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED'] = 'true'
        expected['PUSHER_RECORD_SEAL_WAKE_ENABLED'] = 'true'
    else:
        expected['RECORD_SEAL_REPAIR_FRESH_ENABLED'] = 'true'
        expected['RECORD_INTAKE_AGE_PRIORITY_ENABLED'] = 'true'
        expected['BATCH_HELD_DEAD_LETTER_ENABLED'] = 'true'
    expected['PUSHER_RECORD_CLOSE_NOTIFY_ENABLED'] = 'false'
    expected['PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_PERCENT'] = '100'
    expected['PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_UID_SHA256S'] = ''
    expected['PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED'] = 'true'
    contract = _MANIFEST['environments'][environment]['gke'][chart]['env']
    for key, value in expected.items():
        entries = [entry for container in containers for entry in container.get('env', []) if entry['name'] == key]
        assert entries == [{'name': key, 'value': value}]
        assert contract[key]['value'] == value


@pytest.mark.parametrize('environment', ['dev', 'prod'])
@pytest.mark.parametrize('service', ['backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'])
def test_record_close_notify_renders_on_every_cloud_run_listener(environment, service, monkeypatch):
    config = _MANIFEST['environments'][environment]
    _set_workflow_bound_env(monkeypatch, config)
    rendered = _MODULE['_parse_deploy_cloud_run_env_vars'](
        _MODULE['_render_env_vars'](config['cloud_run']['services'][service]['env'])
    )
    for key, expected in {
        'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED': 'false',
        'PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED': 'true',
        'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_PERCENT': '100',
        'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_UID_SHA256S': '',
    }.items():
        assert [(name, value) for name, value in rendered if name == key] == [(key, expected)]


def test_prod_silence_read_skip_respects_backend_backfill_and_listen_pins():
    key = 'BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED'
    prod = _MANIFEST['environments']['prod']
    for name in ('backend-sync', 'backend-integration'):
        assert prod['cloud_run']['services'][name]['env'][key] == {'value': 'true', 'category': 'ops_kill'}
    assert prod['cloud_run']['services']['backend-sync-backfill']['env'][key] == {
        'value': 'false',
        'category': 'ops_kill',
    }
    # SCA-3555: keep live backend behavior until the SCA-1824 guard covers first traffic.
    assert prod['cloud_run']['services']['backend']['env'][key] == {'value': 'false', 'category': 'ops_kill'}
    # SCA-3516: the listen roll preserves live listen behaviour; listen activation is its own one-key step.
    assert prod['gke']['backend-listen']['env'][key] == {'value': 'false', 'category': 'ops_kill'}
    chart = Path(__file__).resolve().parents[2] / 'charts/backend-listen/prod_omi_backend_listen_values.yaml'
    values = yaml.safe_load(chart.read_text())
    assert [entry['value'] for entry in values['env'] if entry['name'] == key] == ['false']


def test_prod_backend_renders_sibling_skip_preservation_pin(monkeypatch):
    prod = _MANIFEST['environments']['prod']
    _set_workflow_bound_env(monkeypatch, prod)
    backend = prod['cloud_run']['services']['backend']
    rendered = dict(_MODULE['_parse_deploy_cloud_run_env_vars'](_MODULE['_render_env_vars'](backend['env'])))

    assert rendered['BATCH_PIPELINE_FOLLOWUP_CLAIMED_SIBLING_SKIP_ENABLED'] == 'false'


def test_prod_logging_reductions_render_only_on_backend_integration(monkeypatch):
    prod = _MANIFEST['environments']['prod']
    _set_workflow_bound_env(monkeypatch, prod)
    expected = {
        'BATCH_PIPELINE_PROJECTION_PHASE_SAMPLE_ENABLED': 'true',
        'BATCH_PIPELINE_PROJECTION_PHASE_SAMPLE_PERCENT': '1',
        'BATCH_POLICY_KILL_SWITCH_LOG_ON_CHANGE_ENABLED': 'true',
    }

    for name, service in prod['cloud_run']['services'].items():
        rendered = dict(_MODULE['_parse_deploy_cloud_run_env_vars'](_MODULE['_render_env_vars'](service['env'])))
        actual = {key: rendered[key] for key in expected if key in rendered}
        assert actual == (expected if name == 'backend-integration' else {}), name


def test_prod_backfill_renders_sibling_skip_preservation_pin(monkeypatch):
    prod = _MANIFEST['environments']['prod']
    _set_workflow_bound_env(monkeypatch, prod)
    backfill = prod['cloud_run']['services']['backend-sync-backfill']
    rendered = _MODULE['_parse_deploy_cloud_run_env_vars'](_MODULE['_render_env_vars'](backfill['env']))

    for key, expected in {
        'BATCH_PIPELINE_FOLLOWUP_CLAIMED_SIBLING_SKIP_ENABLED': 'false',
    }.items():
        assert [(name, value) for name, value in rendered if name == key] == [(key, expected)]


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_retired_job_status_poll_settings_are_absent(monkeypatch, environment):
    config = _MANIFEST['environments'][environment]
    _set_workflow_bound_env(monkeypatch, config)
    retired = {'SYNC_POLL_BACKOFF_ENABLED', 'SYNC_POLL_BACKOFF_PERCENT'}
    for service in config['cloud_run']['services'].values():
        rendered = _MODULE['_render_env_vars'](service['env'])
        assert retired.isdisjoint(dict(_MODULE['_parse_deploy_cloud_run_env_vars'](rendered)))


@pytest.mark.parametrize('service', ['backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'])
def test_prod_record_routing_and_settlement_settings(service):
    env = _MANIFEST['environments']['prod']['cloud_run']['services'][service]['env']
    # SCA-12002: a read-only comparison of 10% of recordings on backend-integration, back to 'false' Jan 3 2027.
    record_mode = 'shadow:10' if service == 'backend-integration' else 'false'
    assert env['GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED'] == {'value': record_mode, 'category': 'rollout'}
    assert env['GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED'] == {'value': 'true', 'category': 'rollout'}


def test_prod_import_jobs_tasks_queue_binds_on_backend_and_integration(monkeypatch):
    prod = _MANIFEST['environments']['prod']
    _set_workflow_bound_env(monkeypatch, prod)
    expected = {
        'IMPORT_JOBS_TASKS_QUEUE': 'import-jobs',
        'IMPORT_JOBS_HANDLER_URL': 'https://backend-integration-hhibjajaja-uc.a.run.app/v2/internal/imports/limitless/run',
    }
    for name, service in prod['cloud_run']['services'].items():
        rendered = dict(_MODULE['_parse_deploy_cloud_run_env_vars'](_MODULE['_render_env_vars'](service['env'])))
        actual = {key: rendered[key] for key in expected if key in rendered}
        if name in {'backend', 'backend-integration'}:
            assert actual == expected, name
            for key, value in expected.items():
                assert service['env'][key] == {'value': value, 'category': 'reliability'}, (name, key)
        else:
            assert actual == {}, name


@pytest.mark.parametrize('stage', ['dev', 'prod'])
@pytest.mark.parametrize('service', ['backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'])
def test_cloud_run_services_name_the_private_archive_bucket(stage, service):
    """Recordings are saved, read and erased here, so no service may depend on a code default."""
    env = _MANIFEST['environments'][stage]['cloud_run']['services'][service]['env']
    live_only = Path(__file__).resolve().parents[2] / 'deploy/ops/live_only.yaml'
    carried = yaml.safe_load(live_only.read_text())['prod']['manifest']
    if stage == 'prod' and service in carried['BUCKET_PRIVATE_CLOUD_SYNC']:
        return  # omi-deployer carries the serving revision's value.
    assert env['BUCKET_PRIVATE_CLOUD_SYNC']['value'] == 'omi-private-cloud-sync'
