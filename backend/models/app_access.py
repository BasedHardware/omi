"""Account-approved marketplace access, independent of catalog approval."""

import hashlib
import json
from collections.abc import Iterator
from typing import Any

import httpx
from pydantic import ValidationError

CHAT_TOOLS_MARKER = 'migration:chat_tools_v1'


def _chat_tools(app: dict[str, Any]) -> Iterator[tuple[str, Any]]:
    """Normalize Firestore parameter strings and omitted defaults just as execution does."""
    for raw in app.get('chat_tools') or []:
        from models.app import ChatTool

        try:
            tool = ChatTool.model_validate(raw)
        except ValidationError:
            continue
        definition = tool.model_dump(mode='json')
        if tool.is_mcp:
            definition['mcp_server_url'] = (app.get('external_integration') or {}).get('mcp_server_url')
        canonical = json.dumps(definition, sort_keys=True, separators=(',', ':'))
        yield 'chat_tool:' + hashlib.sha256(canonical.encode()).hexdigest(), raw


def _action_key(item: dict[str, Any]) -> str:
    action = item.get('action')
    return f'action:{getattr(action, "value", action)}'


def _webhook_key(url: str) -> str:
    # Mobile displays the final colon-delimited field. Bind even same-host edits
    # without putting credentials, private paths or query strings in the prompt.
    digest = hashlib.sha256(url.encode()).hexdigest()
    try:
        parsed = httpx.URL(url)
        host = parsed.raw_host.decode('ascii')
        if parsed.port:
            host += f' (port {parsed.port})'
    except httpx.InvalidURL:
        host = ''
    return f'webhook:{digest}:→ {host or "?"}'


def requested_access(app: dict[str, Any]) -> set[str]:
    integration = app.get('external_integration') or {}
    notifications = app.get('proactive_notification') or {}
    access = {f'capability:{value}' for value in app.get('capabilities') or []}
    access.update(f'scope:{value}' for value in notifications.get('scopes') or [])
    access.update(_action_key(item) for item in integration.get('actions') or [] if isinstance(item, dict))
    access.update(key for key, _ in _chat_tools(app))
    if trigger := integration.get('triggers_on'):
        access.add(f'trigger:{trigger}')
    if url := integration.get('webhook_url'):
        access.add(_webhook_key(url))
    return access


def tool_access(app: dict[str, Any]) -> set[str]:
    return {CHAT_TOOLS_MARKER, *(key for key, _ in _chat_tools(app))}


def install_access(app: dict[str, Any]) -> set[str]:
    return requested_access(app) | {CHAT_TOOLS_MARKER}


def legacy_access(app: dict[str, Any]) -> set[str]:
    """Use the published catalog at migration until the first promotion freezes it."""
    if 'legacy_access' in app:
        return set(app['legacy_access'])
    return requested_access(app) if app.get('approved') else set()


def permitted_app(app: dict[str, Any], grant: set[str] | None) -> dict[str, Any]:
    """Intersect with current access. Never mutate shared catalog records or restore removed access."""
    allowed = legacy_access(app) if grant is None else grant
    result = dict(app)
    result['capabilities'] = [c for c in app.get('capabilities') or [] if f'capability:{c}' in allowed]
    # Catalog fallback for older capabilities must never authorize a chat tool.
    if app.get('chat_tools'):
        result['chat_tools'] = [raw for key, raw in _chat_tools(app) if key in grant] if grant else []
    if notifications := app.get('proactive_notification'):
        scopes = [s for s in notifications.get('scopes') or [] if f'scope:{s}' in allowed]
        result['proactive_notification'] = {**notifications, 'scopes': scopes}
    if integration := app.get('external_integration'):
        actions = [
            item for item in integration.get('actions') or [] if isinstance(item, dict) and _action_key(item) in allowed
        ]
        trigger = integration.get('triggers_on')
        url = integration.get('webhook_url')
        if url and _webhook_key(url) not in allowed:
            integration = {**integration, 'webhook_url': None}
            trigger = None
        result['external_integration'] = {
            **integration,
            'actions': actions,
            'triggers_on': trigger if f'trigger:{trigger}' in allowed else None,
        }
    return result
