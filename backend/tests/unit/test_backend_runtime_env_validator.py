from __future__ import annotations

import copy
import functools
from datetime import date, timedelta
import importlib.util
import json
import re
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from deploy import generate_read_lever_manifest as read_lever_manifest
from scripts.verify_pusher_cohost_env_diff import parse_env_entries
from scripts.runtime_env_validation import manifest as manifest_validation
from scripts.runtime_env_validation.manifest import (
    _validate_directory_routing_bindings,  # pyright: ignore[reportPrivateUsage]
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts/validate-backend-runtime-env.py'
RENDERER_SCRIPT = ROOT / 'scripts/render_backend_runtime_env.py'
ALLOWANCE_INTAKE_PARK_BY_SERVICE = {
    'backend': 'false',
    'backend-sync': 'true',
    'backend-sync-backfill': 'false',
    'backend-integration': 'true',
}
READINESS_PROPOSAL_ARGS = (
    ' --proposal-output "$FIRESTORE_PROPOSAL_PATH"'
    ' --source-commit "$FIRESTORE_SOURCE_COMMIT"'
    ' --proposal-ttl-seconds 3600'
)


@pytest.fixture
def directory_manifest():
    """Synthetic provisioning only; B2 intentionally ships no real PG bindings."""
    bindings = {'DIRECTORY_ROUTING_MODE': {'value': 'new_owners'}}
    for prefix in ('DIRECTORY', 'CELLS'):
        for suffix, value in (
            ('HOST', 'localhost'),
            ('DATABASE', 'synthetic'),
            ('USER', 'synthetic'),
            ('POOL_SIZE', '2'),
        ):
            bindings[f'{prefix}_PG_{suffix}'] = {'value': value}
    return {
        'cloud_run': {
            'services': {
                name: {'env': copy.deepcopy(bindings)} for name in ('backend', 'backend-sync', 'backend-sync-backfill')
            }
        },
        'gke': {name: {'env': copy.deepcopy(bindings)} for name in ('backend-listen', 'pusher')},
    }


@pytest.mark.parametrize('environment', ['dev', 'prod'])
@pytest.mark.parametrize('binding_kind', ['iam', 'dsn', 'config_map'])
def test_directory_enablement_requires_complete_fleet_bindings(directory_manifest, environment, binding_kind):
    if binding_kind == 'dsn':
        hosts = list(directory_manifest['cloud_run']['services'].values()) + list(directory_manifest['gke'].values())
        for host in hosts:
            for prefix in ('DIRECTORY', 'CELLS'):
                for suffix in ('HOST', 'DATABASE', 'USER'):
                    host['env'].pop(f'{prefix}_PG_{suffix}')
                host['env'][f'{prefix}_PG_DSN'] = {'value': 'host=localhost dbname=synthetic'}
    elif binding_kind == 'config_map':
        entries = {}
        for name in ('backend-listen', 'pusher'):
            for key, entry in directory_manifest['gke'][name]['env'].items():
                entries[key] = entry['value']
                directory_manifest['gke'][name]['env'][key] = {'config_map': {'name': 'synthetic-config', 'key': key}}
        directory_manifest['gke']['config_map'] = {'name': 'synthetic-config', 'entries': entries}
    assert _validate_directory_routing_bindings(environment, directory_manifest) == []


@pytest.mark.parametrize('surface', ['backend', 'backend-sync', 'backend-sync-backfill', 'backend-listen', 'pusher'])
@pytest.mark.parametrize(
    'missing',
    [
        'DIRECTORY_PG_HOST',
        'DIRECTORY_PG_DATABASE',
        'DIRECTORY_PG_USER',
        'DIRECTORY_PG_POOL_SIZE',
        'CELLS_PG_HOST',
        'DIRECTORY_ROUTING_MODE',
    ],
)
def test_directory_enablement_rejects_partial_bindings(directory_manifest, surface, missing):
    hosts = (
        directory_manifest['cloud_run']['services']
        if surface.startswith('backend') and surface != 'backend-listen'
        else directory_manifest['gke']
    )
    hosts[surface]['env'].pop(missing)
    errors = _validate_directory_routing_bindings('prod', directory_manifest)
    assert any(surface in error.scope and missing.split('_PG_')[0] in error.message for error in errors)


@pytest.mark.parametrize('mode', ['typo', '', None])
def test_directory_enablement_rejects_invalid_or_unresolved_mode(directory_manifest, mode):
    directory_manifest['cloud_run']['services']['backend']['env']['DIRECTORY_ROUTING_MODE'] = {'value': mode}
    assert _validate_directory_routing_bindings('dev', directory_manifest)


@pytest.mark.parametrize('mode', [None, 'off'])
def test_directory_dark_manifest_needs_no_pg_bindings(mode):
    bindings = {} if mode is None else {'DIRECTORY_ROUTING_MODE': {'value': mode}}
    manifest = {'cloud_run': {'services': {'backend': {'env': bindings}}}}
    assert _validate_directory_routing_bindings('prod', manifest) == []


def test_directory_mode_inherited_from_shared_config_map_cannot_bypass_guard():
    manifest = {
        'gke': {'config_map': {'name': 'synthetic-config', 'entries': {'DIRECTORY_ROUTING_MODE': 'new_owners'}}}
    }
    errors = _validate_directory_routing_bindings('prod', manifest)
    assert any(error.scope == 'prod/gke/pusher' and 'DIRECTORY_PG_*' in error.message for error in errors)
    assert any(
        error.scope == 'prod/cloud_run/backend' and 'DIRECTORY_ROUTING_MODE' in error.message for error in errors
    )


@pytest.mark.parametrize('surface', ['integration', 'job', 'desktop'])
def test_directory_activation_elsewhere_still_requires_all_five_surfaces(surface):
    host = {'env': {'DIRECTORY_ROUTING_MODE': {'value': 'new_owners'}}}
    if surface == 'integration':
        manifest = {'cloud_run': {'services': {'backend-integration': host}}}
    elif surface == 'job':
        manifest = {'cloud_run': {'jobs': {'notifications-job': host}}}
    else:
        manifest = {'desktop_backend': host}
    errors = _validate_directory_routing_bindings('prod', manifest)
    assert len({error.scope for error in errors}) == 5
    assert any('DIRECTORY_PG_*' in error.message for error in errors)


def test_directory_mode_off_elsewhere_does_not_require_bindings():
    manifest = {'desktop_backend': {'env': {'DIRECTORY_ROUTING_MODE': {'value': 'off'}}}}
    assert _validate_directory_routing_bindings('prod', manifest) == []


def test_directory_binding_guard_is_in_deploy_validator(directory_manifest, monkeypatch):
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    manifest['environments']['prod']['cloud_run']['services']['backend']['env']['DIRECTORY_ROUTING_MODE'] = {
        'value': 'new_owners'
    }
    monkeypatch.setattr(manifest_validation, '_load_yaml', lambda path: manifest)
    # The manifest guard rejects this before consulting charts or live state.
    errors = validator.validate_runtime_env(env='prod')
    assert any('DIRECTORY_PG_*' in error.message for error in errors)


@pytest.fixture(autouse=True)
def fast_safe_yaml_for_contract_fixtures(monkeypatch):
    # Keep the same safe YAML schema and every validator assertion, without
    # spending the call-phase budget on Python tokenization of large manifests.
    monkeypatch.setattr(yaml, 'safe_load', lambda stream: yaml.load(stream, Loader=yaml.CSafeLoader))


@functools.lru_cache(maxsize=1)
def _parsed_repo_manifest() -> dict:
    with (ROOT / 'deploy/runtime_env.yaml').open(encoding='utf-8') as handle:
        return yaml.load(handle, Loader=yaml.CSafeLoader)


def _repo_manifest() -> dict:
    """The committed runtime manifest, parsed once per session (~0.1 s CPU); each caller gets its own copy."""
    return copy.deepcopy(_parsed_repo_manifest())


def load_validator():
    spec = importlib.util.spec_from_file_location('validate_backend_runtime_env', SCRIPT)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_yaml(path: Path, payload: dict) -> None:
    # Same safe schema as ``yaml.safe_dump``; the C dumper avoids ~0.16 s of Python
    # serialization per call for the ~280 KB runtime manifest, which several tests
    # here rewrite before validating.
    with path.open('w', encoding='utf-8') as handle:
        yaml.dump(payload, handle, Dumper=getattr(yaml, 'CSafeDumper', yaml.SafeDumper), sort_keys=False)


def render_cloud_run_state(env_config: dict, monkeypatch) -> dict:
    cloud_run = env_config.get('cloud_run') or {}
    for raw_entry in (cloud_run.get('network') or {}).get('flags', {}).values():
        if isinstance(raw_entry, dict) and isinstance(raw_entry.get('env_var'), str):
            monkeypatch.setenv(raw_entry['env_var'], str(raw_entry.get('default', 'rendered-flag')))
    runtime_targets = [
        *(cloud_run.get('services') or {}).values(),
        *(cloud_run.get('jobs') or {}).values(),
    ]
    for target in runtime_targets:
        for raw_entry in (target.get('env') or {}).values():
            if isinstance(raw_entry, dict) and isinstance(raw_entry.get('env_var'), str):
                monkeypatch.setenv(raw_entry['env_var'], str(raw_entry.get('default', 'rendered-value')))
    renderer = runpy.run_path(str(RENDERER_SCRIPT), run_name='runtime_env_state_test_renderer')
    return renderer['_render_cloud_run_state'](env_config)


def with_memory_env(payload: str) -> str:
    memory_env = '''\
        {"name": "EPISODE_COMPOSER_DEFAULT_CONTEXT_ENABLED", "value": "true"},
        {"name": "HOME_SETTLED_EMPTY_WIRE_ENABLED", "value": "true"},
        {"name": "CONVERSATION_NOTES_SCALED_DETAIL_ENABLED", "value": "true"},
        {"name": "HOME_TRANSCRIPTION_PRESENTATION_GATE", "value": "true"},
        {"name": "RECORD_FRESH_MERGE_ENABLED", "value": "false"},
        {"name": "RECORD_NOTES_EAGER_ENABLED", "value": "false"},
        {"name": "RECORD_FOLLOWUP_WAKE_ENABLED", "value": "true"},
        {"name": "RECORD_SEAL_WAKE_PRESERVED_ENABLED", "value": "true"},
        {"name": "HOME_TRANSCRIPTION_DEADLINE_SECONDS", "value": "7200"},
        {"name": "HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED", "value": "true"},
        {"name": "SYNC_FUTURE_CAPTURE_CLAMP_ENABLED", "value": "false"},
        {"name": "RECORD_SEAL_REPAIR_FRESH_ENABLED", "value": "true"},
        {"name": "RECORD_INTAKE_AGE_PRIORITY_ENABLED", "value": "true"},
        {"name": "HOME_TRANSCRIPTION_MAX_AGE_SECONDS", "value": "86400"},
        {"name": "HOME_PROCESSING_MAX_AGE_SECONDS", "value": "21600"},
        {"name": "STT_CAP_DISPATCH_ENFORCEMENT", "value": "false"},
        {"name": "STT_CAP_DISPATCH_COHORT", "value": ""},
        {"name": "CLOUD_ADMISSION_GATE_ENABLED", "value": "false"},
        {"name": "STT_CAP_DISPATCH_LANES", "value": "live"},
        {"name": "UNLIMITED_V2_BACKFILL_HOURS_CAP_ENABLED", "value": "false"},
        {"name": "UNLIMITED_V2_BACKFILL_HOURS_CAP_HOURS", "value": "24"},
        {"name": "BATCH_PIPELINE_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_PACKING_SAMPLE_RATE", "value": "0.001"},
        {"name": "BATCH_PIPELINE_UID_ALLOWLIST", "value": ""},
        {"name": "BATCH_PIPELINE_PERCENT", "value": "0"},
        {"name": "FIRST_SUMMARY_DEADLINE_PERCENT", "value": "0"},
        {"name": "BATCH_LIVE_STT_RETIRE_PERCENT", "value": "0"},
        {"name": "BATCH_PIPELINE_SERVING_ENABLED", "value": "false"},
        {"name": "RECORD_SEAL_OVERLAP_TRIM_ENABLED", "value": "true"},
        {"name": "RECORD_TOKEN_LEASE_MODE", "value": "off"},
        {"name": "RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT", "value": "0"},
        {"name": "RECORD_TOKEN_LEASE_SECONDS", "value": "3600"},
        {"name": "RECORD_TOKEN_LEASE_DEPLOYED_AT", "value": "0"},
        {"name": "BATCH_PIPELINE_AUTHORITATIVE_LABELS_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_LIVE_ADMISSION_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_REQUIRE_LIVE_TARGET_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED", "value": "true"},
        {"name": "BATCH_PIPELINE_SPEECH_EMPTY_MULTILINGUAL_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_TERMINAL_EMPTY_DISPOSITION_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_RECOVERY_ALL_ADMITTED", "value": "false"},
        {"name": "BATCH_PIPELINE_CORRECTNESS_METRICS_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_HEAD_PRIORITY_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_ASYNC_PROJECTION_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED", "value": "true"},
        {"name": "BATCH_PIPELINE_READ_ONLY_METRICS_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_PROJECTION_TIMING_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_PROJECTION_GHOST_SETTLE_COHORT", "value": "g1"},
        {"name": "FIRST_SUMMARY_PRESERVE_ADMITTED_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_RECOVERY_MODE", "value": "off"},
        {"name": "BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST", "value": ""},
        {"name": "BATCH_PIPELINE_WORKER_ENABLED", "value": "false"},
        {"name": "BATCH_PIPELINE_API_URL", "value": ""},
        {"name": "BATCH_PIPELINE_WORKER_AUDIENCE", "value": ""},
        {"name": "BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT", "value": ""},
        {"name": "BUCKET_BATCH_PIPELINE", "value": ""},
        {"name": "BATCH_PIPELINE_UNIT_SECONDS", "value": "3600"},
        {"name": "PLAYBACK_ON_DEMAND_ENABLED", "value": "true"},
        {"name": "REPEAT_WORK_LLM_VERSION", "value": "2026-10-16-v1"},
        {"name": "SYNC_RECORD_COVERAGE_WAIT_MEMO", "value": "true"},
        {"name": "SYNC_RECORD_WAIT_MEMO_FIRST", "value": "true"},
        {"name": "SYNC_RECORD_DECODE_FAILURE_MEMO", "value": "true"},
        {"name": "OMI_EXTERNAL_LIST_POLLING_CACHE_ENABLED", "value": "true"},
        {"name": "OMI_EXTERNAL_LIST_POLLING_CACHE_PERCENT", "value": "100"},
        {"name": "AUDIO_ARCHIVE_LIVE_ENABLED", "value": "true"},
        {"name": "AUDIO_ARCHIVE_READ_ENABLED", "value": "true"},
        {"name": "AUDIO_ARCHIVE_SYNC_ENABLED", "value": "false"},
        {"name": "AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED", "value": "false"},
        {"name": "AUDIO_ARCHIVE_COALESCE_ENABLED", "value": "true"},
        {"name": "AUDIO_ARCHIVE_PERCENT", "value": "0"},
        {"name": "AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT", "value": "0"},
        {"name": "AUDIO_ARCHIVE_UID_ALLOWLIST", "value": "vi7SA9ckQCe4ccobWNxlbdcNdC23"},
        {"name": "BUCKET_AUDIO_DERIVED", "value": ""},
        {"name": "REDIS_DB_PORT", "value": "13151"},
        {"name": "CLIENT_SUMMARIES_AT_CAP_ENABLED", "value": "true"},
        {"name": "DESKTOP_UPDATE_POINTERS_MODE", "value": "primary"},
        {"name": "DESKTOP_UPDATE_RECONCILE_SAMPLE_RATE", "value": "0.01"},
        {"name": "OMI_ENV_STAGE", "value": "dev"},
        {"name": "HOSTED_PARAKEET_API_URL", "value": "http://parakeet.omiapi.com"},
        {"name": "HOSTED_SPEAKER_EMBEDDING_API_URL", "value": "http://diarizer.omiapi.com:80"},
        {"name": "OMI_LLM_GATEWAY_FEATURE_MODE", "value": "gateway"},
        {"name": "OMI_LLM_CHAT_AGENT_ROUTE", "value": "gateway"},
        {"name": "PUBLIC_SHARED_CONVERSATION_CHAT_MODE", "value": "gateway"},
        {"name": "OMI_LLM_GATEWAY_ALLOW_DIRECT_MODEL_EXCEPTION", "value": "false"},
        {"name": "POSTHOG_HOST", "value": "https://app.posthog.com"},
        {"name": "SYNC_EMPTY_MULTILINGUAL_RECOVERY_ENABLED", "value": "false"},
        {"name": "STT_PRERECORDED_MODEL", "value": "parakeet,modulate-velma-2"},
        {"name": "HOSTED_PARAKEET_API_URL", "value": "http://parakeet.omiapi.com"},
        {"name": "MODULATE_API_KEY", "valueFrom": {"secretKeyRef": {"name": "MODULATE_API_KEY", "key": "latest"}}},
        {"name": "GOOGLE_CLIENT_ID", "value": "fake-public-client-id"},
        {"name": "GOOGLE_CLIENT_SECRET", "valueFrom": {"secretKeyRef": {"name": "GOOGLE_CLIENT_SECRET", "key": "latest"}}},
        {"name": "POSTHOG_PROJECT_API_KEY", "valueFrom": {"secretKeyRef": {"name": "POSTHOG_PROJECT_API_KEY", "key": "latest"}}},
        {"name": "MEMORY_ENABLED", "value": "on"},
        {"name": "MEMORY_V3_CURSOR_SECRET_VERSION", "value": "dev-v1"},
'''
    return payload.replace(
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},',
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},\n'
        '        {"name": "PRERECORDED_SONIOX_FAILOVER_ENABLED", "value": "true"},\n'
        '        {"name": "GCP_LOCATION", "value": "us-central1"},\n'
        '        {"name": "USE_VERTEX_AI", "value": "true"},\n'
        # Direct-provider surfaces (desktop_proxy, omni_relay) write their attempts to the
        # gateway ledger under this switch; the manifest declares it on the Cloud Run
        # `backend` service, so the deployed state must carry it too.
        '        {"name": "LLM_GATEWAY_ACCOUNTING_ENABLED", "value": "true"},\n' + memory_env,
    )


def with_backend_pusher_env(payload: str) -> str:
    return re.sub(
        r'("backend":\s*\{.*?"env":\s*\[\s*\{"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"\},)',
        r'\1\n        {"name": "HOSTED_PUSHER_API_URL", "value": "http://pusher.omiapi.com"},',
        payload,
        count=1,
        flags=re.DOTALL,
    )


def with_conversation_notes_v2_env(payload: str) -> str:
    """The summary rollout flags are declared on every Cloud Run process_conversation host.

    `backend` runs reprocess inline; `backend-sync` is the Cloud Tasks
    conversation-finalization writer. A deploy that carries the flags on
    backend-listen alone (or on backend but not backend-sync) is the drift
    this catches.
    """
    flags = (
        r'\1'
        r'\n        {"name": "MEETING_NOTES_EVIDENCE_WAIT_SECONDS", "value": "25"},'
        r'\n        {"name": "CLIENT_SUMMARIES_AT_CAP_ENABLED", "value": "true"},'
    )
    payload = re.sub(
        r'("backend":\s*\{.*?"env":\s*\[\s*\{"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"\},)',
        flags + r'\n        {"name": "OMI_VERTEX_RESERVATION_PROJECT", "value": "based-hardware-dev"},'
        r'\n        {"name": "CLOUD_SCREEN_VECTORS_EMBED_REFUSAL_ENABLED", "value": "true"},',
        payload,
        count=1,
        flags=re.DOTALL,
    )
    return re.sub(
        r'("backend-sync":\s*\{.*?"env":\s*\[\s*\{"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"\},)',
        # backend-sync finalizes conversations, so it reads this environment's frame docs.
        flags + r'\n        {"name": "OMI_VERTEX_RESERVATION_PROJECT", "value": "based-hardware-dev"},'
        r'\n        {"name": "BUCKET_SCREEN_FRAMES", "value": "based-hardware-prod-screen-frames"},'
        r'\n        {"name": "BUCKET_CHAT_FILES", "value": ""},'
        r'\n        {"name": "BUCKET_MEMORIES_RECORDINGS", "value": ""},'
        r'\n        {"name": "BUCKET_OMIGLASS", "value": ""},'
        r'\n        {"name": "TYPESENSE_HOST_PORT", "value": "443"},'
        r'\n        {"name": "TYPESENSE_HOST", "valueFrom": {"secretKeyRef": {"name": "TYPESENSE_HOST", "key": "latest"}}},'
        r'\n        {"name": "TYPESENSE_API_KEY", "valueFrom": {"secretKeyRef": {"name": "TYPESENSE_API_KEY", "key": "latest"}}},',
        payload,
        count=1,
        flags=re.DOTALL,
    )


def with_wake_word_adjudication_env(payload: str) -> str:
    """The wake-word adjudicator kill switch is declared on Cloud Run `backend` too.

    Live finalization runs in backend-listen; reprocess runs process_conversation
    inline here. A deploy that carries the flag on only one host cannot turn the
    adjudicator off for both paths.
    """
    return re.sub(
        r'("backend":\s*\{.*?"env":\s*\[\s*\{"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"\},)',
        r'\1\n        {"name": "WAKE_WORD_ADJUDICATION_ENABLED", "value": "true"},',
        payload,
        count=1,
        flags=re.DOTALL,
    )


def with_trial_decline_push_env(payload: str) -> str:
    """The trial-decline push switch is declared off on every Cloud Run host that serves the Stripe webhook."""
    for service in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'):
        payload = re.sub(
            rf'("{service}":\s*\{{.*?"env":\s*\[\s*\{{"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"\}},)',
            r'\1\n        {"name": "TRIAL_DECLINE_PUSH_MODE", "value": "off"},',
            payload,
            count=1,
            flags=re.DOTALL,
        )
    return payload


def with_backend_public_shared_chat_auth_env(payload: str) -> str:
    return re.sub(
        r'("backend":\s*\{.*?"env":\s*\[\s*\{"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"\},)',
        r'\1\n'
        r'        {"name": "PUBLIC_SHARED_CONVERSATION_CHAT_FRONTEND_AUDIENCE", "value": "https://backend.example/chat"},\n'
        r'        {"name": "PUBLIC_SHARED_CONVERSATION_CHAT_FRONTEND_INVOKER_SA", "value": "frontend@example.iam.gserviceaccount.com"},',
        payload,
        count=1,
        flags=re.DOTALL,
    )


def with_audio_timeline_span_env(payload: str) -> str:
    """Keep offline Cloud Run state fixtures aligned with the span rollout defaults."""
    return payload.replace(
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},',
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},\n'
        '        {"name": "LIVE_CAPTURE_WINDOW_RETENTION", "value": "false"},\n'
        '        {"name": "LIVE_CAPTURE_WINDOW_STRICT_PROJECTION", "value": "false"},\n'
        '        {"name": "LIVE_CAPTURE_WINDOW_MERGE_UNION", "value": "false"},\n'
        '        {"name": "LIVE_CAPTURE_WINDOW_TRANSLATOR_SENDS", "value": "false"},\n'
        '        {"name": "SONIOX_CAPTURE_AXIS_DIAGNOSTICS", "value": "false"},\n'
        '        {"name": "SONIOX_WIRE_LEDGER", "value": "false"},',
    )


def with_firestore_read_ledger_env(payload: str) -> str:
    """Keep offline Cloud Run state fixtures aligned with the per-service Firestore read ledger (#20655)."""
    for service in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'):
        payload = re.sub(
            rf'("{service}":\s*\{{.*?"env":\s*\[\s*\{{"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"\}},)',
            rf'\1\n        {{"name": "FIRESTORE_READ_LEDGER", "value": "1"}},'
            rf'\n        {{"name": "FIRESTORE_READ_LEDGER_SERVICE", "value": "{service}"}},',
            payload,
            count=1,
            flags=re.DOTALL,
        )
    return payload


FIRESTORE_READ_RUNTIME_ENV_NAMES = (
    'FIRESTORE_READ_LEVERS',
    'FSR_QUEUE_AGE_PUBLISHER',
    'FSR_QUEUE_AGE_LEASE_SECONDS',
    'FSR_LEADER_LEASE_TTL_SECONDS',
    'DELETION_WIPE_RECONCILE_INTERVAL_SECONDS',
    'FSR_DELETION_NEGATIVE_TTL_SECONDS',
    'FSR_USAGE_MONTH_TTL_SECONDS',
    'FSR_USAGE_MONTH_TOTAL_EPOCH',
    'FSR_SUBSCRIPTION_TTL_SECONDS',
    'FSR_SERVING_CONFIG_TTL_SECONDS',
    'ACTION_ITEMS_PAGE_CACHE_TTL_SECONDS',
    'CANDIDATES_COMPATIBILITY_CACHE_TTL_SECONDS',
)


def with_firestore_read_runtime_env(payload: str) -> str:
    """Add the manifest's new Firestore read settings to hand-authored service snapshots."""
    manifest = _repo_manifest()
    services = manifest['environments']['dev']['cloud_run']['services']
    for service in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'):
        env = services[service]['env']
        entries = ',\n'.join(
            '        ' + json.dumps({'name': name, 'value': env[name]['value']})
            for name in FIRESTORE_READ_RUNTIME_ENV_NAMES
        )
        payload, _ = re.subn(
            rf'("{service}":\s*\{{.*?"env":\s*\[)',
            lambda match: match.group(1) + '\n' + entries + ',',
            payload,
            count=1,
            flags=re.DOTALL,
        )
    return payload


def with_sync_ledger_fence_mode(payload: str) -> str:
    """Keep offline Cloud Run state fixtures aligned with the protected rollout default."""
    return payload.replace(
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},',
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},\n'
        '        {"name": "SYNC_FINALIZE_TARGET_RECOVERY_ENABLED", "value": "true"},\n'
        '        {"name": "SYNC_LEDGER_FENCE_MODE", "value": "legacy"},',
    )


def with_account_cutover_enforcement(payload: str) -> str:
    """Keep offline Cloud Run state fixtures aligned with the defaults apid's W1 interlock pins (SCA-9189)."""
    return payload.replace(
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},',
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},\n'
        '        {"name": "ACCOUNT_CUTOVER_ENFORCEMENT", "value": "off"},\n'
        '        {"name": "LOCKED_CONTENT_RESET_RECOVERY_ENABLED", "value": "false"},\n'
        '        {"name": "DIRECTORY_ROUTING_MODE", "value": "off"},',
    )


def with_listen_finalization_orphan_env(payload: str) -> str:
    """Keep offline Cloud Run state fixtures aligned with the reliability recovery setting."""
    return payload.replace(
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},',
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},\n'
        '        {"name": "LISTEN_QUIET_FINALIZATION_ENABLED", "value": "true"},\n'
        '        {"name": "LISTEN_FINALIZATION_ORPHAN_STALE_SECONDS", "value": "900"},',
    )


