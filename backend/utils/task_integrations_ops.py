"""Task integration operations — external API calls and OAuth token management.

Lives in utils/ so auto-sync (task_sync) and the HTTP router share one implementation
without violating the utils → routers import hierarchy.
"""

import os
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx
from fastapi import HTTPException

import database.notifications as notifications_db
import database.users as users_db
from utils.executors import db_executor, run_blocking
from utils.http_client import get_webhook_circuit_breaker, get_webhook_semaphore
from utils.log_sanitizer import sanitize
import logging

logger = logging.getLogger(__name__)

OAUTH_CONFIGS = {
    'todoist': {'name': 'Todoist'},
    'asana': {'name': 'Asana'},
    'google_tasks': {'name': 'Google Tasks'},
    'clickup': {'name': 'ClickUp'},
}

# What a sign-in the app no longer accepts is stored as, so clients offer to connect again.
SIGN_IN_REFUSED = {'connected': False}

http_client: Optional[httpx.AsyncClient] = None


def get_http_client() -> httpx.AsyncClient:
    """Get or create the HTTP client instance."""
    global http_client
    if http_client is None:
        http_client = httpx.AsyncClient(timeout=10.0)
    return http_client


async def close_http_client():
    """Close the HTTP client and cleanup resources."""
    global http_client
    if http_client is not None:
        await http_client.aclose()
        http_client = None


def _build_refresh_request(app_key: str, refresh_token: str) -> dict:
    name = OAUTH_CONFIGS.get(app_key, {'name': app_key}).get('name', app_key)
    if app_key == 'google_tasks':
        client_id = os.getenv('GOOGLE_TASKS_CLIENT_ID')
        client_secret = os.getenv('GOOGLE_TASKS_CLIENT_SECRET')
        if not all([client_id, client_secret]):
            raise HTTPException(status_code=500, detail=f"{name} not configured")
        return {
            'url': 'https://oauth2.googleapis.com/token',
            'type': 'form',
            'headers': {'Content-Type': 'application/x-www-form-urlencoded'},
            'data': {
                'client_id': client_id,
                'client_secret': client_secret,
                'refresh_token': refresh_token,
                'grant_type': 'refresh_token',
            },
        }
    if app_key == 'asana':
        client_id = os.getenv('ASANA_CLIENT_ID')
        client_secret = os.getenv('ASANA_CLIENT_SECRET')
        if not all([client_id, client_secret]):
            raise HTTPException(status_code=500, detail=f"{name} not configured")
        return {
            'url': 'https://app.asana.com/-/oauth_token',
            'type': 'form',
            'headers': {'Content-Type': 'application/x-www-form-urlencoded'},
            'data': {
                'grant_type': 'refresh_token',
                'client_id': client_id,
                'client_secret': client_secret,
                'refresh_token': refresh_token,
            },
        }
    raise HTTPException(status_code=400, detail=f"Unsupported integration: {app_key}")


async def _go_on_with(uid: str, app_key: str, integration: dict, update: dict) -> dict:
    """Save ``update`` for the sign-in ``integration`` was read from; the connection the caller goes on with."""
    current = await run_blocking(
        db_executor, users_db.update_task_integration_sign_in, uid, app_key, integration, update
    )
    if current is None:
        # The person disconnected or signed in again meanwhile; nothing more is done as the old account.
        name = OAUTH_CONFIGS.get(app_key, {'name': app_key}).get('name', app_key)
        raise HTTPException(status_code=401, detail=f"{name} was reconnected or disconnected")
    return current


