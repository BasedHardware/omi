"""Reading and writing tasks in Todoist and Google Tasks.

Both readers return only what the app states: a live task, or an explicit deletion. A task that is
missing, moved out of reach or unreadable is simply not reported. Any failed page raises, so a
partial read never reaches the comparison.
"""

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

import httpx
from fastapi import HTTPException

import database.task_app_sync as sync_db
from utils.executors import db_executor, run_blocking
from utils.observability.delivery import task_app_status_reason
from utils.observability.reasons import TaskAppFailureReason
from utils.task_integrations_ops import ensure_valid_oauth_token, perform_request_with_token_retry

TODOIST_API = 'https://api.todoist.com/api/v1'
GOOGLE_API = 'https://tasks.googleapis.com/tasks/v1'
# Todoist executes at most this many commands per request.
_TODOIST_COMMANDS = 100
_TODOIST_COMPLETED_WINDOW = timedelta(days=89)
# Re-read a little, so clock differences cannot skip a change.
_OVERLAP = timedelta(minutes=5)
_COMMAND_IDS = uuid.UUID('6f0f2b0e-6f0b-4f4f-9a53-3d2f0f1d7a11')

Row = dict[str, Any]
LoadLinked = Callable[[], Awaitable[list[Row]]]


class TaskAppCallFailed(Exception):
    """The pass stops here and is tried again later. Nothing was concluded from it."""

    def __init__(self, reason: TaskAppFailureReason, retry_after: float = 0.0):
        super().__init__(reason.value)
        self.reason = reason
        self.retry_after = retry_after


@dataclass(frozen=True)
class AppTask:
    """One outside task. ``due`` is ``YYYY-MM-DD``, or a UTC time ending in ``Z``."""

    id: str
    title: str = ''
    due: Optional[str] = None
    done: bool = False
    recurring: bool = False
    deleted: bool = False
    list_id: Optional[str] = None

    def state(self) -> dict[str, Any]:
        if self.deleted:
            return {'deleted': True}
        return {'title': self.title, 'due': self.due, 'done': self.done, 'recurring': self.recurring}


@dataclass(frozen=True, eq=False)
class Change:
    """Fields to write outside for one Omi task; ``delete`` removes the outside task."""

    external_id: str
    list_id: Optional[str] = None
    fields: Mapping[str, Any] = field(default_factory=dict)
    delete: bool = False
    ticked_at: str = ''


Outcome = Callable[[Change, Optional[TaskAppFailureReason]], Awaitable[None]]