def with_parity_pack_env(payload: str) -> str:
    """Keep offline dev Cloud Run states aligned with replay-capture bindings."""
    return payload.replace(
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},',
        '        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},\n'
        '        {"name": "OMI_PARITY_PACK_CAPTURE", "value": "0"},\n'
        '        {"name": "OMI_PARITY_PACK_ALLOWED_PRINCIPALS", "value": ""},\n'
        '        {"name": "OMI_PARITY_PACK_ROOT", "value": "/tmp/omi-parity-pack"},\n'
        '        {"name": "OMI_PARITY_PACK_GCS_URI", "value": "gs://based-hardware-dev-omi-parity-pack-v0/parity-pack/v0"},\n'
        '        {"name": "OMI_PARITY_PACK_EXPORT_INTERVAL_SECONDS", "value": "3600"},',
    )


GOOGLE_OAUTH_SECRETS = '''\
        {"name": "MEMORY_V3_CURSOR_SECRET", "valueFrom": {"secretKeyRef": {"name": "MEMORY_V3_CURSOR_SECRET", "key": "latest"}}},
        {"name": "GOOGLE_CLIENT_SECRET", "valueFrom": {"secretKeyRef": {"name": "GOOGLE_CLIENT_SECRET"}}},
        {"name": "MODULATE_API_KEY", "valueFrom": {"secretKeyRef": {"name": "MODULATE_API_KEY", "key": "latest"}}},
        {"name": "GOOGLE_MAPS_API_KEY", "valueFrom": {"secretKeyRef": {"name": "GOOGLE_MAPS_API_KEY", "key": "latest"}}},'''

# POSTHOG_EVENTS_API_KEY is declared only for backend-integration
# in deploy/runtime_env; deployed-state fixtures must scope it the same way.
INTEGRATION_EVENTS_SECRET = (
    '        {"name": "POSTHOG_EVENTS_API_KEY", "valueFrom": {"secretKeyRef": '
    '{"name": "POSTHOG_EVENTS_API_KEY", "key": "latest"}}}'
)


def with_backend_integration_events_secret(payload: str) -> str:
    marker = '"backend-integration": {'
    head, sep, tail = payload.partition(marker)
    assert sep, "fixture payload is missing a backend-integration block"
    needle = (
        '{"name": "GOOGLE_MAPS_API_KEY", "valueFrom": {"secretKeyRef": '
        '{"name": "GOOGLE_MAPS_API_KEY", "key": "latest"}}}'
    )
    assert needle in tail, "backend-integration block is missing the shared secrets tail"
    tail = tail.replace(needle, needle + ",\n" + INTEGRATION_EVENTS_SECRET, 1)
    return head + sep + tail


def with_backend_storage_env(payload: str) -> str:
    """Dev backend snapshots carry screenshot egress and voice staging bindings."""
    return re.sub(
        r'("backend":\s*\{.*?"env":\s*\[\s*\{"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"\},)',
        r'\1\n        {"name": "BUCKET_TEMPORAL_SYNC_LOCAL", "value": "syncing-local-development"},'
        r'\n        {"name": "BUCKET_SCREEN_FRAMES", "value": "based-hardware-prod-screen-frames"},'
        r'\n        {"name": "SCREEN_FRAME_SIGNING_SECRET", "valueFrom": {"secretKeyRef": {"name": "SCREEN_FRAME_SIGNING_SECRET", "key": "latest"}}},',
        payload,
        count=1,
        flags=re.DOTALL,
    )


def with_conversations_v3_env(payload: str) -> str:
    """The conversations v3 rollout stage, first app build and task queue ride every product API host."""
    for service in ('backend', 'backend-sync', 'backend-integration'):
        payload = re.sub(
            rf'("{service}":\s*\{{.*?"env":\s*\[)',
            r'\1\n        {"name": "CONVERSATIONS_V3_STAGE", "value": "all"},'
            r'\n        {"name": "CONVERSATIONS_V3_FIRST_APP_BUILD", "value": ""},'
            r'\n        {"name": "CONVERSATIONS_V3_TASKS_QUEUE", "value": "conversations-v3"},'
            r'\n        {"name": "CONVERSATIONS_V3_BACKFILL_QUEUE", "value": "conversations-v3-backfill"},',
            payload,
            count=1,
            flags=re.DOTALL,
        )
    return payload


def with_object_lake_env(payload: str) -> str:
    """Complete synthetic revisions with the six inert C1 lake bindings."""
    manifest = _repo_manifest()
    services = manifest['environments']['dev']['cloud_run']['services']
    names = (
        'BUCKET_OBJECT_LAKE',
        'OBJECT_LAKE_KMS_KEY',
        'OBJECT_LAKE_WRITE_ENABLED',
        'OBJECT_LAKE_WRITE_PERCENT',
        'OBJECT_LAKE_READ_ENABLED',
        'OBJECT_LAKE_INLINE_MAX_BYTES',
    )
    for service in ('backend', 'backend-sync'):
        entries = ',\n'.join(
            json.dumps({'name': name, 'value': services[service]['env'][name]['value']}) for name in names
        )
        payload = re.sub(
            rf'("{service}":\s*\{{.*?"env":\s*\[)',
            lambda match: match.group(1) + '\n' + entries + ',',
            payload,
            count=1,
            flags=re.DOTALL,
        )
    return payload


def with_cloud_run_oauth_secrets(payload: str) -> str:
    # Keep integration snapshots complete while tests remove unrelated fields.
    payload = re.sub(
        r'("backend-integration":\s*\{.*?"flags":\s*\{)',
        r'\1"--timeout": "3600s", ',
        payload,
        count=1,
        flags=re.DOTALL,
    )
    payload = with_account_cutover_enforcement(payload)
    payload = with_sync_ledger_fence_mode(payload)
    payload = with_memory_env(payload)
    payload = with_listen_finalization_orphan_env(payload)
    payload = with_parity_pack_env(payload)
    payload = with_backend_pusher_env(payload)
    payload = with_conversation_notes_v2_env(payload)
    payload = with_wake_word_adjudication_env(payload)
    payload = with_trial_decline_push_env(payload)
    payload = with_backend_public_shared_chat_auth_env(payload)
    payload = with_audio_timeline_span_env(payload)
    payload = with_backend_storage_env(payload)
    payload = with_firestore_read_ledger_env(payload).replace(
        '"FIRESTORE_READ_LEDGER", "value": "1"},',
        '"FIRESTORE_READ_LEDGER", "value": "1"},\n        {"name": "PROMETHEUS_SIDECAR_PORT", "value": "9090"},',
    )
    # Keep dev snapshots complete while individual tests remove unrelated
    # gateway/secret fields. The repeat-work coalesce/dedupe switches resolve
    # from code defaults since 2026-11-01 and are forbidden_env on the sync
    # hosts, so dev snapshots must not carry them.
    for service in ('backend-sync', 'backend-sync-backfill'):
        payload = re.sub(
            rf'("{service}":\s*\{{.*?"env":\s*\[\s*\{{"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"\}},)',
            r'\1\n        {"name": "SYNC_BACKFILL_RETIRE_EXPIRED_AT_CLAIM", "value": "false"},'
            r'\n        {"name": "SYNC_REPROCESS_SETTLE_SECONDS", "value": "600"},',
            payload,
            count=1,
            flags=re.DOTALL,
        )
    # Carry the dev finalization worker's explicit dark shadow bindings.
    payload = re.sub(
        r'("backend-sync":\s*\{.*?"env":\s*\[\s*\{"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"\},)',
        r'\1\n        {"name": "TRANSCRIPTION_SHADOW_ENABLED", "value": "false"},'
        r'\n        {"name": "TRANSCRIPTION_SHADOW_KILL_SWITCH", "value": "false"},'
        r'\n        {"name": "TRANSCRIPTION_SHADOW_UID_ALLOWLIST", "value": ""},'
        r'\n        {"name": "TRANSCRIPTION_SHADOW_PERCENT", "value": "0"},'
        r'\n        {"name": "TRANSCRIPTION_SHADOW_DAILY_AUDIO_HOURS", "value": "0"},',
        payload,
        count=1,
        flags=re.DOTALL,
    )
    payload = re.sub(
        r'^(\s*\{"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN".*\}\s*\})\s*,?\s*$',
        r'\1,\n' + GOOGLE_OAUTH_SECRETS.rstrip(','),
        payload,
        flags=re.MULTILINE,
    )
    backend_defaults = {
        'CLIENT_TELEMETRY_DEVICE_SIGNALS_EXPORT': 'off',
        'TRANSLATION_DEMAND_GATE_ENABLED': 'true',
        'TRANSLATION_ONOPEN_ENABLED': 'true',
        'TRANSLATION_ONDEMAND_MAX_SEGMENTS': '50',
        'TRANSLATION_ONDEMAND_MAX_CHARS': '12000',
        'TRANSLATION_ONDEMAND_DEADLINE_SECONDS': '3',
        'TRANSLATION_ONDEMAND_MAX_OUTPUT_TOKENS': '4096',
        'TRANSLATION_ONDEMAND_UID_DAILY_CHARS': '10000000',
        'TRANSLATION_ONDEMAND_GLOBAL_DAILY_CHARS': '1000000000',
        'TRANSLATION_ONDEMAND_MAX_CATCHUP_PAGES': '4',
    }
    entries = ',\n'.join('        ' + json.dumps({'name': k, 'value': v}) for k, v in backend_defaults.items())
    payload = re.sub(
        r'("backend":\s*\{.*?"env":\s*\[\s*\{"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"\},)',
        lambda match: match.group(1) + '\n' + entries + ',',
        payload,
        count=1,
        flags=re.DOTALL,
    )
    payload = re.sub(
        r'("backend(?:-sync|-sync-backfill|-integration)?":\s*\{.*?"env":\s*\[)',
        r'\1\n        {"name": "ACTION_ITEM_REFRESH_PRESERVE_ENABLED", "value": "true"},'
        r'\n        {"name": "PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED", "value": "true"},'
        r'\n        {"name": "BATCH_HELD_DEAD_LETTER_ENABLED", "value": "true"},'
        r'\n        {"name": "BATCH_PARKED_JOB_SWEEPER_ENABLED", "value": "true"},'
        r'\n        {"name": "DELETION_MARKER_FOUND_CACHE", "value": "false"},'
        r'\n        {"name": "BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED", "value": "true"},'
        r'\n        {"name": "BPP_FENCE_PRECONDITION_EXEMPT", "value": "true"},'
        r'\n        {"name": "LISTEN_LIFECYCLE_EPOCH", "value": "on"},'
        r'\n        {"name": "PUSHER_CREATOR_FILTER_FIRST", "value": "true"},'
        r'\n        {"name": "BATCH_READY_COUNT_CAP_ENABLED", "value": "true"},'
        r'\n        {"name": "BPP_CERT_MODE", "value": "off"},'
        r'\n        {"name": "CAPTURE_CLOCK_PREFIX_PROBE_ENABLED", "value": "true"},'
        r'\n        {"name": "CONVERSATION_TERMINAL_FAMILY_MODE", "value": "on"},',
        payload,
        flags=re.DOTALL,
    )
    payload = re.sub(
        r'("backend(?:-sync|-sync-backfill|-integration)?":\s*\{.*?"env":\s*\[)',
        r'\1'
        r'\n        {"name": "SYNC_WAL_AUDIO_COVERAGE_ENABLED", "value": "true"},'
        r'\n        {"name": "SYNC_LINEAGE_LIVE_DEDUPE_ENABLED", "value": "true"},'
        r'\n        {"name": "SYNC_SAFETY_WAL_DEDUPE_ENABLED", "value": "true"},',
        payload,
        flags=re.DOTALL,
    )
    payload = re.sub(
        r'("backend(?:-sync|-sync-backfill|-integration)?":\s*\{.*?"env":\s*\[)',
        r'\1\n        {"name": "CAPTURE_GROUP_CONTAINMENT_MODE", "value": "off"},'
        r'\n        {"name": "NOTES_PACKET_V2_MODE", "value": "off"},'
        r'\n        {"name": "CALLS_RECAP_MODE", "value": "off"},',
        payload,
        flags=re.DOTALL,
    )
    # Carry the role-specific intake switch and explicit ledger bindings.
    payload = re.sub(
        r'("(?P<service>backend(?:-sync|-sync-backfill|-integration)?)":\s*\{.*?"env":\s*\[)',
        lambda match: match.group(1)
        + '\n        '
        + json.dumps(
            {
                'name': 'BATCH_ALLOWANCE_INTAKE_PARK_ENABLED',
                'value': ALLOWANCE_INTAKE_PARK_BY_SERVICE[match.group('service')],
            }
        )
        + ','
        + '\n        '
        + json.dumps({'name': 'BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED', 'value': 'off'})
        + ','
        + '\n        '
        + json.dumps({'name': 'FIRESTORE_READ_LEDGER', 'value': '1'})
        + ',\n        '
        + json.dumps({'name': 'FIRESTORE_READ_LEDGER_SERVICE', 'value': match.group('service')})
        + ',',
        payload,
        flags=re.DOTALL,
    )
    payload = re.sub(
        r'("backend-sync(?:-backfill)?":\s*\{.*?"env":\s*\[)',
        r'\1\n        {"name": "SYNC_PHASE_METRICS_EXPORT_ENABLED", "value": "true"},'
        r'\n        {"name": "SYNC_PHASE_METRICS_PROJECT", "value": "based-hardware-dev"},',
        payload,
        flags=re.DOTALL,
    )
    # SCA-7495: the serving-off residual loops switch is pinned on backend-integration only.
    payload = re.sub(
        r'("backend-integration":\s*\{.*?"env":\s*\[)',
        r'\1\n        {"name": "BATCH_PIPELINE_RESIDUAL_LOOPS_WHEN_SERVING_OFF", "value": "true"},',
        payload,
        count=1,
        flags=re.DOTALL,
    )
    # These gateway/secret fixtures still need the dedicated public v2 binding.
    token_match = re.search(
        r'apiKey = "(phc_[^"]+)"',
        (ROOT.parent / 'desktop/macos/Desktop/Sources/PostHogManager.swift').read_text(),
    )
    assert token_match is not None
    public_token = token_match[1]
    public_bindings = {
        'PROACTIVITY_V2_POSTHOG_TOKEN': public_token,
        'PROACTIVITY_V2_POSTHOG_HOST': 'https://us.posthog.com',
    }
    entries = ',\n'.join('        ' + json.dumps({'name': k, 'value': v}) for k, v in public_bindings.items())
    payload = re.sub(
        r'("backend(?:-sync|-sync-backfill|-integration)?":\s*\{.*?"env":\s*\[)',
        lambda match: match.group(1) + '\n' + entries + ',',
        payload,
        flags=re.DOTALL,
    )
    # Keep unrelated Cloud Run failure fixtures complete under the new dark gate.
    payload = re.sub(
        r'("backend-sync(?:-backfill)?":\s*\{.*?"env":\s*\[)',
        r'\1\n        {"name": "SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED", "value": "false"},',
        payload,
        flags=re.DOTALL,
    )
    # These fixtures exercise unrelated gateway/secret failures. Carry explicit
    # Dream and demand defaults from the manifest, including empty allowlists.
    manifest = _repo_manifest()
    services = manifest['environments']['dev']['cloud_run']['services']
    for service in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'):
        bindings = services[service]['env']
        entries = ',\n'.join(
            '        ' + json.dumps({'name': name, 'value': bindings[name]['value']})
            for name in (
                *(('STRIPE_DUNNING_GRACE_ENABLED',) if service == 'backend' else ()),
                'HOSTED_LID_API_URL',
                'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED',
                'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_PERCENT',
                'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_UID_SHA256S',
                'PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED',
                'BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED',
                'BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED',
                'BATCH_ALLOWANCE_IDLE_PROMOTE_ENABLED',
                'BATCH_INPUT_EXPIRING_ENABLED',
                'BATCH_PROJECTION_OUTBOX',
                'DREAM_AGENT_ELIGIBILITY',
                'DREAM_ON_DEMAND_ENABLED',
                'DEMAND_PROCESSING_ENABLED',
                'DEMAND_PROCESSING_LAZY_ENABLED',
                'DEMAND_PROCESSING_TOOL_ENABLED',
                'DEMAND_PROCESSING_SURFACE_REPORTING_ENABLED',
                'DEMAND_PROCESSING_PERCENT',
                'CONVERSATION_RELEVANCE_JEV_PERCENT',
            )
        )
        payload = re.sub(
            rf'("{service}":\s*\{{.*?"env":\s*\[)',
            lambda match: match.group(1) + '\n' + entries + ',',
            payload,
            count=1,
            flags=re.DOTALL,
        )
    payload = with_backend_integration_events_secret(payload)
    payload = re.sub(
        r'("backend-integration":\s*\{.*?"env":\s*\[)',
        r'\1{"name": "BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED", "value": "false"},'
        r'{"name": "BATCH_PIPELINE_GUARDED_LONG_RECOVERY_MAX_SECONDS", "value": "0"},'
        r'{"name": "BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE", '
        r'"value": "https://backend-integration-dt5lrfkkoa-uc.a.run.app"},',
        payload,
        count=1,
        flags=re.DOTALL,
    )
    payload = re.sub(
        r'("backend(?:-sync|-sync-backfill|-integration)?":\s*\{.*?"env":\s*\[)',
        r'\1\n        {"name": "BATCH_PIPELINE_SHADOW_PERCENT", "value": "0"},'
        r'\n        {"name": "BATCH_PIPELINE_SHADOW_PAID_RECOVERY_PER_HOUR", "value": "200"},'
        r'\n        {"name": "BATCH_CONTROL_CANDIDATE_FANOUT", "value": "16"},'
        r'\n        {"name": "BATCH_ADMISSION_PARALLEL_CALLS", "value": "true"},'
        r'\n        {"name": "BATCH_PIPELINE_IDLE_POLL_MAX_SECONDS", "value": "10"},',
        payload,
        flags=re.DOTALL,
    )
    payload = re.sub(
        r'("backend-integration":\s*\{.*?"name": "BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT", "value": )""',
        r'\1"batch-pipeline-worker@based-hardware-dev.iam.gserviceaccount.com"',
        payload,
        count=1,
        flags=re.DOTALL,
    )
    # Prepending lake entries earlier hides the leading GOOGLE_CLOUD_PROJECT
    # anchor used by the translation and sync fixture helpers above.
    return with_conversations_v3_env(with_object_lake_env(with_firestore_read_runtime_env(payload)))


def validate_cloud_run_workflows_only(validator, *, env: str, manifest_path: Path, workflow_root: Path | None = None):
    """Exercise a workflow fixture without unrelated full-manifest rollout contracts."""
    manifest = validator._load_yaml(manifest_path)
    return validator._validate_cloud_run_workflows(
        env,
        validator._get_env_config(manifest, env),
        strict_provisional=False,
        manifest_path=manifest_path,
        manifest=manifest,
        workflow_root=workflow_root,
    )


STANDARD_CLOUD_RUN_SECRETS = {
    'MEMORY_V3_CURSOR_SECRET': {'secret': 'MEMORY_V3_CURSOR_SECRET', 'version': 'latest'},
    'GOOGLE_CLIENT_ID': {'secret': 'GOOGLE_CLIENT_ID', 'version': 'latest'},
    'GOOGLE_CLIENT_SECRET': {'secret': 'GOOGLE_CLIENT_SECRET', 'version': 'latest'},
    'MODULATE_API_KEY': {'secret': 'MODULATE_API_KEY', 'version': 'latest'},
}


def x_connector_sync_job_block() -> dict:
    """Minimal job contract for fixture manifests (keeps validator happy)."""
    return {
        'env': {
            'OMI_LLM_GATEWAY_URL': {
                'env_var': 'OMI_LLM_GATEWAY_URL',
                'default': 'http://127.0.0.1:9',
                'category': 'service_discovery',
            },
            'OMI_BACKGROUND_FLEX_CAPABLE': {'value': 'true', 'category': 'memory_rollout'},
        },
        'secrets': {
            'OMI_LLM_GATEWAY_SERVICE_TOKEN': {'secret': 'OMI_LLM_GATEWAY_SERVICE_TOKEN', 'version': 'latest'},
        },
    }


def test_repo_gke_values_match_manifest():
    validator = load_validator()

    errors = validator.validate_runtime_env(env='dev')

    assert errors == []


def test_repo_prod_gke_values_match_manifest():
    validator = load_validator()

    errors = validator.validate_runtime_env(env='prod')

    assert errors == []


@pytest.mark.parametrize('stage', ['dev', 'prod'])
@pytest.mark.parametrize('enabled,percent', [('true', '0'), ('false', '1'), ('true', '100')])
def test_runtime_manifest_lake_writes_allow_dev_but_require_c4_for_prod(tmp_path, stage, enabled, percent):
    validator = load_validator()
    manifest = _repo_manifest()
    bindings = manifest['environments'][stage]['gke']['pusher']['env']
    for name, value in {
        'BUCKET_OBJECT_LAKE': 'bound-lake',
        'OBJECT_LAKE_KMS_KEY': 'projects/p/locations/l/keyRings/r/cryptoKeys/k',
        'OBJECT_LAKE_WRITE_ENABLED': enabled,
        'OBJECT_LAKE_WRITE_PERCENT': percent,
    }.items():
        bindings[name]['value'] = value
    # Keep the rendered GKE fixture aligned; this test changes admission, not
    # the independent manifest-versus-Helm drift contract.
    host = manifest['environments'][stage]['gke']['pusher']
    values = yaml.safe_load((ROOT.parent / host['values_file']).read_text())
    for entry in values['env']:
        if entry['name'] in (
            'BUCKET_OBJECT_LAKE',
            'OBJECT_LAKE_KMS_KEY',
            'OBJECT_LAKE_WRITE_ENABLED',
            'OBJECT_LAKE_WRITE_PERCENT',
        ):
            entry['value'] = bindings[entry['name']]['value']
    values_path = tmp_path / 'values.yaml'
    write_yaml(values_path, values)
    host['values_file'] = str(values_path)
    path = tmp_path / 'runtime_env.yaml'
    write_yaml(path, manifest)
    errors = validator.validate_runtime_env(env=stage, manifest_path=path)
    if stage == 'dev':
        assert errors == []
    else:
        assert any('C4 wipe-coverage' in str(error) for error in errors)


@pytest.mark.parametrize('missing', ['BUCKET_OBJECT_LAKE', 'OBJECT_LAKE_KMS_KEY'])
def test_dev_lake_writes_require_real_bindings(tmp_path, missing):
    validator = load_validator()
    manifest = _repo_manifest()
    bindings = manifest['environments']['dev']['gke']['pusher']['env']
    for name, value in {
        'BUCKET_OBJECT_LAKE': 'bound-lake',
        'OBJECT_LAKE_KMS_KEY': 'projects/p/locations/l/keyRings/r/cryptoKeys/k',
        'OBJECT_LAKE_WRITE_ENABLED': 'true',
        'OBJECT_LAKE_WRITE_PERCENT': '1',
    }.items():
        bindings[name]['value'] = '' if name == missing else value
    path = tmp_path / 'runtime_env.yaml'
    write_yaml(path, manifest)
    errors = validator.validate_runtime_env(env='dev', manifest_path=path)
    assert any(f'enabled writes require a real {missing}' in str(error) for error in errors)


def test_translation_cache_ttls_are_set_on_cloud_run_backend_services_in_both_envs():
    manifest = _repo_manifest()
    for environment in ('dev', 'prod'):
        services = manifest['environments'][environment]['cloud_run']['services']
        for service in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'):
            env = services[service]['env']
            assert env['TRANSLATION_CACHE_TTL']['value'] == '86400'
            assert env['TRANSLATION_NEGATIVE_CACHE_TTL']['value'] == '21600'


def test_conversation_finalization_capability_inventory_explicitly_covers_pusher_in_every_environment(cap_env):
    for env in ('dev', 'prod'):
        validator, env_config = cap_env(env)
        pusher = env_config['gke']['pusher']
        assert set(pusher['capabilities']) == {
            'conversation.finalize.persisted',
            'memory.canonical.mutate',
        }
        assert pusher['env']['MEMORY_ENABLED']['value'] == 'on'
        assert validator.validate_conversation_finalization_capabilities(env, env_config) == []


@pytest.fixture(scope='module')
def cap_env():
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    return lambda env: (validator, copy.deepcopy(manifest['environments'][env]))


@pytest.mark.parametrize('env', ['dev', 'prod'])
def test_conversation_finalization_capability_contract_rejects_omitted_pusher(env, cap_env):
    validator, env_config = cap_env(env)
    del env_config['gke']['pusher']

    errors = validator.validate_conversation_finalization_capabilities(env, env_config)

    assert (
        validator.ValidationError(
            f'{env}/gke/pusher',
            'required conversation-finalization deployable is omitted from runtime_env',
        )
        in errors
    )


def test_conversation_finalization_capability_contract_rejects_missing_declared_capability(cap_env):
    validator, env_config = cap_env('prod')
    env_config['gke']['pusher']['capabilities'].remove('memory.canonical.mutate')

    errors = validator.validate_conversation_finalization_capabilities('prod', env_config)

    assert (
        validator.ValidationError(
            'prod/gke/pusher',
            "missing required runtime capability 'memory.canonical.mutate'",
        )
        in errors
    )


@pytest.mark.parametrize('memory_enabled', [None, 'off', 'invalid'])
def test_conversation_finalization_capability_contract_rejects_non_writable_memory_fence(memory_enabled, cap_env):
    validator, env_config = cap_env('prod')
    pusher_env = env_config['gke']['pusher']['env']
    if memory_enabled is None:
        del pusher_env['MEMORY_ENABLED']
    else:
        pusher_env['MEMORY_ENABLED']['value'] = memory_enabled

    errors = validator.validate_conversation_finalization_capabilities('prod', env_config)

    assert any(
        error.scope == 'prod/gke/pusher'
        and error.message.startswith(
            'capability memory.canonical.mutate requires the runtime memory fence to permit writes'
        )
        for error in errors
    )


@pytest.mark.parametrize('literal', ['on', '1', 'yes', ' true ', 'True', ''])
def test_basic_plan_gate_switch_admits_only_the_spellings_its_reader_accepts(literal, cap_env):
    validator, env_config = cap_env('dev')
    # utils.free_tier_basic_gates lights a gate only on an untrimmed,
    # case-insensitive 'true'. A uniform 'on' would pass co-host agreement and
    # the loose summary-flag literal set while every host ran ungated.
    flag = 'CLIENT_SUMMARIES_AT_CAP_ENABLED'
    env_config['gke']['backend-listen']['env'][flag]['value'] = literal
    env_config['gke']['pusher']['env'][flag]['value'] = literal
    env_config['cloud_run']['services']['backend']['env'][flag]['value'] = literal
    env_config['cloud_run']['services']['backend-sync']['env'][flag]['value'] = literal

    errors = validator.validate_conversation_finalization_capabilities('dev', env_config)

    assert any(f"{flag} must be exactly 'true' or 'false'" in error.message for error in errors)


