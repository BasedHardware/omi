"""Tests for metadata-only pusher ConfigMap/Secret deployment preflight."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import textwrap
from types import SimpleNamespace

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_pusher_config_references.py"
CLASSIFICATION = SCRIPT.parents[2] / "config" / "deployment-setting-classification.json"


@pytest.fixture
def preflight() -> SimpleNamespace:
    return SimpleNamespace(**runpy.run_path(str(SCRIPT)))


@pytest.fixture(scope="module")
def dev_pusher_contract_baseline() -> tuple[dict, tuple]:
    module = SimpleNamespace(**runpy.run_path(str(SCRIPT)))
    return module.rendered_pusher_deployment("dev"), module.dev_pusher_binding_contract()


@pytest.fixture(autouse=True)
def fast_safe_yaml_for_contract_fixtures(monkeypatch):
    # Identical safe schema; avoid Python tokenization of full chart/manifests.
    monkeypatch.setattr(yaml, 'safe_load', lambda stream: yaml.load(stream, Loader=yaml.CSafeLoader))


@pytest.fixture(scope='module')
def intake_priority_bindings():
    root = SCRIPT.parents[2]
    manifest = yaml.safe_load((root / 'backend/deploy/runtime_env.yaml').read_text())['environments']
    classification = json.loads(CLASSIFICATION.read_text())['kinds']['config']
    cohost = runpy.run_path(str(root / 'backend/scripts/verify_pusher_cohost_env_diff.py'))
    return manifest, classification, cohost['_BATCH_PIPELINE_LISTEN_ONLY']


def deployment(refs: list[dict]) -> list[dict]:
    return [{"kind": "Deployment", "spec": {"template": {"spec": {"containers": [{"envFrom": refs}]}}}}]


def test_extracts_object_and_key_names_without_values(preflight: SimpleNamespace):
    refs = preflight.references({"env": [{"valueFrom": {"secretKeyRef": {"name": "safe-name", "key": "KEY"}}}]})
    assert refs == {("secret", "safe-name", "KEY")}


def test_optional_secret_key_requires_only_the_secret_object(preflight: SimpleNamespace):
    # SCA-8182: PUSHER_SHARED_SECRET is mounted optional before its key exists.
    refs = preflight.references(
        {"env": [{"valueFrom": {"secretKeyRef": {"name": "safe-name", "key": "LATER", "optional": True}}}]}
    )
    assert refs == {("secret", "safe-name", None)}


@pytest.mark.parametrize("environment", ["dev", "prod"])
def test_rendered_pusher_shared_secret_key_is_not_a_required_key(preflight: SimpleNamespace, environment: str):
    refs = preflight.pusher_references(environment)
    assert not any(key == "PUSHER_SHARED_SECRET" for _kind, _name, key in refs)
    assert ("secret", f"{environment}-omi-backend-secrets", None) in refs


def test_rejects_missing_required_configmap_fixture(monkeypatch, preflight: SimpleNamespace):
    monkeypatch.setitem(
        preflight.pusher_references.__globals__,
        "render",
        lambda _env: deployment([{"secretRef": {"name": "dev-omi-backend-secrets"}}]),
    )
    with pytest.raises(RuntimeError, match="configmap/dev-omi-backend-config"):
        preflight.pusher_references("dev")


def test_accepts_expected_dev_reference_fixture(monkeypatch, preflight: SimpleNamespace):
    monkeypatch.setitem(
        preflight.pusher_references.__globals__,
        "render",
        lambda _env: deployment(
            [
                {"configMapRef": {"name": "dev-omi-backend-config"}},
                {"secretRef": {"name": "dev-omi-backend-secrets"}},
            ]
        ),
    )
    assert preflight.pusher_references("dev") == {
        ("configmap", "dev-omi-backend-config", None),
        ("secret", "dev-omi-backend-secrets", None),
    }


def test_rendered_dev_pusher_values_reference_configured_redis_host_key(preflight: SimpleNamespace):
    assert ("configmap", "dev-omi-backend-config", "REDIS_DB_HOST") in preflight.pusher_references("dev")


def test_rendered_prod_pusher_values_use_literal_memorystore_redis_host(preflight: SimpleNamespace):
    refs = preflight.pusher_references("prod")
    assert ("configmap", "prod-omi-backend-config", "REDIS_DB_HOST") not in refs
    assert ("configmap", "prod-omi-backend-config", "PROACTIVITY_REDIS_HOST") not in refs
    assert ("secret", "prod-omi-backend-secrets", "REDIS_MEMORYSTORE_AUTH") in refs
    assert ("secret", "prod-omi-backend-secrets", "REDIS_MEMORYSTORE_CA_CERT") in refs
    literals = preflight.literal_pusher_values(preflight.rendered_pusher_deployment("prod"))
    assert literals["REDIS_DB_HOST"] == "172.25.30.4"
    assert literals["PROACTIVITY_REDIS_HOST"] == "172.25.30.4"


def test_rendered_dev_pusher_redis_host_clears_legacy_secret_source(preflight: SimpleNamespace):
    environment = "dev"
    deployment = next(document for document in preflight.render(environment) if document.get("kind") == "Deployment")
    env = deployment["spec"]["template"]["spec"]["containers"][0]["env"]
    redis_host = next(item for item in env if item["name"] == "REDIS_DB_HOST")
    redis_password = next(item for item in env if item["name"] == "REDIS_DB_PASSWORD")

    assert redis_host["valueFrom"] == {
        "configMapKeyRef": {"name": f"{environment}-omi-backend-config", "key": "REDIS_DB_HOST"},
        "secretKeyRef": None,
    }
    assert redis_password["valueFrom"] == {
        "secretKeyRef": {"name": f"{environment}-omi-backend-secrets", "key": "REDIS_DB_PASSWORD"}
    }


def test_rendered_dev_pusher_google_client_id_clears_legacy_secret_source(preflight: SimpleNamespace):
    environment = "dev"
    deployment = next(document for document in preflight.render(environment) if document.get("kind") == "Deployment")
    env = deployment["spec"]["template"]["spec"]["containers"][0]["env"]
    google_client_id = next(item for item in env if item["name"] == "GOOGLE_CLIENT_ID")
    google_client_secret = next(item for item in env if item["name"] == "GOOGLE_CLIENT_SECRET")

    assert google_client_id["valueFrom"] == {
        "configMapKeyRef": {"name": f"{environment}-omi-backend-config", "key": "GOOGLE_CLIENT_ID"},
        "secretKeyRef": None,
    }
    assert google_client_secret["valueFrom"] == {
        "secretKeyRef": {"name": f"{environment}-omi-backend-secrets", "key": "GOOGLE_CLIENT_SECRET"}
    }


@pytest.mark.parametrize("environment", ["dev", "prod"])
def test_rendered_pusher_typesense_host_clears_legacy_secret_source(preflight: SimpleNamespace, environment: str):
    deployment = next(document for document in preflight.render(environment) if document.get("kind") == "Deployment")
    env = deployment["spec"]["template"]["spec"]["containers"][0]["env"]
    typesense_host = next(item for item in env if item["name"] == "TYPESENSE_HOST")
    typesense_api_key = next(item for item in env if item["name"] == "TYPESENSE_API_KEY")

    assert typesense_host["valueFrom"] == {
        "configMapKeyRef": {"name": f"{environment}-omi-backend-config", "key": "TYPESENSE_HOST"},
        "secretKeyRef": None,
    }
    assert typesense_api_key["valueFrom"] == {
        "secretKeyRef": {"name": f"{environment}-omi-backend-secrets", "key": "TYPESENSE_API_KEY"}
    }


def test_typesense_and_google_binding_classifications_are_explicit():
    kinds = json.loads(CLASSIFICATION.read_text(encoding="utf-8"))["kinds"]

    assert "TYPESENSE_HOST" in kinds["config"]
    assert {"TYPESENSE_API_KEY", "GOOGLE_CLIENT_SECRET"}.issubset(kinds["secret"])


def test_standalone_pusher_reconciles_non_secret_config_before_preflight():
    """Static workflow contract: reconciliation makes rendered references live before Helm."""
    workflow = (SCRIPT.parents[2] / ".github/workflows/gcp_backend_pusher.yml").read_text(encoding="utf-8")
    required_config = {
        "CONVERSATION_SUMMARIZED_APP_IDS",
        "GOOGLE_CLIENT_ID",
        "MCP_AUTHORIZATION_SERVER_URL",
        "MCP_OAUTH_CHATGPT_CLIENT_ID",
        "MCP_OAUTH_CHATGPT_REDIRECT_URIS",
        "MCP_OAUTH_PUBLIC_CLIENT_ID",
        "MCP_OAUTH_PUBLIC_REDIRECT_URIS",
        "MCP_RESOURCE_URL",
        "RAPID_API_HOST",
        "REDIS_DB_HOST",
        "STT_PRERECORDED_MODEL",
        "PRERECORDED_SONIOX_FAILOVER_ENABLED",
        "STT_SERVICE_MODELS",
        "TYPESENSE_HOST",
        "TWILIO_ACCOUNT_SID",
        "TWILIO_API_KEY_SID",
        "TWILIO_TWIML_APP_SID",
        "X_OAUTH_CLIENT_ID",
        "X_OAUTH_REDIRECT_URI",
    }
    prod_only_config = {
        "ACCOUNT_DELETION_HANDLER_URL",
        "MCP_OAUTH_CLAUDE_CLIENT_ID",
        "MCP_OAUTH_CLAUDE_CLIENT_NAME",
        "MCP_OAUTH_CLAUDE_REDIRECT_URIS",
        "SYNC_TASKS_HANDLER_URL",
        "SYNC_TASKS_INVOKER_SA",
    }

    resolve_index = workflow.index("- name: Resolve production pusher runtime targets")
    reconcile_index = workflow.index("- name: Apply non-secret pusher runtime config")
    existing_preflight_index = workflow.index("- name: Preflight existing pusher ConfigMap and Secret references")
    preflight_index = workflow.index("- name: Verify reconciled pusher ConfigMap and Secret references")
    helm_index = workflow.index("helm -n ${{ vars.ENV }}-omi-backend upgrade --install")
    reconcile = workflow[reconcile_index:preflight_index]

    assert resolve_index < existing_preflight_index < reconcile_index < preflight_index < helm_index
    assert all(f"          {name}:" in reconcile for name in required_config | prod_only_config)
    assert "backend/scripts/deploy-backend-config.sh" in reconcile
    assert "secrets." not in reconcile


def test_rendered_prod_pusher_carries_only_admitted_firestore_switches(preflight: SimpleNamespace):
    deployment = preflight.rendered_pusher_deployment("prod")
    literals = preflight.literal_pusher_values(deployment)
    expected = {
        "PUSHER_CREATOR_FILTER_FIRST": "true",
        "LISTEN_LIFECYCLE_EPOCH": "on",
        "LIVE_PRIVACY_LEASE": "shadow",
        "LIVE_PRIVACY_LEASE_SERVE_PERCENT": "0",
        "LIVE_PRIVACY_LEASE_TOMBSTONES": "false",
    }
    assert {key: literals.get(key) for key in expected} == expected
    entries = preflight.pusher_env_entries(deployment)
    assert "BATCH_READY_COUNT_CAP_ENABLED" not in entries
    assert "DELETION_MARKER_FOUND_CACHE" not in entries


def test_rendered_dev_pusher_direct_bindings_match_source_contract(preflight: SimpleNamespace):
    deployment = preflight.rendered_pusher_deployment("dev")
    expected, literals, clear_historical_secret = preflight.dev_pusher_binding_contract()
    swift = (SCRIPT.parents[2] / "desktop/macos/Desktop/Sources/PostHogManager.swift").read_text(encoding="utf-8")
    public_token = re.search(r'apiKey = "(phc_[^"]+)"', swift)[1]

    assert preflight.direct_pusher_bindings(deployment) == expected
    assert {name: preflight.literal_pusher_values(deployment)[name] for name in literals} == literals
    assert literals == {
        "CLOUD_ADMISSION_GATE_ENABLED": "false",
        "EPISODE_COMPOSER_DEFAULT_CONTEXT_ENABLED": "true",
        "HOME_SETTLED_EMPTY_WIRE_ENABLED": "true",
        "CONVERSATION_NOTES_SCALED_DETAIL_ENABLED": "true",
        # Dev-only canary (lead2 2afa3e); prod stays "0".
        "PUSHER_STORAGE_PCM_BUDGET_MB": "512",
        # SCA-6366: the listen lifecycle epoch ships on (kill switch: shadow or off).
        "LISTEN_LIFECYCLE_EPOCH": "on",
        # SCA-3508 L1 ships shadow; tombstone reuse and found-status caching ship off.
        "LIVE_PRIVACY_LEASE": "shadow",
        "LIVE_PRIVACY_LEASE_SERVE_PERCENT": "0",
        "LIVE_PRIVACY_LEASE_TOMBSTONES": "false",
        "DELETION_MARKER_FOUND_CACHE": "false",
        "BPP_FENCE_PRECONDITION_EXEMPT": "true",
        "CONVERSATION_TERMINAL_FAMILY_MODE": "on",
        "BPP_FENCE_PRECONDITION_EXEMPT": "true",
        "PUSHER_CREATOR_FILTER_FIRST": "true",
        "PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED": "true",
        "BPP_FENCE_PRECONDITION_EXEMPT": "true",
        "BATCH_READY_COUNT_CAP_ENABLED": "true",
        "SYNC_RECORD_COVERAGE_WAIT_MEMO": "true",
        "SYNC_RECORD_WAIT_MEMO_FIRST": "true",
        "SYNC_RECORD_DECODE_FAILURE_MEMO": "true",
        "HOME_TRANSCRIPTION_PRESENTATION_GATE": "true",
        "HOME_TRANSCRIPTION_DEADLINE_SECONDS": "7200",
        "HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED": "true",
        "HOME_TRANSCRIPTION_MAX_AGE_SECONDS": "86400",
        "PUSHER_RECORD_SEAL_PENDING_RETRY_BOUND_ENABLED": "true",
        "PUSHER_RECORD_CLOSE_NOTIFY_ENABLED": "false",
        "PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_PERCENT": "100",
        "PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_UID_SHA256S": "",
        "PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED": "true",
        "PUSHER_RECORD_SEAL_WAKE_ENABLED": "true",
        "HOME_PROCESSING_MAX_AGE_SECONDS": "21600",
        "RECORD_SEAL_OVERLAP_TRIM_ENABLED": "true",
        "LISTEN_QUIET_FINALIZATION_ENABLED": "true",
        "STT_CAP_DISPATCH_ENFORCEMENT": "false",
        "STT_CAP_DISPATCH_COHORT": "",
        "STT_CAP_DISPATCH_LANES": "live",
        "BATCH_LIVE_STT_RETIRE_PERCENT": "0",
        "BATCH_PIPELINE_READ_ONLY_METRICS_ENABLED": "false",
        "BATCH_PIPELINE_PROJECTION_TIMING_ENABLED": "false",
        "BATCH_PIPELINE_PROJECTION_GHOST_SETTLE_COHORT": "g1",
        "FIRST_SUMMARY_PRESERVE_ADMITTED_ENABLED": "false",
        "BATCH_PIPELINE_LIVE_ADMISSION_ENABLED": "false",
        "DEMAND_PROCESSING_ENABLED": "false",
        "DEMAND_PROCESSING_LAZY_ENABLED": "false",
        "DEMAND_PROCESSING_TOOL_ENABLED": "false",
        "DEMAND_PROCESSING_SURFACE_REPORTING_ENABLED": "false",
        "DEMAND_PROCESSING_UID_ALLOWLIST": "",
        "DEMAND_PROCESSING_PERCENT": "0",
        "PLAYBACK_ON_DEMAND_ENABLED": "true",
        "AUDIO_ARCHIVE_LIVE_ENABLED": "true",
        "AUDIO_ARCHIVE_READ_ENABLED": "true",
        "AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED": "false",
        "AUDIO_ARCHIVE_PERCENT": "0",
        "AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT": "0",
        "BUCKET_AUDIO_DERIVED": "",
        "ACTION_ITEM_REFRESH_PRESERVE_ENABLED": "true",
        "BUCKET_SCREEN_FRAMES": "based-hardware-prod-screen-frames",
        "BUCKET_OBJECT_LAKE": "omi-dev-object-lake-uc1",
        "OBJECT_LAKE_KMS_KEY": "projects/based-hardware-dev/locations/us-central1/keyRings/object-lake/cryptoKeys/space-deks",
        "OBJECT_LAKE_WRITE_ENABLED": "false",
        "OBJECT_LAKE_WRITE_PERCENT": "0",
        "OBJECT_LAKE_READ_ENABLED": "true",
        "OBJECT_LAKE_INLINE_MAX_BYTES": "4096",
        "CONVERSATION_RELEVANCE_JEV_PERCENT": "0",
        "DREAM_AGENT_ELIGIBILITY": "allowlist",
        "DREAM_AGENT_UID_ALLOWLIST": "",
        "DREAM_ON_DEMAND_ENABLED": "true",
        "CONVERSATION_SMART_MERGE_FLATTEN_ENABLED": "true",
        "OMI_SHAPED_AGENT_MODE": "on",
        "CAPTURE_GROUP_CONTAINMENT_MODE": "off",
        "NOTES_PACKET_V2_MODE": "off",
        "CALLS_RECAP_MODE": "off",
        "CLIENT_SUMMARIES_AT_CAP_ENABLED": "true",
        "FIRESTORE_READ_LEVERS": '{"action_items_page":100,"action_items_ttl120":100,"backfill_task_reads":100,"bpp_decision_cache":0,"bpp_generation_memo":100,"candidates_page":100,"canonical_statuses_dedupe":100,"conversation_list_cursor":100,"deletion_marker_cache":100,"finjob_candidate_queries":100,"historical_scan_memo":100,"ledger_purge_coalesce":100,"lifecycle_record_pending_head":5,"mcp_conversation_cards_cache":100,"memory_list_index_window":100,"people_scan_dedupe":100,"privacy_checks_shadow":0,"privacy_ttl60":0,"queue_age_sample_budget":100,"request_read_dedupe":100,"serving_config_cache":100,"singleton_loops":100,"subscription_cache":100,"sync_snapshot_resolve_cache":100,"usage_month_cache":0,"usage_month_total":0}',
        "FSR_QUEUE_AGE_PUBLISHER": "0",
        "FSR_QUEUE_AGE_LEASE_SECONDS": "120",
        "FSR_LEADER_LEASE_TTL_SECONDS": "0",
        "DELETION_WIPE_RECONCILE_INTERVAL_SECONDS": "300",
        "FSR_DELETION_NEGATIVE_TTL_SECONDS": "30",
        "FSR_USAGE_MONTH_TTL_SECONDS": "60",
        "FSR_USAGE_MONTH_TOTAL_EPOCH": "v1",
        "FSR_SUBSCRIPTION_TTL_SECONDS": "55",
        "FSR_SERVING_CONFIG_TTL_SECONDS": "60",
        "ACTION_ITEMS_PAGE_CACHE_TTL_SECONDS": "30",
        "CANDIDATES_COMPATIBILITY_CACHE_TTL_SECONDS": "30",
        "GOOGLE_CLOUD_PROJECT": "based-hardware-dev",
        "HOSTED_LID_API_URL": "",
        "HOSTED_PARAKEET_API_URL": "http://parakeet.omiapi.com",
        "HOSTED_SPEAKER_EMBEDDING_API_URL": "http://diarizer.omiapi.com:80",
        "LLM_GATEWAY_ACCOUNTING_ENABLED": "true",
        "LIVE_CAPTURE_WINDOW_MERGE_UNION": "false",
        "LIVE_CAPTURE_WINDOW_TRANSLATOR_SENDS": "false",
        "SONIOX_CAPTURE_AXIS_DIAGNOSTICS": "false",
        "SONIOX_WIRE_LEDGER": "false",
        "MEETING_NOTES_EVIDENCE_WAIT_SECONDS": "25",
        "MEMORY_ENABLED": "on",
        "OMI_CUSTOMER_DATA_PROJECT": "based-hardware",
        # SCA-6184: dev Pusher reads the single-region Firestore data plane (#27379).
        "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID": "omi-uc1",
        "OMI_ENV_STAGE": "dev",
        "OMI_LLM_CHAT_AGENT_ROUTE": "gateway",
        "OMI_LLM_GATEWAY_ALLOW_DIRECT_MODEL_EXCEPTION": "false",
        "OMI_LLM_GATEWAY_FEATURE_MODE": "gateway",
        "OMI_LLM_GATEWAY_URL": "http://dev-omi-llm-gateway.dev-omi-backend.svc.cluster.local:8080",
        "PROACTIVITY_V2_POSTHOG_TOKEN": public_token,
        "PROACTIVITY_V2_POSTHOG_HOST": "https://us.posthog.com",
        "STT_PRERECORDED_MODEL": "parakeet,modulate-velma-2",
        "PRERECORDED_SONIOX_FAILOVER_ENABLED": "true",
        "STT_SERVICE_MODELS": "modulate-velma-2,soniox",
        "TRANSCRIPTION_SHADOW_DAILY_AUDIO_HOURS": "1",
        "TRANSCRIPTION_SHADOW_ENABLED": "true",
        "TRANSCRIPTION_SHADOW_KILL_SWITCH": "false",
        "TRANSCRIPTION_SHADOW_PERCENT": "0",
        "TRANSCRIPTION_SHADOW_UID_ALLOWLIST": "omi-release-probe",
    }
    assert clear_historical_secret == {"REDIS_DB_HOST", "GOOGLE_CLIENT_ID", "TYPESENSE_HOST"}
    assert preflight.validate_dev_pusher_binding_contract(deployment) == []


@pytest.mark.parametrize(
    "env_name",
    ["PROACTIVITY_V2_POSTHOG_TOKEN", "PROACTIVITY_V2_POSTHOG_HOST", "BATCH_PIPELINE_PROJECTION_GHOST_SETTLE_COHORT"],
)
@pytest.mark.parametrize("mutation", ["missing", "changed", "secret"])
def test_dev_pusher_literal_contracts_reject_rendered_drift(
    monkeypatch,
    preflight: SimpleNamespace,
    dev_pusher_contract_baseline: tuple[dict, tuple],
    env_name: str,
    mutation: str,
):
    deployment = copy.deepcopy(dev_pusher_contract_baseline[0])
    monkeypatch.setitem(
        preflight.validate_dev_pusher_binding_contract.__globals__,
        "dev_pusher_binding_contract",
        lambda: dev_pusher_contract_baseline[1],
    )
    env = deployment["spec"]["template"]["spec"]["containers"][0]["env"]
    entry = next(item for item in env if item["name"] == env_name)
    if mutation == "missing":
        env.remove(entry)
    elif mutation == "changed":
        entry["value"] = "disabled"
    else:
        del entry["value"]
        entry["valueFrom"] = {"secretKeyRef": {"name": "dev-omi-backend-secrets", "key": env_name}}

    failures = preflight.validate_dev_pusher_binding_contract(deployment)
    if mutation == "changed":
        assert any(f"literal contract mismatch for {env_name}:" in failure for failure in failures)
    else:
        assert f"dev pusher literal contract missing rendered value for {env_name}" in failures
    if mutation == "secret":
        assert f"dev pusher binding contract has unclassified rendered binding for {env_name}" in failures


def test_prod_pusher_retires_self_hosted_deepgram_without_changing_cloud_policy(preflight: SimpleNamespace):
    deployment = preflight.rendered_pusher_deployment("prod")
    bindings = preflight.direct_pusher_bindings(deployment)
    literals = preflight.literal_pusher_values(deployment)

    # Deepgram retired 2026-08-27: the cloud credential binding is gone too.
    assert "DEEPGRAM_API_KEY" not in bindings
    assert "SPEAKER_MATCH_SCORES_ENABLED" not in literals
    assert literals["CONVERSATION_RELEVANCE_JEV_PERCENT"] == "100"
    for retired in (
        "CONVERSATION_RELEVANCE_JEV_ENABLED",
        "CONVERSATION_RELEVANCE_JEV_SHADOW_PERCENT",
        "CONVERSATION_RELEVANCE_JEV_SHADOW_DAILY_CAP",
        "CONVERSATION_RELEVANCE_JEV_UID_ALLOWLIST",
        "CONVERSATION_RELEVANCE_KEEP_ALL_PERCENT",
        "CONVERSATION_SMART_MERGE_WALLCLOCK_GAP_MODE",
        "MEMORY_OWNER_JEV_FLIP_ENABLED",
        "MEMORY_OWNER_JEV_FLIP_PERCENT",
        "MEMORY_OWNER_JEV_SHADOW_PERCENT",
        "MEMORY_OWNER_JEV_SHADOW_DAILY_CAP",
        "DESKTOP_PENDANT_CALL_LINK_MODE",
        "DESKTOP_PENDANT_CALL_LINK_PERCENT",
        "DEEPGRAM_SELF_HOSTED_ENABLED",
        "DEEPGRAM_SELF_HOSTED_URL",
    ):
        assert retired not in literals
    assert literals["STT_SERVICE_MODELS"] == "modulate-velma-2,soniox"


def test_dev_pusher_literal_policy_rejects_stale_deepgram_model(preflight: SimpleNamespace):
    deployment = copy.deepcopy(preflight.rendered_pusher_deployment("dev"))
    env = deployment["spec"]["template"]["spec"]["containers"][0]["env"]
    stt_models = next(item for item in env if item["name"] == "STT_SERVICE_MODELS")
    stt_models["value"] = "modulate-velma-2"

    assert preflight.validate_dev_pusher_binding_contract(deployment) == [
        "dev pusher literal contract mismatch for STT_SERVICE_MODELS: "
        "expected 'modulate-velma-2,soniox', got 'modulate-velma-2'"
    ]


def test_dev_pusher_contract_requires_typesense_host_secret_clear(preflight: SimpleNamespace):
    deployment = copy.deepcopy(preflight.rendered_pusher_deployment("dev"))
    env = deployment["spec"]["template"]["spec"]["containers"][0]["env"]
    typesense_host = next(item for item in env if item["name"] == "TYPESENSE_HOST")
    del typesense_host["valueFrom"]["secretKeyRef"]

    assert preflight.validate_dev_pusher_binding_contract(deployment) == [
        "dev pusher binding contract must clear historical Secret source for TYPESENSE_HOST"
    ]


@pytest.mark.skipif(shutil.which("kubectl") is None, reason="kubectl is required for the local strategic-merge fixture")
@pytest.mark.parametrize(
    ("environment", "env_name"),
    [
        ("dev", "REDIS_DB_HOST"),
        ("dev", "GOOGLE_CLIENT_ID"),
        ("dev", "TYPESENSE_HOST"),
        ("prod", "TYPESENSE_HOST"),
    ],
)
def test_historical_secret_named_env_upgrade_uses_kubernetes_strategic_merge(
    tmp_path: Path, preflight: SimpleNamespace, environment: str, env_name: str
):
    """Exercise Kubernetes' named-env strategic merge behavior without a cluster.

    Helm emits the new named env item for the release update. The fixture starts
    with the historical live Secret source and applies that item through
    Kustomize's Kubernetes strategic-merge implementation. Without an explicit
    null, the nested valueFrom map retains the Secret source and produces the
    invalid dual-source representation. The explicit null removes it while
    retaining the ConfigMap source.
    """

    base = tmp_path / "base"
    base.mkdir()
    (base / "kustomization.yaml").write_text("resources:\n  - deployment.yaml\n")
    (base / "deployment.yaml").write_text(textwrap.dedent(f"""\
            apiVersion: apps/v1
            kind: Deployment
            metadata:
              name: pusher
            spec:
              selector:
                matchLabels:
                  app: pusher
              template:
                metadata:
                  labels:
                    app: pusher
                spec:
                  containers:
                    - name: pusher
                      image: example/pusher
                      env:
                        - name: {env_name}
                          valueFrom:
                            secretKeyRef:
                              name: {environment}-omi-backend-secrets
                              key: {env_name}
            """))

    def render(value_from: str) -> dict:
        overlay = tmp_path / f"overlay-{len(list(tmp_path.glob('overlay-*')))}"
        overlay.mkdir()
        strategic_patch = textwrap.dedent(f"""\
            apiVersion: apps/v1
            kind: Deployment
            metadata:
              name: pusher
            spec:
              template:
                spec:
                  containers:
                    - name: pusher
                      env:
                        - name: {env_name}
                          valueFrom:
            """)
        strategic_patch += textwrap.indent(value_from, " " * 16)
        kustomization = textwrap.dedent("""\
            resources:
              - ../base
            patches:
              - target:
                  kind: Deployment
                  name: pusher
                patch: |-
            """)
        (overlay / "kustomization.yaml").write_text(kustomization + textwrap.indent(strategic_patch, " " * 6))
        result = subprocess.run(["kubectl", "kustomize", str(overlay)], check=True, capture_output=True, text=True)
        return yaml.safe_load(result.stdout)

    broken = render(f"""\
