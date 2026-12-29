from __future__ import annotations

import os
from pathlib import Path
from collections.abc import Mapping
from typing import Any, TypeAlias, cast

import yaml
from pydantic import BaseModel, ConfigDict

from config.jev_decisions import (
    JEV_AUTO_LANE_ID,
    JEV_GATEWAY_REQUEST_MS,
    JEV_MODEL,
    JEV_PROVIDER,
    SCREEN_TASK_JEV_AUTO_LANE_ID,
    SCREEN_TASK_JEV_MODEL,
)
from llm_gateway.gateway.cache_policy import POLICY_FILE, validate_policy_coverage
from llm_gateway.gateway.dream_lanes import DREAM_LANES, dream_lane_items, validate_dream_route
from llm_gateway.gateway.schemas import FeatureBundle, GeneratedRouteOverride, LaneConfig, RouteArtifact
from utils.llm import vertex_pt_routing as ptr
from utils.llm.model_constants import LUNA_MODEL
from utils.llm.gateway_client import feature_auto_lane_id
from utils.llm.model_config import (
    get_all_configured_features,
    get_model,
    get_provider,
    get_route_options,
    is_structured_output_feature,
)

# Conversations v3 gateway-only features (never part of the legacy route fingerprint).
V3_FEATURES = {
    'conversation_v3_early_name': (LUNA_MODEL, 'openai'),
    'conversation_v3_live_title': (LUNA_MODEL, 'openai'),
    'conversation_v3_outline': (LUNA_MODEL, 'openai'),
    'conversation_v3_summary': (LUNA_MODEL, 'openai'),
    'conversation_v3_summary_open': (LUNA_MODEL, 'openai'),
}

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[1] / 'config'
PROD_ENV_VAR = 'OMI_LLM_GATEWAY_PROD'
GENERATED_ROUTE_OVERRIDES_FILE = 'generated_route_overrides.yaml'
ConfigItem: TypeAlias = dict[str, Any]


class ConfigValidationError(ValueError):
    pass


class GatewayConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')

    lanes: dict[str, LaneConfig]
    route_artifacts: dict[str, RouteArtifact]
    feature_bundles: dict[str, FeatureBundle]


def load_gateway_config(config_dir: str | Path | None = None, *, prod_mode: bool | None = None) -> GatewayConfig:
    resolved_config_dir = Path(config_dir) if config_dir is not None else DEFAULT_CONFIG_DIR
    resolved_prod_mode = _resolve_prod_mode(prod_mode)

    lane_items = _load_config_list(resolved_config_dir / 'lanes.yaml', 'lanes')
    artifact_items = _load_config_list(resolved_config_dir / 'route_artifacts.yaml', 'route_artifacts')
    bundle_items = _load_config_list(resolved_config_dir / 'feature_bundles.yaml', 'feature_bundles')

    generated_route_overrides = load_generated_route_overrides(resolved_config_dir)
    generated_lane_items, generated_artifact_items, generated_bundle_items = _generated_feature_route_items(
        generated_route_overrides
    )
    desktop_lane_items, desktop_artifact_items = _generated_desktop_vertex_items()
    dream_lanes, dream_artifacts = dream_lane_items()
    embedding_lane_items, embedding_artifact_items = _generated_embedding_items()
    systemone_lane_items, systemone_artifact_items = _generated_systemone_items()

    lanes = _parse_lanes(
        [
            *generated_lane_items,
            *desktop_lane_items,
            *embedding_lane_items,
            *systemone_lane_items,
            *dream_lanes,
            *lane_items,
        ]
    )
    route_artifacts = _parse_route_artifacts(
        [
            *generated_artifact_items,
            *desktop_artifact_items,
            *embedding_artifact_items,
            *systemone_artifact_items,
            *dream_artifacts,
            *artifact_items,
        ],
        prod_mode=resolved_prod_mode,
    )
    feature_bundles = _parse_feature_bundles([*generated_bundle_items, *bundle_items])

    _validate_reserved_generation_routes(route_artifacts)
    _validate_lane_routes(lanes, route_artifacts)
    _validate_feature_bundles(feature_bundles, lanes)

    if resolved_prod_mode:
        try:
            validate_policy_coverage(set(lanes), path=resolved_config_dir / POLICY_FILE.name)
        except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
            raise ConfigValidationError(f'Invalid production cache policy: {exc}') from exc

    return GatewayConfig(lanes=lanes, route_artifacts=route_artifacts, feature_bundles=feature_bundles)


