"""No route may answer as if nothing were wrong while a call it depends on is failing.

Each request runs once against healthy fakes, which also lists every outside call it makes. It then
runs again for each of those calls, on a fresh account, with every call of that one kind failing.
The answer must be an error (5xx) or be exactly the healthy one. A write must also leave the same
stored data. Anything else tells a person something false: an empty list, "not found", "saved".

Every GET route is found from the app itself, so a new one is covered without touching this file.
"""

import itertools
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from fakes.outage import OutageBoundary
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

ADMIN_KEY = 'hermetic-outage-admin-key-'
NOW = datetime.now(timezone.utc).replace(microsecond=0)
SHARDS = 4
_ACCOUNTS = itertools.count()  # never reused: the app remembers accounts between requests

_TICK = 'the tick is saved on the task itself; only the copy its conversation lists can stay behind'

# Routes that may answer during an outage: (method and path, start of the call's name) -> why.
# Keep this short. An entry needs a reason a person would accept, not "it always did that".
MAY_ANSWER = {
    ('GET /v1/candidates/control', 'firestore read users/*/task_intelligence_control'): (
        'answers "off", which hides the optional suggestions feature and nothing the person made'
    ),
    ('GET /v1/screen-task/admission', ''): (
        'only tells a desktop whether to look at the screen now; it asks again within a minute'
    ),
    ('GET /v1/search/overview', 'firestore read users/*/folders'): (
        'each part of the page fails alone and the failure is counted; released apps need a list here'
    ),
    ('GET /v1/conversations/{conversation_id}', 'firestore read users/*/deleted_conversations'): (
        'hides the conversation rather than risk showing one the person deleted'
    ),
    ('GET /v1/sync/audio/{conversation_id}/urls', 'firestore read users/*/deleted_conversations'): (
        'hides the recording rather than risk playing one the person deleted'
    ),
    ('PATCH /v1/action-items/task-1/completed', 'firestore read users/*/conversations/*'): _TICK,
    ('PATCH /v1/action-items/task-1/completed', 'firestore write users/*/conversations/*'): _TICK,
    ('DELETE /v1/conversations/conv-1', 'firestore read legal_holds/*'): (
        'refuses with 409 "busy" and deletes nothing, because it cannot tell whether it may'
    ),
    ('GET /v1/tools/', ''): 'says "Error retrieving ..." in the text and sets is_error, which the assistant reads',
}

PATH_VALUES = {
    'conversation_id': 'conv-1',
    'memory_id': 'mem-1',
    'action_item_id': 'task-1',
    'person_id': 'person-1',
    'folder_id': 'folder-1',
    'goal_id': 'goal-1',
    'message_id': 'msg-1',
    'session_id': 'chat-1',
    'app_id': 'app-1',
    'app_key': 'todoist',
    'year': '2025',
    'date': '2026-12-24',
    'summary_id': 'sum-1',
    'token': 'share-1',
}

WRITES = [
    ('POST', '/v1/action-items', {'description': 'Call the plumber'}),
    ('PATCH', '/v1/action-items/task-1', {'description': 'Book two tables'}),
    ('PATCH', '/v1/action-items/task-1/completed?completed=true', None),
    ('DELETE', '/v1/action-items/task-1', None),
    ('PATCH', '/v1/conversations/conv-1/title?title=Dinner', None),
    ('PATCH', '/v1/conversations/conv-1/starred?starred=false', None),
    ('PATCH', '/v1/conversations/conv-1/visibility?value=public', None),
    ('PATCH', '/v1/conversations/conv-1/action-items', {'items_idx': [0], 'values': [True]}),
    ('PATCH', '/v1/conversations/conv-1/action-items/0', {'old_description': 'Book the table', 'description': 'New'}),
    ('DELETE', '/v1/conversations/conv-1/action-items', {'description': 'Book the table', 'completed': False}),
    ('DELETE', '/v1/conversations/conv-1', None),
    ('POST', '/v1/users/people', {'name': 'Robin'}),
    ('PATCH', '/v1/users/people/person-1/name?value=Robin', None),
    ('DELETE', '/v1/users/people/person-1', None),
    ('POST', '/v1/folders', {'name': 'Work'}),
    ('PATCH', '/v1/users/language', {'language': 'fr'}),
    ('PATCH', '/v2/messages/msg-1/rating', {'rating': 1}),
    ('POST', '/v2/messages/msg-1/report', None),
]


