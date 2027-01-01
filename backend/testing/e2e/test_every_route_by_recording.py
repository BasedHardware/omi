"""Every route that takes a recording's id answers a marked one as it answers an id that does not exist.

``recording_routes.json`` names each such route once for both languages; a new route fails
``test_no_route_is_forgotten`` until it is added there. ``call`` in its ``python`` field means ``CALLS`` below
exercises it, anything else says which test does or why the mark does not matter.
"""

import json
import re
from pathlib import Path
from typing import get_args

import pytest
from early_recording_fixture import UID, WORD, account
from fastapi.dependencies.utils import get_flat_dependant
from fastapi.routing import APIRoute
from pydantic import BaseModel

__all__ = ['account']  # Expose the shared recording fixture to pytest.
pytestmark = pytest.mark.usefixtures('account')

LISTED = json.loads((Path(__file__).parents[3] / 'contracts/recording_routes.json').read_text(encoding='utf-8'))
ONE = '/v1/conversations/{conversation_id}'
AT = '2026-12-01T12:00:00Z'
SEGMENTS = {'segment_ids': ['s1'], 'assign_type': 'is_user', 'value': 'true'}

# (method, route, query, body). ``ID`` stands for the recording.
CALLS = [
    ('GET', ONE, '', None),
    ('GET', ONE + '/action-items', '', None),
    ('GET', ONE + '/action-items/count', '', None),
    ('PATCH', ONE + '/action-items', '', {'items_idx': [0], 'values': [True]}),
    ('DELETE', ONE + '/action-items', '', {'description': 'harbor task', 'completed': False}),
    ('PATCH', ONE + '/action-items/{action_item_idx}', '', {'old_description': 'harbor task', 'description': 'x'}),
    ('GET', ONE + '/analytics', '', None),
    ('PATCH', ONE + '/assign-speaker/{speaker_id}', '?assign_type=is_user&value=true', None),
    ('DELETE', ONE + '/calendar-event', '', None),
    ('POST', ONE + '/calendar-event', '', {'event_id': 'e'}),
    ('POST', ONE + '/calendar-event/auto-link', '', None),
    ('POST', ONE + '/capture-group/separate', '', None),
    ('GET', ONE + '/entities', '', None),
    ('PATCH', ONE + '/events', '', {'events_idx': [0], 'values': [True]}),
    ('GET', ONE + '/finalization', '', None),
    ('POST', ONE + '/finalize', '', {}),
    ('PATCH', ONE + '/folder', '', {'folder_id': None}),
    (
        'POST',
        ONE + '/mutations',
        '',
        {'client_mutation_id': 'm', 'base_revision': AT, 'operation': {'type': 'set_starred', 'starred': True}},
    ),
    ('GET', ONE + '/photos', '', None),
    ('GET', ONE + '/photos/{photo_id}/image', '', None),
    ('GET', ONE + '/recording', '', None),
    ('GET', ONE + '/recording-speakers', '', None),
    (
        'PATCH',
        ONE + '/recording-speakers',
        '',
        {'is_user': True, 'selections': [{'conversation_id': 'ID', 'segment_ids': ['s1']}]},
    ),
    ('POST', ONE + '/reprocess', '', None),
    ('POST', ONE + '/reprocess/stream', '', None),
    ('PATCH', ONE + '/screenshot-sharing', '', {'enabled': True}),
    ('GET', ONE + '/screenshots', '', None),
    ('PATCH', ONE + '/segments/assign-bulk', '', SEGMENTS),
    ('PATCH', ONE + '/segments/text', '', {'segment_id': 's1', 'text': 'x'}),
    ('PATCH', ONE + '/segments/{segment_idx}/assign', '?assign_type=is_user&value=true', None),
    ('POST', ONE + '/share-email', '', {'recipient_emails': ['a@example.com']}),
    ('GET', ONE + '/share-recipients', '', None),
    ('GET', ONE + '/shared', '', None),
    ('GET', ONE + '/shared/screenshots', '', None),
    ('POST', ONE + '/speakers/{speaker_id}/reject', '', {'kind': 'not_me', 'segment_ids': ['s1']}),
    ('PATCH', ONE + '/starred', '?starred=true', None),
    ('GET', ONE + '/suggested-apps', '', None),
    ('PATCH', ONE + '/summary', '', {'content': 'x'}),
    ('GET', ONE + '/summary/live-catchup/stream', '', None),
    ('POST', ONE + '/summary/open', '', None),
    ('GET', ONE + '/summary/stream', '', None),
    ('GET', ONE + '/summary/wait', '', None),
    ('POST', ONE + '/test-prompt', '', {'prompt': 'x'}),
    ('PATCH', ONE + '/title', '?title=x', None),
    ('GET', ONE + '/transcripts', '', None),
    ('PATCH', ONE + '/visibility', '?value=shared', None),
    ('POST', '/v1/conversations/merge', '', {'conversation_ids': ['ID', 'later']}),
    ('POST', '/v1/conversations/shared/chat', '', {'conversation_id': 'ID', 'question': 'x', 'history': []}),
    ('POST', '/v1/conversations/task-presence', '', {'conversation_ids': ['ID']}),
    ('POST', '/v1/action-items', '', {'description': 'x', 'conversation_id': 'ID'}),
    ('POST', '/v1/action-items/batch', '', [{'description': 'x', 'conversation_id': 'ID'}]),
    ('POST', '/v1/tools/action-items', '', {'description': 'x', 'conversation_id': 'ID'}),
    (
        'POST',
        '/v1/candidates/from-conversation',
        '',
        {'conversation_id': 'ID', 'action_item_index': 0, 'expected_description': 'harbor task'},
    ),
    ('GET', '/v1/episodes/by-conversation/{conversation_id}', '', None),
    ('POST', '/v1/folders/{folder_id}/conversations/bulk-move', '', {'conversation_ids': ['ID']}),
    ('POST', '/v1/frame-requests', '', {'device_id': 'd', 'dedupe_key': 'k', 'conversation_id': 'ID'}),
    ('GET', '/v1/speaker-tag-prompts/clip', '?conversation_id=ID&start=0&end=5', None),
    (
        'POST',
        '/v1/speaker-tag-prompts/answer',
        '',
        {
            'prompt_id': 'p',
            'kind': 'identify',
            'origin': 'unnamed',
            'conversation_id': 'ID',
            'speaker_id': 0,
            'segment_ids': ['s1'],
            'answer': 'skip',
        },
    ),
    ('POST', '/v1/sync/audio/{conversation_id}/precache', '', None),
    ('GET', '/v1/sync/audio/{conversation_id}/urls', '', None),
    ('GET', '/v1/sync/audio/{conversation_id}/{audio_file_id}', '', None),
    ('GET', '/v1/users/analytics/memory_summary', '?memory_id=ID', None),
    ('POST', '/v1/users/analytics/memory_summary', '?memory_id=ID&value=1', None),
    ('GET', '/v1/dev/user/conversations/{conversation_id}', '', None),
    ('PATCH', '/v1/dev/user/conversations/{conversation_id}', '', {'title': 'x'}),
    ('DELETE', '/v1/dev/user/conversations/{conversation_id}', '', None),
    ('GET', '/v1/mcp/conversations/{conversation_id}', '', None),
    ('DELETE', ONE + '/screenshots', '', None),
    ('DELETE', ONE + '/screenshots/{frame_id}', '', None),
    ('DELETE', '/v1/joan/{memory_id}/followup-question', '', None),
    ('GET', '/v1/action-items', '?conversation_id=ID', None),
    ('GET', '/v1/tools/action-items', '?conversation_id=ID', None),
    ('GET', '/v1/dev/user/action-items', '?conversation_id=ID', None),
    ('POST', '/v1/users/migration/requests', '', {'type': 'conversation', 'id': 'ID', 'target_level': 'enhanced'}),
    (
        'POST',
        '/v1/users/migration/batch-requests',
        '',
        {'requests': [{'type': 'conversation', 'id': 'ID', 'target_level': 'enhanced'}]},
    ),
    ('DELETE', '/v2/messages', '?conversation_id=ID', None),
    ('GET', '/v2/messages', '?conversation_id=ID', None),
    ('POST', '/v2/messages', '?conversation_id=ID', {'text': 'Make this shorter'}),
]
# These name a recording in their body or answer, not in a parameter called conversation_id.
OTHERS = {
    'GET /v1/users/analytics/memory_summary',
    'POST /v1/users/analytics/memory_summary',
    'DELETE /v1/joan/{memory_id}/followup-question',
    'DELETE /v3/speech-profile/expand',
    'GET /v1/users/export',
    'GET /v1/users/migration/requests',
    'POST /v1/users/migration/requests',
    'POST /v1/users/migration/batch-requests',
    'GET /v1/review/changes',
    'POST /v1/review/changes/{change_id}/undo',
    'POST /v1/review/changes/{change_id}/redo',
}


