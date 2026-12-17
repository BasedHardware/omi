"""Compile the LLM gateway's policy configuration into one JSON document for Go.

The gateway's configuration is three YAML files plus lanes generated in Python
(``llm_gateway/gateway/config_loader.py``), a cache-policy file, a rate-card
file and constants in several modules. This script runs the real loaders once
and writes the result as one canonical document. The Go policy plane
(``backend-go/internal/gatewaypolicy``) loads that document at start-up and
refuses to start on any value it does not know.

Hermetic: no network, no credentials. Run from ``backend/``::

    .venv/bin/python testing/go_port_vectors/gateway_policy/export_config.py          # write
    .venv/bin/python testing/go_port_vectors/gateway_policy/export_config.py --check  # fail if stale
"""

from __future__ import annotations

import argparse
import inspect
import sys
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[3]
for entry in (str(BACKEND), str(Path(__file__).resolve().parent)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from config import vertex_reservations as reservations  # noqa: E402
from llm_gateway.gateway import accounting, cache_policy, executor, validator  # noqa: E402
from llm_gateway.gateway.config_loader import GatewayConfig, load_gateway_config  # noqa: E402
from llm_gateway.gateway.dream_lanes import DREAM_LANES, DREAM_LOCATION, DREAM_MODEL  # noqa: E402
from llm_gateway.gateway.errors import GatewayError  # noqa: E402
from llm_gateway.gateway.schemas import CredentialPolicy, LaneConfig, RouteArtifact  # noqa: E402
from utils.llm import vertex_pt_routing as ptr  # noqa: E402

SCHEMA = 'gateway-policy-config/v1'
OUTPUT = BACKEND.parent / 'backend-go' / 'internal' / 'gatewaypolicy' / 'policy.json'

LIVE_TITLE_LANE = 'omi:auto:conversation-v3-live-title'
OUTLINE_LANE = 'omi:auto:conversation-v3-outline'
SEED_LANES = frozenset({'omi:auto:dream-reasoning', 'omi:auto:chat-agent'})
DEFAULT_BACKGROUND_RESERVE_MS = 45_000


def _assert_literals_still_in_source() -> None:
    """Traits below restate literals that Python keeps inline. Fail loudly when the source moves."""
    checks = (
        (executor.execute_chat_completion, f"'{LIVE_TITLE_LANE}'"),
        (executor._background_flex_applies, f"route.lane_id == '{OUTLINE_LANE}'"),
        (executor._background_flex_applies, 'route.lane_id == V3_SUMMARY_LANE'),
        (executor.execute_chat_completion, '45_000'),
        (
            cache_policy.apply_lane_cache_policy,
            "lane in {'omi:auto:dream-reasoning', 'omi:auto:chat-agent'} or 'session' in lane",
        ),
    )
    for function, literal in checks:
        if literal not in inspect.getsource(function):
            raise SystemExit(f'{function.__name__} no longer contains {literal!r}: update export_config.py')


def _service_tier_flex(lane: LaneConfig) -> bool:
    """Ask the real validator whether this lane accepts service_tier=flex."""
    try:
        validator._validate_service_tier('flex', lane)
    except GatewayError:
        return False
    return True


def _credential_policy(policy: CredentialPolicy) -> dict[str, Any]:
    return {
        'mode': policy.mode.value,
        'allow_byok_to_omi_paid_fallback': policy.allow_byok_to_omi_paid_fallback,
        'fallback_eligible_failure_classes': [item.value for item in policy.fallback_eligible_failure_classes],
        'never_fallback_failure_classes': [item.value for item in policy.never_fallback_failure_classes],
    }


def _capabilities(lane_or_route: LaneConfig | RouteArtifact) -> dict[str, Any]:
    capabilities = lane_or_route.capabilities
    return {
        'text_input': capabilities.text_input,
        'streaming': capabilities.streaming,
        'structured_output': capabilities.structured_output.value,
        'tools': capabilities.tools,
        'translation': capabilities.translation,
    }


def _traits(lane_id: str, lane: LaneConfig) -> dict[str, Any]:
    if lane_id == OUTLINE_LANE and lane_id in executor.BACKGROUND_FLEX_LANES:
        background_gate = 'outline_switch'
    elif lane_id == executor.V3_SUMMARY_LANE and lane_id in executor.BACKGROUND_FLEX_LANES:
        background_gate = 'summary_switch'
    elif lane_id in executor.BACKGROUND_FLEX_LANES:
        background_gate = 'flex_first_lanes'
    else:
        background_gate = 'none'
    return {
        'dream': lane_id in DREAM_LANES,
        'service_tier_flex': _service_tier_flex(lane),
        'single_attempt': lane_id == LIVE_TITLE_LANE,
        'flex_first_default': lane_id in executor.DEFAULT_FLEX_FIRST_LANES,
        'flex_first_excluded': lane_id in DREAM_LANES or lane_id in executor.V3_SUMMARY_LANES,
        'flex_first_timeout_ms': executor.FLEX_FIRST_LANE_TIMEOUT_MS.get(
            lane_id, executor.DEFAULT_FLEX_FIRST_TIMEOUT_MS
        ),
        'background_flex_gate': background_gate,
        'background_flex_reserve_ms': executor.BACKGROUND_FLEX_STANDARD_RESERVE_MS.get(
            lane_id, DEFAULT_BACKGROUND_RESERVE_MS
        ),
        'cache_seed': lane_id in SEED_LANES or 'session' in lane_id,
        'outline_cache_switch': lane_id == cache_policy.OUTLINE_LANE,
    }


def _lane(lane: LaneConfig) -> dict[str, Any]:
    return {
        'lane_id': lane.lane_id,
        'surface': lane.surface.value,
        'capabilities': _capabilities(lane),
        'credential_policy': _credential_policy(lane.credential_policy),
        'active_route': lane.active_route,
        'last_known_good': lane.last_known_good,
        'traits': _traits(lane.lane_id, lane),
    }


def _route(route: RouteArtifact) -> dict[str, Any]:
    options = dict(route.provider_options)
    reserved = options.get(ptr.RESERVED_CAPACITY_OPTION, False)
    if not isinstance(reserved, bool):
        raise SystemExit(f'{route.route_artifact_id}: {ptr.RESERVED_CAPACITY_OPTION} must be a boolean')
    dream_mode = options.get('_dream_capacity_mode', 'none')
    if dream_mode not in ('none', 'reserved', 'on_demand'):
        raise SystemExit(f'{route.route_artifact_id}: unknown _dream_capacity_mode')
    location = options.get('location', '')
    if not isinstance(location, str):
        raise SystemExit(f'{route.route_artifact_id}: location must be a string')
    return {
        'route_artifact_id': route.route_artifact_id,
        'lane_id': route.lane_id,
        'surface': route.surface.value,
        'primary': route.primary.model_dump(),
        'fallbacks': [ref.model_dump() for ref in route.fallbacks],
        'reserved_capacity_only': reserved,
        'dream_capacity_mode': dream_mode,
        'location': location,
        # Opaque to the policy plane: the HTTP unit applies these to the provider request.
        'provider_options': options,
        'output_budget_max_completion_tokens': (
            route.output_budget.max_completion_tokens if route.output_budget is not None else 0
        ),
        'request_ms': route.timeouts.request_ms,
        'max_attempts': route.retry.max_attempts,
        'capabilities': _capabilities(route),
        'rollout': {'stage': route.rollout.stage.value, 'percent': route.rollout.percent},
        'credential_policy': _credential_policy(route.credential_policy),
        'fallback_policy': {
            'fallback_on': [item.value for item in route.fallback_policy.fallback_on],
            'never_fallback_on': [item.value for item in route.fallback_policy.never_fallback_on],
        },
        'content_digest': route.content_digest,
    }


def _mode_entries(table: dict[str, str], key: str) -> list[dict[str, str]]:
    return [{key: name, 'mode': mode} for name, mode in table.items()]


def _cache_policies() -> dict[str, Any]:
    policies = cache_policy.cache_policies()
    return {
        'default': policies['default'],
        # File order is the match order for prefixes; lanes are exact matches and are sorted.
        'lanes': sorted(_mode_entries(policies['lanes'], 'lane'), key=lambda item: item['lane']),
        'prefixes': _mode_entries(policies['prefixes'], 'prefix'),
        'providers': [
            {
                'provider': provider,
                'lanes': sorted(_mode_entries(table.get('lanes', {}), 'lane'), key=lambda item: item['lane']),
                'prefixes': _mode_entries(table.get('prefixes', {}), 'prefix'),
            }
            for provider, table in sorted(policies.get('providers', {}).items())
        ],
    }


RATE_FIELDS = (
    'input_micro_usd_per_million',
    'cached_input_micro_usd_per_million',
    'output_micro_usd_per_million',
    'cache_write_micro_usd_per_million',
    'cache_write_1h_micro_usd_per_million',
    'cache_storage_micro_usd_per_million_token_hours',
    'audio_input_micro_usd_per_million',
    'long_context_threshold_tokens',
    'long_context_input_micro_usd_per_million',
    'long_context_cached_input_micro_usd_per_million',
    'long_context_output_micro_usd_per_million',
    'long_context_cache_write_micro_usd_per_million',
    'long_context_cache_write_1h_micro_usd_per_million',
)


def _rate_cards() -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for choices in accounting._load_rate_cards().values():
        for card in choices:
            item: dict[str, Any] = {
                'rate_card_id': card.rate_card_id,
                'provider': card.provider,
                'model': card.model,
                'effective_from': card.effective_from.isoformat() if card.effective_from is not None else '',
            }
            for field in RATE_FIELDS:
                item[field] = getattr(card, field)
            cards.append(item)
    return sorted(cards, key=lambda item: item['rate_card_id'])


def _image_rate_cards() -> list[dict[str, Any]]:
    cards = [
        {
            'rate_card_id': card.rate_card_id,
            'provider': card.provider,
            'model': card.model,
            'size': card.size,
            'quality': card.quality,
            'micro_usd_per_image': card.micro_usd_per_image,
        }
        for card in accounting._load_image_rate_cards().values()
    ]
    return sorted(cards, key=lambda item: item['rate_card_id'])


def _vertex_pt() -> dict[str, Any]:
    return {
        'current_model': ptr.PT_MODEL_CURRENT,
        'target_model': ptr.PT_MODEL_TARGET,
        'luna_model': reservations.LUNA.model,
        'luna_fallback': dict(ptr.LUNA_FALLBACK),
        'dream_model': DREAM_MODEL,
        'dream_location': DREAM_LOCATION,
        'anchors': [{'model': model, 'lane_id': lane} for model, lane in ptr.DESKTOP_TEXT_LANES.items()],
        'reservation_models': sorted(reservations.RESERVATIONS),
        'pin_models': sorted(ptr.COMPANY_PAID_VERTEX_TEXT_MODELS),
        'default_inactive_lane': 'desktop_other',
        'inactive_destinations': [
            {'lane': lane, 'action': action.kind} for lane, action in sorted(reservations.INACTIVE_DESTINATIONS.items())
        ],
    }


def build(config: GatewayConfig | None = None) -> dict[str, Any]:
    _assert_literals_still_in_source()
    loaded = config or load_gateway_config(prod_mode=True)
    return {
        'schema': SCHEMA,
        'lanes': [_lane(loaded.lanes[lane_id]) for lane_id in sorted(loaded.lanes)],
        'routes': [_route(loaded.route_artifacts[route_id]) for route_id in sorted(loaded.route_artifacts)],
        'cache_policies': _cache_policies(),
        'rate_cards': _rate_cards(),
        'image_rate_cards': _image_rate_cards(),
        'vertex_pt': _vertex_pt(),
    }


def render(document: dict[str, Any]) -> str:
    from common import render_document

    return render_document(document)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true', help='fail when the committed document is stale')
    parser.add_argument('--output', type=Path, default=OUTPUT)
    args = parser.parse_args()
    rendered = render(build())
    if args.check:
        current = args.output.read_text(encoding='utf-8') if args.output.exists() else ''
        if current != rendered:
            print(f'{args.output} is stale: run export_config.py', file=sys.stderr)
            return 1
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding='utf-8')
    print(f'wrote {args.output} ({len(rendered)} bytes)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