def load_generated_route_overrides(
    config_dir: str | Path | None = None,
) -> dict[str, GeneratedRouteOverride]:
    resolved_config_dir = Path(config_dir) if config_dir is not None else DEFAULT_CONFIG_DIR
    items = _load_optional_config_list(
        resolved_config_dir / GENERATED_ROUTE_OVERRIDES_FILE,
        'generated_route_overrides',
    )
    configured_features = get_all_configured_features() | V3_FEATURES.keys()
    overrides: dict[str, GeneratedRouteOverride] = {}
    for item in items:
        override = GeneratedRouteOverride.model_validate(item)
        if override.feature not in configured_features:
            raise ConfigValidationError(f'gateway route override references unknown feature: {override.feature}')
        if override.feature in overrides:
            raise ConfigValidationError(f'duplicate gateway route override: {override.feature}')
        overrides[override.feature] = override
    return overrides


def _resolve_prod_mode(prod_mode: bool | None) -> bool:
    if prod_mode is not None:
        return prod_mode
    return os.getenv(PROD_ENV_VAR, '').strip().lower() in {'1', 'true', 'yes'}


def _load_config_list(path: Path, top_level_key: str) -> list[ConfigItem]:
    if not path.exists():
        raise ConfigValidationError(f'missing gateway config file: {path}')

    with path.open('r', encoding='utf-8') as handle:
        loaded = cast(object, yaml.safe_load(handle))

    raw_items: object
    if loaded is None:
        return []
    if isinstance(loaded, list):
        raw_items = cast(list[object], loaded)
    elif isinstance(loaded, dict) and top_level_key in loaded:
        loaded_mapping = cast(Mapping[str, object], loaded)
        raw_items = loaded_mapping[top_level_key]
    else:
        raise ConfigValidationError(f'{path} must contain a list or top-level {top_level_key} list')

    if not isinstance(raw_items, list):
        raise ConfigValidationError(f'{path} {top_level_key} must be a list')
    items = cast(list[object], raw_items)
    for item in items:
        if not isinstance(item, Mapping):
            raise ConfigValidationError(f'{path} {top_level_key} entries must be mappings')
    return [dict(cast(Mapping[str, Any], item)) for item in items]


def _load_optional_config_list(path: Path, top_level_key: str) -> list[ConfigItem]:
    if not path.exists():
        return []
    return _load_config_list(path, top_level_key)


def _parse_lanes(items: list[ConfigItem]) -> dict[str, LaneConfig]:
    lanes: dict[str, LaneConfig] = {}
    for item in items:
        lane = LaneConfig.model_validate(item)
        if lane.lane_id in lanes:
            raise ConfigValidationError(f'duplicate lane_id: {lane.lane_id}')
        lanes[lane.lane_id] = lane
    return lanes


def _parse_route_artifacts(items: list[ConfigItem], *, prod_mode: bool) -> dict[str, RouteArtifact]:
    route_artifacts: dict[str, RouteArtifact] = {}
    for item in items:
        artifact = RouteArtifact.model_validate(item)
        if artifact.route_artifact_id in route_artifacts:
            raise ConfigValidationError(f'duplicate route_artifact_id: {artifact.route_artifact_id}')
        if artifact.artifact_digest is not None and artifact.artifact_digest != artifact.content_digest:
            raise ConfigValidationError(
                f'artifact_digest mismatch for {artifact.route_artifact_id}: '
                f'expected {artifact.content_digest}, got {artifact.artifact_digest}'
            )
        if prod_mode and not artifact.evidence.is_prod_eligible():
            raise ConfigValidationError(f'route artifact {artifact.route_artifact_id} uses dev-only benchmark evidence')
        route_artifacts[artifact.route_artifact_id] = artifact
    return route_artifacts


def _parse_feature_bundles(items: list[ConfigItem]) -> dict[str, FeatureBundle]:
    feature_bundles: dict[str, FeatureBundle] = {}
    for item in items:
        bundle = FeatureBundle.model_validate(item)
        if bundle.feature in feature_bundles:
            raise ConfigValidationError(f'duplicate feature bundle: {bundle.feature}')
        feature_bundles[bundle.feature] = bundle
    return feature_bundles