configMapKeyRef:
  name: {environment}-omi-backend-config
  key: {env_name}
""")
    broken_value_from = broken["spec"]["template"]["spec"]["containers"][0]["env"][0]["valueFrom"]
    assert broken_value_from == {
        "configMapKeyRef": {"name": f"{environment}-omi-backend-config", "key": env_name},
        "secretKeyRef": {"name": f"{environment}-omi-backend-secrets", "key": env_name},
    }

    rendered_deployment = next(
        document for document in preflight.render(environment) if document.get("kind") == "Deployment"
    )
    rendered_env = rendered_deployment["spec"]["template"]["spec"]["containers"][0]["env"]
    rendered_item = next(item for item in rendered_env if item["name"] == env_name)
    fixed = render(yaml.safe_dump(rendered_item["valueFrom"], sort_keys=False))
    fixed_value_from = fixed["spec"]["template"]["spec"]["containers"][0]["env"][0]["valueFrom"]
    assert fixed_value_from == {"configMapKeyRef": {"name": f"{environment}-omi-backend-config", "key": env_name}}


@pytest.mark.parametrize("kind", ["configmap", "secret"])
def test_rejects_missing_referenced_key_without_reading_values(monkeypatch, preflight: SimpleNamespace, kind: str):
    calls: list[list[str]] = []

    def fake_run(argv, **_kwargs):
        calls.append(argv)
        if "go-template={{range $key, $_ := .data}}{{$key}}{{\"\\n\"}}{{end}}" in argv:
            return SimpleNamespace(returncode=0, stdout="OTHER_KEY\n", stderr="")
        return SimpleNamespace(returncode=0, stdout=f"{kind}/safe-name\n", stderr="")

    monkeypatch.setattr(preflight.subprocess, "run", fake_run)
    failures = preflight.verify("safe-ns", {(kind, "safe-name", "REQUIRED_KEY")})
    assert failures == [f"required {kind}/safe-name key REQUIRED_KEY unavailable"]
    assert all("REQUIRED_KEY" not in call[-1] for call in calls)


def test_accepts_referenced_secret_key_from_key_only_output(monkeypatch, preflight: SimpleNamespace):
    def fake_run(argv, **_kwargs):
        if "go-template={{range $key, $_ := .data}}{{$key}}{{\"\\n\"}}{{end}}" in argv:
            return SimpleNamespace(returncode=0, stdout="REQUIRED_KEY\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="secret/safe-name\n", stderr="")

    monkeypatch.setattr(preflight.subprocess, "run", fake_run)
    assert preflight.verify("safe-ns", {("secret", "safe-name", "REQUIRED_KEY")}) == []


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_post_seal_controls_are_listen_only_rendered_bindings(environment, preflight):
    root = SCRIPT.parents[2]
    flags = [
        'RECORD_FRESH_MERGE_ENABLED',
        'RECORD_NOTES_EAGER_ENABLED',
        'RECORD_FOLLOWUP_WAKE_ENABLED',
        'RECORD_SEAL_WAKE_PRESERVED_ENABLED',
    ]
    module = runpy.run_path(str(root / 'backend/scripts/verify_pusher_cohost_env_diff.py'))
    for key in flags:
        assert key in module['LISTEN_ONLY_ALLOWED'][environment]
    values = yaml.safe_load(
        (root / f'backend/charts/backend-listen/{environment}_omi_backend_listen_values.yaml').read_text()
    )
    listen = {entry['name']: entry.get('value') for entry in values['env']}
    pusher = yaml.safe_load((root / f'backend/charts/pusher/{environment}_omi_pusher_values.yaml').read_text())
    assert set(flags).isdisjoint(entry['name'] for entry in pusher['env'])
    assert set(flags).isdisjoint(preflight.literal_pusher_values(preflight.rendered_pusher_deployment(environment)))
    expected = dict.fromkeys(flags, 'true')
    expected['RECORD_FRESH_MERGE_ENABLED'] = 'false'
    expected['RECORD_NOTES_EAGER_ENABLED'] = 'false'
    assert {key: listen[key] for key in flags} == expected


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_native_record_intake_priority_binding_is_owned_by_listen(environment, intake_priority_bindings):
    manifests, classification, listen_only = intake_priority_bindings
    manifest = manifests[environment]
    key = 'RECORD_INTAKE_AGE_PRIORITY_ENABLED'
    assert key in classification
    for host in [manifest['gke']['backend-listen'], *manifest['cloud_run']['services'].values()]:
        assert host['env'][key] == {'value': 'true', 'category': 'ops_kill'}
    assert key not in manifest['gke']['pusher']['env']
    assert key in listen_only