@pytest.fixture()
def answer(account, client, auth_headers, fake_firestore):
    """Send one call for one recording: (status, body with the id taken out, whether anything stored changed)."""
    from database.dev_api_key import create_dev_key
    from database.mcp_api_key import create_mcp_key

    dev, _ = create_dev_key(UID, 'all', scopes=['conversations:read', 'conversations:write', 'action_items:read'])
    mcp, _ = create_mcp_key(UID, 'all')
    user = fake_firestore.collection('users').document(UID)
    recording = user.collection('conversations').document('early')
    recording.update({'visibility': 'shared'})

    def send(cid, method, route, query, body):
        path = route.replace('{conversation_id}', cid).replace('{memory_id}', cid)
        path = path.replace('{folder_id}', 'folder').replace('{photo_id}', 'photo')
        path = re.sub(r'\{\w+\}', '0', path) + query.replace('ID', cid)
        key = dev if '/dev/' in path else mcp if '/mcp/' in path else None
        headers = {'Authorization': f'Bearer {key}'} if key else dict(auth_headers)
        headers |= {'Idempotency-Key': 'key', 'X-Account-Generation': '0'}
        sent = None if body is None else json.loads(json.dumps(body).replace('"ID"', f'"{cid}"'))
        before = json.dumps(recording.get().to_dict(), default=str, sort_keys=True)
        with client.stream(method, path, headers=headers, json=sent) as response:
            text = response.read().decode()
        if route == '/v2/messages':
            assert response.status_code == 404, text
            assert not user.collection('chat_sessions').document(f'conv_{cid}').get().exists
        assert json.dumps(recording.get().to_dict(), default=str, sort_keys=True) == before
        return response.status_code, re.sub(r'\b(frame-)?[0-9a-f]{64}\b|\d{4}-\d\d-\d\dT[\d:.]+', '*', text).replace(
            cid, 'ID'
        )

    return send