def _validate_lane_routes(lanes: dict[str, LaneConfig], route_artifacts: dict[str, RouteArtifact]) -> None:
    for lane in lanes.values():
        active = _route_for_lane_pointer(lane, 'active_route', lane.active_route, route_artifacts)
        last_known_good = _route_for_lane_pointer(lane, 'last_known_good', lane.last_known_good, route_artifacts)
        _validate_route_matches_lane(lane, active, 'active_route')
        _validate_route_matches_lane(lane, last_known_good, 'last_known_good')


def _route_for_lane_pointer(
    lane: LaneConfig,
    pointer_name: str,
    route_artifact_id: str,
    route_artifacts: dict[str, RouteArtifact],
) -> RouteArtifact:
    artifact = route_artifacts.get(route_artifact_id)
    if artifact is None:
        raise ConfigValidationError(f'lane {lane.lane_id} {pointer_name} route not found: {route_artifact_id}')
    return artifact


def _validate_route_matches_lane(lane: LaneConfig, artifact: RouteArtifact, pointer_name: str) -> None:
    prefix = f'lane {lane.lane_id} {pointer_name} {artifact.route_artifact_id}'
    if artifact.lane_id != lane.lane_id:
        raise ConfigValidationError(f'{prefix} lane_id mismatch: {artifact.lane_id}')
    if artifact.surface != lane.surface:
        raise ConfigValidationError(f'{prefix} surface mismatch: {artifact.surface}')
    if artifact.capabilities.structured_output != lane.capabilities.structured_output:
        raise ConfigValidationError(f'{prefix} structured_output mismatch')
    if artifact.capabilities != lane.capabilities:
        raise ConfigValidationError(f'{prefix} capabilities mismatch')
    if artifact.credential_policy.mode != lane.credential_policy.mode:
        raise ConfigValidationError(f'{prefix} credential mode mismatch: {artifact.credential_policy.mode}')


def _validate_feature_bundles(feature_bundles: dict[str, FeatureBundle], lanes: dict[str, LaneConfig]) -> None:
    for bundle in feature_bundles.values():
        if bundle.lane_id not in lanes:
            raise ConfigValidationError(f'feature bundle {bundle.feature} references unknown lane: {bundle.lane_id}')


def feature_lane_id(feature: str) -> str:
    return feature_auto_lane_id(feature)