def test_conversation_finalization_capability_contract_rejects_unknown_and_uncovered_declarations(cap_env):
    validator, env_config = cap_env('dev')
    env_config['gke']['pusher']['capabilities'].append('conversation.finalize.unknown')
    env_config['gke']['uncovered-finalizer'] = {
        'capabilities': ['conversation.finalize.persisted'],
        'env': {'MEMORY_ENABLED': {'value': 'on'}},
    }

    errors = validator.validate_conversation_finalization_capabilities('dev', env_config)

    assert (
        validator.ValidationError(
            'dev/gke/pusher',
            "unknown runtime capability 'conversation.finalize.unknown'",
        )
        in errors
    )
    assert (
        validator.ValidationError(
            'dev/gke/uncovered-finalizer',
            'declares conversation-finalization capability but is not covered by the explicit deployable roster',
        )
        in errors
    )


def test_prod_account_deletion_dispatch_contract_rejects_missing_or_inline_profile():
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    prod = manifest['environments']['prod']

    assert validator._validate_account_deletion_dispatch_contract('prod', prod) == []

    backend_env = prod['cloud_run']['services']['backend']['env']
    missing_entry = backend_env.pop('ACCOUNT_DELETION_DISPATCH_MODE')
    try:
        assert validator.ValidationError(
            'prod/cloud_run/backend',
            'missing required account-deletion env ACCOUNT_DELETION_DISPATCH_MODE',
        ) in validator._validate_account_deletion_dispatch_contract('prod', prod)
    finally:
        backend_env['ACCOUNT_DELETION_DISPATCH_MODE'] = missing_entry

    dispatch_mode = prod['gke']['backend-listen']['env']['ACCOUNT_DELETION_DISPATCH_MODE']
    original_mode = dispatch_mode['value']
    dispatch_mode['value'] = 'inline'
    try:
        assert validator.ValidationError(
            'prod/gke/backend-listen',
            "account-deletion env ACCOUNT_DELETION_DISPATCH_MODE must be literal 'cloud_tasks'",
        ) in validator._validate_account_deletion_dispatch_contract('prod', prod)
    finally:
        dispatch_mode['value'] = original_mode


def test_prod_listen_finalization_contract_requires_the_dedicated_worker_bindings():
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    prod = manifest['environments']['prod']

    assert validator._validate_listen_finalization_dispatch_contract('prod', prod) == []

    backend_env = prod['cloud_run']['services']['backend']['env']
    queue = backend_env['LISTEN_FINALIZATION_TASKS_QUEUE']
    queue['value'] = 'sync-jobs'
    try:
        assert validator.ValidationError(
            'prod/cloud_run/backend',
            "listen-finalization env LISTEN_FINALIZATION_TASKS_QUEUE must be literal 'conversation-finalization'",
        ) in validator._validate_listen_finalization_dispatch_contract('prod', prod)
    finally:
        queue['value'] = 'conversation-finalization'

    missing_entry = backend_env.pop('LISTEN_FINALIZATION_TASKS_HANDLER_URL')
    try:
        assert validator.ValidationError(
            'prod/cloud_run/backend',
            'missing required listen-finalization env LISTEN_FINALIZATION_TASKS_HANDLER_URL',
        ) in validator._validate_listen_finalization_dispatch_contract('prod', prod)
    finally:
        backend_env['LISTEN_FINALIZATION_TASKS_HANDLER_URL'] = missing_entry


def test_listen_finalization_contract_requires_maps_key_on_backend_sync():
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)

    for env in ('dev', 'prod'):
        env_config = manifest['environments'][env]
        secrets = env_config['cloud_run']['services']['backend-sync']['secrets']
        assert secrets['GOOGLE_MAPS_API_KEY'] == {'secret': 'GOOGLE_MAPS_API_KEY', 'version': 'latest'}

        missing = secrets.pop('GOOGLE_MAPS_API_KEY')
        try:
            assert validator.ValidationError(
                f'{env}/cloud_run/backend-sync',
                'missing required listen-finalization secret GOOGLE_MAPS_API_KEY',
            ) in validator._validate_listen_finalization_dispatch_contract(env, env_config)
        finally:
            secrets['GOOGLE_MAPS_API_KEY'] = missing


def test_gke_config_map_contract_rejects_missing_config_map(tmp_path):
    validator = load_validator()
    values_path = tmp_path / 'values.yaml'
    write_yaml(
        values_path,
        {
            'envFrom': [{'configMapRef': {'name': 'test-omi-backend-config'}}],
            'env': [],
        },
    )
    env_config = {
        'gke': {
            'backend-listen': {
                'values_file': str(values_path),
                'env': {
                    'FAKE_RUNTIME_CONFIG': {
                        'config_map': {
                            'name': 'test-omi-backend-config',
                            'key': 'FAKE_RUNTIME_CONFIG',
                        }
                    }
                },
            }
        }
    }

    assert validator._validate_gke(env_config, strict_provisional=False) == []

    write_yaml(values_path, {'envFrom': [], 'env': []})

    assert validator._validate_gke(env_config, strict_provisional=False) == [
        validator.ValidationError(
            'gke/backend-listen',
            "env FAKE_RUNTIME_CONFIG must come from ConfigMap 'test-omi-backend-config'",
        )
    ]


def test_selected_release_reads_the_admitted_listen_chart(tmp_path):
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    prod = manifest['environments']['prod']
    bindings = prod['gke']['backend-listen']
    values_relative = Path(bindings['values_file'])
    current_values = validator._load_yaml(validator.ROOT / values_relative)
    # An older admitted source still binds this key through envFrom. The
    # control's newer chart has moved it to a direct secret reference.
    env_name = 'FIREBASE_SERVICE_ACCOUNT_JSON'
    values = copy.deepcopy(current_values)
    values['env'] = [entry for entry in values.get('env', []) if entry.get('name') != env_name]
    values.setdefault('envFrom', []).append({'configMapRef': {'name': 'legacy-config'}})
    bindings['env'][env_name] = {'config_map': {'name': 'legacy-config'}}
    config = {'gke': {'backend-listen': bindings}}
    admitted_chart = tmp_path / values_relative
    admitted_chart.parent.mkdir(parents=True)
    write_yaml(admitted_chart, values)

    control_errors = validator._validate_gke(config, strict_provisional=False)
    assert any(env_name in error.message for error in control_errors)
    assert validator._validate_gke(config, strict_provisional=False, chart_root=tmp_path) == [
        error for error in control_errors if env_name not in error.message
    ]


def test_gke_config_map_contract_rejects_declared_map_name_and_key_drift(tmp_path):
    validator = load_validator()
    values_path = tmp_path / 'values.yaml'
    write_yaml(values_path, {'envFrom': [{'configMapRef': {'name': 'expected-map'}}], 'env': []})
    env_config = {
        'gke': {
            'config_map': {'name': 'expected-map', 'entries': {'REDIS_DB_HOST': {'source': 'environment'}}},
            'backend-listen': {
                'values_file': str(values_path),
                'env': {'REDIS_DB_HOST': {'config_map': {'name': 'wrong-map', 'key': 'MISSING'}}},
            },
        }
    }

    errors = validator._validate_gke(env_config, strict_provisional=True)

    assert (
        validator.ValidationError(
            'gke/backend-listen',
            "env REDIS_DB_HOST ConfigMap name must match declared gke.config_map.name 'expected-map'",
        )
        in errors
    )
    assert (
        validator.ValidationError('gke/backend-listen', "env REDIS_DB_HOST ConfigMap key 'MISSING' is undeclared")
        in errors
    )


def test_repo_cloud_run_workflows_match_manifest():
    validator = load_validator()

    errors = validator.validate_runtime_env(env='dev', check_workflows=True)

    assert errors == []


def test_repo_prod_cloud_run_workflows_match_manifest(monkeypatch):
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    env_config = validator._get_env_config(manifest, 'prod')
    load_yaml = validator._load_yaml

    def load_workflow_only(path):
        if path == validator.DEFAULT_MANIFEST:
            pytest.fail('workflow validation must reuse the already-loaded runtime manifest')
        return load_yaml(path)

    monkeypatch.setattr(
        validator,
        '_load_yaml',
        load_workflow_only,
    )

    errors = validator._validate_cloud_run_workflows(
        'prod',
        env_config,
        strict_provisional=False,
        manifest_path=validator.DEFAULT_MANIFEST,
        manifest=manifest,
    )

    assert errors == []


def test_workflow_validation_uses_immutable_workflow_root_with_admitted_runtime_manifest(tmp_path):
    validator = load_validator()
    workflow_path = ROOT.parent / '.github/workflows/gcp_backend.yml'
    admitted_workflow = validator._load_yaml(workflow_path)
    old_admitted_workflow = copy.deepcopy(admitted_workflow)
    deploy_stack = next(
        step
        for step in old_admitted_workflow['jobs']['deploy']['steps']
        if 'deploy-backend-stack' in str(step.get('uses', ''))
    )
    deploy_stack['with']['admitted_sha'] = '${{ github.event.workflow_run.head_sha }}'
    assert validator.ValidationError(
        f'cloud_run_workflow/{workflow_path}',
        'backend deploy checkout must remain bound to the readiness-approved commit',
    ) in validator._validate_firestore_readiness_workflow_contract(str(workflow_path), old_admitted_workflow)

    workflow_root = tmp_path / 'workflow-source'
    staged_workflow_path = workflow_root / '.github/workflows/deploy.yml'
    staged_workflow_path.parent.mkdir(parents=True)
    write_yaml(staged_workflow_path, {'jobs': {}})
    manifest_path = tmp_path / 'admitted-runtime-env.yaml'
    write_yaml(
        manifest_path,
        {
            'schema_version': 1,
            'environments': {
                'dev': {
                    'gcp_project': 'deployment-project',
                    'runtime_gcp_project': 'serving-project',
                    'region': 'us-central1',
                    'gke': {},
                    'cloud_run': {'workflow_files': ['.github/workflows/deploy.yml'], 'services': {}, 'jobs': {}},
                }
            },
        },
    )

    assert (
        validate_cloud_run_workflows_only(
            validator, env='dev', manifest_path=manifest_path, workflow_root=workflow_root
        )
        == []
    )


def test_local_composite_actions_resolve_from_workflow_root(tmp_path):
    validator = load_validator()
    workflow_root = tmp_path / 'workflow-source'
    action_path = workflow_root / '.github/actions/workflow-root-only/action.yml'
    action_path.parent.mkdir(parents=True)
    write_yaml(
        action_path,
        {
            'runs': {
                'using': 'composite',
                'steps': [
                    {
                        'uses': 'google-github-actions/deploy-cloudrun@v2',
                        'with': {'service': 'backend', 'env_vars': 'RUNTIME_SOURCE=admitted\n'},
                    }
                ],
            }
        },
    )

    assert validator._expand_cloud_run_deploy_steps(
        {'uses': './.github/actions/workflow-root-only'}, workflow_root=workflow_root
    ) == [
        {
            'uses': 'google-github-actions/deploy-cloudrun@v2',
            'with': {'service': 'backend', 'env_vars': 'RUNTIME_SOURCE=admitted\n'},
        }
    ]


@pytest.mark.parametrize(
    ('run', 'message'),
    [
        (
            'python3 backend/scripts/reconcile_firestore_indexes.py '
            '--project "${{ vars.GCP_PROJECT_ID }}" --check-only' + READINESS_PROPOSAL_ARGS,
            'Firestore index reconciliation must target vars.RUNTIME_GCP_PROJECT_ID',
        ),
        (
            'python3 backend/scripts/reconcile_firestore_indexes.py ' '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}"',
            'backend deploy Firestore reconciliation must use bounded --check-only proposal mode',
        ),
        (
            'python3 backend/scripts/reconcile_firestore_indexes.py '
            '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}" --check-only',
            'backend deploy Firestore reconciliation must use bounded --check-only proposal mode',
        ),
        (
            'python3 backend/scripts/reconcile_firestore_indexes.py '
            '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}" --check-only'
            + READINESS_PROPOSAL_ARGS.replace('3600', '7200'),
            'backend deploy Firestore reconciliation must use bounded --check-only proposal mode',
        ),
        (
            'python3 backend/scripts/reconcile_firestore_indexes.py '
            '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}" --check-only --provision-missing',
            'backend deploy Firestore reconciliation must use bounded --check-only proposal mode',
        ),
        (
            'python3 backend/scripts/reconcile_firestore_indexes.py '
            '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}" --check-only --dry-run',
            'backend deploy Firestore reconciliation must use bounded --check-only proposal mode',
        ),
        (
            'python3 backend/scripts/reconcile_firestore_indexes.py '
            '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}" --check-only' + READINESS_PROPOSAL_ARGS + '\n'
            'python3 backend/scripts/reconcile_firestore_indexes.py '
            '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}"',
            'backend deploy Firestore reconciliation must use bounded --check-only proposal mode',
        ),
        (
            '# readiness check\n'
            'python3 backend/scripts/reconcile_firestore_indexes.py '
            '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}" --check-only' + READINESS_PROPOSAL_ARGS + '\n'
            '# the writer below must remain visible\n'
            'python3 backend/scripts/reconcile_firestore_indexes.py '
            '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}"',
            'backend deploy Firestore reconciliation must use bounded --check-only proposal mode',
        ),
        (
            'npx firebase deploy --only firestore:indexes',
            'backend deploy Firestore operations must be read-only (--check-only)',
        ),
        (
            'npx firebase deploy',
            'backend deploy Firestore operations must be read-only (--check-only)',
        ),
        (
            'npx firebase deploy --project prod --only=firestore:indexes',
            'backend deploy Firestore operations must be read-only (--check-only)',
        ),
        (
            'gcloud --project=prod firestore indexes composite create --collection-group=memories',
            'backend deploy Firestore operations must be read-only (--check-only)',
        ),
    ],
)
def test_firestore_index_reconciliation_preserves_the_read_only_runtime_boundary(tmp_path, run, message):
    validator = load_validator()
    workflow_path = tmp_path / 'deploy.yml'
    manifest_path = tmp_path / 'runtime_env.yaml'
    workflow = {'jobs': {'deploy': {'steps': [{'run': run}]}}}
    manifest = {
        'schema_version': 1,
        'environments': {
            'dev': {
                'gcp_project': 'deployment-project',
                'runtime_gcp_project': 'serving-project',
                'region': 'us-central1',
                'gke': {},
                'cloud_run': {
                    'workflow_files': [str(workflow_path)],
                    'services': {},
                    'jobs': {},
                },
            }
        },
    }
    write_yaml(workflow_path, workflow)
    write_yaml(manifest_path, manifest)

    errors = validate_cloud_run_workflows_only(validator, env='dev', manifest_path=manifest_path)

    assert errors == [
        validator.ValidationError(
            f'cloud_run_workflow/{workflow_path}',
            message,
        )
    ]

    workflow['jobs']['deploy']['steps'][0]['run'] = (
        'python3 backend/scripts/reconcile_firestore_indexes.py '
        '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}" --check-only' + READINESS_PROPOSAL_ARGS
    )
    write_yaml(workflow_path, workflow)

    assert validate_cloud_run_workflows_only(validator, env='dev', manifest_path=manifest_path) == []


@pytest.mark.parametrize('workflow_name', ['gcp_backend.yml', 'gcp_backend_auto_dev.yml'])
def test_firestore_readiness_contract_requires_isolated_job_dependency(workflow_name):
    validator = load_validator()
    workflow_path = ROOT.parent / '.github/workflows' / workflow_name
    workflow = validator._load_yaml(workflow_path)
    workflow['jobs']['deploy'].pop('needs')

    errors = validator._validate_firestore_index_reconciliation_boundary(str(workflow_path), workflow)

    assert any('deploy must depend on the isolated Firestore readiness job' in error.message for error in errors)


def test_automatic_firestore_readiness_contract_requires_current_main_then_admitted_sha():
    validator = load_validator()
    workflow_path = ROOT.parent / '.github/workflows/gcp_backend_auto_dev.yml'
    workflow = validator._load_yaml(workflow_path)

    assert validator._validate_firestore_readiness_workflow_contract(str(workflow_path), workflow) == []

    stale_source_workflow = copy.deepcopy(workflow)
    current_main_checkout = next(
        step
        for step in stale_source_workflow['jobs']['admit_source']['steps']
        if step.get('name') == 'Checkout current main for automatic source admission'
    )
    current_main_checkout['with']['ref'] = '${{ github.event.workflow_run.head_sha }}'

    errors = validator._validate_firestore_readiness_workflow_contract(str(workflow_path), stale_source_workflow)

    assert (
        validator.ValidationError(
            f'cloud_run_workflow/{workflow_path}',
            'automatic Firestore readiness must check out current main then the admitted SHA',
        )
        in errors
    )


def test_automatic_firestore_readiness_contract_requires_readiness_admitted_sha_for_deploy():
    validator = load_validator()
    workflow_path = ROOT.parent / '.github/workflows/gcp_backend_auto_dev.yml'
    workflow = validator._load_yaml(workflow_path)
    deploy_stack = next(
        step for step in workflow['jobs']['deploy']['steps'] if 'deploy-backend-stack' in str(step.get('uses', ''))
    )
    deploy_stack['with']['admitted_sha'] = '${{ github.event.workflow_run.head_sha }}'

    errors = validator._validate_firestore_readiness_workflow_contract(str(workflow_path), workflow)

    assert (
        validator.ValidationError(
            f'cloud_run_workflow/{workflow_path}',
            'backend deploy checkout must remain bound to the readiness-approved commit',
        )
        in errors
    )


def test_manual_firestore_readiness_contract_allows_one_staged_workflow_control_checkout():
    validator = load_validator()
    workflow_path = ROOT.parent / '.github/workflows/gcp_backend.yml'
    workflow = validator._load_yaml(workflow_path)

    assert validator._validate_firestore_readiness_workflow_contract(str(workflow_path), workflow) == []

    deploy_stack = next(
        step for step in workflow['jobs']['deploy']['steps'] if 'deploy-backend-stack' in str(step.get('uses', ''))
    )
    deploy_stack['with'].pop('admitted_sha')
    errors = validator._validate_firestore_readiness_workflow_contract(str(workflow_path), workflow)

    assert (
        validator.ValidationError(
            f'cloud_run_workflow/{workflow_path}',
            'backend deploy checkout must remain bound to the readiness-approved commit',
        )
        in errors
    )


@pytest.mark.parametrize('workflow_name', ['gcp_backend.yml', 'gcp_backend_auto_dev.yml'])
def test_firestore_readiness_contract_requires_validation_before_artifact_upload(workflow_name):
    validator = load_validator()
    workflow_path = ROOT.parent / '.github/workflows' / workflow_name
    action = validator._load_yaml(ROOT.parent / '.github/actions/firestore-readiness/action.yml')
    steps = action['runs']['steps']
    upload_index = next(index for index, step in enumerate(steps) if step.get('uses') == 'actions/upload-artifact@v7')
    upload = steps.pop(upload_index)
    validation_index = next(
        index for index, step in enumerate(steps) if step.get('id') == 'validate_firestore_proposal'
    )
    steps.insert(validation_index, upload)

    errors = validator._validate_firestore_readiness_composite(f'cloud_run_workflow/{workflow_path}', action)

    assert any('only a successfully validated bounded proposal may be uploaded' in error.message for error in errors)


@pytest.mark.parametrize('workflow_name', ['gcp_backend.yml', 'gcp_backend_auto_dev.yml'])
def test_firestore_readiness_contract_rejects_backend_deployment_credentials(workflow_name):
    validator = load_validator()
    workflow_path = ROOT.parent / '.github/workflows' / workflow_name
    workflow = validator._load_yaml(workflow_path)
    gate = next(
        step
        for step in workflow['jobs']['firestore_readiness']['steps']
        if 'firestore-readiness' in str(step.get('uses', ''))
    )
    gate['with']['credentials_json'] = '${{ secrets.GCP_CREDENTIALS }}'

    errors = validator._validate_firestore_index_reconciliation_boundary(str(workflow_path), workflow)

    assert any('must not receive backend deployment credentials' in error.message for error in errors)


@pytest.mark.parametrize('service', ['backend', 'backend-sync'])
@pytest.mark.parametrize(
    'setting,stale',
    [
        ('DREAM_AGENT_FEEDBACK_SALT', None),
        ('DREAM_AGENT_FEEDBACK_SALT', '1'),
        ('DREAM_AGENT_PASSES_PER_DAY', '4'),
        ('DREAM_AGENT_MANUAL_RUNS_PER_DAY', '4'),
        ('DREAM_AGENT_DAILY_USD', '10'),
    ],
)
def test_repo_prod_rendered_cloud_run_state_matches_manifest(monkeypatch, service, setting, stale):
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    env_config = validator._get_env_config(manifest, 'prod')
    rendered_state = render_cloud_run_state(env_config, monkeypatch)
    errors = validator._validate_cloud_run(env_config, rendered_state, strict_provisional=False)
    assert errors == []
    entries = rendered_state['services'][service]['env']
    entry = next(item for item in entries if item['name'] == setting)
    if stale is None:
        entries.remove(entry)
    elif setting in {'DREAM_AGENT_FEEDBACK_SALT'}:
        entry['valueFrom']['secretKeyRef']['key'] = stale
    else:
        entry['value'] = stale
    errors = validator._validate_cloud_run(env_config, rendered_state, strict_provisional=False)
    assert len(errors) == 1 and errors[0].scope == f'cloud_run/{service}'
    assert setting in errors[0].message


def test_dev_cloud_run_pusher_contract_rejects_legacy_and_non_listener_bindings(monkeypatch):
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    env_config = validator._get_env_config(manifest, 'dev')
    rendered_state = render_cloud_run_state(env_config, monkeypatch)

    backend_env = rendered_state['services']['backend']['env']
    next(entry for entry in backend_env if entry['name'] == 'HOSTED_PUSHER_API_URL')[
        'value'
    ] = 'http://internal-alb.pusher-ep-dev.il7.us-central1.lb.based-hardware-dev.internal'
    rendered_state['services']['backend-sync']['env'].append(
        {
            'name': 'HOSTED_PUSHER_API_URL',
            'value': 'http://internal-alb.pusher-ep-dev.il7.us-central1.lb.based-hardware-dev.internal',
        }
    )
    rendered_state['services']['backend-sync-backfill']['env'].append(
        {
            'name': 'HOSTED_PUSHER_API_URL',
            'value': 'http://internal-alb.pusher-ep-dev.il7.us-central1.lb.based-hardware-dev.internal',
        }
    )

    errors = validator._validate_cloud_run(env_config, rendered_state, strict_provisional=False)

    assert errors == [
        validator.ValidationError(
            'cloud_run/backend',
            "env HOSTED_PUSHER_API_URL value mismatch: expected 'http://pusher.omiapi.com'",
        ),
        validator.ValidationError('cloud_run/backend-sync', 'forbidden env HOSTED_PUSHER_API_URL is present'),
        validator.ValidationError('cloud_run/backend-sync-backfill', 'forbidden env HOSTED_PUSHER_API_URL is present'),
    ]


def test_dev_cloud_run_pusher_contract_rejects_job_binding(monkeypatch):
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    env_config = validator._get_env_config(manifest, 'dev')
    rendered_state = render_cloud_run_state(env_config, monkeypatch)
    rendered_state['jobs'] = {
        'notifications-job': {
            'env': [
                {
                    'name': 'HOSTED_PUSHER_API_URL',
                    'value': 'http://internal-alb.pusher-ep-dev.il7.us-central1.lb.based-hardware-dev.internal',
                }
            ]
        }
    }
    rendered_state['jobs']['notifications-job']['env'].append(
        {
            'name': 'OMI_BACKGROUND_FLEX_CAPABLE',
            'value': 'true',
        }
    )

    errors = validator._validate_cloud_run(env_config, rendered_state, strict_provisional=False)

    assert (
        validator.ValidationError('cloud_run/notifications-job', 'forbidden env HOSTED_PUSHER_API_URL is present')
        in errors
    )


def test_cloud_run_workflow_forbidden_env_requires_remove_env_vars(tmp_path):
    validator = load_validator()
    values_file = tmp_path / 'backend_listen.yaml'
    write_yaml(values_file, {'env': []})
    workflow_file = tmp_path / 'deploy.yml'
    workflow = {
        'env': {'SERVICE': 'notifications-job'},
        'jobs': {
            'deploy': {
                'steps': [
                    {
                        'uses': 'google-github-actions/deploy-cloudrun@v2',
                        'with': {
                            'job': '${{ env.SERVICE }}',
                            'env_vars': 'GOOGLE_CLOUD_PROJECT=based-hardware\n',
                            'secrets': 'SERVICE_ACCOUNT_JSON=SERVICE_ACCOUNT_JSON:latest\n',
                            'flags': '--remove-env-vars=STALE_KEY',
                        },
                    }
                ]
            }
        },
    }
    write_yaml(workflow_file, workflow)
    manifest_path = tmp_path / 'runtime_env.yaml'
    write_yaml(
        manifest_path,
        {
            'schema_version': 1,
            'environments': {
                'dev': {
                    'gcp_project': 'based-hardware',
                    'runtime_gcp_project': 'based-hardware',
                    'region': 'us-central1',
                    'gke': {'backend-listen': {'values_file': str(values_file), 'env': {}}},
                    'cloud_run': {
                        'workflow_files': [str(workflow_file)],
                        'services': {},
                        'jobs': {
                            'notifications-job': {
                                'env': {'GOOGLE_CLOUD_PROJECT': {'value': 'based-hardware'}},
                                'forbidden_env': ['HOSTED_PUSHER_API_URL'],
                                'secrets': {
                                    'SERVICE_ACCOUNT_JSON': {
                                        'secret': 'SERVICE_ACCOUNT_JSON',
                                        'version': 'latest',
                                    }
                                },
                            }
                        },
                    },
                }
            },
        },
    )

    errors = validate_cloud_run_workflows_only(validator, env='dev', manifest_path=manifest_path)

    assert (
        validator.ValidationError(
            'cloud_run_workflow/notifications-job',
            'forbidden env HOSTED_PUSHER_API_URL must be listed in --remove-env-vars',
        )
        in errors
    )

    workflow['jobs'] = {
        'deploy': {
            'steps': [
                {
                    'uses': 'google-github-actions/deploy-cloudrun@v2',
                    'with': {
                        'job': '${{ env.SERVICE }}',
                        'env_vars': 'GOOGLE_CLOUD_PROJECT=based-hardware\n',
                        'secrets': 'SERVICE_ACCOUNT_JSON=SERVICE_ACCOUNT_JSON:latest\n',
                        'flags': '--remove-env-vars=STALE_KEY,HOSTED_PUSHER_API_URL',
                    },
                }
            ]
        }
    }
    write_yaml(workflow_file, workflow)

    errors = validate_cloud_run_workflows_only(validator, env='dev', manifest_path=manifest_path)

    assert not any('HOSTED_PUSHER_API_URL must be listed' in error.message for error in errors)


