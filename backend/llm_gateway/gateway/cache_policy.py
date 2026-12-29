"""Gateway-owned cache defaults. Configuration contains no request or owner data."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from utils.llm.prompt_cache import EXPLICIT_CACHE_BREAKPOINT, EXPLICIT_CACHE_OPTIONS

OUTLINE_LANE = 'omi:auto:conversation-v3-outline'
POLICY_FILE = Path(__file__).resolve().parents[1] / 'config' / 'cache_policies.yaml'
INTERNAL_POLICY = '_gateway_cache_policy'


@lru_cache(maxsize=1)
def cache_policies(path: Path = POLICY_FILE) -> dict[str, Any]:
    with path.open() as source:
        policies = yaml.safe_load(source)
    values = [policies['default'], *policies['lanes'].values(), *policies['prefixes'].values()]
    for provider_policy in policies.get('providers', {}).values():
        values.extend(provider_policy.get('lanes', {}).values())
        values.extend(provider_policy.get('prefixes', {}).values())
    for value in values:
        if value not in {'explicit', 'implicit', 'off', 'legacy_explicit'}:
            raise ValueError('Invalid gateway cache policy')
    for value in policies['service_tiers'].values():
        if value not in {'standard', 'flex', 'flex_first', 'caller_flex'}:
            raise ValueError('Invalid gateway service tier')
    explicit_lanes = {lane for lane, policy in policies['lanes'].items() if policy == 'explicit'}
    if explicit_lanes != policies['prefix_probes'].keys():
        mismatches = explicit_lanes ^ policies['prefix_probes'].keys()
        raise ValueError(f'Explicit caching and prefix probes must match: {", ".join(sorted(mismatches))}')
    return policies


def validate_policy_coverage(lanes: set[str], *, path: Path = POLICY_FILE) -> None:
    policies = cache_policies(path)
    for field in ('lanes', 'service_tiers'):
        missing = lanes - policies[field].keys()
        if missing:
            raise ValueError(f'Missing gateway {field} in cache_policies.yaml: {", ".join(sorted(missing))}')


def lane_service_tier(lane: str) -> str | None:
    return cache_policies()['service_tiers'].get(lane)


def lanes_for_service_tier(tier: str) -> frozenset[str]:
    return frozenset(lane for lane, declared in cache_policies()['service_tiers'].items() if declared == tier)


def lane_cache_policy(lane: str, *, provider: str | None = None) -> str:
    mode = _declared_cache_mode(lane, provider=provider)
    return 'explicit' if mode == 'legacy_explicit' else mode


def _declared_cache_mode(lane: str, *, provider: str | None = None) -> str:
    policies = cache_policies()
    provider_policy = policies.get('providers', {}).get(provider, {}) if provider else {}
    if lane in provider_policy.get('lanes', {}):
        return provider_policy['lanes'][lane]
    for prefix, policy in provider_policy.get('prefixes', {}).items():
        if lane.startswith(prefix):
            return policy
    if lane in policies['lanes']:
        return policies['lanes'][lane]
    for prefix, policy in policies['prefixes'].items():
        if lane.startswith(prefix):
            return policy
    return policies['default']


def split_prefix(messages: list[Any], *, seed: bool = False) -> tuple[list[Any], list[Any]]:
    """Split at an explicit part boundary; otherwise use system or initial agent seed.

    Never manufacture an empty user message. Never reorder messages or split a
    tool-call/response pair. A marked prefix always wins over inferred policy.
    """
    for index, message in enumerate(messages):
        parts = message.get('content') if isinstance(message, Mapping) else None
        if not isinstance(parts, list):
            continue
        for part_index, part in enumerate(parts):
            if isinstance(part, Mapping) and 'prompt_cache_breakpoint' in part:
                prefix = copy.deepcopy(messages[:index])
                prefix.append({**message, 'content': copy.deepcopy(parts[: part_index + 1])})
                suffix = copy.deepcopy(messages[index + 1 :])
                if parts[part_index + 1 :]:
                    suffix.insert(0, {**message, 'content': copy.deepcopy(parts[part_index + 1 :])})
                return prefix, suffix
    boundary = 0
    for message in messages:
        if not isinstance(message, Mapping) or message.get('role') != 'system':
            break
        boundary += 1
    if seed and boundary < len(messages) and messages[boundary].get('role') == 'user':
        boundary += 1
    return copy.deepcopy(messages[:boundary]), copy.deepcopy(messages[boundary:])


def estimated_prefix_tokens(prefix: object, tools: object = None) -> int:
    # Heuristic only: provider minimum validation remains authoritative. Counting
    # serialized bytes as tokens dramatically overstates eligibility and budget.
    return len(json.dumps([prefix, tools], ensure_ascii=False, separators=(',', ':'))) // 4


def _outline_explicit_cache_enabled() -> bool:
    """Kill switch: LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE=off returns the outline lane to implicit caching."""
    return os.getenv('LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE', 'true').strip().lower() not in {'off', 'false', '0', 'no'}


def apply_lane_cache_policy(
    request: dict[str, Any], *, lane: str, provider: str, model: str, responses: bool = False
) -> None:
    from utils.llm.model_config import uses_explicit_cache_and_chat_sanitizer

    policy = lane_cache_policy(lane, provider=provider)
    outline_disabled = lane == OUTLINE_LANE and policy == 'explicit' and not _outline_explicit_cache_enabled()
    if outline_disabled:
        policy = 'implicit'
    seed = lane in {'omi:auto:dream-reasoning', 'omi:auto:chat-agent'} or 'session' in lane
    field = 'input' if responses else 'messages'
    messages = request.get(field, [])
    if responses and isinstance(messages, str):
        # Keep short native string inputs intact. Only a generated breakpoint
        # requires expanding the string to a Responses message.
        messages = [{'role': 'user', 'content': messages}]
    prefix, _ = split_prefix(messages, seed=seed)
    # Native instructions precede input on the wire. Include them in both
    # eligibility and key identity without duplicating them in the input.
    instructions = request.get('instructions') if responses else None
    estimate = (
        estimated_prefix_tokens([instructions, prefix] if instructions else prefix, request.get('tools'))
        if prefix or instructions
        else 0
    )
    request[INTERNAL_POLICY] = {'lane': lane, 'mode': policy, 'prefix_tokens': estimate, 'seed': seed}
    if outline_disabled and provider == 'openai':
        # Explicit options without markers disable automatic caching too.
        request.pop('prompt_cache_options', None)
        request.pop('prompt_cache_key', None)
        _strip_breakpoints(messages)
        return
    if provider != 'openai' or not uses_explicit_cache_and_chat_sanitizer(model):
        return
    # Preserve deliberate caller opt-outs and markings; lane defaults fill only
    # absent choices. Off always strips markers and disables premium writes.
    if policy == 'off':
        request['prompt_cache_options'] = dict(EXPLICIT_CACHE_OPTIONS)
        request.pop('prompt_cache_key', None)
        _strip_breakpoints(messages)
        return
    if request.get('prompt_cache_options') is not None or request.get('prompt_cache_key') is not None:
        return
    if policy == 'explicit':
        request['prompt_cache_options'] = dict(EXPLICIT_CACHE_OPTIONS)
        if prefix and estimate >= 1024:
            prefix, suffix = split_prefix(messages, seed=seed)
            last = prefix[-1]
            content = last.get('content')
            if isinstance(content, str):
                last['content'] = [
                    {
                        'type': 'input_text' if responses else 'text',
                        'text': content,
                        'prompt_cache_breakpoint': dict(EXPLICIT_CACHE_BREAKPOINT),
                    }
                ]
            elif isinstance(content, list) and content:
                content[-1]['prompt_cache_breakpoint'] = dict(EXPLICIT_CACHE_BREAKPOINT)
            request[field] = prefix + suffix
            request['prompt_cache_key'] = (
                'gateway-'
                + hashlib.sha256(
                    json.dumps(
                        [[instructions, prefix] if instructions else prefix, request.get('tools')], sort_keys=True
                    ).encode()
                ).hexdigest()
            )


def _strip_breakpoints(messages: list[Any]) -> None:
    for message in messages:
        if isinstance(message, dict) and isinstance(message.get('content'), list):
            for part in message['content']:
                if isinstance(part, dict):
                    part.pop('prompt_cache_breakpoint', None)


# Pin reviewed UTF-8 bytes independently of the backend prompt builder. Prompt edits
# fall back to owner scope until reviewed. Never derive this list from live traffic.
_PUBLIC_OUTLINE_DIGESTS = {
    '59b5b5ef4be984d4eb58c73234e9a134c880a04694b04d1607754323f9daaec8',  # OUTLINE_CACHE_PREFIX
    '4e41edc96b720d0a287c00997781e6cca26e826771ba5da49d991bcf536ffbca',  # OUTLINE_CACHE_PREFIX_COMPACT
}
_OUTLINE_FIELDS = {
    'model',
    'messages',
    'stream',
    'stream_options',
    'response_format',
    'reasoning_effort',
    'max_completion_tokens',
    'max_tokens',
    'service_tier',
    'temperature',
    'prompt_cache_options',
    'prompt_cache_key',
}


def shared_outline_request(request: Mapping[str, Any]) -> dict[str, Any] | None:
    """Check the final owner-scoped OpenAI body before replacing its key."""
    if os.getenv('LLM_GATEWAY_OUTLINE_SHARED_PREFIX', '').strip().lower() != 'on':
        return None
    if (
        request.keys() - _OUTLINE_FIELDS
        or request.get('model') != 'gpt-6-luna'
        or request.get('response_format') != {'type': 'json_object'}
        or request.get('reasoning_effort') != 'none'
        or request.get('prompt_cache_options') != EXPLICIT_CACHE_OPTIONS
        or not isinstance(request.get('prompt_cache_key'), str)
        or request.get('stream_options', {'include_usage': True}) != {'include_usage': True}
    ):
        return None
    messages = request.get('messages')
    if not isinstance(messages, list) or not messages or not isinstance(messages[0], dict):
        return None
    first = messages[0]
    parts = first.get('content')
    if not isinstance(parts, list) or len(parts) != 1 or not isinstance(parts[0], dict):
        return None
    text = parts[0].get('text')
    if not isinstance(text, str) or first != {
        'role': 'system',
        'content': [{'type': 'text', 'text': text, 'prompt_cache_breakpoint': EXPLICIT_CACHE_BREAKPOINT}],
    }:
        return None
    digest = hashlib.sha256(text.encode()).hexdigest()
    if digest not in _PUBLIC_OUTLINE_DIGESTS:
        return None
    # The key applies to every breakpoint on this request. Only the first
    # instruction block is public, including when compact reuse marked a transcript.
    suffix = copy.deepcopy(messages[1:])
    _strip_breakpoints(suffix)
    for message in suffix:
        if (
            not isinstance(message, dict)
            or message.keys() != {'role', 'content'}
            or message['role'] not in ('system', 'user')
        ):
            return None
        content = message['content']
        if isinstance(content, str):
            continue
        if not isinstance(content, list) or not all(
            isinstance(part, dict)
            and part.keys() == {'type', 'text'}
            and part['type'] == 'text'
            and isinstance(part['text'], str)
            for part in content
        ):
            return None
    key = hashlib.sha256(f'public-v1:openai:gpt-6-luna:{OUTLINE_LANE}:{digest}'.encode()).hexdigest()
    return {**request, 'messages': [first, *suffix], 'prompt_cache_key': key}


def provider_cache_request(request: Mapping[str, Any], *, owner: str | None) -> dict[str, Any]:
    """Remove gateway metadata and scope OpenAI routing keys to the authenticated owner."""
    body = dict(request)
    body.pop(INTERNAL_POLICY, None)
    if isinstance(body.get('prompt_cache_key'), str):
        if owner:
            body['prompt_cache_key'] = hashlib.sha256(
                json.dumps([owner, body['prompt_cache_key']]).encode()
            ).hexdigest()
        else:
            # Ownerless requests must never route onto another owner's cache.
            body.pop('prompt_cache_key', None)
            body['prompt_cache_options'] = dict(EXPLICIT_CACHE_OPTIONS)
    return body


def cache_owner_scope(caller: Any) -> str | None:
    """Bind both tenant and authenticated user; tenant collisions cannot share handles."""
    if not caller.user_uid:
        return None
    return json.dumps([caller.tenant_id, caller.user_uid], separators=(',', ':'))
