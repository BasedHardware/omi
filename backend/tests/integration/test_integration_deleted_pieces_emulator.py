"""What installed apps read on a real database while a delete of a neighboring conversation is running.

Run: firebase emulators:exec --only firestore --project demo-app-reads \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-app-reads .venv/bin/python -m pytest \\
      tests/integration/test_integration_deleted_pieces_emulator.py"
"""

import json
import os
import zlib
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import _client, conversations as conversations_db
from routers import integration
from utils.conversations.media_disclosure import is_visible, project_card, visible_cards

AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
CARDS = 60


def _at(seconds):
    return AT + timedelta(seconds=seconds)


def _row(cid, minutes, **fields):
    speech = [
        dict(id='a', start=0, end=1, is_user=True, text='withdrawn'),
        dict(id='b', start=2, end=3, is_user=True, text='retained'),
    ]
    return dict(
        id=cid,
        created_at=AT + timedelta(minutes=minutes),
        started_at=AT,
        finished_at=_at(10),
        status='completed',
        source='omi',
        discarded=False,
        structured=dict(title='withdrawn', overview='withdrawn'),
        transcript_segments_compressed=True,
        transcript_segments=zlib.compress(json.dumps(speech).encode()),
        **fields,
    )


def _claim(cid, start, end):
    return dict(conversation_id=cid, start=_at(start), end=_at(end))


@pytest.fixture
def user():
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('requires a loopback Firestore emulator')
    client = _client.get_firestore_client()
    user = client.collection('users').document('app-reads-' + uuid4().hex[:12])
    user.set({'time_zone': 'UTC'})
    rows = user.collection('conversations')
    try:
        batch = client.batch()
        for n in range(CARDS):
            card, neighbor, source = f'card{n:02}', f'neighbor{n:02}', f'source{n:02}'
            batch.set(rows.document(card), _row(card, n, v3_derived=True, v3_recording_ids=[source]))
            # Alone, beside a neighbor that owns the first line, or sharing that line with it.
            claims = [[], [_claim(neighbor, 0, 1)], [_claim(neighbor, 0, 1)]][n % 3]
            claims.append(_claim(card, 1 if n % 3 == 1 else 0, 10))
            batch.set(rows.document(source), _row(source, n, recording=True, claims=claims))
        batch.commit()
        yield user
    finally:
        client.recursive_delete(user)


@pytest.fixture
def app(user, monkeypatch):
    external = dict(actions=[{'action': 'read_conversations'}])
    monkeypatch.setattr(integration, 'verify_api_key', lambda app_id, key: True)
    monkeypatch.setattr(integration, 'check_rate_limit_inline', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        integration.apps_utils,
        'get_app_by_id_db',
        lambda _: dict(id='app', approved=True, private=False, external_integration=external),
    )
    monkeypatch.setattr(integration.apps_utils.app_state, 'get_app_grants', lambda uid, ids: {})
    monkeypatch.setattr(integration.redis_db, 'get_enabled_apps', lambda uid: ['app'])
    found = dict(items=[dict(id=f'card{n:02}') for n in range(CARDS)], current_page=1, total_pages=1, per_page=CARDS)
    monkeypatch.setattr(integration, 'search_conversations', lambda **kwargs: found)
    api = FastAPI()
    api.include_router(integration.router)
    client = TestClient(api, headers={'Authorization': 'Bearer synthetic'})

    def read(endpoint):
        url, params = f'/v2/integrations/app/{endpoint}', dict(uid=user.id, limit=CARDS)
        sent = (
            client.get(url, params=params)
            if endpoint == 'conversations'
            else client.post(url, params=params, json=dict(query='speech'))
        )
        assert sent.status_code == 200, sent.text
        return {
            row['id']: [line['text'] for line in row['transcript_segments']] for row in sent.json()['conversations']
        }

    return read


@pytest.mark.parametrize('endpoint', ['conversations', 'search/conversations'])
def test_an_app_sees_each_step_of_a_delete_in_the_next_read(user, app, endpoint):
    expected = {f'card{n:02}': ['withdrawn', 'retained'] for n in range(CARDS)}
    markers = user.collection('deleted_conversations')
    assert app(endpoint) == expected

    markers.document('neighbor02').set({'conversation_id': 'neighbor02'})
    expected['card02'] = ['retained']
    assert app(endpoint) == expected

    markers.document('neighbor01').set({'conversation_id': 'neighbor01'})
    expected['card01'] = ['retained']
    assert app(endpoint) == expected
    # The delete also takes its words off the recording.
    cut = dict(claims=[_claim('card01', 1, 10)], deleted_spans=[_claim('neighbor01', 0, 1)])
    user.collection('conversations').document('source01').update(cut)
    assert app(endpoint) == expected

    markers.document('card00').set({'conversation_id': 'card00'})
    del expected['card00']
    assert app(endpoint) == expected


def test_a_page_is_what_each_card_shows_on_its_own_and_every_undeleted_card(user):
    markers = user.collection('deleted_conversations')
    for cid in ('neighbor01', 'neighbor02', 'card06'):
        markers.document(cid).set({'conversation_id': cid})
    rows = conversations_db.get_conversations_by_id(user.id, [f'card{n:02}' for n in range(CARDS)])
    rows = [row for row in rows if is_visible(user.id, row['id'], row)]
    # The rule for one card also cuts a line of a live neighbor. A page for an app does not.
    beside = {f'card{n:02}' for n in range(CARDS) if n % 3 == 1} - {'card01'}
    alone = [project_card(user.id, row['id'], row) for row in rows]
    assert {row['id'] for row, card in zip(rows, alone) if card is not row} == beside | {'card01', 'card02'}
    page = visible_cards(user.id, rows)
    assert page == [row if row['id'] in beside else card for row, card in zip(rows, alone)]
    assert len(page) == CARDS - 1