def test_parakeet_cloud_run_surface_requires_hosted_endpoint():
    validator = load_validator()
    env_config = {
        'gke': {},
        'cloud_run': {
            'services': {
                service: {
                    'env': {'HOSTED_PARAKEET_API_URL': {'value': 'http://parakeet.omiapi.com'}},
                    'secrets': {
                        'STT_PRERECORDED_MODEL': {
                            'secret': 'STT_PRERECORDED_MODEL',
                            'version': 'latest',
                        },
                        'DEEPGRAM_API_KEY': {'secret': 'DEEPGRAM_API_KEY', 'version': 'latest'},
                        'MODULATE_API_KEY': {'secret': 'MODULATE_API_KEY', 'version': 'latest'},
                    },
                }
                for service in ('backend', 'backend-sync', 'backend-integration')
            }
        },
    }
    del env_config['cloud_run']['services']['backend']['env']['HOSTED_PARAKEET_API_URL']

    for environment in ('dev', 'prod'):
        errors = validator._validate_prerecorded_stt_contract(environment, env_config)

        assert errors == [
            validator.ValidationError(
                f'{environment}/cloud_run/backend',
                'required Cloud Run service is missing non-empty HOSTED_PARAKEET_API_URL',
            )
        ]


def test_soniox_live_retirement_bindings_keep_recovery_gate_integration_only():
    manifest = _repo_manifest()
    for stage in ('dev', 'prod'):
        services = manifest['environments'][stage]['cloud_run']['services']
        holders = {name for name, service in services.items() if 'SONIOX_API_KEY' in service.get('secrets', {})}
        # Lead 2026-11-02 17:42Z: reuse the existing key and runtime identity for
        # live GPU retirement; the independent recovery gate remains integration-only.
        assert holders == (
            {'backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'} if stage == 'prod' else set()
        )
        assert services['backend-integration']['env']['BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED'][
            'value'
        ] == ('true' if stage == 'prod' else 'false')
        # Lead 5da7dc/ebc45a: only the prod recovery role runs independent language recovery.
        assert {
            name
            for name, service in services.items()
            if service.get('env', {}).get('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', {}).get('value')
            == 'true'
        } == ({'backend-integration'} if stage == 'prod' else set())


@pytest.mark.parametrize('binding', [None, {'value': ' '}, {'secret': 'SONIOX_API_KEY', 'version': 'latest'}])
@pytest.mark.parametrize('disabled', [False, True])
def test_recovery_host_requires_shared_soniox_contract(binding, disabled):
    validator = load_validator()
    env_map = {'BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE': {'value': 'https://synthetic-recovery'}}
    if disabled:
        env_map['BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED'] = {'value': 'false'}
    secrets = {} if binding is None else {'SONIOX_API_KEY': binding}
    services = {'synthetic-recovery': {'env': env_map, 'secrets': secrets}}
    errors = validator._validate_prerecorded_stt_contract('dev', {'cloud_run': {'services': services}})
    configured = binding is not None and 'secret' in binding
    assert errors == (
        []
        if disabled or configured
        else [
            validator.ValidationError(
                'dev/cloud_run/synthetic-recovery', 'independent held recovery requires non-empty SONIOX_API_KEY'
            )
        ]
    )


def test_dev_cloud_run_prerecorded_stt_services_require_both_bindings():
    validator = load_validator()
    env_config = {
        'cloud_run': {
            'services': {
                'backend': {'env': {}, 'secrets': {}},
                'backend-sync': {'env': {}, 'secrets': {}},
                'backend-integration': {'env': {}, 'secrets': {}},
            }
        }
    }

    errors = validator._validate_prerecorded_stt_contract('dev', env_config)

    assert len(errors) == 9
    assert {error.scope for error in errors} == {
        'dev/cloud_run/backend',
        'dev/cloud_run/backend-sync',
        'dev/cloud_run/backend-integration',
    }
    assert {error.message for error in errors} == {
        'required Cloud Run service is missing STT_PRERECORDED_MODEL',
        'required Cloud Run service is missing non-empty MODULATE_API_KEY',
        'required Cloud Run service is missing non-empty HOSTED_PARAKEET_API_URL',
    }


def test_retired_deepgram_model_requires_non_deepgram_defaults():
    validator = load_validator()
    env_config = {
        'gke': {
            'backend-listen': {
                'env': {
                    'STT_PRERECORDED_MODEL': {'value': 'dg-nova-3'},
                    'DEEPGRAM_API_KEY': {'secret': {'name': 'secret', 'key': 'DEEPGRAM_API_KEY'}},
                },
            }
        },
        'cloud_run': {'services': {}},
    }

    assert validator._validate_prerecorded_stt_contract('prod', env_config) == [
        validator.ValidationError(
            'prod/gke/backend-listen',
            'STT_PRERECORDED_MODEL requires non-empty HOSTED_PARAKEET_API_URL',
        ),
        validator.ValidationError(
            'prod/gke/backend-listen',
            'STT_PRERECORDED_MODEL requires non-empty MODULATE_API_KEY',
        ),
    ]


def test_deployment_stt_models_must_match_the_central_serving_policy():
    validator = load_validator()
    env_config = {
        'gke': {
            'backend-listen': {
                'env': {
                    'STT_PRERECORDED_MODEL': {'value': 'dg-nova-3'},
                    'STT_SERVICE_MODELS': {'value': 'modulate-velma-2'},
                },
            }
        },
        'cloud_run': {'services': {}},
    }

    assert validator._validate_stt_serving_model_policy('prod', env_config) == [
        validator.ValidationError(
            'prod/gke/backend-listen',
            "STT_PRERECORDED_MODEL must match stt_provider_policy: expected 'parakeet,modulate-velma-2', got 'dg-nova-3'",
        ),
    ]


def test_repo_prod_manifest_rejects_noncanonical_model_order_for_every_surface(tmp_path):
    validator = load_validator()
    manifest = copy.deepcopy(validator._load_yaml(ROOT / 'deploy/runtime_env.yaml'))
    prod = manifest['environments']['prod']
    changed_scopes = []
    for platform in ('gke', 'cloud_run'):
        services = (prod.get(platform) or {}).get('services', {}) if platform == 'cloud_run' else prod.get(platform, {})
        for service_name, service in services.items():
            for key in ('STT_SERVICE_MODELS', 'STT_PRERECORDED_MODEL'):
                entry = (service.get('env') or {}).get(key)
                if isinstance(entry, dict) and 'value' in entry:
                    entry['value'] = (
                        'parakeet,modulate-velma-2' if key == 'STT_SERVICE_MODELS' else 'modulate-velma-2,parakeet'
                    )
                    # Plain Parakeet is no longer admissible even on the listener;
                    # reviewed window aliases still have their separate policy.
                    changed_scopes.append((f'prod/{platform}/{service_name}', key))

    path = tmp_path / 'runtime_env.yaml'
    write_yaml(path, manifest)

    errors = validator.validate_runtime_env(env='prod', manifest_path=path)

    assert {
        (error.scope, error.message.split(' must match stt_provider_policy', 1)[0])
        for error in errors
        if 'must match stt_provider_policy' in error.message
    } == set(changed_scopes)


def test_repo_parakeet_admission_deploy_contract_is_explicit():
    validator = load_validator()
    for environment in ('dev', 'prod'):
        manifest = validator._load_yaml(ROOT / 'deploy/runtime_env.yaml')
        env_config = manifest['environments'][environment]
        assert validator.validate_parakeet_admission_contract(environment, env_config) == []


@pytest.mark.parametrize(
    ('key', 'value', 'message'),
    [
        ('PARAKEET_STREAM_CAPACITY', None, 'missing PARAKEET_STREAM_CAPACITY'),
        ('PARAKEET_STREAM_CAPACITY', '0', 'PARAKEET_STREAM_CAPACITY must be an integer >= 1'),
        (
            'PARAKEET_STREAM_ALLOCATION_PERCENT',
            '101',
            'PARAKEET_STREAM_ALLOCATION_PERCENT must be an integer from 0 through 100',
        ),
    ],
)
def test_parakeet_admission_deploy_contract_rejects_missing_or_invalid_values(key, value, message):
    validator = load_validator()
    manifest = validator._load_yaml(ROOT / 'deploy/runtime_env.yaml')
    env_config = copy.deepcopy(manifest['environments']['prod'])
    env = env_config['gke']['parakeet']['env']
    if value is None:
        env.pop(key)
    else:
        env[key]['value'] = value

    assert validator.validate_parakeet_admission_contract('prod', env_config) == [
        validator.ValidationError('prod/gke/parakeet', message)
    ]


def test_literal_modulate_model_requires_all_non_deepgram_fallback_bindings():
    validator = load_validator()
    env_config = {
        'gke': {
            'backend-listen': {
                'env': {
                    'STT_PRERECORDED_MODEL': {'value': 'modulate-velma-2'},
                    'DEEPGRAM_API_KEY': {'secret': {'name': 'secret', 'key': 'DEEPGRAM_API_KEY'}},
                },
            }
        },
        'cloud_run': {'services': {}},
    }

    assert validator._validate_prerecorded_stt_contract('prod', env_config) == [
        validator.ValidationError(
            'prod/gke/backend-listen',
            'STT_PRERECORDED_MODEL requires non-empty MODULATE_API_KEY',
        ),
        validator.ValidationError(
            'prod/gke/backend-listen',
            'STT_PRERECORDED_MODEL requires non-empty HOSTED_PARAKEET_API_URL',
        ),
    ]


def test_literal_model_configs_require_non_deepgram_fallback_bindings():
    validator = load_validator()
    cases = (
        ('parakeet', {'HOSTED_PARAKEET_API_URL': {'value': 'http://parakeet.local'}}),
        ('modulate-velma-2', {'MODULATE_API_KEY': {'secret': {'name': 'secret', 'key': 'MODULATE_API_KEY'}}}),
        ('unknown-model', {}),
    )

    for models, provider_env in cases:
        env_config = {
            'gke': {
                'backend-listen': {
                    'env': {
                        'STT_PRERECORDED_MODEL': {'value': models},
                        **provider_env,
                    },
                }
            },
            'cloud_run': {'services': {}},
        }

        errors = validator._validate_prerecorded_stt_contract('prod', env_config)
        assert all('DEEPGRAM_API_KEY' not in error.message for error in errors)
        assert errors


def test_full_validation_reports_missing_provider_binding_once():
    """Missing HOSTED_PARAKEET_API_URL must surface once per service, not fan out.

    Uses the pure STT contract helper with a tiny synthetic env so this stays under
    the fast-unit CPU budget (full-manifest validate_runtime_env is covered elsewhere).
    """
    validator = load_validator()
    env_config = {
        'gke': {},
        'cloud_run': {
            'services': {
                service: {
                    'env': {'HOSTED_PARAKEET_API_URL': {'value': 'http://parakeet.local'}},
                    'secrets': {
                        'STT_PRERECORDED_MODEL': {
                            'secret': 'STT_PRERECORDED_MODEL',
                            'version': 'latest',
                        },
                        'MODULATE_API_KEY': {'secret': 'MODULATE_API_KEY', 'version': 'latest'},
                    },
                }
                for service in ('backend', 'backend-sync', 'backend-integration')
            }
        },
    }
    del env_config['cloud_run']['services']['backend']['env']['HOSTED_PARAKEET_API_URL']

    errors = validator._validate_prerecorded_stt_contract('dev', env_config)
    matching = [
        error
        for error in errors
        if error.scope == 'dev/cloud_run/backend' and 'HOSTED_PARAKEET_API_URL' in error.message
    ]

    assert matching == [
        validator.ValidationError(
            'dev/cloud_run/backend',
            'required Cloud Run service is missing non-empty HOSTED_PARAKEET_API_URL',
        )
    ]
    assert len(errors) == 1


_MISSING_GATEWAY_CLOUD_RUN_STATE = '''
{
  "services": {
    "backend": {
      "flags": {"--network": "omi-dev-vpc-1", "--subnet": "omi-us-central1-dev-vpc-1-subnet-1", "--vpc-egress": "private-ranges-only"},
      "env": [
        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},
        {"name": "OMI_CUSTOMER_DATA_PROJECT", "value": "based-hardware"},
        {"name": "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID", "value": "omi-uc1"},
        {"name": "TRANSLATION_CACHE_TTL", "value": "86400"},
        {"name": "TRANSLATION_NEGATIVE_CACHE_TTL", "value": "21600"},
        {"name": "VAD_CACHE_TTL_SECONDS", "value": "86400"},
        {"name": "REVIEW_SURFACE_MODE", "value": "on"},
        {"name": "PREPAID_CODE_REDEEM", "value": "off"},
        {"name": "CONVERSATION_SMART_MERGE_FLATTEN_ENABLED", "value": "true"},
        {"name": "SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED", "value": "off"},
        {"name": "OMI_SHAPED_AGENT_MODE", "value": "on"},
        {"name": "FIREBASE_SIGNER_SERVICE_ACCOUNT", "value": "dev-auth-token-signer@based-hardware.iam.gserviceaccount.com"},
        {"name": "CONVERSATION_REPROCESS_RESULT_CONTRACT_ENABLED", "value": "false"},
        {"name": "PROMETHEUS_SIDECAR_PORT", "value": "9090"},
        {"name": "PUBLIC_SHARED_CONVERSATION_CHAT_MODE", "value": "gateway"},
        {"name": "OMI_LLM_CHAT_AGENT_ROUTE", "value": "gateway"},
        {"name": "MEMORY_TYPESENSE_COLLECTION", "value": "canonical_memory_atoms"},
        {"name": "SERVICE_ACCOUNT_JSON", "valueFrom": {"secretKeyRef": {"name": "SERVICE_ACCOUNT_JSON"}}},
        {"name": "ENCRYPTION_SECRET", "valueFrom": {"secretKeyRef": {"name": "ENCRYPTION_SECRET"}}},
        {"name": "METRICS_SECRET", "valueFrom": {"secretKeyRef": {"name": "METRICS_SECRET"}}},
        {"name": "LIFECYCLE_EMAIL_SIGNING_SECRET", "valueFrom": {"secretKeyRef": {"name": "LIFECYCLE_EMAIL_SIGNING_SECRET"}}},
        {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "valueFrom": {"secretKeyRef": {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN"}}},
      ]
    },
    "backend-sync": {
      "flags": {"--network": "omi-dev-vpc-1", "--subnet": "omi-us-central1-dev-vpc-1-subnet-1", "--vpc-egress": "private-ranges-only"},
      "env": [
        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},
        {"name": "OMI_CUSTOMER_DATA_PROJECT", "value": "based-hardware"},
        {"name": "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID", "value": "omi-uc1"},
        {"name": "TRANSLATION_CACHE_TTL", "value": "86400"},
        {"name": "TRANSLATION_NEGATIVE_CACHE_TTL", "value": "21600"},
        {"name": "VAD_CACHE_TTL_SECONDS", "value": "86400"},
        {"name": "CONVERSATION_SMART_MERGE_FLATTEN_ENABLED", "value": "true"},
        {"name": "SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED", "value": "off"},
        {"name": "OMI_SHAPED_AGENT_MODE", "value": "on"},
        {"name": "OMI_LLM_GATEWAY_URL", "value": "http://172.16.63.232"},
        {"name": "PUBLIC_SHARED_CONVERSATION_CHAT_MODE", "value": "gateway"},
        {"name": "OMI_LLM_CHAT_AGENT_ROUTE", "value": "gateway"},
        {"name": "MEMORY_TYPESENSE_COLLECTION", "value": "canonical_memory_atoms"},
        {"name": "SERVICE_ACCOUNT_JSON", "valueFrom": {"secretKeyRef": {"name": "SERVICE_ACCOUNT_JSON"}}},
        {"name": "ENCRYPTION_SECRET", "valueFrom": {"secretKeyRef": {"name": "ENCRYPTION_SECRET"}}},
        {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "valueFrom": {"secretKeyRef": {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN"}}}
      ]
    },
    "backend-integration": {
      "flags": {"--network": "omi-dev-vpc-1", "--subnet": "omi-us-central1-dev-vpc-1-subnet-1", "--vpc-egress": "private-ranges-only"},
      "env": [
        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},
        {"name": "OMI_CUSTOMER_DATA_PROJECT", "value": "based-hardware"},
        {"name": "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID", "value": "omi-uc1"},
        {"name": "TRANSLATION_CACHE_TTL", "value": "86400"},
        {"name": "TRANSLATION_NEGATIVE_CACHE_TTL", "value": "21600"},
        {"name": "CONVERSATION_SMART_MERGE_FLATTEN_ENABLED", "value": "true"},
        {"name": "SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED", "value": "off"},
        {"name": "OMI_SHAPED_AGENT_MODE", "value": "on"},
        {"name": "OMI_LLM_GATEWAY_URL", "value": "http://172.16.63.232"},
        {"name": "PUBLIC_SHARED_CONVERSATION_CHAT_MODE", "value": "gateway"},
        {"name": "OMI_LLM_CHAT_AGENT_ROUTE", "value": "gateway"},
        {"name": "MEMORY_TYPESENSE_COLLECTION", "value": "canonical_memory_atoms"},
        {"name": "SERVICE_ACCOUNT_JSON", "valueFrom": {"secretKeyRef": {"name": "SERVICE_ACCOUNT_JSON"}}},
        {"name": "ENCRYPTION_SECRET", "valueFrom": {"secretKeyRef": {"name": "ENCRYPTION_SECRET"}}},
        {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "valueFrom": {"secretKeyRef": {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN"}}}
      ]
    }
  }
}
'''


@pytest.fixture(scope='module')
def missing_gateway_cloud_run_state():
    # Normalize the complete synthetic revision once; the test still mutates
    # independent on-disk JSON snapshots and runs the full real validator.
    return with_cloud_run_oauth_secrets(_MISSING_GATEWAY_CLOUD_RUN_STATE)


@pytest.mark.parametrize(
    'missing',
    [
        None,
        'BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED',
        'BATCH_INPUT_EXPIRING_ENABLED',
        'BATCH_PROJECTION_OUTBOX',
        'BATCH_HELD_DEAD_LETTER_ENABLED',
        'SYNC_LINEAGE_LIVE_DEDUPE_ENABLED',
        'SYNC_WAL_AUDIO_COVERAGE_ENABLED',
    ],
)
def test_cloud_run_state_reports_missing_gateway_url(tmp_path, missing_gateway_cloud_run_state, missing):
    validator = load_validator()
    state = missing_gateway_cloud_run_state
    expected = {('cloud_run/backend', 'missing env OMI_LLM_GATEWAY_URL')}
    if missing is not None:
        marker = f'{{"name": "{missing}", "value": "true"}},\n        '
        assert marker in state
        state = state.replace(marker, '')
        expected.update(
            (f'cloud_run/{host}', f'missing env {missing}')
            for host in ('backend', 'backend-sync', 'backend-integration')
        )
    state_path = tmp_path / 'cloud_run_state.json'
    state_path.write_text(state, encoding='utf-8')
    errors = validator.validate_runtime_env(env='dev', cloud_run_state_path=state_path)
    assert len(errors) == len(expected)
    assert {(error.scope, error.message) for error in errors} == expected


def test_cloud_run_workflow_reports_missing_gateway_url(tmp_path):
    validator = load_validator()
    values_file = tmp_path / 'backend_listen.yaml'
    write_yaml(
        values_file,
        {
            'env': [
                {'name': 'OMI_LLM_GATEWAY_URL', 'value': 'http://gateway.local'},
            ]
        },
    )
    workflow_file = tmp_path / 'deploy.yml'
    write_yaml(
        workflow_file,
        {
            'env': {'SERVICE': 'backend'},
            'jobs': {
                'deploy': {
                    'steps': [
                        {
                            'uses': 'google-github-actions/deploy-cloudrun@v2',
                            'with': {
                                'service': '${{ env.SERVICE }}',
                                'env_vars': 'GOOGLE_CLOUD_PROJECT=${{ vars.RUNTIME_GCP_PROJECT_ID }}\n',
                            },
                        },
                        {
                            'uses': 'google-github-actions/deploy-cloudrun@v2',
                            'with': {
                                'job': 'x-connector-sync-job',
                                'env_vars': (
                                    'MEMORY_MODE=off\n'
                                    'MEMORY_ENABLED_USERS=\n'
                                    'MEMORY_V3_GET_ENABLED=false\n'
                                    'MEMORY_CANONICAL_CONSOLIDATION_ENABLED=true\n'
                                ),
                                'secrets': (
                                    'SERVICE_ACCOUNT_JSON=SERVICE_ACCOUNT_JSON:latest\n'
                                    'ENCRYPTION_SECRET=ENCRYPTION_SECRET:latest\n'
                                    'OPENAI_API_KEY=OPENAI_API_KEY:latest\n'
                                    'PINECONE_API_KEY=PINECONE_API_KEY:latest\n'
                                    'TYPESENSE_HOST=TYPESENSE_HOST:latest\n'
                                    'TYPESENSE_API_KEY=TYPESENSE_API_KEY:latest\n'
                                ),
                            },
                        },
                    ]
                }
            },
        },
    )
    manifest_path = tmp_path / 'runtime_env.yaml'
    write_yaml(
        manifest_path,
        {
            'schema_version': 1,
            'environments': {
                'dev': {
                    'gcp_project': 'based-hardware-dev',
                    'runtime_gcp_project': 'based-hardware',
                    'region': 'us-central1',
                    'gke': {
                        'backend-listen': {
                            'values_file': str(values_file),
                            'env': {
                                'OMI_LLM_GATEWAY_URL': {
                                    'value': 'http://gateway.local',
                                },
                            },
                        }
                    },
                    'cloud_run': {
                        'workflow_files': [str(workflow_file)],
                        'services': {
                            'backend': {
                                'env': {
                                    'GOOGLE_CLOUD_PROJECT': {'value': 'based-hardware'},
                                    'OMI_LLM_GATEWAY_URL': {'value': 'http://172.16.63.232'},
                                },
                                'secrets': {},
                            }
                        },
                        'jobs': {
                            'x-connector-sync-job': x_connector_sync_job_block(),
                        },
                    },
                }
            },
        },
    )

    errors = validate_cloud_run_workflows_only(validator, env='dev', manifest_path=manifest_path)

    assert any(error.message == 'missing env OMI_LLM_GATEWAY_URL' for error in errors)
    assert any(error.scope == 'cloud_run_workflow/backend' for error in errors)