def _seed(db, uid: str) -> None:
    user = db.collection('users').document(uid)
    user.set({'id': uid, 'uid': uid, 'language': 'en', 'time_zone': 'UTC', 'name': 'Pat', 'created_at': NOW})
    segment = {'id': 's1', 'text': 'Book the harbour table.', 'speaker': 'SPEAKER_00', 'is_user': True}
    for index in (1, 2):
        started = NOW - timedelta(hours=index)
        user.collection('conversations').document(f'conv-{index}').set(
            {
                'id': f'conv-{index}',
                'created_at': started,
                'started_at': started,
                'finished_at': started + timedelta(minutes=2),
                'source': 'omi',
                'language': 'en',
                'status': 'completed',
                'visibility': 'private',
                'discarded': False,
                'is_locked': False,
                'starred': True,
                'folder_id': 'folder-1',
                'data_protection_level': 'standard',
                'structured': {
                    'title': f'Harbour plan {index}',
                    'overview': 'Booking a table.',
                    'emoji': 'x',
                    'category': 'other',
                    'action_items': [{'description': 'Book the table', 'completed': False}],
                    'events': [],
                },
                'transcript_segments': [{**segment, 'start': 0.0, 'end': 3.0}],
                'apps_results': [],
                'photos': [],
            }
        )
    stamps = {'created_at': NOW, 'updated_at': NOW}
    for collection, key, row in (
        (
            'memories',
            'mem-1',
            {
                'uid': uid,
                'content': 'Prefers the harbour table',
                'category': 'interesting',
                'visibility': 'public',
                'tags': [],
                'reviewed': False,
                'user_review': True,
                'manually_added': False,
                'edited': False,
                'is_locked': False,
                'scoring': '00_999_0000000000',
                'data_protection_level': 'standard',
            },
        ),
        (
            'action_items',
            'task-1',
            {
                'description': 'Book the table',
                'completed': False,
                'due_at': NOW + timedelta(days=1),
                'conversation_id': 'conv-1',
                'is_locked': False,
            },
        ),
        ('people', 'person-1', {'name': 'Sam', 'speech_samples': []}),
        (
            'folders',
            'folder-1',
            {
                'name': 'Trips',
                'description': '',
                'color': '#111111',
                'icon': 'x',
                'order': 0,
                'is_default': True,
                'is_system': False,
                'conversation_count': 2,
            },
        ),
        (
            'goals',
            'goal-1',
            {
                'title': 'Walk more',
                'goal_type': 'numeric',
                'target_value': 10,
                'current_value': 3,
                'min_value': 0,
                'max_value': 10,
                'unit': 'km',
                'is_active': True,
            },
        ),
        (
            'chat_sessions',
            'chat-1',
            {'plugin_id': None, 'app_id': None, 'title': 'Trip', 'message_ids': ['msg-1'], 'file_ids': []},
        ),
        (
            'messages',
            'msg-1',
            {
                'text': 'The table is booked.',
                'sender': 'ai',
                'type': 'text',
                'plugin_id': None,
                'app_id': None,
                'chat_session_id': 'chat-1',
                'session_id': 'chat-1',
                'memories_id': [],
                'deleted': False,
                'reported': False,
                'data_protection_level': 'standard',
            },
        ),
        ('task_integrations', 'todoist', {'connected': True, 'access_token': 'token'}),
        ('integrations', 'google_calendar', {'connected': True, 'access_token': 'token'}),
    ):
        user.collection(collection).document(key).set({'id': key, **stamps, **row})


