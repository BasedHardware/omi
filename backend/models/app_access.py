"""Account-approved marketplace access, independent of catalog approval."""

from typing import Any


def _action_key(item: dict[str, Any]) -> str:
    action = item.get('action')
    return f'action:{getattr(action, "value", action)}'


def requested_access(app: dict[str, Any]) -> set[str]:
    integration = app.get('external_integration') or {}
    notifications = app.get('proactive_notification') or {}
    access = {f'capability:{value}' for value in app.get('capabilities') or []}
    access.update(f'scope:{value}' for value in notifications.get('scopes') or [])
    access.update(_action_key(item) for item in integration.get('actions') or [] if isinstance(item, dict))
    if trigger := integration.get('triggers_on'):
        access.add(f'trigger:{trigger}')
    return access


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
    if notifications := app.get('proactive_notification'):
        scopes = [s for s in notifications.get('scopes') or [] if f'scope:{s}' in allowed]
        result['proactive_notification'] = {**notifications, 'scopes': scopes}
    if integration := app.get('external_integration'):
        actions = [
            item for item in integration.get('actions') or [] if isinstance(item, dict) and _action_key(item) in allowed
        ]
        trigger = integration.get('triggers_on')
        result['external_integration'] = {
            **integration,
            'actions': actions,
            'triggers_on': trigger if f'trigger:{trigger}' in allowed else None,
        }
    return result