def test_cloud_run_workflow_validation_uses_custom_manifest_for_runtime_env_outputs(tmp_path):
    validator = load_validator()
    values_file = tmp_path / 'backend_listen.yaml'
    write_yaml(
        values_file,
        {
            'env': [
                {'name': 'OMI_LLM_GATEWAY_URL', 'value': 'http://gateway.local'},
            ]
        },
    )
    workflow_file = tmp_path / 'deploy.yml'
    write_yaml(
        workflow_file,
        {
            'env': {'SERVICE': 'backend'},
            'jobs': {
                'deploy': {
                    'steps': [
                        {
                            'id': 'runtime-env',
                            'run': 'python3 backend/scripts/render_backend_runtime_env.py --env dev',
                        },
                        {
                            'uses': 'google-github-actions/deploy-cloudrun@v2',
                            'with': {
                                'service': '${{ env.SERVICE }}',
                                'flags': '${{ steps.runtime-env.outputs.cloud_run_flags }}',
                                'env_vars': '${{ steps.runtime-env.outputs.backend_env_vars }}',
                                'secrets': '${{ steps.runtime-env.outputs.backend_secrets }}',
                            },
                        },
                        {
                            'uses': 'google-github-actions/deploy-cloudrun@v2',
                            'with': {
                                'job': 'x-connector-sync-job',
                                'env_vars': '${{ steps.runtime-env.outputs.x_connector_sync_job_env_vars }}',
                                'secrets': '${{ steps.runtime-env.outputs.x_connector_sync_job_secrets }}',
                            },
                        },
                    ]
                }
            },
        },
    )
    manifest_path = tmp_path / 'runtime_env.yaml'
    write_yaml(
        manifest_path,
        {
            'schema_version': 1,
            'environments': {
                'dev': {
                    'gcp_project': 'based-hardware-dev',
                    'runtime_gcp_project': 'based-hardware',
                    'region': 'us-central1',
                    'gke': {
                        'backend-listen': {
                            'values_file': str(values_file),
                            'env': {
                                'OMI_LLM_GATEWAY_URL': {
                                    'value': 'http://gateway.local',
                                },
                            },
                        }
                    },
                    'cloud_run': {
                        'workflow_files': [str(workflow_file)],
                        'network': {
                            'flags': {
                                '--network': 'custom-network',
                                '--subnet': 'custom-subnet',
                                '--vpc-egress': 'private-ranges-only',
                            }
                        },
                        'services': {
                            'backend': {
                                'env': {
                                    'GOOGLE_CLOUD_PROJECT': {'value': 'based-hardware'},
                                    'OMI_ENV_STAGE': {'value': 'dev'},
                                    'TRANSLATION_CACHE_TTL': {'value': '86400'},
                                    'TRANSLATION_NEGATIVE_CACHE_TTL': {'value': '21600'},
                                    'OMI_LLM_GATEWAY_URL': {'value': 'http://custom-manifest-gateway'},
                                    'OMI_LLM_GATEWAY_FEATURE_MODE': {'value': 'gateway'},
                                    'PUBLIC_SHARED_CONVERSATION_CHAT_MODE': {'value': 'gateway'},
                                    'OMI_LLM_CHAT_AGENT_ROUTE': {'value': 'gateway'},
                                    'OMI_LLM_GATEWAY_ALLOW_DIRECT_MODEL_EXCEPTION': {'value': 'true'},
                                    'HOSTED_PARAKEET_API_URL': {'value': 'http://parakeet.omiapi.com'},
                                    'STT_PRERECORDED_MODEL': {'value': 'parakeet,modulate-velma-2'},
                                    'CUSTOM_MANIFEST_ONLY_MARKER': {'value': 'present'},
                                    'PROMETHEUS_SIDECAR_PORT': {'value': '9090'},
                                    'CONVERSATION_RELEVANCE_JEV_PERCENT': {'value': '0'},
                                },
                                'secrets': {
                                    **STANDARD_CLOUD_RUN_SECRETS,
                                    'METRICS_SECRET': {'secret': 'METRICS_SECRET', 'version': 'latest'},
                                    'LIFECYCLE_EMAIL_SIGNING_SECRET': {
                                        'secret': 'LIFECYCLE_EMAIL_SIGNING_SECRET',
                                        'version': 'latest',
                                    },
                                },
                            }
                        },
                        'jobs': {
                            'x-connector-sync-job': x_connector_sync_job_block(),
                        },
                    },
                }
            },
        },
    )

    errors = validate_cloud_run_workflows_only(validator, env='dev', manifest_path=manifest_path)

    assert errors == []

    validator = load_validator()
    state_path = tmp_path / 'cloud_run_state.json'
    state_path.write_text(
        with_cloud_run_oauth_secrets(
            '''
{
  "services": {
    "backend": {
      "flags": {"--network": "omi-dev-vpc-1", "--subnet": "omi-us-central1-dev-vpc-1-subnet-1", "--vpc-egress": "private-ranges-only"},
      "env": [
        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},
        {"name": "OMI_CUSTOMER_DATA_PROJECT", "value": "based-hardware"},
        {"name": "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID", "value": "omi-uc1"},
        {"name": "TRANSLATION_CACHE_TTL", "value": "86400"},
        {"name": "TRANSLATION_NEGATIVE_CACHE_TTL", "value": "21600"},
        {"name": "VAD_CACHE_TTL_SECONDS", "value": "86400"},
        {"name": "REVIEW_SURFACE_MODE", "value": "on"},
        {"name": "PREPAID_CODE_REDEEM", "value": "off"},
        {"name": "CONVERSATION_SMART_MERGE_FLATTEN_ENABLED", "value": "true"},
        {"name": "SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED", "value": "off"},
        {"name": "OMI_SHAPED_AGENT_MODE", "value": "on"},
        {"name": "FIREBASE_SIGNER_SERVICE_ACCOUNT", "value": "dev-auth-token-signer@based-hardware.iam.gserviceaccount.com"},
        {"name": "CONVERSATION_REPROCESS_RESULT_CONTRACT_ENABLED", "value": "false"},
        {"name": "PROMETHEUS_SIDECAR_PORT", "value": "9090"},
        {"name": "OMI_LLM_GATEWAY_URL", "value": "http://172.16.63.232"},
        {"name": "PUBLIC_SHARED_CONVERSATION_CHAT_MODE", "value": "gateway"},
        {"name": "OMI_LLM_CHAT_AGENT_ROUTE", "value": "gateway"},
        {"name": "MEMORY_TYPESENSE_COLLECTION", "value": "canonical_memory_atoms"},
        {"name": "SERVICE_ACCOUNT_JSON", "valueFrom": {"secretKeyRef": {"name": "SERVICE_ACCOUNT_JSON"}}},
        {"name": "ENCRYPTION_SECRET", "valueFrom": {"secretKeyRef": {"name": "ENCRYPTION_SECRET"}}},
        {"name": "METRICS_SECRET", "valueFrom": {"secretKeyRef": {"name": "METRICS_SECRET"}}},
        {"name": "LIFECYCLE_EMAIL_SIGNING_SECRET", "valueFrom": {"secretKeyRef": {"name": "LIFECYCLE_EMAIL_SIGNING_SECRET"}}},
        {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "valueFrom": {"secretKeyRef": {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN"}}},
      ]
    },
    "backend-sync": {
      "flags": {"--network": "omi-dev-vpc-1", "--subnet": "omi-us-central1-dev-vpc-1-subnet-1", "--vpc-egress": "private-ranges-only"},
      "env": [
        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},
        {"name": "OMI_CUSTOMER_DATA_PROJECT", "value": "based-hardware"},
        {"name": "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID", "value": "omi-uc1"},
        {"name": "TRANSLATION_CACHE_TTL", "value": "86400"},
        {"name": "TRANSLATION_NEGATIVE_CACHE_TTL", "value": "21600"},
        {"name": "VAD_CACHE_TTL_SECONDS", "value": "86400"},
        {"name": "CONVERSATION_SMART_MERGE_FLATTEN_ENABLED", "value": "true"},
        {"name": "SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED", "value": "off"},
        {"name": "OMI_SHAPED_AGENT_MODE", "value": "on"},
        {"name": "OMI_LLM_GATEWAY_URL", "value": "http://172.16.63.232"},
        {"name": "PUBLIC_SHARED_CONVERSATION_CHAT_MODE", "value": "gateway"},
        {"name": "OMI_LLM_CHAT_AGENT_ROUTE", "value": "gateway"},
        {"name": "MEMORY_TYPESENSE_COLLECTION", "value": "canonical_memory_atoms"},
        {"name": "SERVICE_ACCOUNT_JSON", "valueFrom": {"secretKeyRef": {"name": "SERVICE_ACCOUNT_JSON"}}},
        {"name": "ENCRYPTION_SECRET", "valueFrom": {"secretKeyRef": {"name": "ENCRYPTION_SECRET"}}},
        {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "valueFrom": {"secretKeyRef": {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN"}}}
      ]
    },
    "backend-integration": {
      "flags": {"--network": "omi-dev-vpc-1", "--subnet": "omi-us-central1-dev-vpc-1-subnet-1", "--vpc-egress": "private-ranges-only"},
      "env": [
        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},
        {"name": "OMI_CUSTOMER_DATA_PROJECT", "value": "based-hardware"},
        {"name": "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID", "value": "omi-uc1"},
        {"name": "TRANSLATION_CACHE_TTL", "value": "86400"},
        {"name": "TRANSLATION_NEGATIVE_CACHE_TTL", "value": "21600"},
        {"name": "CONVERSATION_SMART_MERGE_FLATTEN_ENABLED", "value": "true"},
        {"name": "SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED", "value": "off"},
        {"name": "OMI_SHAPED_AGENT_MODE", "value": "on"},
        {"name": "OMI_LLM_GATEWAY_URL", "value": "http://172.16.63.232"},
        {"name": "PUBLIC_SHARED_CONVERSATION_CHAT_MODE", "value": "gateway"},
        {"name": "OMI_LLM_CHAT_AGENT_ROUTE", "value": "gateway"},
        {"name": "MEMORY_TYPESENSE_COLLECTION", "value": "canonical_memory_atoms"},
        {"name": "SERVICE_ACCOUNT_JSON", "valueFrom": {"secretKeyRef": {"name": "SERVICE_ACCOUNT_JSON"}}},
        {"name": "ENCRYPTION_SECRET", "valueFrom": {"secretKeyRef": {"name": "ENCRYPTION_SECRET"}}},
        {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "valueFrom": {"secretKeyRef": {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN"}}}
      ]
    }
  }
}
''',
        ),
        encoding='utf-8',
    )

    errors = validator.validate_runtime_env(env='dev', cloud_run_state_path=state_path)

    assert errors == []


def test_cloud_run_state_rejects_old_secret_versions(tmp_path):
    validator = load_validator()
    state_path = tmp_path / 'cloud_run_state.json'
    state_path.write_text(
        with_cloud_run_oauth_secrets(
            '''
{
  "services": {
    "backend": {
      "flags": {"--network": "omi-dev-vpc-1", "--subnet": "omi-us-central1-dev-vpc-1-subnet-1", "--vpc-egress": "private-ranges-only"},
      "env": [
        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},
        {"name": "OMI_CUSTOMER_DATA_PROJECT", "value": "based-hardware"},
        {"name": "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID", "value": "omi-uc1"},
        {"name": "TRANSLATION_CACHE_TTL", "value": "86400"},
        {"name": "TRANSLATION_NEGATIVE_CACHE_TTL", "value": "21600"},
        {"name": "VAD_CACHE_TTL_SECONDS", "value": "86400"},
        {"name": "REVIEW_SURFACE_MODE", "value": "on"},
        {"name": "PREPAID_CODE_REDEEM", "value": "off"},
        {"name": "CONVERSATION_SMART_MERGE_FLATTEN_ENABLED", "value": "true"},
        {"name": "SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED", "value": "off"},
        {"name": "OMI_SHAPED_AGENT_MODE", "value": "on"},
        {"name": "FIREBASE_SIGNER_SERVICE_ACCOUNT", "value": "dev-auth-token-signer@based-hardware.iam.gserviceaccount.com"},
        {"name": "CONVERSATION_REPROCESS_RESULT_CONTRACT_ENABLED", "value": "false"},
        {"name": "PROMETHEUS_SIDECAR_PORT", "value": "9090"},
        {"name": "OMI_LLM_GATEWAY_URL", "value": "http://172.16.63.232"},
        {"name": "OMI_LLM_CHAT_AGENT_ROUTE", "value": "gateway"},
        {"name": "MEMORY_TYPESENSE_COLLECTION", "value": "canonical_memory_atoms"},
        {"name": "POSTHOG_PROJECT_API_KEY", "valueFrom": {"secretKeyRef": {"name": "POSTHOG_PROJECT_API_KEY", "key": "1"}}},
        {"name": "ENCRYPTION_SECRET", "valueFrom": {"secretKeyRef": {"name": "ENCRYPTION_SECRET", "key": "latest"}}},
        {"name": "METRICS_SECRET", "valueFrom": {"secretKeyRef": {"name": "METRICS_SECRET"}}},
        {"name": "LIFECYCLE_EMAIL_SIGNING_SECRET", "valueFrom": {"secretKeyRef": {"name": "LIFECYCLE_EMAIL_SIGNING_SECRET"}}},
        {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "valueFrom": {"secretKeyRef": {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "key": "latest"}}},
      ]
    },
    "backend-sync": {
      "flags": {"--network": "omi-dev-vpc-1", "--subnet": "omi-us-central1-dev-vpc-1-subnet-1", "--vpc-egress": "private-ranges-only"},
      "env": [
        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},
        {"name": "OMI_CUSTOMER_DATA_PROJECT", "value": "based-hardware"},
        {"name": "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID", "value": "omi-uc1"},
        {"name": "TRANSLATION_CACHE_TTL", "value": "86400"},
        {"name": "TRANSLATION_NEGATIVE_CACHE_TTL", "value": "21600"},
        {"name": "VAD_CACHE_TTL_SECONDS", "value": "86400"},
        {"name": "CONVERSATION_SMART_MERGE_FLATTEN_ENABLED", "value": "true"},
        {"name": "SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED", "value": "off"},
        {"name": "OMI_SHAPED_AGENT_MODE", "value": "on"},
        {"name": "OMI_LLM_GATEWAY_URL", "value": "http://172.16.63.232"},
        {"name": "OMI_LLM_CHAT_AGENT_ROUTE", "value": "gateway"},
        {"name": "MEMORY_TYPESENSE_COLLECTION", "value": "canonical_memory_atoms"},
        {"name": "POSTHOG_PROJECT_API_KEY", "valueFrom": {"secretKeyRef": {"name": "POSTHOG_PROJECT_API_KEY", "key": "latest"}}},
        {"name": "ENCRYPTION_SECRET", "valueFrom": {"secretKeyRef": {"name": "ENCRYPTION_SECRET", "key": "latest"}}},
        {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "valueFrom": {"secretKeyRef": {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "key": "latest"}}}
      ]
    },
    "backend-integration": {
      "flags": {"--network": "omi-dev-vpc-1", "--subnet": "omi-us-central1-dev-vpc-1-subnet-1", "--vpc-egress": "private-ranges-only"},
      "env": [
        {"name": "GOOGLE_CLOUD_PROJECT", "value": "based-hardware"},
        {"name": "OMI_CUSTOMER_DATA_PROJECT", "value": "based-hardware"},
        {"name": "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID", "value": "omi-uc1"},
        {"name": "TRANSLATION_CACHE_TTL", "value": "86400"},
        {"name": "TRANSLATION_NEGATIVE_CACHE_TTL", "value": "21600"},
        {"name": "CONVERSATION_SMART_MERGE_FLATTEN_ENABLED", "value": "true"},
        {"name": "SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED", "value": "off"},
        {"name": "OMI_SHAPED_AGENT_MODE", "value": "on"},
        {"name": "OMI_LLM_GATEWAY_URL", "value": "http://172.16.63.232"},
        {"name": "OMI_LLM_CHAT_AGENT_ROUTE", "value": "gateway"},
        {"name": "MEMORY_TYPESENSE_COLLECTION", "value": "canonical_memory_atoms"},
        {"name": "POSTHOG_PROJECT_API_KEY", "valueFrom": {"secretKeyRef": {"name": "POSTHOG_PROJECT_API_KEY", "key": "latest"}}},
        {"name": "ENCRYPTION_SECRET", "valueFrom": {"secretKeyRef": {"name": "ENCRYPTION_SECRET", "key": "latest"}}},
        {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "valueFrom": {"secretKeyRef": {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "key": "latest"}}}
      ]
    }
  }
}
''',
        ),
        encoding='utf-8',
    )

    errors = validator.validate_runtime_env(env='dev', cloud_run_state_path=state_path)

    assert len(errors) == 1
    assert errors[0].scope == 'cloud_run/backend'
    assert errors[0].message == (
        "secret binding POSTHOG_PROJECT_API_KEY mismatch: "
        "expected {'secret': 'POSTHOG_PROJECT_API_KEY', 'version': 'latest'}"
    )


def test_provisional_prod_endpoint_requires_presence_but_not_exact_value(tmp_path):
    validator = load_validator()
    values_file = tmp_path / 'prod_backend_listen.yaml'
    write_yaml(
        values_file,
        {
            'env': [
                {
                    'name': 'OMI_LLM_GATEWAY_URL',
                    'value': 'http://prod-omi-llm-gateway.prod-omi-backend.svc.cluster.local:8080',
                },
                {
                    'name': 'OMI_LLM_GATEWAY_SERVICE_TOKEN',
                    'valueFrom': {
                        'secretKeyRef': {
                            'name': 'prod-omi-backend-secrets',
                            'key': 'OMI_LLM_GATEWAY_SERVICE_TOKEN',
                        }
                    },
                },
            ]
        },
    )
    manifest_path = tmp_path / 'runtime_env.yaml'
    write_yaml(
        manifest_path,
        {
            'schema_version': 1,
            'environments': {
                'prod': {
                    'gcp_project': 'based-hardware',
                    'region': 'us-central1',
                    'gke': {
                        'backend-listen': {
                            'values_file': str(values_file),
                            'env': {
                                'OMI_LLM_GATEWAY_URL': {
                                    'value': 'http://prod-omi-llm-gateway.prod-omi-backend.svc.cluster.local:8080'
                                },
                                'OMI_LLM_GATEWAY_SERVICE_TOKEN': {
                                    'secret': {
                                        'name': 'prod-omi-backend-secrets',
                                        'key': 'OMI_LLM_GATEWAY_SERVICE_TOKEN',
                                    }
                                },
                            },
                        }
                    },
                    'cloud_run': {
                        'services': {
                            'backend': {
                                'env': {
                                    'OMI_LLM_GATEWAY_URL': {
                                        'value': 'TBD_STABLE_PRIVATE_ENDPOINT',
                                        'provisional': True,
                                    },
                                    'HOSTED_PARAKEET_API_URL': {'value': 'http://parakeet.omi.me'},
                                },
                                'secrets': {
                                    'OMI_LLM_GATEWAY_SERVICE_TOKEN': {
                                        'secret': 'OMI_LLM_GATEWAY_SERVICE_TOKEN',
                                        'version': 'latest',
                                    },
                                    'STT_PRERECORDED_MODEL': {
                                        'secret': 'STT_PRERECORDED_MODEL',
                                        'version': 'latest',
                                    },
                                    'DEEPGRAM_API_KEY': {'secret': 'DEEPGRAM_API_KEY', 'version': 'latest'},
                                    'MODULATE_API_KEY': {'secret': 'MODULATE_API_KEY', 'version': 'latest'},
                                },
                            }
                        },
                        'jobs': {
                            'x-connector-sync-job': x_connector_sync_job_block(),
                        },
                    },
                }
            },
        },
    )
    state_path = tmp_path / 'cloud_run_state.json'
    state_path.write_text(
        '''
{
  "services": {
    "backend": {
        "env": [
          {"name": "OMI_LLM_GATEWAY_URL", "value": "http://stable-private-endpoint"},
          {"name": "BUCKET_TEMPORAL_SYNC_LOCAL", "value": "syncing-local"},
          {"name": "HOSTED_PARAKEET_API_URL", "value": "http://parakeet.omi.me"},
          {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN", "valueFrom": {"secretKeyRef": {"name": "OMI_LLM_GATEWAY_SERVICE_TOKEN"}}},
          {"name": "STT_PRERECORDED_MODEL", "valueFrom": {"secretKeyRef": {"name": "STT_PRERECORDED_MODEL"}}},
          {"name": "DEEPGRAM_API_KEY", "valueFrom": {"secretKeyRef": {"name": "DEEPGRAM_API_KEY"}}},
          {"name": "MODULATE_API_KEY", "valueFrom": {"secretKeyRef": {"name": "MODULATE_API_KEY"}}}
      ]
    }
  }
}
''',
        encoding='utf-8',
    )

    manifest = validator._load_yaml(manifest_path)
    errors = validator._validate_cloud_run(
        validator._get_env_config(manifest, 'prod'),
        validator._load_json(state_path),
        strict_provisional=False,
    )

    assert errors == []


def test_provisional_cloud_run_env_missing_is_allowed():
    validator = load_validator()
    errors = validator._validate_env_entries(
        scope='cloud_run/backend',
        expected={
            'OMI_LLM_GATEWAY_URL': {
                'env_var': 'OMI_LLM_GATEWAY_URL',
                'provisional': True,
            },
            'MEMORY_MODE': {'value': 'canonical'},
        },
        actual={'MEMORY_MODE': {'name': 'MEMORY_MODE', 'value': 'canonical'}},
        strict_provisional=False,
    )

    assert errors == []


def test_empty_literal_env_matches_cloud_run_entry_without_value():
    validator = load_validator()
    errors = validator._validate_env_entries(
        scope='cloud_run/backend',
        expected={'MEMORY_ENABLED_USERS': {'value': ''}},
        actual={'MEMORY_ENABLED_USERS': {'name': 'MEMORY_ENABLED_USERS'}},
        strict_provisional=False,
    )

    assert errors == []


def test_non_empty_literal_env_still_rejects_cloud_run_entry_without_value():
    validator = load_validator()
    errors = validator._validate_env_entries(
        scope='cloud_run/backend',
        expected={'MEMORY_MODE': {'value': 'off'}},
        actual={'MEMORY_MODE': {'name': 'MEMORY_MODE'}},
        strict_provisional=False,
    )

    assert len(errors) == 1
    assert errors[0].message == "env MEMORY_MODE value mismatch: expected 'off'"


def test_backend_listen_chart_only_workflow_preserves_runtime_project(tmp_path):
    import subprocess

    workflow_path = ROOT.parent / '.github/workflows/gcp_backend_listen_helm.yml'
    workflow_text = workflow_path.read_text(encoding='utf-8')
    workflow = yaml.safe_load(workflow_text)
    steps = {s['name']: s for s in workflow['jobs']['helm-upgrade']['steps']}
    dry_run = steps['Helm diff (dry run)']['run']
    upgrade = steps['Upgrade backend-listen Helm chart']['run']
    assert dry_run.count('--runtime-project "${{ vars.RUNTIME_GCP_PROJECT_ID }}"') == 1
    assert 'DRY_RUN=("${DEPLOY_ARGV[@]}" --dry-run=client)' in dry_run
    assert 'mapfile -t DEPLOY_ARGV < "$RUNNER_TEMP/listen-deploy.argv"' in upgrade
    assert '"${DEPLOY_ARGV[@]}"' in upgrade
    # Exercise the actual shared builder with distinct control/runtime projects;
    # matching two old literal strings would miss a swapped or dropped binding.
    argv_file = tmp_path / 'listen.argv'
    subprocess.run(
        [
            sys.executable,
            str(ROOT.parent / '.github/scripts/listen_helm_argv.py'),
            'argv',
            '--output',
            str(argv_file),
            '--image-tag',
            'abcdef1',
            '--environment',
            'prod',
            '--project',
            'infra-control',
            '--runtime-project',
            'based-hardware',
        ],
        check=True,
        capture_output=True,
        timeout=10,
    )
    argv = argv_file.read_text().splitlines()
    assert 'gcpProjectId=infra-control' in argv
    assert 'runtimeGcpProjectId=based-hardware' in argv
    assert 'runtimeGcpProjectId=infra-control' not in argv


def test_repo_rendered_cloud_run_artifact_matches_manifest(tmp_path, monkeypatch):
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    for env in ('dev', 'prod'):
        state_path = tmp_path / f'{env}-cloud-run-state.json'
        state_path.write_text(
            json.dumps(render_cloud_run_state(validator._get_env_config(manifest, env), monkeypatch)),
            encoding='utf-8',
        )
        assert validator.validate_runtime_env(env=env, cloud_run_state_path=state_path) == []


# Every service that deploys the backend image (`uvicorn main:app`) runs the
# stale-processing reconciliation scheduler registered in main.py startup, so it
# reads LISTEN_FINALIZATION_ORPHAN_STALE_SECONDS. A scheduler surface that omits
# it silently falls back to the code default, breaking the source-controlled
# reliability contract. When a new main.py surface is added, extend this list.
_MAIN_APP_SCHEDULER_SURFACES: dict[str, list[tuple[str, str]]] = {
    'dev': [
        ('gke', 'backend-listen'),
        ('cloud_run', 'backend'),
        ('cloud_run', 'backend-sync'),
        ('cloud_run', 'backend-sync-backfill'),
        ('cloud_run', 'backend-integration'),
    ],
    'prod': [
        ('gke', 'backend-listen'),
        ('cloud_run', 'backend'),
        ('cloud_run', 'backend-sync'),
        ('cloud_run', 'backend-sync-backfill'),
        ('cloud_run', 'backend-integration'),
    ],
}


def _scheduler_surface_env_block(env_config: dict, section: str, service: str) -> dict:
    if section == 'gke':
        return ((env_config.get('gke') or {}).get(service) or {}).get('env') or {}
    services = (env_config.get('cloud_run') or {}).get('services') or {}
    return (services.get(service) or {}).get('env') or {}


@pytest.mark.parametrize('env', ['dev', 'prod'])
def test_scheduler_runtime_surfaces_declare_orphan_stale_setting(env):
    validator = load_validator()
    manifest = validator._load_yaml(ROOT / 'deploy/runtime_env.yaml')
    env_config = manifest['environments'][env]
    for section, service in _MAIN_APP_SCHEDULER_SURFACES[env]:
        env_block = _scheduler_surface_env_block(env_config, section, service)
        entry = env_block.get('LISTEN_FINALIZATION_ORPHAN_STALE_SECONDS')
        assert entry is not None, (
            f'{env}/{section}/{service} runs the stale-processing scheduler but '
            f'omits LISTEN_FINALIZATION_ORPHAN_STALE_SECONDS'
        )
        assert (
            entry.get('category') == 'reliability'
        ), f'{env}/{section}/{service} must classify the recovery setting as reliability'


def test_parakeet_selected_without_endpoint_is_rejected_for_rendered_cloud_run_state(tmp_path, monkeypatch):
    validator = load_validator()
    manifest = copy.deepcopy(validator._load_yaml(ROOT / 'deploy/runtime_env.yaml'))
    services = manifest['environments']['dev']['cloud_run']['services']
    required_dev_services = {'backend', 'backend-sync', 'backend-integration'}
    affected_services: list[str] = []
    for service_name, service in services.items():
        env = service.setdefault('env', {})
        secrets = service.get('secrets') or {}
        has_prerecorded_binding = (
            'HOSTED_PARAKEET_API_URL' in env or 'STT_PRERECORDED_MODEL' in env or 'STT_PRERECORDED_MODEL' in secrets
        )
        if not has_prerecorded_binding:
            continue
        affected_services.append(service_name)
        env.pop('HOSTED_PARAKEET_API_URL', None)

    manifest_path = tmp_path / 'runtime_env.yaml'
    write_yaml(manifest_path, manifest)
    state_path = tmp_path / 'cloud-run-state.json'
    state_path.write_text(
        json.dumps(render_cloud_run_state(manifest['environments']['dev'], monkeypatch)),
        encoding='utf-8',
    )

    errors = validator.validate_runtime_env(
        env='dev',
        manifest_path=manifest_path,
        cloud_run_state_path=state_path,
    )

    missing_endpoint_messages = {
        'required Cloud Run service is missing non-empty HOSTED_PARAKEET_API_URL',
        'STT_PRERECORDED_MODEL requires non-empty HOSTED_PARAKEET_API_URL',
    }
    assert {(error.scope, error.message) for error in errors if error.message in missing_endpoint_messages} == {
        (
            f'dev/cloud_run/{service_name}',
            (
                'required Cloud Run service is missing non-empty HOSTED_PARAKEET_API_URL'
                if service_name in required_dev_services
                else 'STT_PRERECORDED_MODEL requires non-empty HOSTED_PARAKEET_API_URL'
            ),
        )
        for service_name in affected_services
    }


def test_prod_cloud_run_secret_bindings_exclude_stale_optional_secrets():
    validator = load_validator()
    manifest = validator._load_yaml(ROOT / 'deploy/runtime_env.yaml')
    prod_services = manifest['environments']['prod']['cloud_run']['services']
    stale_secrets = {'SERVICE_ACCOUNT_JSON', 'POSTHOG_PROJECT_API_KEY', 'PROACTIVITY_REDIS_PASSWORD'}

    for service_name, service_config in prod_services.items():
        secret_names = set((service_config.get('secrets') or {}).keys())
        assert stale_secrets.isdisjoint(secret_names), f'{service_name} introduces an unnecessary runtime secret mount'


def test_memory_job_retirement_passes_for_repo_manifest():
    validator = load_validator()
    assert validator.validate_runtime_env(env='dev') == []
    assert validator.validate_runtime_env(env='prod') == []


@pytest.mark.parametrize('env', ['dev', 'prod'])
def test_desktop_backend_compose_requires_vertex_pt_env(env):
    validator = load_validator()
    errors = validator.validate_runtime_env(env=env)
    assert errors == []
    manifest = validator._load_yaml(ROOT / 'deploy/runtime_env.yaml')
    desktop_env = manifest['environments'][env]['desktop_backend']['env']
    expected_project = 'based-hardware' if env == 'prod' else 'based-hardware-dev'
    assert desktop_env['USE_VERTEX_AI']['value'] == 'true'
    assert desktop_env['GOOGLE_CLOUD_PROJECT']['value'] == expected_project
    assert desktop_env['GCP_LOCATION']['value'] == 'us-central1'
    assert desktop_env['PROMETHEUS_SIDECAR_PORT']['value'] == '9090'
    desktop_secrets = manifest['environments'][env]['desktop_backend']['secrets']
    assert desktop_secrets['METRICS_SECRET'] == {'secret': 'METRICS_SECRET', 'version': 'latest'}
    assert desktop_secrets['POSTHOG_PROJECT_API_KEY'] == {
        'secret': 'POSTHOG_PROJECT_API_KEY',
        'version': 'latest',
    }
    backend = manifest['environments'][env]['cloud_run']['services']['backend']
    assert backend['env']['PROMETHEUS_SIDECAR_PORT']['value'] == '9090'
    assert backend['secrets']['METRICS_SECRET'] == {'secret': 'METRICS_SECRET', 'version': 'latest'}


def test_desktop_backend_vertex_pt_omission_fails_loud(tmp_path):
    validator = load_validator()
    manifest = copy.deepcopy(validator._load_yaml(ROOT / 'deploy/runtime_env.yaml'))
    del manifest['environments']['prod']['desktop_backend']
    path = tmp_path / 'runtime_env.yaml'
    write_yaml(path, manifest)

    errors = validator.validate_runtime_env(env='prod', manifest_path=path)
    messages = [error.message for error in errors if error.scope == 'prod/desktop_backend']
    assert messages
    assert any('Vertex PT: 5 GSU gemini-2.5-flash us-central1, expires ~2027-05-28' in message for message in messages)


