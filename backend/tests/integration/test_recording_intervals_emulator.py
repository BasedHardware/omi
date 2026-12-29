"""Synthetic recording clocks, using the loopback-only builder and replay fixtures."""

import json
from pathlib import Path
from datetime import datetime, timedelta
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI

from database import conversations
from routers import conversations as routes
from services.users import data_export
from tests.integration.test_conversations_v3_fewer_requests_firestore import DAY, pair, recording
from tests.integration.test_held_rejoin_emulator import held
from tests.integration.test_merge_own_audio_firestore import world
from tests.unit.test_merge_own_audio import AT
from utils.conversations import media_disclosure


def span(start, end, cid='part'):
    return {'start': DAY + timedelta(seconds=start), 'end': DAY + timedelta(seconds=end), 'conversation_id': cid}


def client_for(uid, monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: uid
    monkeypatch.setattr(routes.redis_db, 'get_conversation_uid', lambda _: uid)
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda _: False)
    monkeypatch.setattr(routes.transcribing_hold, 'read_admissions', lambda *args, **kwargs: {})
    monkeypatch.setattr(routes.v3_first_open, 'note', Mock())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test')


def exported(uid, monkeypatch):
    monkeypatch.setattr(data_export, 'get_user_profile', lambda _: {})
    chunks = data_export._iter_user_data_export_from_spool(uid, None)
    try:
        body = ''
        for chunk in chunks:
            body += chunk
            if chunk == '\n  ],\n':
                return {row['id']: row for row in json.loads(body.rstrip(',\n') + '}')['conversations']}
    finally:
        chunks.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('stage', ['detail', 'shared', 'preview', 'export', 'home'])
async def test_rejoined_intervals(held, monkeypatch, stage):
    commit, target, *_ = held
    uid = target.parent.parent.id
    row = recording(
        target.id,
        DAY,
        5,
        v3_pending=False,
        claims=[span(16, 22, 'card')],
        deleted_spans=[span(9, 11)],
        send_blocked_spans=[span(24, 30, 'other')],
        visibility='shared',
    )
    target.update(
        {**row, 'structured': {'title': 'Colors', 'overview': 'Four colors'}, 'record_projection_revision': 'ready'}
    )
    assert commit().outcome == 'committed'
    current = conversations.get_conversation(uid, target.id)
    assert not current['recording']
    card = recording(
        'card',
        DAY + timedelta(seconds=16),
        1,
        v3_derived=True,
        v3_recording_ids=[target.id],
        recording=False,
        v3_pending=False,
        structured={'title': 'Kept'},
    )
    assert media_disclosure.read_card(uid, 'card', card, owner=True, allow_claimed_sources=True).view is card
    if stage == 'home':
        async with client_for(uid, monkeypatch) as client:
            response = await client.get('/v1/conversations?limit=10&include_discarded=true')
        assert response.status_code == 200
        [view] = response.json()
    elif stage == 'preview':
        [view] = media_disclosure.visible_cards(uid, [current], owner=True)
    elif stage == 'export':
        view = exported(uid, monkeypatch)[target.id]
    else:
        async with client_for(uid, monkeypatch) as client:
            response = await client.get(
                '/v1/conversations/' + target.id + ('/shared' if stage == 'shared' else '?status_poll=1')
            )
        assert response.status_code == 200
        view = response.json()
    if stage in ('detail', 'shared', 'home'):
        assert view['structured']['overview'] == 'Four colors'
    assert all(f'Synthetic line {n} ' in str(view) for n in (0, 2, 4))
    assert all(f'Synthetic line {n} ' not in str(view) for n in (1, 3))


def test_piece_clock_combines_intervals(world):
    world.v3('card', 'source', 0, 10, 7)
    world.seed()
    world.documents.document('source').update(
        {
            'claims': [
                {'conversation_id': 'card', 'start': AT + timedelta(seconds=a), 'end': AT + timedelta(seconds=b)}
                for a, b in [(0, 1), (3, 6), (8, 10)]
            ],
            'deleted_spans': [{'start': AT + timedelta(seconds=1), 'end': AT + timedelta(seconds=3)}],
            'send_blocked_spans': [{'start': AT + timedelta(seconds=6), 'end': AT + timedelta(seconds=8)}],
        }
    )
    assert world.heard('card') == [(0, 1, 7), (3, 3, 7), (8, 2, 7)]


CASES = json.loads(Path(__file__).with_name('shared-read-rule-cases.json').read_text())


