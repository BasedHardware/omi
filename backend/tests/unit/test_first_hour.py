"""First-hour internal API contract and transaction retries using the same account document as pairing."""

from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from database import first_hour
from routers import first_hour as route
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

START = datetime(2026, 12, 29, 11, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
UID = 'qa-0'
KEY = ('users', UID)
PENDANT = 'QA-PENDANT'


@pytest.fixture
def store():
    client = StrictFirestore({KEY: {'first_device_paired_at': START - HOUR}}, require_begun=True)
    client.project = 'based-hardware-dev'
    return client


def assign(store, **kwargs):
    args = dict(uid=UID, action='assign', baseline=False, paywall='none', device_id=PENDANT, now=START)
    args.update(kwargs)
    return first_hour.apply(firestore_client=store, **args)


def test_internal_api_and_default_baseline(monkeypatch, store):
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.get_current_user_uid] = lambda: UID
    client = TestClient(app)
    endpoint = '/v1/users/me/first-hour'
    body = {'action': 'assign', 'paywall': 'none', 'device_id': PENDANT}
    monkeypatch.setattr(first_hour, 'get_firestore_client', lambda: store)
    monkeypatch.delenv('OMI_FIRST_HOUR_QA_TRIAL_ENABLED', raising=False)
    monkeypatch.setenv('OMI_FIRST_HOUR_QA_UIDS', f'{UID}0,*')
    assert client.post(endpoint, json=body).status_code == 404
    assert not store.transactions
    monkeypatch.setenv('OMI_FIRST_HOUR_QA_UIDS', UID)
    store.rows[KEY]['first_device_paired_at'] = datetime.now(timezone.utc) - HOUR
    assert client.post(endpoint, json={'action': 'read'}).json() == {'state': None}
    assert client.post(endpoint, json={'action': 'assign'}).status_code == 422
    assert client.post(endpoint, json={**body, 'uid': 'another'}).status_code == 422
    result = client.post(endpoint, json=body)
    assert result.status_code == 200
    state = result.json()['state']
    assert state['baseline'] and state['decision'] == 'pending'
    assert PENDANT not in result.text and PENDANT not in str(store.rows)
    assert len(state['device_hash']) == 16
    monkeypatch.setenv('OMI_FIRST_HOUR_QA_TRIAL_ENABLED', '1')
    assert client.post(endpoint, json={'action': 'start'}).json()['state'] == state
    monkeypatch.setenv('OMI_FIRST_HOUR_QA_TRIAL_ENABLED', 'unrecognized')
    assert client.post(endpoint, json=body).status_code == 404


def test_production_project_is_never_written(store):
    store.project = 'based-hardware'
    assert assign(store) is None
    assert not store.transactions


def test_requires_first_account_pairing_inside_window(store):
    assert assign(store, now=START + 23 * HOUR) is None
    assert assign(store, now=START - 2 * HOUR) is None
    store.rows[KEY]['paired_pendants'] = {'another': {'first_paired_at': START - 50 * HOUR}}
    assert assign(store) is None
    store.rows[KEY] = {}
    assert assign(store) is None
    assert assign(store, action='start') is None
    assert not store.rewritten


@pytest.mark.parametrize('choice', ['start', 'decline'])
def test_first_choice_and_assignment_survive_retry_and_account_reopen(store, choice):
    state = assign(store)
    assert state['arm'] == 'invitation'
    assert assign(store, paywall='different', device_id='another', now=START + 26 * HOUR) == state
    decided = assign(store, action=choice, now=START + HOUR)
    assert decided['decision'] == ('started' if choice == 'start' else 'declined')
    assert decided['started_at'] == (START + HOUR if choice == 'start' else None)
    for action in ('start', 'decline', 'read', 'assign'):
        assert assign(store, action=action, now=START + 2 * HOUR) == decided


@pytest.mark.parametrize('uid,baseline', [('qa-7', False), (UID, True), (UID, False)])
def test_new_speech_return_on_every_arm_including_decline(store, uid, baseline):
    store.rows[('users', uid)] = {'first_device_paired_at': START}
    state = assign(store, uid=uid, baseline=baseline)
    assert state['arm'] == ('usualHome' if uid == 'qa-7' else 'invitation')
    if baseline or uid == 'qa-7':
        assert assign(store, uid=uid, action='start') == state
    else:
        state = assign(store, action='decline')
    late = START + 60 * HOUR

    def receive(hours, **kwargs):
        return assign(store, uid=uid, action='return', session_started_at=START + hours * HOUR, now=late, **kwargs)

    assert receive(23) == receive(48) == receive(25, device_id='other') == state
    accepted = receive(24)
    assert accepted['returned_at'] == START + 24 * HOUR
    assert receive(27) == accepted


def test_start_deadline_and_no_future_return(store):
    state = assign(store)
    assert assign(store, action='start', now=START + 24 * HOUR) == state
    assert assign(store, action='return', session_started_at=START + 25 * HOUR) == state