def test_memory_maintenance_contract_rejects_retired_promotion_envs_when_new_contract_is_present():
    validator = load_validator()
    retired = {
        'MEMORY_CANONICAL_PROMOTION_CRON_ENABLED',
        'MEMORY_CANONICAL_PROMOTION_CRON_INTERVAL_HOURS',
        'MEMORY_CANONICAL_PROMOTION_FAST_TRACK_ENABLED',
    }
    env_config = {
        'cloud_run': {
            'jobs': {
                'x-connector-sync-job': {
                    'env': {name: {'value': 'true', 'category': 'memory_rollout'} for name in retired}
                }
            }
        }
    }

    errors = validator.validate_retired_memory_manifest('dev', env_config)

    actual = {(error.scope, error.message) for error in errors}
    expected = {
        (
            'dev/cloud_run/jobs/x-connector-sync-job',
            f'retired canonical memory env {name} is forbidden; use the minimal maintenance contract',
        )
        for name in retired
    }
    assert expected <= actual


def test_live_cloud_run_state_rejects_retired_promotion_env():
    validator = load_validator()
    env_config = {
        'cloud_run': {
            'network': {'flags': {}},
            'services': {'backend': {'env': {}, 'secrets': {}}},
        }
    }
    cloud_run_state = {
        'services': {
            'backend': {
                'env': [{'name': 'MEMORY_CANONICAL_PROMOTION_FAST_TRACK_ENABLED', 'value': 'true'}],
                'flags': {},
            }
        }
    }

    errors = validator._validate_cloud_run(env_config, cloud_run_state, strict_provisional=False)

    assert (
        validator.ValidationError(
            'cloud_run/backend',
            'retired canonical memory env MEMORY_CANONICAL_PROMOTION_FAST_TRACK_ENABLED is forbidden; '
            'use the minimal maintenance contract',
        )
        in errors
    )


def test_memory_maintenance_job_contract_rejects_notifications_job_maintenance_config(tmp_path):
    validator = load_validator()
    manifest = validator._load_yaml(ROOT / 'deploy/runtime_env.yaml')
    notifications_job = manifest['environments']['dev']['cloud_run']['jobs']['notifications-job']
    forbidden_env = {
        'MEMORY_ENABLED',
        'MEMORY_MODE',
        'MEMORY_V3_GET_ENABLED',
        'MEMORY_CANONICAL_MAINTENANCE_ENABLED',
        'MEMORY_CANONICAL_MAINTENANCE_FLEX',
        'MEMORY_CANONICAL_CONSOLIDATION_ENABLED',
        'MEMORY_TYPESENSE_COLLECTION',
        'TYPESENSE_HOST',
        'TYPESENSE_HOST_PORT',
        'TYPESENSE_API_KEY',
    }
    forbidden_secrets = {'TYPESENSE_HOST', 'TYPESENSE_API_KEY'}
    notifications_job['env'].update({name: {'value': 'true', 'category': 'memory_rollout'} for name in forbidden_env})
    notifications_job['secrets'].update({name: {'secret': name, 'version': 'latest'} for name in forbidden_secrets})

    path = tmp_path / 'runtime_env.yaml'
    write_yaml(path, manifest)
    errors = validator.validate_runtime_env(env='dev', manifest_path=path)

    actual = {(error.scope, error.message) for error in errors}
    expected = {
        ('dev/cloud_run/jobs/notifications-job', f'env {name} belongs to the retired memory job')
        for name in forbidden_env
    }
    expected.update(
        {
            ('dev/cloud_run/jobs/notifications-job', f'secret {name} belongs to the retired memory job')
            for name in forbidden_secrets
        }
    )
    assert expected <= actual


def test_memory_job_retirement_rejects_reintroduced_job(tmp_path):
    validator = load_validator()
    manifest = validator._load_yaml(ROOT / 'deploy/runtime_env.yaml')
    manifest['environments']['dev']['cloud_run']['jobs']['memory-maintenance-job'] = {'env': {}, 'secrets': {}}
    path = tmp_path / 'runtime_env.yaml'
    write_yaml(path, manifest)
    errors = validator.validate_runtime_env(env='dev', manifest_path=path)
    assert any('memory-maintenance-job is retired; remove its manifest block' in error.message for error in errors)


def test_memory_job_retirement_rejects_retired_cron_env_on_request_path(tmp_path):
    validator = load_validator()
    manifest = validator._load_yaml(ROOT / 'deploy/runtime_env.yaml')
    backend_env = manifest['environments']['dev']['cloud_run']['services']['backend']['env']
    backend_env['MEMORY_CANONICAL_MAINTENANCE_ENABLED'] = {'value': 'true', 'category': 'memory_rollout'}
    path = tmp_path / 'runtime_env.yaml'
    write_yaml(path, manifest)
    errors = validator.validate_runtime_env(env='dev', manifest_path=path)
    assert (
        validator.ValidationError(
            'cloud_run/backend',
            'retired memory env MEMORY_CANONICAL_MAINTENANCE_ENABLED must be absent',
        )
        in errors
    )


@pytest.mark.parametrize(
    'retired_name',
    ('MEMORY_CANONICAL_CONSOLIDATION_ENABLED', 'MEMORY_CANONICAL_MAINTENANCE_FLEX'),
)
def test_memory_job_retirement_rejects_retired_maintenance_controls_on_request_path(tmp_path, retired_name):
    validator = load_validator()
    manifest = validator._load_yaml(ROOT / 'deploy/runtime_env.yaml')
    backend_env = manifest['environments']['dev']['cloud_run']['services']['backend']['env']
    backend_env[retired_name] = {'value': 'true', 'category': 'memory_rollout'}
    path = tmp_path / 'runtime_env.yaml'
    write_yaml(path, manifest)
    errors = validator.validate_runtime_env(env='dev', manifest_path=path)
    assert (
        validator.ValidationError(
            'cloud_run/backend',
            f'retired memory env {retired_name} must be absent',
        )
        in errors
    )


def test_memory_job_retirement_rejects_captured_after_window(tmp_path):
    validator = load_validator()
    manifest = validator._load_yaml(ROOT / 'deploy/runtime_env.yaml')
    backend_env = manifest['environments']['prod']['cloud_run']['services']['backend']['env']
    backend_env['MEMORY_MAINTENANCE_CAPTURED_AFTER'] = {'value': '2026-10-26T00:00:00Z', 'category': 'memory_rollout'}
    path = tmp_path / 'runtime_env.yaml'
    write_yaml(path, manifest)
    errors = validator.validate_runtime_env(env='prod', manifest_path=path)
    assert any(
        'retired memory env MEMORY_MAINTENANCE_CAPTURED_AFTER must be absent' in error.message for error in errors
    )


def test_runtime_manifest_rejects_retired_per_user_memory_inventory(tmp_path):
    validator = load_validator()
    manifest = validator._load_yaml(ROOT / 'deploy/runtime_env.yaml')
    backend_env = manifest['environments']['dev']['cloud_run']['services']['backend']['env']
    backend_env['MEMORY_ENABLED_USERS'] = {'value': 'synthetic-surface-user', 'category': 'memory_rollout'}
    path = tmp_path / 'runtime_env.yaml'
    write_yaml(path, manifest)
    errors = validator.validate_runtime_env(env='dev', manifest_path=path)
    assert any('universal memory has no per-user runtime inventory' in error.message for error in errors)


def test_x_connector_sync_job_workflow_is_listed_and_targets_job():
    workflow = ROOT.parent / '.github/workflows/gcp_x_connector_sync_job.yml'
    text = workflow.read_text(encoding='utf-8')
    assert 'SERVICE: x-connector-sync-job' in text
    assert 'SCHEDULER_JOB: x-connector-sync-6h' in text
    assert 'Dockerfile.x_connector_sync_job' in text
    deploy = next(
        step
        for step in yaml.safe_load(text)['jobs']['deploy']['steps']
        if step.get('uses', '').startswith('google-github-actions/deploy-cloudrun@')
    )
    assert deploy['with']['secrets_update_strategy'] == 'overwrite'
    assert "id-token: 'write'" in text
    assert 'verify-llm-gateway-serving' in text
    assert (
        'flags: ${{ steps.runtime-env.outputs.cloud_run_flags }} '
        '${{ steps.runtime-env.outputs.x_connector_sync_job_flags }}'
    ) in text
    manifest = _repo_manifest()
    for env_name in ('dev', 'prod'):
        assert (
            '.github/workflows/gcp_x_connector_sync_job.yml'
            in manifest['environments'][env_name]['cloud_run']['workflow_files']
        )
        assert 'x-connector-sync-job' in manifest['environments'][env_name]['cloud_run']['jobs']
        notifications = manifest['environments'][env_name]['cloud_run']['jobs']['notifications-job']
        x_sync = manifest['environments'][env_name]['cloud_run']['jobs']['x-connector-sync-job']
        assert 'X_OAUTH_CLIENT_SECRET' not in notifications.get('secrets', {})
        assert 'RAPID_API_KEY' not in notifications.get('secrets', {})
        assert 'X_OAUTH_CLIENT_ID' not in notifications.get('env', {})
        assert 'X_OAUTH_REDIRECT_URI' not in notifications.get('env', {})
        assert 'RAPID_API_HOST' not in notifications.get('env', {})
        for credential in ('SERVICE_ACCOUNT_JSON', 'GOOGLE_APPLICATION_CREDENTIALS'):
            assert credential not in x_sync.get('secrets', {})
            assert credential not in x_sync.get('env', {})
        assert 'X_OAUTH_CLIENT_SECRET' in x_sync.get('secrets', {})
        assert 'RAPID_API_KEY' in x_sync.get('secrets', {})
        assert 'OMI_LLM_GATEWAY_SERVICE_TOKEN' in x_sync.get('secrets', {})
        assert 'X_OAUTH_CLIENT_ID' in x_sync.get('env', {})
        assert 'X_OAUTH_REDIRECT_URI' in x_sync.get('env', {})
        assert 'RAPID_API_HOST' in x_sync.get('env', {})
        assert (
            x_sync.get('flags', {}).get('--service-account')
            == {
                'dev': 'dev-backend-runtime@based-hardware-dev.iam.gserviceaccount.com',
                'prod': 'backend-runtime@based-hardware.iam.gserviceaccount.com',
            }[env_name]
        )
        assert x_sync.get('env', {}).get('OMI_BACKGROUND_FLEX_CAPABLE', {}).get('value') == 'true'
        assert x_sync.get('env', {}).get('OMI_LLM_GATEWAY_URL', {}).get('env_var') == 'OMI_LLM_GATEWAY_URL'


def test_sync_backfill_co_deploy_is_required_per_workflow(tmp_path):
    validator = load_validator()
    values_file = tmp_path / 'backend_listen.yaml'
    write_yaml(values_file, {'env': [{'name': 'OMI_LLM_GATEWAY_URL', 'value': 'http://gateway.local'}]})
    incomplete = tmp_path / 'incomplete.yml'
    write_yaml(
        incomplete,
        {
            'env': {'SERVICE': 'backend'},
            'jobs': {
                'deploy': {
                    'steps': [
                        {
                            'uses': 'google-github-actions/deploy-cloudrun@v2',
                            'with': {
                                'service': '${{ env.SERVICE }}-sync',
                                'env_vars': 'SYNC_BACKFILL_ENABLED=true\n',
                            },
                        }
                    ]
                }
            },
        },
    )
    complete = tmp_path / 'complete.yml'
    write_yaml(
        complete,
        {
            'env': {'SERVICE': 'backend'},
            'jobs': {
                'deploy': {
                    'steps': [
                        {
                            'uses': 'google-github-actions/deploy-cloudrun@v2',
                            'with': {
                                'service': '${{ env.SERVICE }}-sync',
                                'env_vars': 'SYNC_BACKFILL_ENABLED=true\n',
                            },
                        },
                        {
                            'uses': 'google-github-actions/deploy-cloudrun@v2',
                            'with': {
                                'service': '${{ env.SERVICE }}-sync-backfill',
                                'env_vars': 'SYNC_BACKFILL_ENABLED=true\n',
                            },
                        },
                    ]
                }
            },
        },
    )
    manifest_path = tmp_path / 'runtime_env.yaml'
    write_yaml(
        manifest_path,
        {
            'schema_version': 1,
            'environments': {
                'dev': {
                    'gcp_project': 'based-hardware-dev',
                    'runtime_gcp_project': 'based-hardware',
                    'region': 'us-central1',
                    'gke': {
                        'backend-listen': {
                            'values_file': str(values_file),
                            'env': {'OMI_LLM_GATEWAY_URL': {'value': 'http://gateway.local'}},
                        }
                    },
                    'cloud_run': {
                        'workflow_files': [str(incomplete), str(complete)],
                        'services': {
                            'backend-sync': {'env': {}, 'secrets': {}},
                            'backend-sync-backfill': {'env': {}, 'secrets': {}},
                        },
                        'jobs': {},
                    },
                }
            },
        },
    )

    errors = validate_cloud_run_workflows_only(validator, env='dev', manifest_path=manifest_path)

    assert any(
        error.message == 'deploys backend-sync without backend-sync-backfill' and str(incomplete) in error.scope
        for error in errors
    )
    assert not any(
        str(complete) in error.scope and 'without backend-sync-backfill' in error.message for error in errors
    )


_ILB_ENV_VARS = ['HOSTED_PARAKEET_API_URL', 'HOSTED_TRANSLATION_API_URL', 'HOSTED_SPEAKER_EMBEDDING_API_URL']


@pytest.mark.parametrize('env_name', ['dev', 'prod'])
def test_repo_ilb_endpoints_use_http_scheme(env_name):
    """ILB endpoints are HTTP-only (no TLS) — https:// causes timeouts."""
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    env_config = validator._get_env_config(manifest, env_name)

    violations = []

    def _check_service(surface, svc_name, svc_cfg):
        env_vars = svc_cfg.get('env', {})
        for var_name in _ILB_ENV_VARS:
            if var_name not in env_vars:
                continue
            value = env_vars[var_name]
            url = value.get('value', '') if isinstance(value, dict) else value
            if url.startswith('https://'):
                violations.append(f'{env_name}/{surface}/{svc_name}: {var_name}={url}')

    # cloud_run: nested under 'services' key
    cloud_run_cfg = env_config.get('cloud_run', {})
    for svc_name, svc_cfg in cloud_run_cfg.get('services', {}).items():
        _check_service('cloud_run', svc_name, svc_cfg)

    # gke: service entries are direct children (not under 'services')
    gke_cfg = env_config.get('gke', {})
    for svc_name, svc_cfg in gke_cfg.items():
        if isinstance(svc_cfg, dict) and 'env' in svc_cfg:
            _check_service('gke', svc_name, svc_cfg)

    assert violations == [], f'ILB endpoints must use http:// (no TLS): {violations}'


def test_speaker_embedding_missing_on_sync_host_fails_admission():
    validator = load_validator()
    env_config = {
        'gke': {
            'backend-listen': {
                'env': {
                    'HOSTED_PARAKEET_API_URL': {'value': 'http://parakeet.omiapi.com'},
                    'HOSTED_SPEAKER_EMBEDDING_API_URL': {'value': 'http://diarizer.omiapi.com:80'},
                },
            }
        },
        'cloud_run': {
            'services': {
                'backend-sync': {
                    'env': {'HOSTED_PARAKEET_API_URL': {'value': 'http://parakeet.omiapi.com'}},
                },
            }
        },
    }

    errors = validator.validate_speaker_embedding_hosts('dev', env_config)

    assert errors == [
        validator.ValidationError(
            'dev/cloud_run/backend-sync',
            'HOSTED_SPEAKER_EMBEDDING_API_URL must be a non-empty literal on every speaker-ID host',
        )
    ]


def test_speaker_embedding_cluster_local_url_rejected_on_cloud_run():
    validator = load_validator()
    env_config = {
        'gke': {
            'backend-listen': {
                'env': {'HOSTED_SPEAKER_EMBEDDING_API_URL': {'value': 'http://diarizer.omiapi.com:80'}},
            }
        },
        'cloud_run': {
            'services': {
                'backend-sync': {
                    'env': {
                        'HOSTED_SPEAKER_EMBEDDING_API_URL': {
                            'value': 'http://prod-omi-diarizer.prod-omi-backend.svc.cluster.local:8080',
                        }
                    }
                },
            }
        },
    }

    errors = validator.validate_speaker_embedding_hosts('prod', env_config)
    messages = [error.message for error in errors]
    assert any('not cluster-local DNS' in message for message in messages)
    assert any('approved internal-ALB route' in message for message in messages)


def test_speaker_embedding_cloud_run_must_use_approved_ilb_route():
    validator = load_validator()
    wrong = 'http://172.16.160.20/other'
    env_config = {
        'cloud_run': {
            'services': {
                'backend': {'env': {'HOSTED_SPEAKER_EMBEDDING_API_URL': {'value': wrong}}},
                'backend-sync': {'env': {'HOSTED_SPEAKER_EMBEDDING_API_URL': {'value': wrong}}},
            }
        }
    }

    errors = validator.validate_speaker_embedding_hosts('prod', env_config)

    assert errors
    assert all('approved internal-ALB route' in error.message for error in errors)
    assert all('http://172.16.160.20/diarizer' in error.message for error in errors)


def test_speaker_embedding_disagreement_inside_one_topology_fails():
    validator = load_validator()
    env_config = {
        'gke': {
            'backend-listen': {
                'env': {'HOSTED_SPEAKER_EMBEDDING_API_URL': {'value': 'http://a.example/diarizer'}},
            },
            'pusher': {
                'env': {'HOSTED_SPEAKER_EMBEDDING_API_URL': {'value': 'http://b.example/diarizer'}},
            },
        }
    }

    errors = validator.validate_speaker_embedding_hosts('prod', env_config)

    assert len(errors) == 1
    assert errors[0].scope == 'prod/speaker-embedding'
    assert 'disagrees across hosts' in errors[0].message


@pytest.mark.parametrize('env_name', ['dev', 'prod'])
def test_composed_manifest_declares_speaker_embedding_on_sync_hosts(env_name):
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    env_config = validator._get_env_config(manifest, env_name)

    assert validator.validate_speaker_embedding_hosts(env_name, env_config) == []


# --- live Cloud Run check validates services only (this pipeline deploys no Cloud Run jobs) ---

_LIVE_SERVICE_JSON = '{"spec":{"template":{"metadata":{"annotations":{}},"spec":{"containers":[{"env":[]}]}}}}'


def _live_env_config():
    return {
        'gcp_project': 'based-hardware',
        'region': 'us-central1',
        'cloud_run': {
            'services': {'backend': {}},
            'jobs': {'x-connector-sync-job': {}, 'notifications-job': {}},
        },
    }


def test_fetch_live_cloud_run_state_validates_services_only(monkeypatch):
    # gcp_backend.yml deploys Cloud Run services, not jobs (x-connector-sync-job and
    # notifications-job ship via separate workflows). The live check must describe services
    # only and never `gcloud run jobs describe` — that produced false deploy failures (a
    # not-found job crashed it; a separately-managed job's env legitimately differs).
    validator = load_validator()
    described = []

    def fake_run(command, **kwargs):
        described.append(command)
        assert 'jobs' not in command, f'must not describe Cloud Run jobs: {command}'
        return SimpleNamespace(returncode=0, stdout=_LIVE_SERVICE_JSON, stderr='')

    monkeypatch.setattr(validator.subprocess, 'run', fake_run)
    state = validator._fetch_live_cloud_run_state(_live_env_config())

    assert 'jobs' not in state  # no live job state → consumer skips job env checks
    assert 'backend' in state['services']  # services are still fetched + validated
    assert any('services' in cmd for cmd in described)


def test_live_chain_ramp_accepts_policy_tokens_unconditionally():
    from scripts.runtime_env_validation.manifest import (
        _validate_stt_serving_model_policy,  # pyright: ignore[reportPrivateUsage]
    )

    env_map = {
        'STT_SERVICE_MODELS': {'value': 'parakeet-window,soniox'},
    }
    config = {'gke': {'backend-listen': {'env': env_map}}}
    assert _validate_stt_serving_model_policy('prod', config) == []
    env_map['STT_SERVICE_MODELS']['value'] = 'unapproved-provider,soniox'
    assert _validate_stt_serving_model_policy('prod', config)


def test_non_listener_stt_models_accept_a_policy_ordered_subset():
    from scripts.runtime_env_validation.manifest import (
        _validate_stt_serving_model_policy,  # pyright: ignore[reportPrivateUsage]
    )

    env_map = {'STT_SERVICE_MODELS': {'value': 'modulate-velma-2,soniox'}}
    config = {'gke': {'pusher': {'env': env_map}}}
    assert _validate_stt_serving_model_policy('prod', config) == []

    env_map['STT_SERVICE_MODELS']['value'] = 'parakeet,modulate-velma-2'
    assert _validate_stt_serving_model_policy('prod', config)


@pytest.mark.parametrize('binding', [{'env_var': 'COHORT', 'default': ''}, {'env_var': 'COHORT'}])
@pytest.mark.parametrize('actual', [{}, {'value': ''}, {'valueFrom': {'secretKeyRef': {'name': 'COHORT'}}}])
def test_only_explicit_optional_empty_defaults_admit_empty_values(binding, actual):
    validator = load_validator()
    errors = validator._validate_env_entries(
        scope='fixture',
        expected={'COHORT': binding},
        actual={'COHORT': actual},
        strict_provisional=True,
    )
    assert (errors == []) is (binding.get('default') == '' and actual == {'value': ''})


def test_jev_percent_host_values_preserve_prod_and_dev_behavior():
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    expected = {
        'prod': {
            'cloud_run/backend': '100',
            'cloud_run/backend-sync': '100',
            'cloud_run/backend-sync-backfill': '100',
            'cloud_run/backend-integration': None,
            'gke/backend-listen': '100',
            'gke/pusher': '100',
        },
        'dev': {
            'cloud_run/backend': '0',
            'cloud_run/backend-sync': '0',
            'cloud_run/backend-sync-backfill': '0',
            'cloud_run/backend-integration': '0',
            'gke/backend-listen': '0',
            'gke/pusher': '0',
        },
    }
    for stage, host_values in expected.items():
        config = validator._get_env_config(manifest, stage)
        actual = dict(_manifest_env_blocks(config))
        for scope, value in host_values.items():
            entry = actual[scope].get('CONVERSATION_RELEVANCE_JEV_PERCENT')
            assert (entry or {}).get('value') == value, f'{stage}/{scope}'
    for path, value in (
        (ROOT / 'charts/backend-listen/dev_omi_backend_listen_values.yaml', '0'),
        (ROOT / 'charts/pusher/dev_omi_pusher_values.yaml', '0'),
        (ROOT / 'charts/backend-listen/prod_omi_backend_listen_values.yaml', '100'),
        (ROOT / 'charts/pusher/prod_omi_pusher_values.yaml', '100'),
    ):
        entries = parse_env_entries(path.read_text(encoding='utf-8'))
        assert entries['CONVERSATION_RELEVANCE_JEV_PERCENT'].value == value, path.name
        assert all(
            not key.startswith('CONVERSATION_RELEVANCE_JEV_') or key == 'CONVERSATION_RELEVANCE_JEV_PERCENT'
            for key in entries
        )


def test_batch_pipeline_namespace_is_absent_from_backend_sync_runtime_env(monkeypatch):
    key = 'BATCH_PIPELINE_NAMESPACE'
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    for environment in ('dev', 'prod'):
        config = validator._get_env_config(manifest, environment)
        overlay = validator._load_yaml(ROOT / f'deploy/runtime_env/{environment}.overlay.yaml')['overlay']
        for source in (config, overlay):
            sync_env = source['cloud_run']['services']['backend-sync']['env']
            assert key not in sync_env
            assert all(key not in env for _, env in _manifest_env_blocks(source))
        with monkeypatch.context() as patch:
            state = render_cloud_run_state(config, patch)
        rendered_env = state['services']['backend-sync']['env']
        assert all(entry['name'] != key for entry in rendered_env), environment


def test_transcription_shadow_dev_scope_matches_generated_manifest_and_charts():
    controls = {
        'TRANSCRIPTION_SHADOW_ENABLED': 'true',
        'TRANSCRIPTION_SHADOW_KILL_SWITCH': 'false',
        'TRANSCRIPTION_SHADOW_PERCENT': '0',
        'TRANSCRIPTION_SHADOW_DAILY_AUDIO_HOURS': '1',
    }
    dark = {
        **controls,
        'TRANSCRIPTION_SHADOW_ENABLED': 'false',
        'TRANSCRIPTION_SHADOW_DAILY_AUDIO_HOURS': '0',
    }
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    dev = validator._get_env_config(manifest, 'dev')
    overlay = validator._load_yaml(ROOT / 'deploy/runtime_env/dev.overlay.yaml')['overlay']

    for source in (dev, overlay):
        for scope, expected in (('pusher', controls), ('backend-listen', dark)):
            env = source['gke'][scope]['env']
            assert {key: env[key]['value'] for key in controls} == expected
        sync = source['cloud_run']['services']['backend-sync']['env']
        assert {key: sync[key]['value'] for key in controls} == dark

    for scope, expected in (('pusher', controls), ('backend-listen', dark)):
        chart = (
            ROOT / f'charts/{scope}/dev_omi_backend_listen_values.yaml'
            if scope == 'backend-listen'
            else ROOT / 'charts/pusher/dev_omi_pusher_values.yaml'
        )
        entries = parse_env_entries(chart.read_text(encoding='utf-8'))
        assert {key: entries[key].value for key in controls} == expected


def test_transcription_shadow_prod_scope_matches_generated_manifest_overlay_and_chart():
    stages = json.loads((ROOT.parent / 'config/diarization-cohort-stages.json').read_text())
    controls = stages['A']
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    prod = validator._get_env_config(manifest, 'prod')
    overlay = validator._load_yaml(ROOT / 'deploy/runtime_env/prod.overlay.yaml')['overlay']
    selected = {}
    for source in (prod, overlay):
        pusher = source['gke']['pusher']['env']
        selected = {key: pusher[key]['value'] for key in controls}
        assert selected in stages.values()
        for scope, env in _manifest_env_blocks(source):
            if scope in (
                'gke/pusher',
                'cloud_run/backend',
                'cloud_run/backend-sync',
                'cloud_run/backend-sync-backfill',
            ):
                expected = {
                    key: value
                    for key, value in selected.items()
                    if not (scope.startswith('cloud_run/') and key.endswith('_UID_ALLOWLIST'))
                }
                assert {key: env[key]['value'] for key in expected} == expected, scope
                if scope.startswith('cloud_run/'):
                    assert all(key not in env for key in controls if key.endswith('_UID_ALLOWLIST')), scope
            else:
                assert all(key not in env for key in controls), scope

    pusher_chart = ROOT / 'charts/pusher/prod_omi_pusher_values.yaml'
    pusher_entries = parse_env_entries(pusher_chart.read_text(encoding='utf-8'))
    assert {key: pusher_entries[key].value for key in controls} == selected
    listen_chart = ROOT / 'charts/backend-listen/prod_omi_backend_listen_values.yaml'
    listen_entries = parse_env_entries(listen_chart.read_text(encoding='utf-8'))
    assert all(key not in listen_entries for key in controls)