async def refresh_oauth_token(
    uid: str, app_key: str, integration: dict, client: Optional[httpx.AsyncClient] = None
) -> dict:
    name = OAUTH_CONFIGS.get(app_key, {'name': app_key}).get('name', app_key)
    refresh_token = integration.get('refresh_token')
    if not refresh_token:
        await _go_on_with(uid, app_key, integration, SIGN_IN_REFUSED)
        raise HTTPException(status_code=401, detail=f"No refresh token available for {name}")
    try:
        req = _build_refresh_request(app_key, refresh_token)
        client = client or get_http_client()
        if req['type'] == 'form':
            token_response = await client.post(req['url'], headers=req.get('headers', {}), data=req.get('data', {}))
        else:
            token_response = await client.post(req['url'], headers=req.get('headers', {}), params=req.get('params', {}))
        if token_response.status_code == 200:
            token_data = token_response.json()
            new_access_token = token_data.get('access_token')
            new_refresh_token = token_data.get('refresh_token')
            expires_in = token_data.get('expires_in')
            if not new_access_token:
                raise HTTPException(status_code=401, detail=f"Failed to refresh {name} token")
            # Narrow update payload — only write the fields that changed so a
            # stale snapshot doesn't clobber concurrent changes to workspace_gid,
            # project_gid, etc. via Firestore set(merge=True).
            update_payload: dict = {
                'access_token': new_access_token,
                'connected': True,
            }
            if new_refresh_token:
                update_payload['refresh_token'] = new_refresh_token
            if expires_in:
                expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
                update_payload['expires_at'] = expires_at.isoformat()
            return await _go_on_with(uid, app_key, integration, update_payload)
        else:
            error_text = token_response.text
            logger.error(
                f'{app_key}: Token refresh failed with HTTP {token_response.status_code}: {sanitize(error_text)}'
            )
            if token_response.status_code == 400:
                should_disconnect = False
                try:
                    err_json = token_response.json()
                except Exception:
                    err_json = None
                if err_json:
                    err_code = str(err_json.get('error', '')).lower()
                    err_desc = str(err_json.get('error_description', '')).lower()
                    if (
                        'invalid_grant' in err_code
                        or 'invalid_refresh_token' in err_code
                        or 'invalid_grant' in err_desc
                        or 'invalid_refresh_token' in err_desc
                    ):
                        should_disconnect = True
                else:
                    lower_text = error_text.lower()
                    if 'invalid_grant' in lower_text or 'invalid_refresh_token' in lower_text:
                        should_disconnect = True
                if should_disconnect:
                    current = await _go_on_with(uid, app_key, integration, SIGN_IN_REFUSED)
                    if current.get('connected') is not False:
                        # Another refresh of this sign-in used the token up first; its result works.
                        return current
            raise HTTPException(status_code=401, detail=f"Failed to refresh {name} token")
    except HTTPException:
        raise
    except Exception as e:
        logger.error('%s: Error refreshing token error_type=%s', app_key, type(e).__name__)
        raise HTTPException(status_code=500, detail=f"Failed to refresh {name} token due to an internal error")


async def ensure_valid_oauth_token(
    uid: str,
    app_key: str,
    integration: dict,
    refresh_if_missing_expires_at: bool = False,
    client: Optional[httpx.AsyncClient] = None,
) -> dict:
    supports_refresh = app_key in ['google_tasks', 'asana']
    if not supports_refresh:
        return integration
    expires_at_str = integration.get('expires_at')
    if not expires_at_str:
        if refresh_if_missing_expires_at or integration.get('refresh_token'):
            return await refresh_oauth_token(uid, app_key, integration, client=client)
        return integration
    # Parse/compare the expiry — a malformed timestamp should trigger a refresh,
    # but refresh_oauth_token failures must propagate (not be caught and retried
    # with a stale dict that may have already rotated the refresh token).
    need_refresh = False
    try:
        expires_at = datetime.fromisoformat(expires_at_str.replace('Z', '+00:00'))
        buffer_time = timedelta(minutes=5)
        if datetime.now(timezone.utc) + buffer_time >= expires_at:
            need_refresh = True
    except (ValueError, TypeError):
        need_refresh = True
    if need_refresh:
        if integration.get('refresh_token'):
            return await refresh_oauth_token(uid, app_key, integration, client=client)
        return await _go_on_with(uid, app_key, integration, SIGN_IN_REFUSED)
    return integration


async def perform_request_with_token_retry(
    uid: str,
    app_key: str,
    integration: dict,
    request_fn: Callable,
    client: Optional[httpx.AsyncClient] = None,
    raise_resend_errors: bool = False,
) -> Tuple[Any, dict, Optional[Exception]]:
    """Run ``request_fn`` and retry once after an OAuth refresh on 401.

    A 401 that a refresh cannot clear marks the app as needing a new sign-in.

    With ``raise_resend_errors`` a returned error means the refresh failed
    before any resend, and a failed resend raises, so a create caller can treat
    it as possibly accepted rather than as never sent.
    """
    client = client or get_http_client()
    access_token = integration.get('access_token') or ''
    response = await request_fn(client, access_token)
    if response.status_code == 401:
        if app_key in ['google_tasks', 'asana']:
            try:
                integration = await refresh_oauth_token(uid, app_key, integration, client=client)
            except Exception as e:
                logger.error('%s: Token refresh failed during retry error_type=%s', app_key, type(e).__name__)
                return response, integration, e
            new_access_token = integration.get('access_token') or ''
            try:
                response = await request_fn(client, new_access_token)
            except Exception as e:
                if raise_resend_errors:
                    raise
                logger.error('%s: Request failed after token refresh error_type=%s', app_key, type(e).__name__)
                return response, integration, e
        if response.status_code == 401:
            await run_blocking(
                db_executor,
                users_db.update_task_integration_sign_in,
                uid,
                app_key,
                integration,
                SIGN_IN_REFUSED,
            )
    return response, integration, None