@pytest.mark.parametrize('call', CALLS, ids=[f'{call[0]} {call[1]}' for call in CALLS])
def test_a_marked_recording_is_answered_as_one_that_does_not_exist(answer, call):
    early = answer('early', *call)
    assert early == answer('absent', *call)
    assert WORD not in early[1]
    assert early[0] != 422, early


def _names(kind, seen):
    """Every field name in a request body, however deep."""
    found = set()
    for part in get_args(kind):
        found |= _names(part, seen)
    if isinstance(kind, type) and issubclass(kind, BaseModel) and kind not in seen:
        seen.add(kind)
        for name, field in kind.model_fields.items():
            found |= {name} | _names(field.annotation, seen)
    return found


def test_no_route_is_forgotten(client):
    found = set(OTHERS)
    for route in client.app.routes:
        if not isinstance(route, APIRoute):
            continue
        needs = get_flat_dependant(route.dependant)
        names = {field.alias for field in needs.path_params + needs.query_params}
        for field in needs.body_params:
            names |= {field.alias} | _names(field.field_info.annotation, set())
        if any(re.search(r'conversation_ids?$', name) for name in names):
            found |= {f'{method} {route.path}' for method in route.methods}
    assert found == set(LISTED)
    assert {f'{call[0]} {call[1]}' for call in CALLS} == {
        route for route, by in LISTED.items() if by['python'] == 'call'
    }