def _manifest_env_blocks(env_config: dict) -> list[tuple[str, dict]]:
    blocks: list[tuple[str, dict]] = []
    for name, service in (env_config.get('gke') or {}).items():
        if name == 'config_map':
            continue
        blocks.append((f'gke/{name}', (service or {}).get('env') or {}))
    cloud_run = env_config.get('cloud_run') or {}
    for name, service in (cloud_run.get('services') or {}).items():
        blocks.append((f'cloud_run/{name}', (service or {}).get('env') or {}))
    for name, job in (cloud_run.get('jobs') or {}).items():
        blocks.append((f'cloud_run/jobs/{name}', (job or {}).get('env') or {}))
    blocks.append(('desktop_backend', (env_config.get('desktop_backend') or {}).get('env') or {}))
    return blocks


def test_deploy_actions_remove_retired_jev_runtime_env_values():
    retired = (
        'CONVERSATION_RELEVANCE_JEV_ENABLED,CONVERSATION_RELEVANCE_JEV_SHADOW_PERCENT,'
        'CONVERSATION_RELEVANCE_JEV_SHADOW_DAILY_CAP,CONVERSATION_RELEVANCE_JEV_UID_ALLOWLIST,'
        'CONVERSATION_RELEVANCE_KEEP_ALL_PERCENT,CONVERSATION_RELEVANCE_JEV_RESCUE,'
        'MEMORY_OWNER_JEV_FLIP_ENABLED,MEMORY_OWNER_JEV_FLIP_PERCENT,MEMORY_OWNER_JEV_SHADOW_PERCENT,'
        'MEMORY_OWNER_JEV_SHADOW_DAILY_CAP,CONVERSATION_SMART_MERGE_UID_ALLOWLIST,'
        'CONVERSATION_SMART_MERGE_WALLCLOCK_GAP_MODE,DESKTOP_PENDANT_CALL_LINK_MODE,'
        'DESKTOP_PENDANT_CALL_LINK_PERCENT,MEETING_NOTES_EPISODE_SELECTION,MEETING_NOTES_EPISODE_JEV_THRESHOLD,'
        'MEETING_NOTES_EPISODE_SELECTION_EFFORT,MEETING_NOTES_EPISODE_SELECTION_TIMEOUT_SECONDS'
    ).split(',')
    stack = (ROOT.parent / '.github/actions/deploy-backend-stack/action.yml').read_text().splitlines()
    stack_lines = [line for line in stack if '--remove-env-vars=' in line and 'MEMORY_ENABLED_USERS' in line]
    assert len(stack_lines) == 3
    assert all(all(name in line for name in retired) for line in stack_lines)
    lifecycle = (ROOT.parent / '.github/actions/sync-backfill-lifecycle/action.yml').read_text().splitlines()
    deploy_removals = [line for line in lifecycle if '--remove-env-vars=' in line and 'MEMORY_ENABLED_USERS' in line]
    assert len(deploy_removals) == 1
    assert all(all(name in line for name in retired) for line in deploy_removals)


@pytest.mark.parametrize('pipeline', ['legacy', 'v2', 'cohort', 'typo'])
@pytest.mark.parametrize('kind', ['manifest', 'rendered', 'binding'])
def test_mentor_pipeline_runtime_values(pipeline, kind):
    from scripts.runtime_env_validation.common import validate_mentor_pipeline

    config = {'MENTOR_PIPELINE': {'value': pipeline}}
    if kind == 'rendered':
        config = [{'name': 'MENTOR_PIPELINE', 'value': pipeline}]
    elif kind == 'binding':
        config = {'MENTOR_PIPELINE': {'env_var': 'MENTOR_PIPELINE', 'default': pipeline}}
    # The legacy/v2 modes were removed: only cohort validates (no errors).
    assert bool(validate_mentor_pipeline(scope='host', config=config)) == (pipeline != 'cohort')


# Every deployed service that runs process_conversation. Registry notes name
# Cloud Run backend, backend-sync, backend-sync-backfill, backend-integration
# and GKE backend-listen and pusher. An omitted flag on any one of them
# fail-closes shaped notes on that host alone.
_PROCESS_CONVERSATION_COHOSTS = {
    'gke/backend-listen',
    'gke/pusher',
    'cloud_run/backend',
    'cloud_run/backend-sync',
    'cloud_run/backend-sync-backfill',
    'cloud_run/backend-integration',
}


def test_shaped_notes_enabled_on_every_process_conversation_cohost():
    # Legacy notes are gone, so an unset OMI_SHAPED_AGENT_MODE fail-closes every
    # kept conversation as the generic HTTP 500 at process_conversation._get_structured.
    # The flag must resolve identically on every cohost, in every environment.
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    expected = {'value': 'on', 'category': 'rollout'}
    for env_name in ('dev', 'prod'):
        env_config = validator._get_env_config(manifest, env_name)
        blocks = dict(_manifest_env_blocks(env_config))
        overlay = validator._load_yaml(ROOT / f'deploy/runtime_env/{env_name}.overlay.yaml')['overlay']
        overlay_blocks = dict(_manifest_env_blocks(overlay))
        for scope in sorted(_PROCESS_CONVERSATION_COHOSTS):
            assert scope in blocks, f'{env_name} manifest omits process_conversation cohost {scope}'
            assert scope in overlay_blocks, f'{env_name} overlay omits process_conversation cohost {scope}'
            assert blocks[scope]['OMI_SHAPED_AGENT_MODE'] == expected, f'{env_name} manifest {scope}'
            assert overlay_blocks[scope]['OMI_SHAPED_AGENT_MODE'] == expected, f'{env_name} overlay {scope}'


def test_graduated_speaker_match_scores_have_no_runtime_knob():
    validator = load_validator()
    prod = validator._get_env_config(validator._load_yaml(validator.DEFAULT_MANIFEST), 'prod')
    overlay = validator._load_yaml(ROOT / 'deploy/runtime_env/prod.overlay.yaml')['overlay']
    for source in (prod, overlay):
        assert all('SPEAKER_MATCH_SCORES_ENABLED' not in env for _, env in _manifest_env_blocks(source))
    for chart in (
        ROOT / 'charts/backend-listen/prod_omi_backend_listen_values.yaml',
        ROOT / 'charts/pusher/prod_omi_pusher_values.yaml',
    ):
        assert 'SPEAKER_MATCH_SCORES_ENABLED' not in parse_env_entries(chart.read_text())


def _posthog_billing_key_bindings(node, path='manifest'):
    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            child = f'{path}.{key}'
            if key == 'POSTHOG_BILLING_API_KEY':
                found.append((child, value))
            else:
                found.extend(_posthog_billing_key_bindings(value, child))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(_posthog_billing_key_bindings(value, f'{path}[{index}]'))
    return found


def test_prod_backend_billing_key_is_public_project_token(monkeypatch):
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    prod_backend = manifest['environments']['prod']['cloud_run']['services']['backend']
    token = prod_backend['env']['PROACTIVITY_V2_POSTHOG_TOKEN']['value']
    assert token.startswith('phc_')
    assert prod_backend['env']['POSTHOG_BILLING_API_KEY'] == {'value': token, 'category': 'telemetry'}
    assert prod_backend['env']['POSTHOG_HOST'] == {'value': 'https://us.posthog.com', 'category': 'telemetry'}
    assert 'POSTHOG_PROJECT_API_KEY' not in prod_backend['env']
    assert 'POSTHOG_PROJECT_API_KEY' not in prod_backend['secrets']
    classification = json.loads((ROOT.parent / 'config/deployment-setting-classification.json').read_text())
    assert 'POSTHOG_BILLING_API_KEY' in classification['kinds']['config']
    assert 'POSTHOG_BILLING_API_KEY' not in classification['kinds']['secret']
    assert 'POSTHOG_PROJECT_API_KEY' in classification['kinds']['secret']
    assert _posthog_billing_key_bindings(manifest) == [
        (
            'manifest.environments.prod.cloud_run.services.backend.env.POSTHOG_BILLING_API_KEY',
            {'value': token, 'category': 'telemetry'},
        )
    ]

    env_config = validator._get_env_config(manifest, 'prod')
    deployed = render_cloud_run_state(env_config, monkeypatch)
    for service_name, service in deployed['services'].items():
        matches = [item for item in service['env'] if item['name'] == 'POSTHOG_BILLING_API_KEY']
        if service_name == 'backend':
            assert matches == [{'name': 'POSTHOG_BILLING_API_KEY', 'value': token}]
        else:
            assert matches == []
        assert all(item['name'] != 'POSTHOG_PROJECT_API_KEY' for item in service['env'])
    for job in deployed['jobs'].values():
        assert all(item['name'] != 'POSTHOG_BILLING_API_KEY' for item in job['env'])
    assert validator._validate_cloud_run(env_config, deployed, strict_provisional=False) == []


def test_prod_capture_mark_token_is_only_on_cloud_run_backend():
    """The mark token admits one event where the product family is off; listen and pusher use the product token."""
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    prod = manifest['environments']['prod']
    backend_env = prod['cloud_run']['services']['backend']['env']
    token = prod['gke']['backend-listen']['env']['POSTHOG_PRODUCT_CAPTURE_TOKEN']['value']
    assert backend_env['POSTHOG_CAPTURE_MARK_TOKEN'] == {'value': token, 'category': 'telemetry'}
    assert 'POSTHOG_PRODUCT_CAPTURE_TOKEN' not in backend_env

    classification = json.loads((ROOT.parent / 'config/deployment-setting-classification.json').read_text())
    assert 'POSTHOG_CAPTURE_MARK_TOKEN' in classification['kinds']['config']
    assert 'POSTHOG_CAPTURE_MARK_TOKEN' not in classification['kinds']['secret']

    for scope, env in _manifest_env_blocks(prod):
        if scope != 'cloud_run/backend':
            assert 'POSTHOG_CAPTURE_MARK_TOKEN' not in env, scope


def test_prod_experiment_capture_token_is_only_on_backend_and_notifications_job():
    """Both yearly decline senders need experiment capture. Global product capture stays off."""
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    prod = manifest['environments']['prod']
    job_env = prod['cloud_run']['jobs']['notifications-job']['env']
    job_secrets = prod['cloud_run']['jobs']['notifications-job'].get('secrets') or {}
    token = prod['gke']['backend-listen']['env']['POSTHOG_PRODUCT_CAPTURE_TOKEN']['value']
    assert job_env['POSTHOG_EXPERIMENT_CAPTURE_TOKEN'] == {'value': token, 'category': 'telemetry'}
    service = prod['cloud_run']['services']['backend']
    assert service['env']['POSTHOG_EXPERIMENT_CAPTURE_TOKEN'] == job_env['POSTHOG_EXPERIMENT_CAPTURE_TOKEN']
    for name in ('POSTHOG_PRODUCT_CAPTURE_TOKEN', 'POSTHOG_PROJECT_API_KEY', 'POSTHOG_API_KEY'):
        assert name not in service['env'] and name not in (service.get('secrets') or {}), name
    for name in ('POSTHOG_PRODUCT_CAPTURE_TOKEN', 'POSTHOG_PROJECT_API_KEY', 'POSTHOG_API_KEY'):
        assert name not in job_env and name not in job_secrets, name
    assert job_env['OMI_FLAGS_FIRESTORE_PROJECT']['value'] == 'based-hardware'
    assert job_env['OMI_FLAGS_FIRESTORE_DATABASE']['value'] == 'omi-flags'
    assert job_env['FIRST_WEEK_SILENCE_PUSH_MODE']['value'] == 'on'
    assert job_env['SKIP_DAY_SILENCE_PUSH_MODE']['value'] == 'dry_run'

    classification = json.loads((ROOT.parent / 'config/deployment-setting-classification.json').read_text())
    assert 'POSTHOG_EXPERIMENT_CAPTURE_TOKEN' in classification['kinds']['config']
    assert 'POSTHOG_EXPERIMENT_CAPTURE_TOKEN' not in classification['kinds']['secret']

    for scope, env in _manifest_env_blocks(prod):
        if scope not in ('cloud_run/jobs/notifications-job', 'cloud_run/backend'):
            assert 'POSTHOG_EXPERIMENT_CAPTURE_TOKEN' not in env, scope


def test_prod_product_capture_token_is_scoped_to_gke_listen_and_pusher():
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    prod = manifest['environments']['prod']
    token = prod['gke']['backend-listen']['env']['POSTHOG_PRODUCT_CAPTURE_TOKEN']['value']
    expected = {'value': token, 'category': 'telemetry'}
    assert token.startswith('phc_')
    assert prod['gke']['pusher']['env']['POSTHOG_PRODUCT_CAPTURE_TOKEN'] == expected

    classification = json.loads((ROOT.parent / 'config/deployment-setting-classification.json').read_text())
    assert 'POSTHOG_PRODUCT_CAPTURE_TOKEN' in classification['kinds']['config']
    assert 'POSTHOG_PRODUCT_CAPTURE_TOKEN' not in classification['kinds']['secret']

    for scope, env in _manifest_env_blocks(prod):
        if scope in {'gke/backend-listen', 'gke/pusher'}:
            assert env['POSTHOG_PRODUCT_CAPTURE_TOKEN'] == expected
        else:
            assert 'POSTHOG_PRODUCT_CAPTURE_TOKEN' not in env, scope

    overlay = validator._load_yaml(ROOT / 'deploy/runtime_env/prod.overlay.yaml')['overlay']
    for service_name in ('backend-listen', 'pusher'):
        assert overlay['gke'][service_name]['env']['POSTHOG_PRODUCT_CAPTURE_TOKEN'] == expected

    for chart_path in (
        ROOT / 'charts/backend-listen/prod_omi_backend_listen_values.yaml',
        ROOT / 'charts/pusher/prod_omi_pusher_values.yaml',
    ):
        chart_text = chart_path.read_text(encoding='utf-8')
        chart_entries = parse_env_entries(chart_text)
        assert chart_entries['POSTHOG_PRODUCT_CAPTURE_TOKEN'].value == token
        assert chart_entries['PROACTIVITY_V2_POSTHOG_TOKEN'].value == token
        assert (
            '# Public product-capture token; shared POSTHOG_PROJECT_API_KEY stays disabled to keep flag rollouts dark.'
            in chart_text
        )


@pytest.mark.parametrize('mutation', ['remove', 'placeholder', 'secret_ref'])
def test_prod_backend_billing_key_rejects_non_public_binding(monkeypatch, mutation):
    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    env_config = validator._get_env_config(manifest, 'prod')
    deployed = render_cloud_run_state(env_config, monkeypatch)
    entries = deployed['services']['backend']['env']
    entry = next(item for item in entries if item['name'] == 'POSTHOG_BILLING_API_KEY')
    if mutation == 'remove':
        entries.remove(entry)
    elif mutation == 'placeholder':
        entry['value'] = 'disabled'
    else:
        del entry['value']
        entry['valueFrom'] = {'secretKeyRef': {'name': 'POSTHOG_PROJECT_API_KEY', 'key': 'latest'}}
    errors = validator._validate_cloud_run(env_config, deployed, strict_provisional=False)
    assert any(error.scope == 'cloud_run/backend' and 'POSTHOG_BILLING_API_KEY' in error.message for error in errors)


def test_proactivity_v2_posthog_token_is_required_only_off_the_omi_flag_store():
    from scripts.runtime_env_validation import manifest as manifest_validation

    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    env_config = copy.deepcopy(validator._get_env_config(manifest, 'prod'))
    gateway_env = env_config['llm_gateway']['env']
    assert gateway_env['OMI_FLAGS_SOURCE']['value'] == 'omi'
    assert 'PROACTIVITY_V2_POSTHOG_TOKEN' not in gateway_env
    check_hosts = manifest_validation._validate_proactivity_v2_flag_hosts  # pyright: ignore[reportPrivateUsage]
    assert check_hosts('prod', env_config) == []

    gateway_env['OMI_FLAGS_SOURCE']['value'] = 'dual'
    errors = check_hosts('prod', env_config)
    assert [error.scope for error in errors] == ['prod/llm_gateway']


def _gateway_chart_check(stage, env_config, chart_root=None):
    from scripts.runtime_env_validation import manifest as manifest_validation

    check = manifest_validation._validate_llm_gateway_chart_env  # pyright: ignore[reportPrivateUsage]
    return check(stage, env_config) if chart_root is None else check(stage, env_config, chart_root=chart_root)


@pytest.mark.parametrize('stage', ['dev', 'prod'])
def test_every_manifest_gateway_env_key_is_rendered_by_the_gateway_chart(stage):
    # SCA-6906: the gateway chart is hand-maintained and is all Helm deploys. A key the manifest
    # declares under llm_gateway.env but the chart omits never reaches the gateway.
    validator = load_validator()
    env_config = validator._get_env_config(validator._load_yaml(validator.DEFAULT_MANIFEST), stage)
    assert env_config['llm_gateway']['env']
    assert _gateway_chart_check(stage, env_config) == []


@pytest.mark.parametrize('stage', ['dev', 'prod'])
def test_gateway_chart_drift_fails_for_each_missing_manifest_key(stage, tmp_path):
    validator = load_validator()
    env_config = validator._get_env_config(validator._load_yaml(validator.DEFAULT_MANIFEST), stage)
    relative = Path(f'backend/charts/llm-gateway/{stage}_omi_llm_gateway_values.yaml')
    values = yaml.safe_load((ROOT.parent / relative).read_text())
    (tmp_path / relative).parent.mkdir(parents=True)
    for name in env_config['llm_gateway']['env']:
        drifted = copy.deepcopy(values)
        drifted['env'] = [entry for entry in drifted['env'] if entry['name'] != name]
        write_yaml(tmp_path / relative, drifted)
        errors = _gateway_chart_check(stage, env_config, chart_root=tmp_path)
        assert [(error.scope, error.message) for error in errors] == [(f'{stage}/llm_gateway', f'missing env {name}')]


@pytest.mark.parametrize(
    'name,entry,message',
    [
        ('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', {'value': 'off'}, 'value mismatch'),
        (
            'PROACTIVITY_REDIS_PASSWORD',
            {'valueFrom': {'secretKeyRef': {'name': 'other', 'key': 'X'}}},
            'secret mismatch',
        ),
        (
            'PROACTIVITY_REDIS_HOST',
            {'valueFrom': {'configMapKeyRef': {'name': 'prod-omi-backend-config', 'key': 'OTHER'}}},
            "value mismatch: expected '172.25.30.4'",
        ),
        ('PROACTIVITY_REDIS_HOST', {'value': '10.0.0.1'}, "value mismatch: expected '172.25.30.4'"),
    ],
)
def test_gateway_chart_rejects_a_different_binding_for_a_manifest_key(tmp_path, name, entry, message):
    validator = load_validator()
    env_config = validator._get_env_config(validator._load_yaml(validator.DEFAULT_MANIFEST), 'prod')
    relative = Path('backend/charts/llm-gateway/prod_omi_llm_gateway_values.yaml')
    values = yaml.safe_load((ROOT.parent / relative).read_text())
    values['env'] = [{'name': name, **entry} if item['name'] == name else item for item in values['env']]
    (tmp_path / relative).parent.mkdir(parents=True)
    write_yaml(tmp_path / relative, values)
    errors = _gateway_chart_check('prod', env_config, chart_root=tmp_path)
    assert len(errors) == 1 and errors[0].scope == 'prod/llm_gateway'
    assert name in errors[0].message and message in errors[0].message


@pytest.mark.parametrize(
    'entry',
    [
        {'valueFrom': {'configMapKeyRef': {'name': 'dev-omi-backend-config', 'key': 'OTHER'}}},
        {'value': '10.0.0.1'},
    ],
)
def test_gateway_chart_rejects_config_map_binding_mismatch(tmp_path, entry):
    validator = load_validator()
    env_config = copy.deepcopy(validator._get_env_config(validator._load_yaml(validator.DEFAULT_MANIFEST), 'dev'))
    env_config['llm_gateway']['env']['REDIS_DB_HOST'] = {
        'config_map': {'name': 'dev-omi-backend-config', 'key': 'REDIS_DB_HOST'}
    }
    relative = Path('backend/charts/llm-gateway/dev_omi_llm_gateway_values.yaml')
    values = yaml.safe_load((ROOT.parent / relative).read_text())
    (tmp_path / relative).parent.mkdir(parents=True)
    write_yaml(tmp_path / relative, values)
    assert _gateway_chart_check('dev', env_config, chart_root=tmp_path) == []

    values['env'] = [
        {'name': 'REDIS_DB_HOST', **entry} if item['name'] == 'REDIS_DB_HOST' else item for item in values['env']
    ]
    write_yaml(tmp_path / relative, values)
    errors = _gateway_chart_check('dev', env_config, chart_root=tmp_path)
    assert len(errors) == 1 and errors[0].scope == 'dev/llm_gateway'
    assert 'REDIS_DB_HOST' in errors[0].message and 'ConfigMap mismatch' in errors[0].message


def test_guarded_long_recovery_stays_disabled_and_hours_are_inert():
    manifest = _repo_manifest()
    for stage in ('dev', 'prod'):
        services = manifest['environments'][stage]['cloud_run']['services']
        cap = 'BATCH_PIPELINE_GUARDED_LONG_RECOVERY_MAX_SECONDS'
        assert {name for name, service in services.items() if cap in service.get('env', {})} == {'backend-integration'}
        assert services['backend-integration']['env'][cap] == {
            'value': '0',
            'category': 'ops_kill',
        }
        for name in ('backend-sync', 'backend-sync-backfill'):
            env = services[name]['env']
            assert env['SYNC_BACKFILL_GLOBAL_DAILY_HOURS']['value'] == '1665'
            assert env.get('SYNC_BACKFILL_ADMISSION_LIMITS', {}).get('value', 'false') == 'false'


def _settings_named(node, key):
    if isinstance(node, dict):
        for name, child in node.items():
            if name == key:
                yield child
            else:
                yield from _settings_named(child, key)
    elif isinstance(node, list):
        for child in node:
            yield from _settings_named(child, key)


def test_prod_sync_backfill_lookback_is_sixty_days_and_no_release_reach_undercuts_it():
    # The lookback is checked once, at upload admission; a backlog that older app builds
    # or slow drains cannot clear within the window gets a terminal 422 on the phone.
    # Prod admits 60 days. The batch backlog-release reach (capture-age based) must never
    # hold back what admission accepted, on any prod surface (Cloud Run services and
    # jobs, GKE). This covers the env seed only: the effective reach lives on the
    # Firestore gate row, whose code floor is MIN_REACH_SECONDS (30 days).
    manifest = _repo_manifest()
    prod = manifest['environments']['prod']
    services = prod['cloud_run']['services']
    lookback = 60 * 86400
    for name in ('backend-sync', 'backend-sync-backfill'):
        assert services[name]['env']['SYNC_BACKFILL_MAX_AGE_SECONDS']['value'] == str(lookback)
    assert len(list(_settings_named(prod, 'SYNC_BACKFILL_MAX_AGE_SECONDS'))) >= 2  # walker reaches service env
    for setting in _settings_named(prod, 'BATCH_PIPELINE_BACKLOG_RELEASE_REACH_SECONDS'):
        reach = int(setting.get('value', '0') if isinstance(setting, dict) else setting)
        assert reach == 0 or reach >= lookback


def test_prod_unlimited_backfill_day_cap_is_on_at_24_hours_on_every_declaring_surface_except_prod_listen():
    # Enforced only at sync upload (retryable 503 backfill_capacity); dev keeps it off.
    # Exception: prod backend-listen pins it 'false' so the listen roll (SCA-3516) preserves the serving
    # image's behaviour (44d0a4f runs it 'false', and listen also admits sync backfill uploads, so listen
    # admission stays uncapped as it is today). Turning listen on is its own config
    # change after that roll (Shipping ruling 2026-11-21 13:25Z). Remove this exception then.
    manifest = _repo_manifest()
    listen = manifest['environments']['prod']['gke']['backend-listen']['env']
    assert listen['UNLIMITED_V2_BACKFILL_HOURS_CAP_ENABLED']['value'] == 'false'
    assert listen['UNLIMITED_V2_BACKFILL_HOURS_CAP_HOURS']['value'] == '24'
    # Same roll: no privacy writer and no packing sampling on prod listen until separately approved.
    assert listen['BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED']['value'] == 'false'
    assert listen['BATCH_PIPELINE_PACKING_SAMPLE_RATE']['value'] == '0'
    chart = {
        item['name']: item.get('value')
        for item in yaml.safe_load((ROOT / 'charts/backend-listen/prod_omi_backend_listen_values.yaml').read_text())[
            'env'
        ]
    }
    assert chart['UNLIMITED_V2_BACKFILL_HOURS_CAP_ENABLED'] == 'false'
    assert chart['BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED'] == 'false'
    assert chart['BATCH_PIPELINE_PACKING_SAMPLE_RATE'] == '0'
    manifest['environments']['prod']['gke'].pop('backend-listen')
    for stage, expected in (('prod', 'true'), ('dev', 'false')):
        environment = manifest['environments'][stage]
        enabled = list(_settings_named(environment, 'UNLIMITED_V2_BACKFILL_HOURS_CAP_ENABLED'))
        hours = list(_settings_named(environment, 'UNLIMITED_V2_BACKFILL_HOURS_CAP_HOURS'))
        assert len(enabled) == len(hours) >= 4  # prod: backend, sync, sync-backfill, integration
        assert {setting['value'] for setting in enabled} == {expected}
        assert {setting['value'] for setting in hours} == {'24'}
    services = manifest['environments']['prod']['cloud_run']['services']
    for name in ('backend-sync', 'backend-sync-backfill'):
        assert services[name]['env']['UNLIMITED_V2_BACKFILL_HOURS_CAP_ENABLED']['value'] == 'true'


# M7: compose and validate declarations offline; no cloud clients or rollout writes.
@pytest.fixture(scope='module')
def read_lever_sources():
    return read_lever_manifest.collect_sources()


@pytest.fixture(scope='module')
def committed_evidence_day(read_lever_sources):
    """Earliest committed lever expiry, so the unit suite never reads the wall clock.

    Every committed entry sits inside the 0..7-day window on this day exactly when the entries span at
    most 7 days, so the structural check stays. The live window is enforced by
    `generate_read_lever_manifest.py --check` at renewal, not by every PR on the day the dates lapse.
    """
    policy, _, _ = read_lever_sources
    return min(
        (
            date.fromisoformat(entry['expires'])
            for entries in policy['lever_expiry'].values()
            for entry in entries.values()
        ),
        default=date(2026, 11, 11),
    )