async def _due_date_in_user_zone(uid: str, due_date: datetime) -> datetime:
    if due_date.tzinfo is None:
        return due_date
    tz_name = await run_blocking(db_executor, notifications_db.resolve_user_timezone, uid)
    return due_date.astimezone(ZoneInfo(tz_name))


async def _clickup_all_day_ms(uid: str, integration: dict[str, Any], client: httpx.AsyncClient, day: date) -> int:
    """ClickUp interprets date-only timestamps in the linked user's zone, which can differ from Omi's."""
    url = 'https://api.clickup.com/api/v2/user'

    async def _profile(c: httpx.AsyncClient, token: str) -> httpx.Response:
        breaker = get_webhook_circuit_breaker(url)
        if not breaker.allow_request():
            raise RuntimeError('ClickUp profile unavailable')
        try:
            async with get_webhook_semaphore():
                response = await c.get(url, headers={'Authorization': token})
        except httpx.HTTPError:
            breaker.record_failure()
            raise
        if response.status_code >= 500:
            breaker.record_failure()
        else:
            # A refusal or rate limit on this token must not block other users.
            breaker.record_success()
        return response

    response = (await perform_request_with_token_retry(uid, 'clickup', integration, _profile, client=client))[0]
    if response.status_code != 200:
        raise ValueError('ClickUp profile lookup failed')
    user = response.json()['user']
    # ClickUp v2 examples use timezone, but its schema also spells it timezeone.
    zone = ZoneInfo(user.get('timezone', user.get('timezeone')))
    # Noon keeps the calendar day away from daylight saving changes at midnight.
    return int(datetime.combine(day, time(12), tzinfo=zone).timestamp() * 1000)


