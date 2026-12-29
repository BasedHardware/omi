"""Real HTTP routes and persistence with the harness's synthetic account/providers."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest


def _date_only_proposal():
    from models.candidate import CandidateCreate

    source_at = datetime(2026, 11, 1, 10, tzinfo=timezone.utc)
    return CandidateCreate.model_validate(
        {
            'subject_kind': 'task',
            'proposed_action': 'create',
            'task_change': {
                'description': 'Renew the library card',
                'owner': 'user',
                'due': {'kind': 'date', 'date': '2027-01-15', 'timezone': 'Asia/Ho_Chi_Minh'},
            },
            'capture_confidence': 0.99,
            'ownership_confidence': 1,
            'source_surface': 'conversation',
            'evidence_refs': [
                {
                    'kind': 'conversation',
                    'id': 'synthetic-conversation',
                    'scope': 'canonical',
                    'transcript_segment_ids': ['synthetic-turn'],
                }
            ],
            'reminder_origin': {
                'input_revision': 'synthetic-input',
                'speaker_evidence_revision': 'synthetic-speaker',
                'source_at': source_at,
                'extracted_at': source_at,
            },
        }
    )


def test_date_only_reminder_stages_accepts_and_survives_rollback(
    client, fake_firestore, auth_headers, live_user, monkeypatch
):
    from utils.task_intelligence import candidate_service

    live_user.collection('task_intelligence_control').document('state').set(
        {'workflow_mode': 'read', 'account_generation': 3}
    )
    # Leave the committed delivery intent for the delivery owner. The HTTP
    # exercise must not launch executor/provider work outside this test's lifetime.
    monkeypatch.setattr(candidate_service, '_dispatch_task_integration', lambda *a, **kw: False)
    notifications = []
    monkeypatch.setattr(candidate_service, 'sync_action_item_reminder', lambda **kw: notifications.append(kw))
    proposal = _date_only_proposal()
    headers = {**auth_headers, 'X-Account-Generation': '3', 'Idempotency-Key': 'synthetic-reminder-http'}
    staged = client.post('/v1/candidates', json=proposal.model_dump(mode='json'), headers=headers)
    assert staged.status_code == 200, staged.text
    assert staged.json()['status'] == 'pending'
    candidate_id = staged.json()['candidate_id']
    assert list(live_user.collection('action_items').stream()) == []

    accepted = client.post(f'/v1/candidates/{candidate_id}/accept', headers=headers)
    assert accepted.status_code == 200, accepted.text
    task_id = accepted.json()['task_id']
    fetched = client.get(f'/v1/action-items/{task_id}', headers=auth_headers)
    assert fetched.status_code == 200, fetched.text
    task = fetched.json()
    assert task['due']['date'] == '2027-01-15'
    assert task['due_at'] is None
    assert task['creation_receipt']['operation'] == 'create'
    assert task['creation_receipt']['actor_id'] == '123'
    assert notifications == []

    monkeypatch.setenv('ACTION_ITEM_REMINDER_REDESIGN_ENABLED', 'false')
    replay = client.post(f'/v1/candidates/{candidate_id}/accept', headers=headers)
    assert replay.status_code == 200, replay.text
    assert replay.json()['task_id'] == task_id
    assert replay.json()['newly_resolved'] is False
    assert len(list(live_user.collection('action_items').stream())) == 1
    assert client.get(f'/v1/action-items/{task_id}', headers=auth_headers).json()['due'] == task['due']


@pytest.mark.parametrize("app_key", ["todoist", "clickup"])
def test_accepted_date_only_reminder_reaches_provider_with_its_day(
    client, fake_firestore, auth_headers, live_user, monkeypatch, app_key
):
    import utils.task_sync as task_sync
    from utils.task_intelligence import candidate_service

    live_user.collection('task_intelligence_control').document('state').set(
        {'workflow_mode': 'read', 'account_generation': 3}
    )
    # The account is a day behind the reminder's own zone, as after a flight.
    live_user.set({'time_zone': 'America/Los_Angeles'}, merge=True)
    integration = {'connected': True, 'access_token': 'dummy-token'}
    if app_key == 'clickup':
        integration['list_id'] = 'demo'
    connected = client.put(f'/v1/task-integrations/{app_key}', json=integration, headers=auth_headers)
    assert connected.status_code == 200, connected.text
    default = client.put('/v1/task-integrations/default', json={'app_key': app_key}, headers=auth_headers)
    assert default.status_code == 200, default.text

    bodies = []

    def respond(request):
        if app_key == 'clickup' and request.method == 'GET':
            assert str(request.url) == 'https://api.clickup.com/api/v2/user'
            assert request.headers['Authorization'] == 'dummy-token'
            return httpx.Response(200, json={'user': {'timezone': 'Pacific/Kiritimati'}})
        assert request.method == 'POST'
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={'id': 'todo-1'})

    provider = SimpleNamespace(AsyncClient=lambda **_kw: httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    monkeypatch.setattr(task_sync, 'httpx', provider)
    # Run the export inside the request so it cannot outlive this test.
    monkeypatch.setattr(candidate_service, 'submit_with_context', lambda _executor, fn: fn())

    headers = {**auth_headers, 'X-Account-Generation': '3', 'Idempotency-Key': 'synthetic-reminder-export'}
    staged = client.post('/v1/candidates', json=_date_only_proposal().model_dump(mode='json'), headers=headers)
    assert staged.status_code == 200, staged.text
    accepted = client.post(f"/v1/candidates/{staged.json()['candidate_id']}/accept", headers=headers)
    assert accepted.status_code == 200, accepted.text

    assert len(bodies) == 1
    body = bodies[0]
    if app_key == 'todoist':
        assert (body['content'], body['due_string']) == ('Renew the library card', '2027-01-15')
    else:
        assert body['name'] == 'Renew the library card'
        day = datetime.fromtimestamp(body['due_date'] / 1000, tz=ZoneInfo('Pacific/Kiritimati'))
        assert day.date().isoformat() == '2027-01-15'
        assert 'due_date_time' not in body
    task = client.get(f"/v1/action-items/{accepted.json()['task_id']}", headers=auth_headers).json()
    assert task['exported'] is True
    assert task['due_at'] is None