def utc_text(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _retry_after(response: httpx.Response) -> float:
    value: Any = response.headers.get('retry-after')
    if value is None:
        try:
            value = response.json()['error_extra']['retry_after']
        except (ValueError, KeyError, TypeError):
            return 0.0
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


def _failure(response: httpx.Response) -> TaskAppCallFailed:
    reason = task_app_status_reason(response.status_code)
    # Google reports a spent per-minute or daily quota as 403; the same write is fine later.
    if response.status_code == 403 and re.search('(limit|quota)Exceeded', response.text, re.IGNORECASE):
        reason = TaskAppFailureReason.RATE_LIMITED
    return TaskAppCallFailed(reason, _retry_after(response))


def _payload(response: httpx.Response) -> dict[str, Any]:
    if response.status_code != 200:
        raise _failure(response)
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise TaskAppCallFailed(TaskAppFailureReason.PROVIDER_ERROR)
    return body


def _items(body: Mapping[str, Any], *, required: bool) -> list[dict[str, Any]]:
    items = body.get('items')
    if items is None and not required:
        return []
    if not isinstance(items, list):
        raise TaskAppCallFailed(TaskAppFailureReason.PROVIDER_ERROR)
    return [item for item in items if isinstance(item, dict) and item.get('id')]


def _final(reason: TaskAppFailureReason) -> bool:
    """The app understood this one change and refused it; the same change would be refused again."""
    return reason in {TaskAppFailureReason.NOT_FOUND, TaskAppFailureReason.REJECTED}


class TaskApp:
    """One person's connection for one pass."""

    key = ''

    def __init__(
        self, uid: str, integration: Mapping[str, Any], *, client: httpx.AsyncClient, zone: ZoneInfo, now: datetime
    ):
        self.uid = uid
        self.integration = dict(integration)
        self.position: dict[str, Any] = dict(integration.get('pull') or {})
        self.client = client
        self.zone = zone
        self.now = now
        # What to store on the connection besides the position.
        self.connection_fields: dict[str, Any] = {}
        # Set by ``read``: this was the current state rather than the changes since a position.
        self.full = False

    @staticmethod
    def parse(item: Mapping[str, Any], zone: ZoneInfo, list_id: Optional[str]) -> Optional[AppTask]:
        """One task as the app returns it, or None when it cannot be understood."""
        raise NotImplementedError

    async def read(self, load_linked: LoadLinked) -> list[AppTask]:
        """Everything that changed since the stored position; on a first read, the current state."""
        raise NotImplementedError

    async def find_moved(self, tombstone: AppTask, title: str) -> Optional[AppTask]:
        """The live task a deletion really was, when the app reports a move as a deletion."""
        return None

    async def write(self, changes: Sequence[Change], outcome: Outcome) -> None:
        """Write each change once and report it. A failure that may pass later raises instead."""
        raise NotImplementedError

    async def _call(self, request: Callable[[], Awaitable[httpx.Response]]) -> httpx.Response:
        try:
            return await request()
        except httpx.HTTPError as error:
            raise TaskAppCallFailed(TaskAppFailureReason.NO_ANSWER) from error


# --- Todoist ---------------------------------------------------------------------------------


def todoist_task(item: Mapping[str, Any], zone: ZoneInfo, *, done: Optional[bool] = None) -> Optional[AppTask]:
    item_id = str(item.get('id') or '')
    if item.get('is_deleted') is True:
        return AppTask(item_id, deleted=True)
    title, checked = item.get('content'), item.get('checked') if done is None else done
    if not item_id or not isinstance(title, str) or not isinstance(checked, bool):
        return None
    due = item.get('due')
    if due is not None and not (isinstance(due, dict) and isinstance(due.get('date'), str)):
        return None
    when: Optional[str] = None
    if due:
        try:
            when = _todoist_due(due['date'], zone)
        except ValueError:
            return None
    return AppTask(item_id, title=title, due=when, done=checked, recurring=bool(due and due.get('is_recurring')))


def _todoist_due(value: str, zone: ZoneInfo) -> str:
    if len(value) == 10:
        datetime.strptime(value, '%Y-%m-%d')
        return value
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    # Without a zone the time follows the person's clock.
    return utc_text(parsed if parsed.tzinfo else parsed.replace(tzinfo=zone))


class Todoist(TaskApp):
    key = 'todoist'

    @staticmethod
    def parse(item: Mapping[str, Any], zone: ZoneInfo, list_id: Optional[str]) -> Optional[AppTask]:
        return todoist_task(item, zone)

    def _account(self) -> str:
        return hashlib.sha256(str(self.integration.get('access_token') or '').encode()).hexdigest()

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        token = str(self.integration.get('access_token') or '')
        response = await self._call(
            lambda: self.client.request(
                method, f'{TODOIST_API}{path}', headers={'Authorization': f'Bearer {token}'}, **kwargs
            )
        )
        if response.status_code == 401:
            await run_blocking(db_executor, sync_db.mark_signed_out, self.uid, self.key, token)
        return _payload(response)

    async def read(self, load_linked: LoadLinked) -> list[AppTask]:
        # A new sign-in may be another Todoist account; its feed starts from the beginning.
        first = not self.position.get('token') or self.position.get('account') != self._account()
        body = await self._request(
            'POST',
            '/sync',
            data={
                'sync_token': '*' if first else self.position['token'],
                'resource_types': json.dumps(['items', 'user']),
            },
        )
        token = body.get('sync_token')
        if not isinstance(token, str) or not token:
            raise TaskAppCallFailed(TaskAppFailureReason.PROVIDER_ERROR)
        found = [todoist_task(item, self.zone) for item in _items(body, required=True)]
        tasks = {task.id: task for task in found if task is not None}
        self.full = first or body.get('full_sync') is True
        if self.full:
            # A full read lists open tasks only, so ask the archive about the rest.
            if any(row['external_task_id'] not in tasks and not row.get('completed') for row in await load_linked()):
                for task in await self._completed():
                    tasks.setdefault(task.id, task)
            user_id = (body.get('user') or {}).get('id')
            if user_id:
                self.connection_fields['external_user_id'] = str(user_id)
        self.position = {'token': token, 'account': self._account()}
        return list(tasks.values())

    async def _completed(self) -> list[AppTask]:
        params: dict[str, Any] = {
            'since': utc_text(self.now - _TODOIST_COMPLETED_WINDOW),
            'until': utc_text(self.now),
            'limit': 200,
        }
        tasks: list[AppTask] = []
        while True:
            body = await self._request('GET', '/tasks/completed/by_completion_date', params=params)
            for item in _items(body, required=True):
                task = todoist_task(item, self.zone, done=True)
                # A finished round of a repeating task says nothing about the task itself.
                if task is not None and not task.recurring:
                    tasks.append(task)
            if not body.get('next_cursor'):
                return tasks
            params = {**params, 'cursor': body['next_cursor']}

    def _commands(self, change: Change) -> list[dict[str, Any]]:
        commands: list[tuple[str, dict[str, Any]]] = []
        if change.delete:
            commands.append(('item_delete', {}))
        if change.fields.get('done') is False:
            commands.append(('item_uncomplete', {}))
        edit: dict[str, Any] = {}
        if 'title' in change.fields:
            edit['content'] = change.fields['title']
        if 'due' in change.fields:
            edit['due'] = self._due(change.fields['due'])
        if edit:
            commands.append(('item_update', edit))
        if change.fields.get('done') is True:
            commands.append(('item_close', {}))
        # Todoist runs a uuid once. Closing is the one command whose repeat does harm: after a lost
        # answer it would skip a round of a repeating task. One tick in Omi is one uuid.
        tick = uuid.uuid5(_COMMAND_IDS, f'{change.external_id} {change.ticked_at}')
        return [
            {
                'type': kind,
                'uuid': str(tick if kind == 'item_close' else uuid.uuid4()),
                'args': {'id': change.external_id, **args},
            }
            for kind, args in commands
        ]

    def _due(self, value: Optional[str]) -> Optional[dict[str, str]]:
        if value is None or len(value) == 10:
            return {'date': value} if value else None
        return {'date': parse_time(value).astimezone(self.zone).strftime('%Y-%m-%dT%H:%M:%S')}

    async def write(self, changes: Sequence[Change], outcome: Outcome) -> None:
        # At most two commands per change, so a slice never splits one change over two requests.
        size = _TODOIST_COMMANDS // 2
        for start in range(0, len(changes), size):
            batch = [(change, self._commands(change)) for change in changes[start : start + size]]
            commands = [command for _, group in batch for command in group]
            body = await self._request('POST', '/sync', data={'commands': json.dumps(commands)})
            statuses = body.get('sync_status')
            if not isinstance(statuses, dict):
                raise TaskAppCallFailed(TaskAppFailureReason.PROVIDER_ERROR)
            later: Optional[TaskAppFailureReason] = None
            for change, group in batch:
                reason = None
                for command in group:
                    reason = reason or _command_failure(statuses.get(command['uuid']))
                if reason is None or _final(reason):
                    await outcome(change, reason)
                else:
                    later = reason
            if later is not None:
                raise TaskAppCallFailed(later)


def _command_failure(status: Any) -> Optional[TaskAppFailureReason]:
    if status == 'ok':
        return None
    if not isinstance(status, dict):
        return TaskAppFailureReason.PROVIDER_ERROR
    if 'NOT_FOUND' in str(status.get('error_tag')) or 'not found' in str(status.get('error')).lower():
        return TaskAppFailureReason.NOT_FOUND
    return task_app_status_reason(status.get('http_code'))


# --- Google Tasks ----------------------------------------------------------------------------


def google_task(item: Mapping[str, Any], list_id: Optional[str]) -> Optional[AppTask]:
    item_id = str(item.get('id') or '')
    try:
        if item.get('deleted') is True:
            return AppTask(item_id, deleted=True, list_id=list_id)
        due = item.get('due')
        if due is not None:
            due = due[:10]
            datetime.strptime(due, '%Y-%m-%d')
    except (TypeError, ValueError):
        return None
    if not item_id or item.get('status') not in ('needsAction', 'completed'):
        return None
    return AppTask(
        item_id,
        title=str(item.get('title') or ''),
        due=due,
        done=item['status'] == 'completed',
        list_id=list_id,
    )


class GoogleTasks(TaskApp):
    key = 'google_tasks'

    @staticmethod
    def parse(item: Mapping[str, Any], zone: ZoneInfo, list_id: Optional[str]) -> Optional[AppTask]:
        return google_task(item, list_id)

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._since = self.now
        self._moved: Optional[list[AppTask]] = None

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        async def request(client: httpx.AsyncClient, token: str) -> httpx.Response:
            headers = {'Authorization': f'Bearer {token}'}
            return await client.request(method, f'{GOOGLE_API}{path}', headers=headers, **kwargs)

        try:
            self.integration = await ensure_valid_oauth_token(
                self.uid, self.key, self.integration, refresh_if_missing_expires_at=True, client=self.client
            )
            if self.integration.get('connected') is False:
                raise TaskAppCallFailed(TaskAppFailureReason.SIGN_IN_EXPIRED)
            response, self.integration, _ = await self._retrying(request)
        except HTTPException as error:
            expired = error.status_code == 401
            raise TaskAppCallFailed(
                TaskAppFailureReason.SIGN_IN_EXPIRED if expired else TaskAppFailureReason.INTERNAL
            ) from error
        return response

    async def _retrying(self, request: Any) -> Any:
        try:
            return await perform_request_with_token_retry(
                self.uid, self.key, self.integration, request, client=self.client, raise_resend_errors=True
            )
        except httpx.HTTPError as error:
            raise TaskAppCallFailed(TaskAppFailureReason.NO_ANSWER) from error

    async def _pages(self, path: str, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        query = {**params, 'maxResults': 100}
        while True:
            body = _payload(await self._send('GET', path, params=query))
            items.extend(_items(body, required=False))
            if not body.get('nextPageToken'):
                return items
            query = {**query, 'pageToken': body['nextPageToken']}

    async def _list(self, list_id: str, since: datetime) -> list[AppTask]:
        items = await self._pages(
            f'/lists/{list_id}/tasks',
            {'updatedMin': utc_text(since), 'showCompleted': 'true', 'showHidden': 'true', 'showDeleted': 'true'},
        )
        found = [google_task(item, list_id) for item in items]
        return [task for task in found if task is not None]

    async def _all_lists(self) -> list[str]:
        return [str(item['id']) for item in await self._pages('/users/@me/lists', {})]

    async def read(self, load_linked: LoadLinked) -> list[AppTask]:
        self.full = not self.position
        if self.full:
            rows = await load_linked()
            started = [parse_time(utc_text(value)) for value in (row.get('created_at') for row in rows) if value]
            since = min(started, default=self.now) - timedelta(days=1)
            lists = {str(row['external_list_id']) for row in rows if row.get('external_list_id')}
            if any(not row.get('external_list_id') for row in rows):
                # Linked before Omi remembered the list.
                lists |= set(await self._all_lists())
        else:
            since = parse_time(self.position['since']) - _OVERLAP
            lists = set(self.position['lists'])
        if self.integration.get('default_list_id'):
            lists.add(str(self.integration['default_list_id']))

        self._since = since
        tasks: dict[str, AppTask] = {}
        readable: list[str] = []
        for list_id in sorted(lists):
            try:
                listed = await self._list(list_id, since)
            except TaskAppCallFailed as error:
                # The whole list is gone. That says nothing about its tasks, so they stay as they are.
                if error.reason is TaskAppFailureReason.NOT_FOUND:
                    continue
                raise
            readable.append(list_id)
            for task in listed:
                # The same id can be a deletion in the old list and live in the new one.
                if task.id not in tasks or tasks[task.id].deleted:
                    tasks[task.id] = task
        self.position = {'since': utc_text(self.now), 'lists': readable}
        return list(tasks.values())

    async def find_moved(self, tombstone: AppTask, title: str) -> Optional[AppTask]:
        if self._moved is None:
            live: list[AppTask] = []
            for list_id in await self._all_lists():
                live.extend(task for task in await self._list(list_id, self._since) if not task.deleted)
            self._moved = live
        same_id = [task for task in self._moved if task.id == tombstone.id]
        same_title = [task for task in self._moved if task.title == title and task.list_id != tombstone.list_id]
        found = same_id or same_title
        if len(found) != 1:
            return None
        self.follow_list(found[0].list_id)
        return found[0]

    def follow_list(self, list_id: Optional[str]) -> None:
        if list_id and list_id not in self.position['lists']:
            self.position['lists'].append(list_id)

    async def write(self, changes: Sequence[Change], outcome: Outcome) -> None:
        for change in changes:
            if not change.list_id:
                await outcome(change, TaskAppFailureReason.NO_LIST)
                continue
            path = f'/lists/{change.list_id}/tasks/{change.external_id}'
            if change.delete:
                response = await self._send('DELETE', path)
            else:
                response = await self._send('PATCH', path, json=self._body(change.fields))
            if response.status_code in (200, 204):
                await outcome(change, None)
                continue
            failure = _failure(response)
            if not _final(failure.reason):
                raise failure
            await outcome(change, failure.reason)

    def _body(self, fields: Mapping[str, Any]) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if 'title' in fields:
            body['title'] = fields['title']
        if 'due' in fields:
            body['due'] = f"{fields['due']}T00:00:00.000Z" if fields['due'] else None
        if 'done' in fields:
            body['status'] = 'completed' if fields['done'] else 'needsAction'
        return body


TASK_APPS: dict[str, type[TaskApp]] = {Todoist.key: Todoist, GoogleTasks.key: GoogleTasks}