async def create_task_internal(
    uid: str,
    app_key: str,
    integration: dict,
    title: str,
    description: Optional[str] = None,
    due_date: Optional[datetime] = None,
    client: Optional[httpx.AsyncClient] = None,
    due_day: Optional[date] = None,
    *,
    before_create: Optional[Callable[[str], bool]] = None,
) -> dict[str, Any]:
    """
    Create task in external service. Used by API endpoint and auto-sync.

    ``due_date`` is an instant. ``due_day`` is an all-day date without an hour, sent
    as that same day whatever the user's time zone; an instant wins over it.

    Returns:
        dict: {"success": bool, "external_task_id": str, "error": str, "error_code": str}
    """
    if app_key in ['google_tasks', 'asana']:
        integration = await ensure_valid_oauth_token(
            uid,
            app_key,
            integration,
            refresh_if_missing_expires_at=(app_key == 'google_tasks'),
            client=client,
        )
        # Use `is False` so a missing key (None) falls through to access_token
        # validation below instead of blocking valid tokens on legacy records.
        if integration.get('connected') is False:
            name = OAUTH_CONFIGS.get(app_key, {'name': app_key}).get('name', app_key)
            return {"success": False, "error": f"{name} token refresh failed", "error_code": "token_refresh_failed"}

    access_token = integration.get('access_token')
    if not access_token:
        return {"success": False, "error": f"No access token for {app_key}", "error_code": "no_access_token"}

    # Set immediately before the task-create POST. An exception before that is
    # still pre-accept (token refresh, timezone). After it, a timeout or reset
    # may mean the provider already created the task.
    request_sent = False

    def begin_create() -> bool:
        # Keep the durable outbox marker and the local outcome at the same boundary.
        # A worker interrupted during a read (e.g. ClickUp's profile) can safely retry.
        nonlocal request_sent
        if before_create is not None and not before_create(app_key):
            return False
        request_sent = True
        return True

    try:
        client = client or get_http_client()
        if due_date and app_key != 'clickup':
            due_date = await _due_date_in_user_zone(uid, due_date)
        calendar_day = due_date.date() if due_date else due_day

        if app_key == 'todoist':
            body = {'content': title, 'priority': 2}
            if description:
                body['description'] = description
            if calendar_day:
                body['due_string'] = calendar_day.strftime('%Y-%m-%d')

            async def _todoist_post(c: httpx.AsyncClient, token: str) -> httpx.Response:
                return await c.post(
                    'https://api.todoist.com/api/v1/tasks',
                    headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                    json=body,
                )

            if not begin_create():
                return {"success": False, "error_code": "lease_lost"}
            response, _, _ = await perform_request_with_token_retry(
                uid, app_key, integration, _todoist_post, client=client
            )

            if response.status_code in [200, 201]:
                task_data = response.json()
                return {"success": True, "external_task_id": str(task_data.get('id'))}
            else:
                return {
                    "success": False,
                    "error": f"Todoist API error: {response.status_code}",
                    "error_code": "api_error",
                    "status_code": response.status_code,
                }

        elif app_key == 'asana':
            workspace_gid = integration.get('workspace_gid')
            project_gid = integration.get('project_gid')
            user_gid = integration.get('user_gid')

            if not workspace_gid:
                return {"success": False, "error": "No workspace configured", "error_code": "no_workspace"}

            task_data = {'name': title, 'workspace': workspace_gid}
            if description:
                task_data['notes'] = description
            if calendar_day:
                task_data['due_on'] = calendar_day.strftime('%Y-%m-%d')
            if user_gid:
                task_data['assignee'] = user_gid
            if project_gid:
                task_data['projects'] = [project_gid]

            async def _asana_post(c, token):
                return await c.post(
                    'https://app.asana.com/api/1.0/tasks',
                    headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                    json={'data': task_data},
                )

            if not begin_create():
                return {"success": False, "error_code": "lease_lost"}
            response, integration, retry_err = await perform_request_with_token_retry(
                uid, app_key, integration, _asana_post, client=client, raise_resend_errors=True
            )
            if retry_err:
                return {"success": False, "error": "Asana token refresh failed", "error_code": "token_refresh_failed"}

            if response.status_code in [200, 201]:
                result = response.json()
                return {"success": True, "external_task_id": result.get('data', {}).get('gid')}
            else:
                return {
                    "success": False,
                    "error": f"Asana API error: {response.status_code}",
                    "error_code": "api_error",
                    "status_code": response.status_code,
                }

        elif app_key == 'google_tasks':
            list_id = integration.get('default_list_id')
            if not list_id:
                return {"success": False, "error": "No task list configured", "error_code": "no_list"}

            task_data = {'title': title}
            if description:
                task_data['notes'] = description
            if calendar_day:
                task_data['due'] = calendar_day.strftime('%Y-%m-%dT00:00:00.000Z')

            async def _google_tasks_post(c: httpx.AsyncClient, token: str) -> httpx.Response:
                return await c.post(
                    f'https://tasks.googleapis.com/tasks/v1/lists/{list_id}/tasks',
                    headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                    json=task_data,
                )

            if not begin_create():
                return {"success": False, "error_code": "lease_lost"}
            response, integration, retry_err = await perform_request_with_token_retry(
                uid, app_key, integration, _google_tasks_post, client=client, raise_resend_errors=True
            )
            if retry_err:
                return {
                    "success": False,
                    "error": "Google Tasks token refresh failed",
                    "error_code": "token_refresh_failed",
                }

            if response.status_code in [200, 201]:
                result = response.json()
                return {"success": True, "external_task_id": result.get('id')}
            else:
                return {
                    "success": False,
                    "error": f"Google Tasks API error: {response.status_code}",
                    "error_code": "api_error",
                    "status_code": response.status_code,
                }

        elif app_key == 'clickup':
            list_id = integration.get('list_id')
            if not list_id:
                return {"success": False, "error": "No list configured", "error_code": "no_list"}

            task_data: dict[str, Any] = {'name': title}
            if description:
                task_data['description'] = description
            if due_date:
                task_data['due_date'] = int(due_date.timestamp() * 1000)
            elif due_day:
                # A failed read is safe to retry. Never guess the day or send a partial create.
                task_data['due_date'] = await _clickup_all_day_ms(uid, integration, client, due_day)

            async def _clickup_post(c: httpx.AsyncClient, token: str) -> httpx.Response:
                return await c.post(
                    f'https://api.clickup.com/api/v2/list/{list_id}/task',
                    headers={'Authorization': token, 'Content-Type': 'application/json'},
                    json=task_data,
                )

            if not begin_create():
                return {"success": False, "error_code": "lease_lost"}
            response, _, _ = await perform_request_with_token_retry(
                uid, app_key, integration, _clickup_post, client=client
            )

            if response.status_code in [200, 201]:
                result = response.json()
                return {"success": True, "external_task_id": result.get('id')}
            else:
                return {
                    "success": False,
                    "error": f"ClickUp API error: {response.status_code}",
                    "error_code": "api_error",
                    "status_code": response.status_code,
                }

        else:
            return {"success": False, "error": f"Unsupported integration: {app_key}", "error_code": "unsupported"}

    except Exception as e:
        logger.error('Error creating task in %s error_type=%s', app_key, type(e).__name__)
        # ``not_sent`` is still before the provider could have accepted the create.
        # ``in_doubt`` means the POST was issued and the response was not a definite error.
        error_code = "in_doubt" if request_sent else "not_sent"
        return {"success": False, "error": "Failed to create task due to an internal error", "error_code": error_code}