def test_generated_read_lever_manifest_is_current_and_records_unresolved_sources(committed_evidence_day):
    generated = read_lever_manifest.build_manifest(today=committed_evidence_day)
    assert json.loads(read_lever_manifest.OUTPUT.read_text()) == generated
    assert read_lever_manifest.DEFAULT_PERCENTAGES['bpp_late_erasure_execute'] == 0
    # SCA-8216 stopped the owner ramp. No deploy surface may reopen it.
    for name, surface in generated['surfaces'].items():
        if name != 'code/defaults':
            assert 'bpp_late_erasure_execute' not in surface['explicit'], name
        assert surface['effective']['bpp_late_erasure_execute'] == 0, name
    notes = '\n'.join(generated['notes'])
    assert 'RESOLVED: prod chart-vs-CR batch_timeliness_leader is 100' in notes
    assert 'UNRESOLVED: README-vs-base triple' in notes
    for lever in ('memory_list_index_window', 'people_scan_dedupe', 'finjob_candidate_queries'):
        assert lever in notes
    prod_worker = generated['surfaces']['chart/prod/batch-pipeline-worker']
    integration = generated['surfaces']['runtime/prod/cloud_run/services/backend-integration']
    integration_explicit = {
        lever: value for lever, value in integration['explicit'].items() if lever != 'bpp_late_erasure_execute'
    }
    assert prod_worker['explicit'] == dict(
        integration_explicit,
        usage_month_cache=0,
        usage_month_total=0,
        bpp_decision_cache=0,
        privacy_checks_shadow=0,
        bpp_owner_memo_enforce=0,
    )
    assert prod_worker['effective']['bpp_decision_cache'] == 0
    assert prod_worker['effective']['privacy_checks_shadow'] == 0
    assert prod_worker['effective']['batch_timeliness_leader'] == 100
    for service in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'):
        surface = generated['surfaces'][f'runtime/prod/cloud_run/services/{service}']
        assert surface['explicit']['bpp_decision_cache'] == 0
    dev_worker = generated['surfaces']['chart/dev/batch-pipeline-worker']
    assert dev_worker['explicit'] == {}
    assert dev_worker['inheritance']['status'] == 'UNRESOLVED'
    assert (
        generated['surfaces']['runtime/prod/cloud_run/services/backend']['effective']['batch_timeliness_leader'] == 100
    )


@pytest.mark.parametrize('lever', ['memory_list_index_window', 'people_scan_dedupe', 'finjob_candidate_queries', 'all'])
@pytest.mark.parametrize('source', ['readme', 'base'])
def test_read_lever_manifest_rejects_silently_resolved_readme_discrepancy(
    tmp_path, lever, source, committed_evidence_day
):
    levers = read_lever_manifest.README_TRAIN_LEVERS if lever == 'all' else (lever,)
    kwargs = {}
    if source == 'readme':
        target = tmp_path / 'README.md'
        text = (ROOT / 'deploy/runtime_env/README.md').read_text()
        for key in levers:
            text = text.replace(f'`{key}:0`', f'`{key}:100`')
        kwargs['readme_path'] = target
    else:
        target = tmp_path / '_base.yaml'
        text = read_lever_manifest.composer.DEFAULT_BASE.read_text()
        for key in levers:
            text = text.replace(f'"{key}":100', f'"{key}":0')
        kwargs['base_path'] = target
    target.write_text(text)
    # Real file extraction must detect resolution from either source, including
    # partial resolution of the triple, even though the unchanged note remains.
    with pytest.raises(ValueError, match='README and base now agree.*stale UNRESOLVED'):
        read_lever_manifest.build_manifest(today=committed_evidence_day, **kwargs)


def test_read_lever_manifest_rejects_missing_note_while_readme_disagrees(monkeypatch, committed_evidence_day):
    notes = [
        note
        for note in read_lever_manifest.UNRESOLVED_NOTES
        if not note.startswith(read_lever_manifest.README_TRIPLE_NOTE_PREFIX)
    ]
    monkeypatch.setattr(read_lever_manifest, 'UNRESOLVED_NOTES', notes)
    with pytest.raises(ValueError, match='source disagreement requires its UNRESOLVED note'):
        read_lever_manifest.build_manifest(today=committed_evidence_day)


@pytest.mark.parametrize('lever', ['memory_list_index_window', 'people_scan_dedupe', 'finjob_candidate_queries'])
@pytest.mark.parametrize('mutation', ['missing', 'duplicate'])
def test_read_lever_readme_comparison_rejects_missing_or_ambiguous_claims(
    tmp_path, lever, mutation, committed_evidence_day
):
    target = tmp_path / 'README.md'
    text = (ROOT / 'deploy/runtime_env/README.md').read_text()
    claim = f'`{lever}:0`'
    text = text.replace(claim, lever if mutation == 'missing' else f'{claim} {claim}')
    target.write_text(text)
    with pytest.raises(ValueError, match=f'exactly one historical train claim for {lever}'):
        read_lever_manifest.build_manifest(today=committed_evidence_day, readme_path=target)


def test_read_lever_evidence_metadata_lives_only_in_generator(read_lever_sources, committed_evidence_day):
    base = read_lever_manifest.composer._load_yaml(read_lever_manifest.composer.DEFAULT_BASE)
    assert set(base[read_lever_manifest.POLICY_KEY]) == {'lever_expiry'}
    policy, _, _ = read_lever_sources
    assert policy['reviewed_inheritance'] == read_lever_manifest.REVIEWED_INHERITANCE
    assert policy['unresolved_notes'] == read_lever_manifest.UNRESOLVED_NOTES
    # This inspects current source metadata; fixed-date expiry boundary cases are separate below.
    generated = read_lever_manifest.build_manifest(today=committed_evidence_day)
    assert generated['notes'] == [*read_lever_manifest.RESOLVED_NOTES, *read_lever_manifest.UNRESOLVED_NOTES]
    for surface, annotation in read_lever_manifest.REVIEWED_INHERITANCE.items():
        assert generated['surfaces'][surface]['inheritance'] == annotation


@pytest.mark.parametrize('key', ['reviewed_inheritance', 'unresolved_notes'])
def test_read_lever_policy_rejects_evidence_metadata_in_base(tmp_path, key):
    target = tmp_path / '_base.yaml'
    target.write_text(read_lever_manifest.composer.DEFAULT_BASE.read_text() + f'  {key}: {{}}\n')
    with pytest.raises(ValueError, match='firestore_read_lever_policy must contain only lever_expiry'):
        read_lever_manifest.collect_sources(base_path=target)


@pytest.mark.parametrize('days', [0, 7])
def test_read_lever_expiry_accepts_only_matching_bounded_approvals(days):
    expiry = {
        'surface': {'listen_poll': {'value': 5, 'expires': (date(2026, 11, 11) + timedelta(days=days)).isoformat()}}
    }
    assert read_lever_manifest.expiry_errors({'surface': {'listen_poll': 5}}, expiry, today=date(2026, 11, 11)) == []


@pytest.mark.parametrize(
    'entry',
    [
        None,
        {},
        {'value': 10, 'expires': '2026-11-17'},
        {'value': True, 'expires': '2026-11-17'},
        {'value': 5},
        {'value': 5, 'expires': 'tomorrow'},
        {'value': 5, 'expires': '2026-11-31'},
        {'value': 5, 'expires': '20261117'},
        {'value': 5, 'expires': date(2026, 11, 17)},
        {'value': 5, 'expires': '2026-11-10'},
        {'value': 5, 'expires': '2026-11-19'},
    ],
)
def test_read_lever_expiry_rejects_missing_malformed_stale_or_unbounded(entry):
    assert read_lever_manifest.expiry_errors(
        {'surface': {'listen_poll': 5}}, {'surface': {'listen_poll': entry}}, today=date(2026, 11, 11)
    )


@pytest.mark.parametrize('expiry', [None, [], {'surface': []}, {'surface': {'dead_lever': {}}}])
def test_read_lever_expiry_rejects_malformed_map(expiry):
    assert read_lever_manifest.expiry_errors({'surface': {'listen_poll': 5}}, expiry, today=date(2026, 11, 11))


@pytest.mark.parametrize(
    'values',
    [{'dead_lever': 100}, {'listen_poll': True}, {'listen_poll': -1}, {'listen_poll': 101}, {'listen_poll': 5.5}],
)
def test_read_lever_rejects_unknown_keys_and_invalid_percentages(values):
    with pytest.raises(ValueError):
        read_lever_manifest.parse_levers(json.dumps(values), 'synthetic')


def test_read_lever_partial_code_default_cannot_hide_behind_chart_inheritance(monkeypatch):
    monkeypatch.setitem(read_lever_manifest.DEFAULT_PERCENTAGES, 'listen_poll', 5)
    sources = {'code/defaults': dict(read_lever_manifest.DEFAULT_PERCENTAGES), 'chart/dev/batch-pipeline-worker': {}}
    errors = read_lever_manifest.expiry_errors(sources, {}, today=date(2026, 11, 11))
    assert any('code/defaults/listen_poll=5' in error for error in errors)
    assert any('chart/dev/batch-pipeline-worker/listen_poll=5' in error for error in errors)


@pytest.mark.parametrize(
    ('prefix', 'has_partials'),
    [
        ('base/', True),
        ('overlay/prod/', True),
        ('runtime/dev/', True),
        ('runtime/prod/', True),
        ('chart/dev/', True),
        ('chart/prod/', True),
    ],
)
def test_read_lever_expiry_covers_every_partial_source_surface(read_lever_sources, prefix, has_partials):
    policy, sources, _ = read_lever_sources
    selected = {surface: values for surface, values in sources.items() if surface.startswith(prefix)}
    assert selected
    for surface, values in selected.items():
        partials = {lever: value for lever, value in values.items() if 0 < value < 100}
        for lever in partials:
            expiry = copy.deepcopy(policy['lever_expiry'])
            del expiry[surface][lever]
            errors = read_lever_manifest.expiry_errors(sources, expiry, today=date(2026, 11, 11))
            assert any(f'{surface}/{lever}=' in error for error in errors)
    assert any(0 < value < 100 for values in selected.values() for value in values.values()) == has_partials


@pytest.mark.parametrize(
    'surface',
    [
        'runtime/prod/cloud_run/services/backend',
        'runtime/dev/gke/backend-listen',
        'chart/prod/backend-listen',
        'chart/prod/batch-pipeline-worker',
        'chart/dev/pusher',
    ],
)
def test_read_lever_parity_rejects_effective_drift(read_lever_sources, surface):
    policy, sources, expected = read_lever_sources
    changed = copy.deepcopy(sources)
    changed[surface]['listen_poll'] = 100
    assert read_lever_manifest.parity_errors(changed, expected, policy)


@pytest.mark.parametrize(
    'mutation',
    ['missing_surface', 'extra_surface', 'missing_allowlist', 'resolved_annotation', 'missing_note', 'stale_allowlist'],
)
def test_read_lever_parity_requires_exact_surfaces_and_reviewed_unresolved_annotations(read_lever_sources, mutation):
    policy, sources, expected = copy.deepcopy(read_lever_sources)
    if mutation == 'missing_surface':
        del sources['runtime/dev/gke/pusher']
    elif mutation == 'extra_surface':
        sources['runtime/prod/new-surface'] = {}
    elif mutation == 'missing_allowlist':
        policy['reviewed_inheritance'].clear()
    elif mutation == 'resolved_annotation':
        policy['reviewed_inheritance']['chart/dev/batch-pipeline-worker']['status'] = 'RESOLVED'
    elif mutation == 'missing_note':
        policy['reviewed_inheritance']['chart/dev/batch-pipeline-worker']['notes'] = ''
    else:
        policy['reviewed_inheritance']['chart/dev/unused'] = {}
    assert read_lever_manifest.parity_errors(sources, expected, policy)


@pytest.mark.parametrize('source', ['base', 'dev.overlay', 'prod.overlay', 'runtime', 'chart-dev', 'chart-prod'])
def test_read_lever_unknown_declaration_is_rejected_from_actual_source_files(tmp_path, source):
    """Exercise input discovery, not just the percentage helper, for every source family."""
    base = ROOT / 'deploy/runtime_env/_base.yaml'
    runtime = ROOT / 'deploy/runtime_env.yaml'
    inputs = ROOT / 'deploy/runtime_env'
    charts = ROOT / 'charts'
    kwargs = {}
    if source.startswith('chart-'):
        local_charts = tmp_path / 'charts'
        for chart in read_lever_manifest.CHARTS:
            (local_charts / chart).mkdir(parents=True)
            for path in (charts / chart).glob('*values.yaml'):
                (local_charts / chart / path.name).write_text(path.read_text())
        target = local_charts / 'pusher' / f'{source.removeprefix("chart-")}_omi_pusher_values.yaml'
        kwargs['charts_dir'] = local_charts
    elif source == 'base':
        target = tmp_path / '_base.yaml'
        target.write_text(base.read_text())
        kwargs['base_path'] = target
    elif source == 'runtime':
        target = tmp_path / 'runtime_env.yaml'
        target.write_text(runtime.read_text())
        kwargs['runtime_path'] = target
    else:
        for path in inputs.glob('*.yaml'):
            (tmp_path / path.name).write_text(path.read_text())
        target = tmp_path / f'{source}.yaml'
        # Dev currently has no lever literal: introduce one in a real service env block.
        if source == 'dev.overlay':
            doc = read_lever_manifest.composer._load_yaml(target)
            doc['overlay'].setdefault('cloud_run', {}).setdefault('services', {}).setdefault('backend', {}).setdefault(
                'env', {}
            )['FIRESTORE_READ_LEVERS'] = {'value': '{"dead_lever":100}'}
            target.write_text(yaml.safe_dump(doc))
        kwargs['runtime_env_dir'] = tmp_path
    if source != 'dev.overlay':
        target.write_text(target.read_text().replace('"action_items_page":100', '"dead_lever":100', 1))
    with pytest.raises(ValueError, match='unknown lever dead_lever'):
        read_lever_manifest.collect_sources(**kwargs)


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_allowance_intake_parking_is_bound_only_to_upload_roles(environment, monkeypatch):
    config = _repo_manifest()['environments'][environment]
    state = render_cloud_run_state(config, monkeypatch)
    rendered = {
        service: [entry['value'] for entry in target['env'] if entry['name'] == 'BATCH_ALLOWANCE_INTAKE_PARK_ENABLED']
        for service, target in state['services'].items()
    }
    assert rendered == {service: [value] for service, value in ALLOWANCE_INTAKE_PARK_BY_SERVICE.items()}


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_legacy_period_billing_is_declared_off_on_every_reader(environment, monkeypatch):
    """SCA-6157 (#26997) merges dark: the code default is on, so every reading role pins 'off'.

    backend-sync serves the GPU admission RPC; backend-integration serves provider STT, recovery,
    the allowance-hold release and projection. backend and backend-sync-backfill mount the same
    routers, so they are pinned too.
    """
    config = _repo_manifest()['environments'][environment]
    state = render_cloud_run_state(config, monkeypatch)
    rendered = {
        service: [entry['value'] for entry in target['env'] if entry['name'] == 'BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED']
        for service, target in state['services'].items()
    }
    assert set(rendered) >= {'backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'}
    assert rendered == {service: ['off'] for service in rendered}


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_post_seal_controls_are_rendered_on_every_cpu_reader(environment):
    config = _repo_manifest()['environments'][environment]
    renderer = runpy.run_path(str(RENDERER_SCRIPT), run_name='record_latency_renderer')
    flags = [
        'RECORD_FRESH_MERGE_ENABLED',
        'RECORD_NOTES_EAGER_ENABLED',
        'RECORD_FOLLOWUP_WAKE_ENABLED',
        'RECORD_SEAL_WAKE_PRESERVED_ENABLED',
    ]
    hosts = [config['gke']['backend-listen'], *config['cloud_run']['services'].values()]
    assert len(hosts) == 5
    for host in hosts:
        for key in flags:
            value = 'false' if key in {'RECORD_FRESH_MERGE_ENABLED', 'RECORD_NOTES_EAGER_ENABLED'} else 'true'
            assert host['env'][key] == {'value': value, 'category': 'ops_kill'}
            assert renderer['_render_env_entries']({key: host['env'][key]}) == [{'name': key, 'value': value}]


@pytest.mark.parametrize('env', ['dev', 'prod'])
def test_home_transcription_queue_hold_is_pinned_on_every_existing_host(env):
    manifest = _repo_manifest()
    config = manifest['environments'][env]
    targets = [
        config['gke']['backend-listen'],
        config['gke']['pusher'],
        *(
            config['cloud_run']['services'][name]
            for name in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration')
        ),
    ]
    for target in targets:
        assert target['env']['HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED'] == {'value': 'true', 'category': 'ops_kill'}
        assert target['env']['HOME_TRANSCRIPTION_MAX_AGE_SECONDS'] == {'value': '86400', 'category': 'config'}
    for name in ('backend-listen', 'pusher'):
        values = yaml.safe_load((ROOT.parent / config['gke'][name]['values_file']).read_text())
        chart_env = {entry['name']: entry.get('value') for entry in values['env']}
        assert chart_env['HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED'] == 'true'
        assert chart_env['HOME_TRANSCRIPTION_MAX_AGE_SECONDS'] == '86400'


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_quality_push_switches_are_bound_on_every_owning_backend_host(environment):
    config = _repo_manifest()['environments'][environment]
    expected = {'value': 'true', 'category': 'ops_kill'}
    assert config['gke']['pusher']['env']['PUSHER_RECORD_SEAL_PENDING_RETRY_BOUND_ENABLED'] == expected
    renderer = runpy.run_path(str(RENDERER_SCRIPT), run_name='quality_push_switch_renderer')
    for host, key in [
        (config['gke']['pusher'], 'PUSHER_RECORD_SEAL_PENDING_RETRY_BOUND_ENABLED'),
    ]:
        assert renderer['_render_env_entries']({key: host['env'][key]}) == [{'name': key, 'value': 'true'}]
    classification = json.loads((ROOT.parent / 'config/deployment-setting-classification.json').read_text())
    hosts = [config['gke']['backend-listen']]
    hosts.extend(
        config['cloud_run']['services'][name]
        for name in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration')
    )
    for host in hosts:
        for key in (
            'RECORD_SEAL_REPAIR_FRESH_ENABLED',
            'BATCH_HELD_DEAD_LETTER_ENABLED',
            'BATCH_PARKED_JOB_SWEEPER_ENABLED',
            'RECORD_INTAKE_AGE_PRIORITY_ENABLED',
        ):
            assert key in classification['kinds']['config']
            assert host['env'][key] == expected
            assert renderer['_render_env_entries']({key: host['env'][key]}) == [{'name': key, 'value': 'true'}]
    assert 'RECORD_SEAL_REPAIR_FRESH_ENABLED' not in config['gke']['pusher']['env']


def _assert_record_close_listener_bindings(config):
    # main.py defaults to ALL: every declared backend service can mount /v4/listen.
    hosts = [config['gke']['backend-listen'], config['gke']['pusher']]
    hosts.extend(config['cloud_run']['services'].values())
    expected = {'value': 'true', 'category': 'ops_kill'}
    for host in hosts:
        assert host['env'].get('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED') == {'value': 'false', 'category': 'rollout'}
        assert host['env'].get('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_PERCENT') == {
            'value': '100',
            'category': 'rollout',
        }
        assert host['env'].get('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_UID_SHA256S') == {
            'value': '',
            'category': 'rollout',
        }
        assert host['env'].get('PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED') == expected


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_record_close_notify_bound_on_all_listener_hosts(environment):
    config = _repo_manifest()['environments'][environment]
    _assert_record_close_listener_bindings(config)
    classification = json.loads((ROOT.parent / 'config/deployment-setting-classification.json').read_text())
    assert 'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED' in classification['kinds']['config']
    for host in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'):
        missing = copy.deepcopy(config)
        del missing['cloud_run']['services'][host]['env']['PUSHER_RECORD_CLOSE_NOTIFY_ENABLED']
        with pytest.raises(AssertionError):
            _assert_record_close_listener_bindings(missing)


@pytest.fixture(scope='module')
def listener_close_runtime_yaml():
    validator = load_validator()
    parsed = {validator.DEFAULT_MANIFEST: validator._load_yaml(validator.DEFAULT_MANIFEST)}

    def load(path):
        if path not in parsed:
            parsed[path] = validator._load_yaml(path)
        return copy.deepcopy(parsed[path])

    return load


@pytest.mark.parametrize(
    'key,value',
    [
        ('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED', 'false'),
        ('PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED', 'true'),
        ('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_PERCENT', '100'),
        ('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_UID_SHA256S', ''),
    ],
)
def test_cloud_run_runtime_rejects_missing_listener_close_binding(
    tmp_path, monkeypatch, listener_close_runtime_yaml, key, value
):
    validator = load_validator()
    # Each case mutates the rendered JSON. Reuse the parsed YAML inputs to
    # exercise all missing bindings without repeatedly parsing the fleet manifest.
    monkeypatch.setattr(manifest_validation, '_load_yaml', listener_close_runtime_yaml)
    payload = with_cloud_run_oauth_secrets(_MISSING_GATEWAY_CLOUD_RUN_STATE)
    payload = payload.replace(json.dumps({'name': key, 'value': value}) + ',', '')
    path = tmp_path / 'missing-close-switch.json'
    path.write_text(payload)
    errors = validator.validate_runtime_env(env='dev', cloud_run_state_path=path)
    assert {(error.scope, error.message) for error in errors} == {
        ('cloud_run/backend', 'missing env OMI_LLM_GATEWAY_URL'),
        *(('cloud_run/' + name, 'missing env ' + key) for name in ('backend', 'backend-sync', 'backend-integration')),
    }


@pytest.mark.parametrize(('environment', 'enabled'), [('dev', 'false'), ('prod', 'true')])
def test_future_capture_clamp_respects_backend_and_backfill_preservation_pins(environment, enabled):
    config = _repo_manifest()['environments'][environment]
    hosts = {'backend-listen': config['gke']['backend-listen'], **config['cloud_run']['services']}
    assert len(hosts) == 5
    renderer = runpy.run_path(str(RENDERER_SCRIPT), run_name='future_capture_staged_renderer')
    for name, host in hosts.items():
        # SCA-3555: backend keeps the live value until its SCA-3501 activation step.
        # SCA-3544: backfill preserves false during its catch-up.
        host_value = 'false' if name in ('backend', 'backend-sync-backfill') else enabled
        assert host['env']['SYNC_FUTURE_CAPTURE_CLAMP_ENABLED'] == {'value': host_value, 'category': 'rollout'}
        # Render this host's own manifest entry (not the expected literal).
        entry = {'SYNC_FUTURE_CAPTURE_CLAMP_ENABLED': host['env']['SYNC_FUTURE_CAPTURE_CLAMP_ENABLED']}
        assert renderer['_render_env_entries'](entry) == [
            {'name': 'SYNC_FUTURE_CAPTURE_CLAMP_ENABLED', 'value': host_value}
        ]
    values = yaml.safe_load((ROOT.parent / config['gke']['backend-listen']['values_file']).read_text())
    assert {entry['name']: entry.get('value') for entry in values['env']}[
        'SYNC_FUTURE_CAPTURE_CLAMP_ENABLED'
    ] == enabled


@pytest.mark.parametrize('service', ['all', 'backend-sync'])
def test_control_sync_routing_validates_deployed_values_without_changing_manifest(tmp_path, monkeypatch, service):
    from scripts.sync_backfill_routing import compose_rendered_routing, read_routing

    validator = load_validator()
    manifest = validator._load_yaml(validator.DEFAULT_MANIFEST)
    # Exercise each validation against the same parsed input without reparsing
    # the full fleet manifest on every call.
    monkeypatch.setattr(
        manifest_validation,
        '_load_yaml',
        lambda path: manifest if path == validator.DEFAULT_MANIFEST else validator._load_yaml(path),
    )
    config = validator._get_env_config(manifest, 'prod')
    original = copy.deepcopy(config)
    overlay = tmp_path / 'routing.env'
    overlay.write_text(
        'SYNC_BACKFILL_TASKS_QUEUE=control-current\n'
        'SYNC_BACKFILL_TASKS_HANDLER_URL=https://backfill.example.invalid/v2/sync-jobs/run\n'
        'SYNC_BACKFILL_TASKS_OIDC_AUDIENCE=https://backfill.example.invalid/v2/sync-jobs/run\n'
    )
    state = compose_rendered_routing(render_cloud_run_state(config, monkeypatch), read_routing(overlay))
    path = tmp_path / 'state.json'
    path.write_text(json.dumps(state))
    mismatches = validator.validate_runtime_env(env='prod', cloud_run_state_path=path, cloud_run_service=service)
    assert any('SYNC_BACKFILL_TASKS_QUEUE' in e.message for e in mismatches), [(e.scope, e.message) for e in mismatches]
    assert (
        validator.validate_runtime_env(
            env='prod', cloud_run_state_path=path, cloud_run_service=service, sync_routing_env_path=overlay
        )
        == []
    )
    assert config == original
    assert validator.validate_runtime_env(
        env='prod', cloud_run_state_path=path, cloud_run_service='backend-integration', sync_routing_env_path=overlay
    )[0].message == ('sync routing overlay outside selected service scope')


@pytest.mark.parametrize(
    ('lever', 'drift'), [('bpp_decision_cache', 100), ('privacy_checks_shadow', 10), ('bpp_owner_memo_enforce', 100)]
)
def test_read_lever_parity_rejects_unapproved_worker_privacy_values(read_lever_sources, lever, drift):
    policy, sources, expected = read_lever_sources
    changed = copy.deepcopy(sources)
    worker = 'chart/prod/batch-pipeline-worker'
    assert changed[worker][lever] == 0
    changed[worker][lever] = drift
    assert any(worker in error for error in read_lever_manifest.parity_errors(changed, expected, policy))


def _listen_drift_manifest(validator, monkeypatch):
    manifest = copy.deepcopy(validator._load_yaml(validator.DEFAULT_MANIFEST))
    listen_env = manifest['environments']['prod']['gke']['backend-listen']['env']
    key = next(k for k, v in listen_env.items() if isinstance(v, dict) and v.get('value') in ('true', 'false'))
    listen_env[key] = {**listen_env[key], 'value': 'drifted'}
    monkeypatch.setattr(
        manifest_validation,
        '_load_yaml',
        lambda path: manifest if path == validator.DEFAULT_MANIFEST else validator._load_yaml(path),
    )
    return validator._get_env_config(manifest, 'prod')


def test_every_selector_checks_listen_drift(tmp_path, monkeypatch):
    """A Cloud Run selector never skips the GKE listen drift check."""
    validator = load_validator()
    config = _listen_drift_manifest(validator, monkeypatch)
    state = render_cloud_run_state(config, monkeypatch)
    path = tmp_path / 'state.json'
    path.write_text(json.dumps(state))

    def errors(service):
        return validator.validate_runtime_env(env='prod', cloud_run_state_path=path, cloud_run_service=service)

    assert any(e.scope == 'gke/backend-listen' for e in errors('all'))
    assert any(e.scope == 'gke/backend-listen' for e in errors('backend-integration'))
