"""Verify production lane policies and tokenize static cache prefixes in CI."""

import tiktoken

from llm_gateway.gateway.cache_policy import cache_policies, lane_cache_policy
from llm_gateway.gateway.config_loader import load_gateway_config
from utils.conversations.v3.outline import OUTLINE_CACHE_PREFIX
from utils.llm.conversation_notes_prompts import conversation_notes_static_instructions
from utils.llm.model_constants import LUNA_MODEL
from utils.llm.prompt_cache import EXPLICIT_CACHE_MINIMUM_TOKENS

# Existing gateway-selected prefixes may depend on client-supplied messages.
# Freeze those exact exceptions so another lane cannot inherit unverified writes.
LEGACY_EXPLICIT = {
    'omi:auto:app-generator',
    'omi:auto:chat-agent',
    'omi:auto:chat-graph',
    'omi:auto:chat-responses',
    'omi:auto:chat-structured',
    'omi:auto:conv-action-items',
    'omi:auto:conv-app-result',
    'omi:auto:conv-app-select',
    'omi:auto:daily-summary',
    'omi:auto:daily-summary-simple',
    'omi:auto:external-structure',
    'omi:auto:file-chat-documents',
    'omi:auto:file-chat-vision',
    'omi:auto:knowledge-graph',
    'omi:auto:learnings',
    'omi:auto:memories',
    'omi:auto:memory-conflict-flex',
    'omi:auto:memory-l1',
    'omi:auto:memory-l2',
    'omi:auto:memory-l2-flex',
    'omi:auto:notifications',
    'omi:auto:persona-chat',
    'omi:auto:persona-chat-premium',
    'omi:auto:proactive-notification',
    'omi:auto:translation',
    'omi:auto:trends',
}
LEGACY_OPENAI_OVERRIDES = {
    'omi:auto:desktop-vertex-flash',
    'omi:auto:desktop-vertex-flash-38',
    'omi:auto:desktop-vertex-flash-lite',
    'omi:auto:desktop-vertex-pro',
    'omi:auto:desktop-vertex-target',
}

# These Luna routes already relied on provider-managed caching. New Luna lanes
# must choose a verified boundary or opt out of writes.
LEGACY_LUNA_IMPLICIT = {
    'omi:auto:app-integration',
    'omi:auto:chat-extraction',
    'omi:auto:conv-discard',
    'omi:auto:conv-folder',
    'omi:auto:conversation-v3-live-title',
    'omi:auto:desktop-luna',
    'omi:auto:episode-composer',
    'omi:auto:episode-incremental',
    'omi:auto:followup',
    'omi:auto:goals',
    'omi:auto:goals-advice',
    'omi:auto:memory-category',
    'omi:auto:onboarding',
    'omi:auto:open-loop-card',
    'omi:auto:open-loop-daily',
    'omi:auto:openglass',
    'omi:auto:persona-clone',
    'omi:auto:screen-frame-judge',
    'omi:auto:smart-glasses',
    'omi:auto:sync-redrive-title',
    'omi:auto:wake-word-adjudication',
    'omi:auto:what-matters-now',
    'omi:auto:wrapped-analysis',
    'omi:auto:x-memory-extraction-flex',
}


def main() -> None:
    config = load_gateway_config(prod_mode=True)
    policies = cache_policies()
    legacy = {lane for lane, mode in policies['lanes'].items() if mode == 'legacy_explicit'}
    if extra := legacy - LEGACY_EXPLICIT:
        raise ValueError(f'New lanes require tested cache prefixes: {sorted(extra)}')

    luna_lanes = {
        route.lane_id
        for route in config.route_artifacts.values()
        if any(ref.provider == 'openai' and ref.model == LUNA_MODEL for ref in (route.primary, *route.fallbacks))
    }
    implicit = {lane for lane in luna_lanes if lane_cache_policy(lane, provider='openai') == 'implicit'}
    if extra := implicit - LEGACY_LUNA_IMPLICIT:
        raise ValueError(f'New Luna lanes require explicit caching or an opt-out: {sorted(extra)}')

    # Provider-wide rules would silently exempt newly added routes.
    for provider, overrides in policies['providers'].items():
        allowed = LEGACY_OPENAI_OVERRIDES if provider == 'openai' else set()
        if overrides.get('prefixes') or any(
            lane not in allowed or mode != 'legacy_explicit' for lane, mode in overrides.get('lanes', {}).items()
        ):
            raise ValueError(f'Unproven provider cache overrides for {provider}')
    if policies['prefixes']:
        raise ValueError('Production cache policies require exact lane IDs')

    prefixes = {
        'conversation_outline': OUTLINE_CACHE_PREFIX,
        # This is the common leading text in every notes mount. Schema, feature
        # instructions, and transcript are excluded from the measured floor.
        'conversation_notes': conversation_notes_static_instructions(''),
    }
    encoding = tiktoken.get_encoding('o200k_base')
    for lane, probe in sorted(policies['prefix_probes'].items()):
        if lane not in config.lanes or probe not in prefixes:
            raise ValueError(f'{lane}: unknown prefix source {probe}')
        count = len(encoding.encode_ordinary(prefixes[probe]))
        if count < EXPLICIT_CACHE_MINIMUM_TOKENS:
            raise ValueError(f'{lane}: static prefix has {count} tokens, requires {EXPLICIT_CACHE_MINIMUM_TOKENS}')
        print(f'{lane}: {count} static prefix tokens')


if __name__ == '__main__':
    main()