def _generated_feature_route_items(
    route_overrides: Mapping[str, GeneratedRouteOverride],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    lanes: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []
    bundles: list[dict[str, Any]] = []
    for feature in sorted(get_all_configured_features() | V3_FEATURES.keys()):
        legacy_model = V3_FEATURES[feature][0] if feature in V3_FEATURES else get_model(feature)
        legacy_provider = V3_FEATURES[feature][1] if feature in V3_FEATURES else get_provider(feature)
        override = route_overrides.get(feature)
        model = override.primary.model if override is not None else legacy_model
        provider = override.primary.provider if override is not None else legacy_provider
        lane_id = feature_lane_id(feature)
        route_id = f"route.{feature}.model_config.001"
        surface = _surface_for_feature(feature, provider)
        capabilities = _capabilities_for_feature(feature, provider=provider, surface=surface)
        credential_policy = _credential_policy()

        lanes.append(
            {
                'lane_id': lane_id,
                'surface': surface,
                'capabilities': capabilities,
                'objective': {'quality': 0.6, 'latency': 0.2, 'cost': 0.2},
                'credential_policy': credential_policy,
                'active_route': route_id,
                'last_known_good': route_id,
            }
        )
        primary = {'provider': provider, 'model': _provider_model_name(provider, model)}
        provider_options = get_route_options(feature, model, provider)
        if override is not None:
            provider_options.update(override.provider_options)
        artifacts.append(
            {
                'route_artifact_id': route_id,
                'lane_id': lane_id,
                'surface': surface,
                'primary': primary,
                'fallbacks': [],
                'provider_options': provider_options,
                'output_budget': None,
                'timeouts': {
                    'request_ms': (
                        override.request_timeout_ms
                        if override is not None and override.request_timeout_ms is not None
                        else (120000 if capabilities['streaming'] else 30000)
                    )
                },
                'retry': {'max_attempts': 1},
                'capabilities': capabilities,
                'evidence': {
                    'benchmark_snapshot': 'model_config.source_of_truth',
                    'eval_report': f'{feature}.gateway_coverage',
                    'benchmark_source': 'omi_eval',
                    'dev_only': False,
                },
                'rollout': {'stage': 'active', 'percent': 100},
                'credential_policy': credential_policy,
                'fallback_policy': {
                    'fallback_on': ['timeout_before_output', 'provider_429_omi_paid', 'provider_5xx_omi_paid'],
                    'never_fallback_on': [
                        'byok_auth',
                        'byok_quota',
                        'byok_rate_limit',
                        'byok_unsupported_provider',
                        'missing_byok_key',
                        'capability_mismatch',
                        'provider_invalid_request',
                        'invalid_config',
                    ],
                },
            }
        )
        bundles.append(
            {
                'feature': feature,
                'lane_id': lane_id,
                'prompt_version': f'{feature}.model_config',
                'parser_version': 'callsite',
                'eval_suite': f'{feature}.gateway_coverage',
                'promotion_gates': {'inventory_status': 'gateway_managed'},
            }
        )
    return lanes, artifacts, bundles


def _generated_desktop_vertex_items() -> tuple[list[ConfigItem], list[ConfigItem]]:
    """Company-paid desktop Gemini text lanes, generated from the PT policy.

    One lane per desktop-requested anchor model: the desktop BFF maps the
    requested model to `vertex_pt_routing.DESKTOP_TEXT_LANES`, and the Vertex
    provider consumes the declarative INACTIVE destinations at request time.
    A luna destination skips Vertex and enters this existing Luna fallback;
    after the move only Dream uses Gemini. No generated route permits PayGo.
    """
    lanes: list[ConfigItem] = []
    artifacts: list[ConfigItem] = []
    for anchor, lane_id in ptr.DESKTOP_TEXT_LANES.items():
        route_id = f'route.{lane_id.removeprefix("omi:auto:")}.vertex_pt.001'
        capabilities = {
            'text_input': True,
            'streaming': True,
            'structured_output': 'json_schema',
            'tools': True,
            'translation': False,
        }
        lanes.append(
            {
                'lane_id': lane_id,
                'surface': 'openai.chat_completions',
                'capabilities': capabilities,
                'objective': {'quality': 0.5, 'latency': 0.3, 'cost': 0.2},
                'credential_policy': _reserved_credential_policy(),
                'active_route': route_id,
                'last_known_good': route_id,
            }
        )
        artifacts.append(
            {
                'route_artifact_id': route_id,
                'lane_id': lane_id,
                'surface': 'openai.chat_completions',
                'primary': {'provider': 'gemini', 'model': anchor},
                'fallbacks': [ptr.LUNA_FALLBACK],
                'provider_options': {ptr.RESERVED_CAPACITY_OPTION: True, 'reasoning_effort': 'none'},
                'output_budget': None,
                'timeouts': {'request_ms': 120000},
                'retry': {'max_attempts': 1},
                'capabilities': capabilities,
                'evidence': {
                    'benchmark_snapshot': 'vertex_pt_routing.source_of_truth',
                    'eval_report': f'{lane_id}.desktop_vertex_coverage',
                    'benchmark_source': 'omi_eval',
                    'dev_only': False,
                },
                'rollout': {'stage': 'active', 'percent': 100},
                'credential_policy': _reserved_credential_policy(),
                'fallback_policy': {
                    'fallback_on': [
                        'reserved_capacity_unavailable',
                        'timeout_before_output',
                        'provider_5xx_omi_paid',
                        'provider_invalid_request',
                    ],
                    'never_fallback_on': [
                        'byok_auth',
                        'byok_quota',
                        'byok_rate_limit',
                        'byok_unsupported_provider',
                        'missing_byok_key',
                        'capability_mismatch',
                        'invalid_config',
                    ],
                },
            }
        )
    luna_lane = {
        **lanes[0],
        'lane_id': ptr.DESKTOP_LUNA_LANE_ID,
        'active_route': 'route.desktop-luna.001',
        'last_known_good': 'route.desktop-luna.001',
    }
    luna_artifact = {
        **artifacts[0],
        'route_artifact_id': 'route.desktop-luna.001',
        'lane_id': ptr.DESKTOP_LUNA_LANE_ID,
        'primary': ptr.LUNA_FALLBACK,
        'fallbacks': [],
        'provider_options': {'reasoning_effort': 'none'},
    }
    lanes.append(luna_lane)
    artifacts.append(luna_artifact)
    return lanes, artifacts


def _generated_embedding_items() -> tuple[list[ConfigItem], list[ConfigItem]]:
    """Embedding lanes for the OpenAI-shaped /v1/embeddings surface.

    ``omi:auto:gemini-embeddings`` serves both the server-side screen-activity
    query embedding and the desktop proxy's company-paid embedContent traffic
    (task type passed per request); ``omi:auto:openai-embeddings`` serves the
    text-embedding-3-large vector pipeline.
    """
    entries = (
        ('openai-embeddings', 'openai', 'text-embedding-3-large'),
        ('gemini-embeddings', 'gemini', ptr.DESKTOP_EMBEDDING_MODEL),
    )
    lanes: list[ConfigItem] = []
    artifacts: list[ConfigItem] = []
    capabilities = {
        'text_input': True,
        'streaming': False,
        'structured_output': 'none',
        'tools': False,
        'translation': False,
    }
    for slug, provider, model in entries:
        lane_id = f'omi:auto:{slug}'
        route_id = f'route.{slug}.embeddings.001'
        lanes.append(
            {
                'lane_id': lane_id,
                'surface': 'openai.embeddings',
                'capabilities': capabilities,
                'objective': {'quality': 0.2, 'latency': 0.5, 'cost': 0.3},
                'credential_policy': _credential_policy(),
                'active_route': route_id,
                'last_known_good': route_id,
            }
        )
        artifacts.append(
            {
                'route_artifact_id': route_id,
                'lane_id': lane_id,
                'surface': 'openai.embeddings',
                'primary': {'provider': provider, 'model': model},
                'fallbacks': [],
                'provider_options': {},
                'output_budget': None,
                'timeouts': {'request_ms': 60000},
                'retry': {'max_attempts': 1},
                'capabilities': capabilities,
                'evidence': {
                    'benchmark_snapshot': 'model_endpoint_inventory.source_of_truth',
                    'eval_report': f'{slug}.embeddings_coverage',
                    'benchmark_source': 'omi_eval',
                    'dev_only': False,
                },
                'rollout': {'stage': 'active', 'percent': 100},
                'credential_policy': _credential_policy(),
                'fallback_policy': {
                    'fallback_on': ['timeout_before_output', 'provider_429_omi_paid', 'provider_5xx_omi_paid'],
                    'never_fallback_on': [
                        'byok_auth',
                        'byok_quota',
                        'byok_rate_limit',
                        'byok_unsupported_provider',
                        'missing_byok_key',
                        'capability_mismatch',
                        'provider_invalid_request',
                        'invalid_config',
                    ],
                },
            }
        )
    return lanes, artifacts


def _generated_systemone_items() -> tuple[list[ConfigItem], list[ConfigItem]]:
    """Decision-model lanes pinned to their reviewed Jev model versions."""
    capabilities = {
        'text_input': True,
        'streaming': False,
        'structured_output': 'none',
        'tools': False,
        'translation': False,
    }
    lanes: list[ConfigItem] = []
    artifacts: list[ConfigItem] = []
    for lane_id, model, route_id, benchmark in (
        (JEV_AUTO_LANE_ID, JEV_MODEL, 'route.jev-decisions.systemone.001', 'jev_pilots_2026_09_23'),
        (
            SCREEN_TASK_JEV_AUTO_LANE_ID,
            SCREEN_TASK_JEV_MODEL,
            'route.screen-task.jev.systemone.001',
            'jev_screen_task_1_14_2026_10_18',
        ),
    ):
        lanes.append(
            {
                'lane_id': lane_id,
                'surface': 'openrouter.systemone',
                'capabilities': capabilities,
                'objective': {'quality': 0.4, 'latency': 0.5, 'cost': 0.1},
                'credential_policy': _credential_policy(),
                'active_route': route_id,
                'last_known_good': route_id,
            }
        )
        artifacts.append(
            {
                'route_artifact_id': route_id,
                'lane_id': lane_id,
                'surface': 'openrouter.systemone',
                'primary': {'provider': JEV_PROVIDER, 'model': model},
                'fallbacks': [],
                'provider_options': {},
                'output_budget': None,
                'timeouts': {'request_ms': JEV_GATEWAY_REQUEST_MS},
                'retry': {'max_attempts': 1},
                'capabilities': capabilities,
                'evidence': {
                    'benchmark_snapshot': benchmark,
                    'eval_report': 'github.com/BasedHardware/omi/issues/14835',
                    'benchmark_source': 'omi_eval',
                    'dev_only': False,
                },
                'rollout': {'stage': 'active', 'percent': 100},
                'credential_policy': _credential_policy(),
                'fallback_policy': {
                    'fallback_on': [],
                    'never_fallback_on': [
                        'byok_auth',
                        'byok_quota',
                        'byok_rate_limit',
                        'byok_unsupported_provider',
                        'missing_byok_key',
                        'capability_mismatch',
                        'provider_invalid_request',
                        'invalid_config',
                    ],
                },
            }
        )
    return lanes, artifacts


def _surface_for_feature(feature: str, provider: str) -> str:
    if feature == 'chat_agent' and provider == 'anthropic':
        return 'anthropic.messages'
    return 'openai.chat_completions'


def _capabilities_for_feature(feature: str, *, provider: str, surface: str) -> dict[str, Any]:
    structured_output = 'json_schema' if is_structured_output_feature(feature) or feature in V3_FEATURES else 'none'
    anthropic_messages = surface == 'anthropic.messages'
    return {
        'text_input': True,
        'streaming': anthropic_messages or provider in {'openai', 'openrouter', 'perplexity', 'gemini'},
        'structured_output': structured_output,
        # conv_structure: agentic meeting notes call read-only tools before a terminal submit.
        'tools': anthropic_messages or feature in {'chat_agent', 'memory_l2', 'conv_structure'},
        'translation': feature == 'translation',
    }


def _credential_policy() -> dict[str, Any]:
    return {
        'mode': 'omi_paid',
        'allow_byok_to_omi_paid_fallback': False,
        'fallback_eligible_failure_classes': [
            'timeout_before_output',
            'provider_429_omi_paid',
            'provider_5xx_omi_paid',
        ],
        'never_fallback_failure_classes': [
            'byok_auth',
            'byok_quota',
            'byok_rate_limit',
            'byok_unsupported_provider',
            'missing_byok_key',
            'capability_mismatch',
            'provider_invalid_request',
            'invalid_config',
        ],
    }


def _provider_model_name(provider: str, model: str) -> str:
    if provider == 'openrouter' and model.startswith('gemini'):
        return f'google/{model}'
    return model


def _reserved_credential_policy() -> dict[str, Any]:
    policy = _credential_policy()
    policy['fallback_eligible_failure_classes'] = [
        'reserved_capacity_unavailable',
        'timeout_before_output',
        'provider_5xx_omi_paid',
        'provider_invalid_request',
    ]
    policy['never_fallback_failure_classes'].remove('provider_invalid_request')
    return policy


def _validate_reserved_generation_routes(artifacts: dict[str, RouteArtifact]) -> None:
    from llm_gateway.gateway.schemas import CredentialMode, Surface, FailureClass

    for artifact in artifacts.values():
        if artifact.lane_id in DREAM_LANES:
            validate_dream_route(artifact)
            continue
        if artifact.credential_policy.mode == CredentialMode.BYOK or artifact.surface == Surface.OPENAI_EMBEDDINGS:
            continue
        refs = [artifact.primary, *artifact.fallbacks]
        for index, ref in enumerate(refs):
            gemini = ref.provider == 'gemini' or ref.model.lower().removeprefix('google/').startswith('gemini')
            if not gemini:
                continue
            if (
                index != 0
                or ref.provider != 'gemini'
                or ref.model not in ptr.DESKTOP_TEXT_LANES
                or artifact.provider_options.get(ptr.RESERVED_CAPACITY_OPTION) is not True
            ):
                raise ConfigValidationError(
                    f'{artifact.route_artifact_id}: company-paid Gemini requires reserved capacity only'
                )
            if (
                not artifact.fallbacks
                or artifact.fallbacks[0].model_dump() != ptr.LUNA_FALLBACK
                or FailureClass.RESERVED_CAPACITY_UNAVAILABLE not in artifact.fallback_policy.fallback_on
                or FailureClass.RESERVED_CAPACITY_UNAVAILABLE
                not in artifact.credential_policy.fallback_eligible_failure_classes
            ):
                raise ConfigValidationError(f'{artifact.route_artifact_id}: reserved Gemini requires Luna fallback')
