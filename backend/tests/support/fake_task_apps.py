"""In-memory Todoist and Google Tasks servers that answer the calls Omi makes, over httpx."""

import json
from datetime import datetime, timezone
from typing import Any, Callable, Optional
from urllib.parse import parse_qs

import httpx


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


class FakeServer:
    def __init__(self) -> None:
        self.token = 'token-1'
        self.requests: list[tuple[str, str]] = []
        # Set to answer (or raise) in place of the server for one matching request.
        self.fault: Optional[Callable[[httpx.Request], Optional[httpx.Response]]] = None
        self.lose_answer = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        if self.fault is not None:
            answer = self.fault(request)
            if answer is not None:
                return answer
        if request.url.host == 'oauth2.googleapis.com':
            return self.refresh()
        if request.headers['authorization'] != f'Bearer {self.token}':
            return httpx.Response(401, json={'error': 'unauthorized'})
        response = self.answer(request)
        if self.lose_answer and request.method != 'GET' and self.is_write(request):
            self.lose_answer = False
            raise httpx.ReadTimeout('lost')
        return response

    def refresh(self) -> httpx.Response:
        return httpx.Response(400, json={'error': 'invalid_grant'})

    def is_write(self, request: httpx.Request) -> bool:
        return True

    def answer(self, request: httpx.Request) -> httpx.Response:
        raise NotImplementedError


class FakeTodoist(FakeServer):
    user_id = 'person-9'

    def __init__(self) -> None:
        super().__init__()
        self.items: dict[str, dict[str, Any]] = {}
        self.log: list[str] = []
        self.seen_commands: set[str] = set()
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.refuse: dict[str, dict[str, Any]] = {}

    def put(self, item_id: str, **fields: Any) -> None:
        blank = {'id': item_id, 'content': '', 'checked': False, 'is_deleted': False, 'due': None}
        self.items[item_id] = {**self.items.get(item_id, blank), **fields}
        self.log.append(item_id)

    def create(self, body: dict[str, Any]) -> dict[str, Any]:
        item_id = f'T{len(self.items) + 1}'
        due = body.get('due_string')
        self.put(item_id, content=body['content'], due={'date': due, 'is_recurring': False} if due else None)
        return self.items[item_id]

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == '/api/v1/tasks':
            return httpx.Response(200, json=self.create(json.loads(request.content)))
        if path == '/api/v1/tasks/completed/by_completion_date':
            done = [item for item in self.items.values() if item['checked'] and not item['is_deleted']]
            return httpx.Response(200, json={'items': done, 'next_cursor': None})
        assert path == '/api/v1/sync', path
        form = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
        body: dict[str, Any] = {'sync_token': str(len(self.log)), 'full_sync': False}
        if 'commands' in form:
            body['sync_status'] = {}
            for command in json.loads(form['commands']):
                body['sync_status'][command['uuid']] = self.execute(command)
        if 'sync_token' in form:
            if form['sync_token'] == '*':
                items = [item for item in self.items.values() if not item['checked'] and not item['is_deleted']]
                body['full_sync'] = True
            else:
                changed = dict.fromkeys(self.log[int(form['sync_token']) :])
                items = [self.items[item_id] for item_id in changed]
            body.update(items=items, user={'id': self.user_id})
        return httpx.Response(200, json=body)

    def is_write(self, request: httpx.Request) -> bool:
        return b'commands' in request.content

    def execute(self, command: dict[str, Any]) -> Any:
        if command['uuid'] in self.seen_commands:
            return 'ok'
        args = dict(command['args'])
        item = self.items.get(args.pop('id'))
        if item is None or item['is_deleted']:
            return {'error_tag': 'ITEM_NOT_FOUND', 'error': 'Item not found', 'http_code': 400}
        if command['type'] in self.refuse:
            return self.refuse[command['type']]
        self.seen_commands.add(command['uuid'])
        self.executed.append((command['type'], args))
        if command['type'] == 'item_update':
            if args.get('due'):
                args['due'] = {'is_recurring': False, **args['due']}
            self.put(item['id'], **args)
        elif command['type'] == 'item_delete':
            self.put(item['id'], is_deleted=True)
        elif command['type'] == 'item_uncomplete':
            self.put(item['id'], checked=False)
        elif item['due'] and item['due'].get('is_recurring'):
            year, rest = item['due']['date'].split('-', 1)
            self.put(item['id'], due={'date': f'{int(year) + 1}-{rest}', 'is_recurring': True})
        else:
            self.put(item['id'], checked=True)
        return 'ok'


class FakeGoogleTasks(FakeServer):
    def __init__(self) -> None:
        super().__init__()
        self.lists: dict[str, dict[str, dict[str, Any]]] = {'inbox': {}}
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.page_size = 100
        self.can_refresh = True

    def refresh(self) -> httpx.Response:
        if not self.can_refresh:
            return super().refresh()
        self.token = f'token-{len(self.requests)}'
        return httpx.Response(200, json={'access_token': self.token, 'expires_in': 3600})

    def put(self, task_id: str, *, list_id: str = 'inbox', **fields: Any) -> None:
        tasks = self.lists.setdefault(list_id, {})
        blank = {'id': task_id, 'title': '', 'status': 'needsAction'}
        task = {**tasks.get(task_id, blank), **fields, 'updated': _stamp()}
        tasks[task_id] = {name: value for name, value in task.items() if value is not None}

    def delete(self, task_id: str, *, list_id: str = 'inbox') -> None:
        self.put(task_id, list_id=list_id, deleted=True)

    def answer(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.removeprefix('/tasks/v1/').split('/')
        if parts == ['users', '@me', 'lists']:
            return self.page(request, [{'id': list_id} for list_id in self.lists])
        tasks = self.lists.get(parts[1])
        if tasks is None:
            return httpx.Response(404, json={})
        if len(parts) == 3 and request.method == 'POST':
            task_id = f'G{sum(map(len, self.lists.values())) + 1}'
            self.put(task_id, list_id=parts[1], **json.loads(request.content))
            return httpx.Response(200, json=tasks[task_id])
        if len(parts) == 3:
            since = datetime.fromisoformat(request.url.params['updatedMin'].replace('Z', '+00:00'))
            assert request.url.params['showDeleted'] == request.url.params['showHidden'] == 'true'
            rows = [t for t in tasks.values() if datetime.fromisoformat(t['updated'].replace('Z', '+00:00')) >= since]
            return self.page(request, rows)
        task = tasks.get(parts[3])
        if task is None or task.get('deleted'):
            return httpx.Response(404, json={})
        if request.method == 'DELETE':
            self.executed.append(('delete', {}))
            self.delete(parts[3], list_id=parts[1])
            return httpx.Response(204)
        body = json.loads(request.content)
        self.executed.append(('patch', body))
        self.put(parts[3], list_id=parts[1], **body)
        return httpx.Response(200, json=tasks[parts[3]])

    def page(self, request: httpx.Request, rows: list[dict[str, Any]]) -> httpx.Response:
        start = int(request.url.params.get('pageToken', 0))
        body: dict[str, Any] = {}
        if rows:
            body['items'] = rows[start : start + self.page_size]
        if start + self.page_size < len(rows):
            body['nextPageToken'] = str(start + self.page_size)
        return httpx.Response(200, json=body)