class Probe:
    """Send one request on a fresh account, with at most one kind of outside call failing."""

    def __init__(self, app, db, redis, boundary):
        self.app, self.db, self.redis, self.boundary = app, db, redis, boundary
        self.client = TestClient(app, raise_server_exceptions=False)

    def send(self, method, path, body=None, broken=None):
        uid = f'probe-{next(_ACCOUNTS)}x'
        self.redis.flushall()
        self.boundary.pause()
        _seed(self.db, uid)
        for kind, listed in (('task_share', {'task_ids': ['task-1']}), ('chat_share', {'message_ids': ['msg-1']})):
            self.redis.set(f'{kind}:share-1', json.dumps({'uid': uid, 'display_name': 'Pat', **listed}))
        self.boundary.begin(broken)
        response = self.client.request(method, path, json=body, headers={'Authorization': f'Bearer {ADMIN_KEY}{uid}'})
        calls, hits = list(self.boundary.calls), self.boundary.hits
        self.boundary.pause()
        kept = self._stored(uid) if method != 'GET' else None
        return response.status_code, self._plain(uid, response.text), kept, calls, hits

    def _stored(self, uid) -> list[str]:
        """Every value kept under the account; the fake holds subcollections inside their document."""

        def values(node, path):
            if isinstance(node, (dict, list)):
                for key, child in node.items() if isinstance(node, dict) else enumerate(node):
                    yield from values(child, f'{path}/{key}')
            else:
                yield self._plain(uid, f'{path}={node}')

        return sorted(values(self.db.collection('users').document(uid).get().to_dict(), ''))

    @staticmethod
    def _plain(uid, text) -> str:
        """Drop what differs between two healthy runs: the account, the clock and generated ids."""
        text = re.sub(r'\d{4}-\d\d-\d\d[T ][\d:.+Z]+', '<time>', text.replace(uid, '<account>'))
        return re.sub(r'[0-9a-f]{8}-?[0-9a-f-]{12,}|\b[A-Za-z0-9]{20}\b|\b\d{10}(\.\d+)?\b', '<id>', text)

    def lies(self, method, route, path, body=None):
        """(healthy status, outages after which the answer was neither an error nor the healthy one)."""
        status, text, kept, calls, _ = self.send(method, path, body)
        found = []
        if status >= 300:
            return status, found
        for call in calls:
            if any(f'{method} {route}'.startswith(r) and call.startswith(c) for r, c in MAY_ANSWER):
                continue
            broken_status, broken_text, broken_kept, _, hits = self.send(method, path, body, broken=call)
            if hits and broken_status < 500 and (broken_status, broken_text, broken_kept) != (status, text, kept):
                what = broken_text if broken_text != text else 'same answer, but different data was stored'
                found.append(f'{method} {route} while "{call}" failed: {broken_status} {what[:160]}')
        return status, found


@pytest.fixture
def probe(client, fake_firestore, fake_redis, monkeypatch):
    from utils.memory import read_resilience

    # The retry allowance is shared by all accounts of a process, so probes would exhaust each other's.
    monkeypatch.setattr(read_resilience.RetryAllowance, 'take', lambda _self: True)
    monkeypatch.setenv('ADMIN_KEY', ADMIN_KEY)
    boundary = OutageBoundary().install()
    try:
        yield Probe(client.app, fake_firestore, fake_redis, boundary)
    finally:
        boundary.uninstall()


def _get_routes(router) -> set[str]:
    found = set()
    for route in router.routes:
        if isinstance(route, APIRoute):
            found |= {route.path} if 'GET' in route.methods else set()
        elif hasattr(route, 'original_router'):
            found |= _get_routes(route.original_router)
        elif hasattr(route, 'routes'):
            found |= _get_routes(route)
    return {path for path in found if 'admin' not in path and '/internal' not in path and '/stream' not in path}


@pytest.mark.parametrize('shard', range(SHARDS))
def test_no_read_answers_as_if_nothing_were_wrong(probe, shard):
    answered, found = 0, []
    for route in sorted(_get_routes(probe.app.router))[shard::SHARDS]:
        path = re.sub(r'\{(\w+)(:\w+)?\}', lambda match: PATH_VALUES.get(match[1], 'x-1'), route)
        status, lies = probe.lies('GET', route, path + ('?query=harbour' if 'search' in route else ''))
        answered += status == 200
        found += lies

    assert found == []
    # A seed that no longer satisfies the routes would make this test pass by asking nothing.
    assert answered >= 30


@pytest.mark.parametrize('method, path, body', WRITES, ids=[f'{method} {path}' for method, path, _ in WRITES])
def test_no_write_is_confirmed_that_did_not_happen(probe, method, path, body):
    status, lies = probe.lies(method, path.split('?')[0], path, body)

    assert status < 300, 'the healthy request must work before an outage can say anything'
    assert lies == []