@pytest.mark.asyncio
@pytest.mark.parametrize('case', CASES['cases'], ids=lambda case: case['name'])
async def test_capture_poll(pair, monkeypatch, case):
    arm = pair.old
    row = {**CASES['base'], **case['patch']}
    row.update(deleted=False, discarded=False)
    for k in ('created_at', 'started_at', 'finished_at'):
        row[k] = datetime.fromisoformat(row[k].replace('Z', '+00:00'))
    for cid in case.get('markers', []):
        arm.user.collection('deleted_conversations').document(cid).set({'delete_scope': 'conversation'})
    arm.coll.document('capture').set(row)
    async with client_for(arm.user.id, monkeypatch) as client:
        response = await client.get('/v1/conversations?statuses=in_progress&limit=1&offset=0')
    assert response.status_code == 200
    [view] = response.json()
    expected = case['expected']
    assert view['id'] == 'capture'
    assert [s['id'] for s in view['transcript_segments']] == expected['ids']
    assert [s['translations'][0]['text'] for s in view['transcript_segments']] == expected['translations']
    assert view['structured']['title'] == expected['title']
    assert view['structured']['overview'] == expected['overview']
    if not expected['overview']:
        assert 'A palette' not in str(view)


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
@pytest.mark.parametrize('stage', ['detail', 'shared', 'home', 'export', 'preview'])
@pytest.mark.asyncio
async def test_card_claim_overlap(pair, monkeypatch, field, stage):
    arm = pair.old
    uid = arm.user.id
    card = recording(
        'card',
        DAY,
        3,
        recording=False,
        v3_pending=False,
        v3_derived=True,
        v3_recording_ids=['source'],
        visibility='shared',
        deleted=False,
        discarded=False,
        structured={'title': 'Colors', 'overview': 'Four colors'},
    )
    source = recording(
        'source',
        DAY,
        3,
        v3_pending=False,
        claims=[span(8, 22, 'card'), span(0, 8, 'neighbor')],
        **{field: [span(0, 14)]},
    )
    arm.coll.document('source').set(source)
    arm.coll.document('card').set(card)
    if stage == 'export':
        view = exported(uid, monkeypatch)['card']
    elif stage == 'preview':
        [view] = media_disclosure.visible_cards(uid, [card], owner=True)
    else:
        async with client_for(uid, monkeypatch) as client:
            route = '/v1/conversations'
            route += (
                '?limit=10&include_discarded=true'
                if stage == 'home'
                else '/card' + ('/shared' if stage == 'shared' else '?status_poll=1')
            )
            response = await client.get(route)
        assert response.status_code == 200
        view = response.json()[0] if stage == 'home' else response.json()
    expected = ['card-s2'] if field == 'deleted_spans' else ['card-s1', 'card-s2']
    assert [s['id'] for s in view['transcript_segments']] == expected


@pytest.mark.parametrize('stage', ['detail', 'export'])
@pytest.mark.asyncio
async def test_owner_content(pair, monkeypatch, stage):
    arm = pair.old
    uid = arm.user.id
    doc = arm.coll.document('visible')
    row = recording(
        'visible',
        DAY,
        3,
        recording=False,
        v3_pending=False,
        send_blocked_spans=[span(0, 14)],
        claims=[span(8, 22, 'card')],
        structured={'title': 'Colors', 'overview': 'Four colors'},
        user_overview='Palette',
        user_corrections=[{'text': 'Blue'}],
    )
    row['photos'] = [{'id': str(n), 'created_at': DAY + timedelta(seconds=n), 'base64': 'YQ=='} for n in (3, 9, 16)]
    row['photos'].append({'id': 'empty', 'base64': 'YQ=='})
    doc.set(row)
    if stage == 'export':
        view = exported(uid, monkeypatch)['visible']
    else:
        async with client_for(uid, monkeypatch) as client:
            response = await client.get('/v1/conversations/visible?status_poll=1')
        assert response.status_code == 200
        view = response.json()
    assert view['user_overview'] == 'Palette'
    assert view['user_corrections'] == [{'text': 'Blue'}]
    assert [photo['id'] for photo in view['photos']] == ['9', '16']
    assert view['structured']['overview'] == 'Four colors'
    assert [s['id'] for s in view['transcript_segments']] == ['visible-s1', 'visible-s2']


def test_piece_claim_overlap(world):
    world.v3('card', 'source', 0, 10, 7)
    world.seed()
    world.documents.document('source').update(
        {
            'claims': [
                {'conversation_id': 'card', 'start': AT + timedelta(seconds=3), 'end': AT + timedelta(seconds=10)}
            ],
            'deleted_spans': [{'start': AT + timedelta(seconds=5), 'end': AT + timedelta(seconds=7)}],
            'send_blocked_spans': [{'start': AT, 'end': AT + timedelta(seconds=4)}],
        }
    )
    assert world.heard('card') == [(3, 2, 7), (7, 3, 7)]
