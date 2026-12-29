"""Synthetic recording clocks, using the loopback-only builder and replay fixtures."""

import json
import zlib
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from google.cloud.firestore_v1 import FieldFilter

from database import conversations
from database.conversation_revisions import SnapshotRow
from routers import conversations as routes
from services.users import data_export
from tests.integration.test_conversations_v3_fewer_requests_firestore import DAY, pair as pair, recording
from tests.integration.test_held_rejoin_emulator import held as held
from tests.integration.test_merge_own_audio_firestore import world as world
from tests.unit.test_merge_own_audio import AT
from tests.unit.test_conversations_v3_sync_repeats import LIVE_LINE
from utils.conversations import media_disclosure
from utils.conversations.v3 import service


def span(start, end, cid='part'):
    return {'start': DAY + timedelta(seconds=start), 'end': DAY + timedelta(seconds=end), 'conversation_id': cid}


def client_for(uid, monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: uid
    monkeypatch.setattr(routes.redis_db, 'get_conversation_uid', lambda _: uid)
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda _: False)
    monkeypatch.setattr(routes.v3_first_open, 'note', Mock())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test')


def exported(uid, monkeypatch):
    monkeypatch.setattr(data_export, 'get_user_profile', lambda _: {})
    chunks = data_export._iter_user_data_export_from_spool(uid, None)  # pyright: ignore[reportPrivateUsage]
    try:
        body = ''
        for chunk in chunks:
            body += chunk
            if chunk == '\n  ],\n':
                return {row['id']: row for row in json.loads(body.rstrip(',\n') + '}')['conversations']}
    finally:
        if hasattr(chunks, 'close'):
            getattr(chunks, 'close')()
    raise AssertionError('Missing conversations in export')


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
        visibility='shared',
    )
    target.update(
        {**row, 'structured': {'title': 'Colors', 'overview': 'Four colors'}, 'record_projection_revision': 'ready'}
    )
    assert commit().outcome == 'committed'
    # A rejoin requires an unclaimed target. These intervals are established before the read.
    target.update(
        dict(claims=[span(16, 22, 'card')], deleted_spans=[span(9, 11)], send_blocked_spans=[span(24, 30, 'other')])
    )
    current = conversations.get_conversation(uid, target.id)
    assert current is not None and not current['recording']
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


@pytest.fixture
def local_reconcile(monkeypatch):
    monkeypatch.setattr(service, 'enqueue', Mock())
    monkeypatch.setattr(service, 'drain_processing', AsyncMock())
    monkeypatch.setattr(service.models, 'require_current_generated_compute', Mock())


@pytest.mark.usefixtures('local_reconcile')
@pytest.mark.asyncio
@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
@pytest.mark.parametrize('stage', ['builder', 'open', 'detail', 'shared', 'export', 'home'])
async def test_phone_copy(pair, monkeypatch, field, stage):
    arm = pair.old
    uid = arm.user.id
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'key')
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'on')
    prompts = []
    monkeypatch.setattr(service.models, 'outline', lambda _, messages: prompts.append(str(messages)) or '')
    copy: dict = recording('acopy', DAY, 12)
    for segment in copy['transcript_segments']:
        segment['speaker_id_scope'] = 'sync:wal-1'
    copy['transcript_segments'][0]['text'] = LIVE_LINE
    original: dict = recording('zlive', DAY, 1, **{field: [span(0, 6)]})
    original['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='socket:0')
    arm.user.collection('deleted_conversations').document('part').set(
        {'delete_scope': 'conversation', 'erases_voice_samples': True, 'deleted_at': DAY}
    )
    arm.coll.document('acopy').set(copy)
    if stage == 'builder':
        arm.coll.document('zlive').set(original)
    await service.reconcile(uid, background=False)
    card = next(s.reference for s in arm.coll.stream() if s.to_dict().get('v3_derived'))
    if stage == 'builder':
        assert prompts and 'Synthetic line 1' in prompts[0]
        assert LIVE_LINE not in prompts[0]
        return
    assert card.get().get('v3_recording_ids') == ['acopy']
    card.update({'visibility': 'shared'})
    arm.coll.document('zlive').set({**original, 'v3_pending': False})
    if stage == 'open':
        prompts.clear()
        await service.reconcile(uid, conversation_id=card.id, on_open=True, promote_llm=True)
        assert prompts and 'Synthetic line 1' in prompts[0]
        assert LIVE_LINE not in prompts[0]
        return
    if stage == 'home':
        async with client_for(uid, monkeypatch) as client:
            response = await client.get('/v1/conversations?limit=10&include_discarded=true')
        assert response.status_code == 200
        view = next(row for row in response.json() if row['id'] == card.id)
    elif stage == 'export':
        archive = exported(uid, monkeypatch)
        view = archive[card.id]
        assert all(LIVE_LINE not in str(v.get('transcript_segments')) for v in archive.values())
    else:
        async with client_for(uid, monkeypatch) as client:
            response = await client.get(
                '/v1/conversations/' + card.id + ('/shared' if stage == 'shared' else '?status_poll=1')
            )
        assert response.status_code == 200
        view = response.json()
    assert 'Synthetic line 1' in str(view)
    assert LIVE_LINE not in str(view['transcript_segments'])


@pytest.mark.asyncio
async def test_unavailable_phone_evidence_keeps_every_line(pair, monkeypatch):
    arm = pair.old
    uid = arm.user.id
    row: dict = recording('mixed', DAY, 3, recording=False, v3_pending=False, visibility='shared', structured={})
    row['transcript_segments'][1].update(speaker_id_scope='sync:wal', start=0.0, end=6.0)
    arm.coll.document('mixed').set(row)
    query = type(arm.coll.where(filter=FieldFilter('started_at', '>=', DAY)))
    stream = query.stream

    def fail_probe(self, *args, **kwargs):
        if self._limit == 65:
            raise TimeoutError
        return stream(self, *args, **kwargs)

    monkeypatch.setattr(query, 'stream', fail_probe)
    async with client_for(uid, monkeypatch) as client:
        response = await client.get('/v1/conversations/mixed?status_poll=1')
    assert response.status_code == 200
    assert [s['id'] for s in response.json()['transcript_segments']] == ['mixed-s0', 'mixed-s1', 'mixed-s2']


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case', ['before', 'after', 'unknown', 'cleanup', 'merge', 'receipt', 'erased', 'sync', 'failure', 'legacy']
)
async def test_surviving_card(pair, monkeypatch, case):
    arm = pair.old
    uid = arm.user.id
    doc = arm.coll.document('card')
    card: dict = recording(
        'card',
        DAY,
        3,
        recording=False,
        v3_pending=False,
        v3_derived=True,
        v3_recording_ids=['phone'],
        structured={'title': 'Colors', 'overview': 'Four colors'},
    )
    card['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='sync:wal-1')
    arm.coll.document('phone').set(recording('phone', DAY, 3, claims=[span(0, 22, 'card')], v3_pending=False))
    if case == 'before':
        doc.set(card)
    marker = arm.user.collection('deleted_conversations').document('part')
    fields = {
        'unknown': {},
        'cleanup': {'delete_scope': 'not_by_person'},
        'merge': {'kept_by_merge': True, 'erases_voice_samples': True},
        'legacy': {'delete_scope': 'everything', 'erases_voice_samples': False},
        'sync': {'sync_merged_into': 'card', 'erases_voice_samples': True},
        'erased': {'erased_with': 'card', 'erases_voice_samples': True},
        'receipt': {'transcript_corrections_moved_to': 'card', 'erases_voice_samples': True},
    }.get(case, {'delete_scope': 'conversation', 'erases_voice_samples': True})
    marker.set({'deleted_at': DAY, **fields})
    if case != 'before':
        doc.set(card)
    original: dict = recording('live', DAY, 1, deleted_spans=[span(0, 6)], v3_pending=False)
    original['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='socket:0')
    arm.coll.document('live').set(original)
    if case == 'failure':
        get = type(marker).get

        def fail(ref, *args, **kwargs):
            if ref.path == marker.path:
                raise TimeoutError
            return get(ref, *args, **kwargs)

        monkeypatch.setattr(type(marker), 'get', fail)
    async with client_for(uid, monkeypatch) as client:
        response = await client.get('/v1/conversations/card?status_poll=1')
    assert response.status_code == 200
    view = response.json()
    assert (LIVE_LINE in str(view)) == (case != 'after')
    assert view['structured']['overview'] == 'Four colors'
    assert 'Synthetic line 1' in str(view)


def test_phone_piece_clock(world):
    world.v3('card', 'phone', 0, 10, 7)
    world.documents.parent.collection('deleted_conversations').document('part').set({'erases_voice_samples': True})
    world.seed()
    line = {'id': 'a', 'start': 2.0, 'end': 4.0, 'text': LIVE_LINE, 'speaker_id_scope': 'sync:wal-2', 'is_user': True}
    for cid in ['card', 'phone']:
        world.documents.document(cid).update({'transcript_segments': [line]})
    world.documents.document('live').set(
        dict(
            recording('live', AT, 1),
            transcript_segments=[dict(line, speaker_id_scope='socket:1')],
            deleted_spans=[{'start': AT, 'end': AT + timedelta(seconds=4), 'conversation_id': 'part'}],
        )
    )
    assert world.heard('card') == [(0, 2, 7), (4, 6, 7)]


@pytest.mark.asyncio
@pytest.mark.parametrize('overflow', [False, True])
async def test_probe_limit(pair, monkeypatch, overflow):
    arm = pair.old
    row: dict = recording('mixed', DAY, 3, recording=False, v3_pending=False)
    row['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='sync:wal')
    row['transcript_segments'][1].update(speaker_id_scope='sync:wal')
    arm.user.collection('deleted_conversations').document('part').set({'erases_voice_samples': True})
    arm.coll.document('mixed').set(row)
    other: dict = recording('origin', DAY, 1, deleted_spans=[span(0, 6)], v3_pending=False)
    other['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='socket:0')
    arm.coll.document('origin').set(other)
    batch = conversations.db.batch()
    for i in range(129 if overflow else 65):
        start = DAY - timedelta(hours=2 if overflow else 48, minutes=i)
        batch.set(
            arm.coll.document('sample-' + str(i)),
            dict(
                started_at=start,
                finished_at=start + timedelta(seconds=1),
                deleted_spans=[dict(conversation_id='past', start=start, end=start + timedelta(seconds=1))],
            ),
        )
    batch.commit()
    async with client_for(arm.user.id, monkeypatch) as client:
        response = await client.get('/v1/conversations/mixed?status_poll=1')
    assert response.status_code == 200
    kept = [s['id'] for s in response.json()['transcript_segments']]
    assert kept == ['mixed-s1', 'mixed-s2']


@pytest.mark.parametrize('when', ['equal', 'missing', 'changed'])
def test_snapshot_identity(pair, when):
    from database.conversation_revisions import SnapshotRow
    from utils.conversations.recording_intervals import copy_decision

    ref = pair.old.coll.document('stored')
    ref.set({'id': 'stored', 'created_at': DAY})
    snapshot = ref.get()
    row = SnapshotRow({'id': 'changed' if when == 'changed' else 'stored'}, None if when == 'missing' else snapshot)
    at = snapshot.create_time if when == 'equal' else DAY
    expected = 'prior_or_uncertain' if when == 'equal' else 'unavailable'
    assert copy_decision({'erases_voice_samples': True, 'accepted': at}, row.created) == expected
    assert 'created' not in row


@pytest.mark.usefixtures('local_reconcile')
@pytest.mark.asyncio
async def test_live_home_uses_no_copy_probes(pair, monkeypatch):
    arm = pair.old
    monkeypatch.setattr(service.models, 'outline', lambda *args: '')
    arm.coll.document('live').set(recording('live', DAY, 12))
    await service.reconcile(arm.user.id, background=False)
    card = next(s.id for s in arm.coll.stream() if s.to_dict().get('v3_derived'))
    query = type(arm.coll.where(filter=FieldFilter('started_at', '>=', DAY)))
    stream, probes = query.stream, []

    def count_probe(self, *args, **kwargs):
        if self._limit == 65:
            probes.append(self)
        return stream(self, *args, **kwargs)

    monkeypatch.setattr(query, 'stream', count_probe)
    async with client_for(arm.user.id, monkeypatch) as client:
        response = await client.get('/v1/conversations?limit=10&include_discarded=true')
    assert response.status_code == 200
    assert card in {row['id'] for row in response.json()}
    assert not probes


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
def test_export_combines_card_and_phone_intervals(pair, monkeypatch, field):
    arm = pair.old
    arm.user.collection('deleted_conversations').document('part').set({'erases_voice_samples': True})
    phone: dict = recording('phone', DAY, 3, claims=[span(0, 22, 'card')], v3_pending=False)
    card: dict = recording(
        'card',
        DAY,
        3,
        recording=False,
        v3_pending=False,
        v3_derived=True,
        v3_recording_ids=['phone'],
        **{field: [span(16, 22, 'other')]},
    )
    for row in (phone, card):
        row['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='sync:wal')
        arm.coll.document(row['id']).set(row)
    original: dict = recording('live', DAY, 1, deleted_spans=[span(0, 6)], v3_pending=False)
    original['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='socket:0')
    arm.coll.document('live').set(original)
    view = exported(arm.user.id, monkeypatch)['card']
    assert [s['id'] for s in view['transcript_segments']] == ['card-s1']


def test_point_cut_from_claim():
    from database.conversation_disclosure import cut_windows
    from database.recording_cuts import _cut_patch  # pyright: ignore[reportPrivateUsage]

    source = {'recording': True, 'status': 'completed', 'claims': [span(5, 5, 'word')]}
    patch = _cut_patch(source, 'word', {'started_at': DAY, 'finished_at': DAY})
    point = DAY + timedelta(seconds=5)
    assert cut_windows(patch) == [(point, point + timedelta(microseconds=1))]
    for invalid in (span(6, 5), {'start': point}):
        with pytest.raises(ValueError):
            cut_windows({'deleted_spans': [invalid]})


@pytest.mark.asyncio
@pytest.mark.parametrize('point', [True, False])
async def test_home_checks_each_clock(pair, monkeypatch, point):
    arm = pair.old
    row: dict = recording('current', DAY, 3, recording=False, v3_pending=False, deleted=False, discarded=False)
    row['transcript_segments'][0]['speaker_id_scope'] = 'sync:wal'
    row['structured'] = {'title': 'Blue'}
    arm.coll.document('current').set(row)
    far = DAY - timedelta(days=300)
    end = far if point else far - timedelta(seconds=1)
    other = recording('earlier', far, 3, recording=False, v3_pending=False, deleted=False, discarded=False)
    other['structured'] = {'title': 'Yellow'}
    other['deleted_spans'] = [{'start': far, 'end': end, 'conversation_id': 'word'}]
    arm.coll.document('earlier').set(other)
    incomplete = recording('incomplete', DAY, 3, recording=False, v3_pending=False, deleted=False, discarded=False)
    arm.coll.document('incomplete').set(dict(incomplete, deleted_spans=[span(0, 1)]))
    async with client_for(arm.user.id, monkeypatch) as client:
        response = await client.get('/v1/conversations?limit=10&include_discarded=true')
    assert response.status_code == 200
    views = {r['id']: [s['id'] for s in r['transcript_segments']] for r in response.json()}
    assert 'incomplete' not in views
    assert views['current'] == ['current-s0', 'current-s1', 'current-s2']
    if point:
        assert views['earlier'] == ['earlier-s1', 'earlier-s2']
    else:
        assert 'earlier' not in views


@pytest.mark.asyncio
async def test_applied_interval_on_visible_source(pair, monkeypatch):
    arm = pair.old
    row = recording(
        'visible', DAY, 3, recording=False, v3_pending=False, deleted_spans=[span(0, 14)], claims=[span(8, 22, 'card')]
    )
    arm.coll.document('visible').set(row)
    async with client_for(arm.user.id, monkeypatch) as client:
        response = await client.get('/v1/conversations/visible?status_poll=1')
    assert response.status_code == 200
    assert [s['id'] for s in response.json()['transcript_segments']] == ['visible-s2']


def test_phone_file_uses_recording_creation_time(world):
    from fastapi import HTTPException
    from utils.conversations.v3 import audio

    world.v3('card', 'phone', 0, 10, 7)
    world.documents.parent.collection('deleted_conversations').document('part').set({'erases_voice_samples': True})
    world.seed()
    line = {'id': 'a', 'start': 2.0, 'end': 4.0, 'text': LIVE_LINE, 'speaker_id_scope': 'sync:wal-2', 'is_user': True}
    world.documents.document('phone').update({'transcript_segments': [line]})
    card = conversations.get_conversation(world.uid, 'card')
    assert card is not None
    alias = card['audio_files'][0]
    assert audio.resolve(world.uid, card, alias)[0] == 'phone'
    world.documents.document('live').set(
        dict(
            recording('live', AT, 1),
            transcript_segments=[dict(line, speaker_id_scope='socket:1')],
            deleted_spans=[{'start': AT, 'end': AT + timedelta(seconds=4), 'conversation_id': 'part'}],
        )
    )
    with pytest.raises(HTTPException) as exc:
        audio.resolve(world.uid, card, alias)
    assert exc.value.status_code == 404


@pytest.mark.parametrize(
    'lane,scope,expected,target,revision,provider',
    [
        ('batch_live_v1', 'final:batch:unit', 0, None, None, {}),
        ('batch_live_v1', 'final:batch:unit', 0, True, None, {}),
        ('batch_live_v1', 'final:batch:unit', 2, False, None, {}),
        ('batch_live_v1', 'sync:wal', 2, None, None, {}),
        (None, 'final:batch:unit', 2, None, None, {}),
        ('batch_live_v1', 'final:batch:unit', 2, True, 1, {}),
        ('batch_live_v1', 'final:batch:unit', 2, True, None, {'timing_store': 'sync'}),
    ],
)
def test_batch_note_copy_probes(pair, monkeypatch, lane, scope, expected, target, revision, provider):
    arm = pair.old
    source = recording('rec', DAY, 3, record_lane_owner=lane, claims=[span(0, 22, 'card')], v3_pending=False)
    arm.coll.document('rec').set(dict(source, sync_live_target=target, sync_content_revision=revision))
    card: dict = recording(
        'card',
        DAY,
        3,
        recording=False,
        v3_pending=False,
        v3_derived=True,
        v3_recording_ids=['rec'],
        sync_content_revision=1,
    )
    card['transcript_segments'][0].update(speaker_id_scope=scope, provider_speaker=provider)
    query = type(arm.coll.where(filter=FieldFilter('started_at', '>=', DAY)))
    stream, probes = query.stream, []

    def count_probe(self, *args, **kwargs):
        if self._limit == 65:
            probes.append(self)
        return stream(self, *args, **kwargs)

    monkeypatch.setattr(query, 'stream', count_probe)
    view = media_disclosure.read_card(arm.user.id, 'card', card, owner=True, for_notes=True)
    assert view.view is card
    assert len(probes) == expected


@pytest.mark.parametrize('before', [True, False])
@pytest.mark.parametrize('reader', ['public', 'batch', 'plain'])
def test_copy_snapshot_order(pair, before, reader):
    arm = pair.old
    ref = arm.coll.document('mixed')
    row: dict = recording('mixed', DAY, 2, recording=False, v3_pending=False, visibility='shared')
    row['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='sync:wal')
    if reader == 'public':
        row.update(
            transcript_segments=zlib.compress(json.dumps(row['transcript_segments']).encode()),
            transcript_segments_compressed=True,
        )
    if before:
        ref.set(row)
    arm.user.collection('deleted_conversations').document('part').set({'erases_voice_samples': True})
    if not before:
        ref.set(row)
    original: dict = recording('live', DAY, 1, deleted_spans=[span(0, 6)], v3_pending=False)
    original['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='socket:0')
    arm.coll.document('live').set(original)
    if reader == 'public':
        view = conversations.get_public_shared_conversation_bounded(
            arm.user.id, ref.id, firestore_client=conversations.db
        )
        assert view is not None and all('speaker_id_scope' not in s for s in view['transcript_segments'])
    else:
        if reader == 'batch':
            (row,) = conversations.get_conversations_by_id_without_photos(arm.user.id, [ref.id])
            assert isinstance(row, SnapshotRow) and row.created == ref.get().create_time
            prepared = conversations.prepare_mcp_card_for_read(row, arm.user.id)
            assert isinstance(prepared, SnapshotRow) and prepared.created == row.created
        view = media_disclosure.project_card(arm.user.id, ref.id, row)
    assert view is not None
    texts = [s['text'] for s in view['transcript_segments']]
    assert any('Synthetic line 1' in text for text in texts)
    assert (LIVE_LINE in texts) == (before and reader != 'plain')


def test_capture_point_claim_keeps_other_lines():
    row = recording('capture', DAY, 2, status='in_progress', claims=[span(1, 1)])
    view = media_disclosure.capture_view(row, {'part'})
    assert [s['id'] for s in view['transcript_segments']] == ['capture-s1']


NEWER = 'mixed-newer'


def synced_only(arm, case, monkeypatch):
    """A card with nothing but synced lines, and evidence that is empty, large, unreadable or proven."""
    card: dict = recording(
        'phone',
        DAY,
        3,
        recording=False,
        v3_pending=False,
        deleted=False,
        discarded=False,
        visibility='shared',
        structured={'title': 'Colors', 'overview': 'Three colors'},
    )
    for line in card['transcript_segments']:
        line['speaker_id_scope'] = 'sync:wal-1'
    marker = arm.user.collection('deleted_conversations').document('part')
    marker.set({'delete_scope': 'conversation', 'erases_voice_samples': True, 'deleted_at': DAY})
    arm.coll.document('phone').set(card)
    # The page window is the span of all its rows, so a record can be near the page and far from the card.
    arm.coll.document(NEWER).set(
        {
            **card,
            'id': NEWER,
            'started_at': DAY + timedelta(hours=6),
            'finished_at': DAY + timedelta(hours=6, minutes=1),
        }
    )
    at = 3 * 3600 if case == 'empty_in_page' else 0
    origin: dict = recording(
        'origin', DAY + timedelta(seconds=at), 3, v3_pending=False, deleted_spans=[span(at, at + 22)], deleted=True
    )
    if case == 'proven_beside_unreadable':
        damaged = dict(origin, id='damaged', transcript_segments=b'synthetic', transcript_segments_compressed=True)
        arm.coll.document('damaged').set(damaged)
    if not case.startswith('proven'):
        origin['transcript_segments'] = []
    else:
        for line, stored in zip(origin['transcript_segments'], card['transcript_segments'], strict=True):
            line.update(text=stored['text'], speaker_id_scope='socket:0')
    if case != 'timeout':
        arm.coll.document('origin').set(origin)
    if case == 'many':
        batch = conversations.db.batch()
        for i in range(135):
            start = DAY + timedelta(minutes=5, seconds=i)
            cut = [dict(conversation_id='past', start=start, end=start + timedelta(seconds=1))]
            batch.set(
                arm.coll.document(f'sample-{i}'),
                dict(started_at=start, finished_at=start, deleted=True, deleted_spans=cut, transcript_segments=[]),
            )
        batch.commit()
    if case == 'timeout':
        fail_probes(arm, monkeypatch)


def fail_probes(arm, monkeypatch):
    query = type(arm.coll.where(filter=FieldFilter('started_at', '>=', DAY)))
    stream = query.stream

    def fail(self, *args, **kwargs):
        if self._limit == 65 and any(
            f.field.field_path in media_disclosure.copies.PROBE_FIELDS for f in self._field_filters
        ):
            raise TimeoutError
        return stream(self, *args, **kwargs)

    monkeypatch.setattr(query, 'stream', fail)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case', ['empty', 'empty_in_page', 'many', 'timeout', 'proven', 'proven_beside_unreadable'], ids=str
)
async def test_synced_only_conversation(pair, monkeypatch, case):
    arm = pair.old
    uid = arm.user.id
    synced_only(arm, case, monkeypatch)
    async with client_for(uid, monkeypatch) as client:
        home = await client.get('/v1/conversations?limit=10&include_discarded=true')
        detail = await client.get('/v1/conversations/phone?status_poll=1')
        shared = await client.get('/v1/conversations/phone/shared')
    assert home.status_code == 200
    listed = {row['id'] for row in home.json()}
    archive = exported(uid, monkeypatch)
    phone = conversations.get_conversation(uid, 'phone')
    assert phone is not None
    heard = media_disclosure.audio_allowed(uid, 'phone', phone)
    if case.startswith('proven'):
        assert 'phone' not in listed and 'phone' not in archive
        assert (detail.status_code, shared.status_code, heard) == (404, 404, False)
        return
    assert {'phone', NEWER} <= listed and {'phone', NEWER} <= archive.keys()
    assert detail.status_code == 200 and heard
    assert detail.json()['structured']['overview'] == 'Three colors'
    for lines in (detail.json()['transcript_segments'], archive['phone']['transcript_segments']):
        assert [line['id'] for line in lines] == ['phone-s0', 'phone-s1', 'phone-s2']
    assert shared.status_code == 200 and 'Synthetic line 1' in shared.text


@pytest.mark.usefixtures('local_reconcile')
@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['empty', 'timeout', 'timeout_overdue'])
async def test_synced_only_build(pair, monkeypatch, case):
    arm = pair.old
    uid = arm.user.id
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'key')
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'on')
    prompts = []
    monkeypatch.setattr(service.models, 'outline', lambda _, messages: prompts.append(str(messages)) or '')
    since = DAY if case == 'timeout_overdue' else datetime.now(timezone.utc)
    row: dict = recording('phone', DAY, 3, v3_pending_since=since)
    for line in row['transcript_segments']:
        line['speaker_id_scope'] = 'sync:wal-1'
    arm.coll.document('phone').set(row)
    arm.coll.document('origin').set(
        recording('origin', DAY, 1, v3_pending=False, deleted_spans=[span(0, 22)], transcript_segments=[])
    )
    with monkeypatch.context() as patch:
        if case != 'empty':
            fail_probes(arm, patch)
        outcome = await service.reconcile(uid, background=False)
    cards = [s for s in arm.coll.stream() if s.to_dict().get('v3_derived')]
    if case == 'timeout':
        assert outcome == 'raced' and not prompts and not cards
        assert isinstance(service.enqueue, Mock) and service.enqueue.call_args.kwargs['source'] == 'self_race'
        assert arm.coll.document('phone').get().get('v3_pending') is True
        outcome = await service.reconcile(uid, background=False)
        cards = [s for s in arm.coll.stream() if s.to_dict().get('v3_derived')]
    assert outcome == 'committed' and len(cards) == 1
    if case == 'timeout_overdue':
        # The overdue pass can finish, but elapsed time does not clear the copy check.
        assert all('Synthetic line' not in prompt for prompt in prompts)
    else:
        assert prompts and all(f'Synthetic line {n} ' in prompts[0] for n in range(3))


@pytest.mark.parametrize('case', ['distant', 'non_person', 'person', 'skew'])
def test_home_copy_work_is_local_to_the_card(pair, monkeypatch, case):
    from database import transcript_pointer
    from utils.conversations import recording_intervals as copies

    arm = pair.old
    uid = arm.user.id
    words = (
        'We moved the outdoor rehearsal into the empty auditorium. The stage crew will bring folding chairs tomorrow.'
    )
    for cid, mark in [
        ('part', {} if case == 'non_person' else {'erases_voice_samples': True}),
        ('merged', {'kept_by_merge': True, 'erases_voice_samples': True}),
    ]:
        arm.user.collection('deleted_conversations').document(cid).set(mark)
        at = 1800 if case == 'distant' else 90 if case == 'skew' else 0
        origin: dict = recording(cid, DAY + timedelta(seconds=at), 1, deleted_spans=[span(at, at + 6, cid)])
        origin['transcript_segments'][0].update(text=words, speaker_id_scope='socket:0')
        arm.coll.document(cid).set(origin)
        if case != 'non_person':
            break
    rows = []
    for i in range(50):
        row: dict = recording(
            f'c{i}',
            DAY + timedelta(hours=i),
            2,
            recording=False,
            v3_pending=False,
            sync_content_revision=1,
            deleted=False,
            discarded=False,
        )
        row['transcript_segments'][0].update(text=words, speaker_id_scope='sync:wal')
        if i == 0:
            arm.coll.document(row['id']).set(row)
        row.pop('transcript_segments')
        rows.append(row)
    evidence = Mock(wraps=copies.evidence)
    decode = Mock(wraps=transcript_pointer.decode_stored_transcript)
    monkeypatch.setattr(copies, 'evidence', evidence)
    monkeypatch.setattr(transcript_pointer, 'decode_stored_transcript', decode)
    load = Mock(side_effect=lambda ids: conversations.get_conversations_by_id_without_photos(uid, ids))
    probes = {k: copies.probe(uid, k, 2.0) for k in copies.PROBE_FIELDS}
    views = media_disclosure.page_views(uid, rows, None, load, prefetched={**probes, 'markers': True})
    assert evidence.call_count == (2 if case in ('person', 'skew') else 1)
    if case in ('person', 'skew'):
        load.assert_called_once_with(['c0'])
        assert list(views) == ['c0']
        assert [s['id'] for s in views['c0']['transcript_segments']] == ['c0-s1']
    else:
        decode.assert_not_called()
        load.assert_not_called()
        assert views == {}


@pytest.mark.parametrize('deleted', [False, True])
def test_home_off_page_claim(pair, monkeypatch, deleted):
    arm = pair.old
    arm.user.collection('deleted_conversations').document('neighbor' if deleted else 'unrelated').set({'id': 'marker'})
    arm.coll.document('source').set(
        recording('source', DAY, 3, v3_pending=False, claims=[span(8, 22, 'card'), span(0, 8, 'neighbor')])
    )
    card = recording('card', DAY, 3, recording=False, v3_pending=False, v3_derived=True, v3_recording_ids=['source'])
    load = Mock(wraps=media_disclosure.visible_cards)
    monkeypatch.setattr(media_disclosure, 'visible_cards', load)
    probes = dict.fromkeys(media_disclosure.copies.PROBE_FIELDS, [])
    views = media_disclosure.page_views(arm.user.id, [card], None, Mock(), prefetched={**probes, 'markers': True})
    if deleted:
        load.assert_called_once()
        assert [s['id'] for s in views['card']['transcript_segments']] == ['card-s1', 'card-s2']
    else:
        load.assert_not_called()
        assert views == {}


@pytest.mark.asyncio
@pytest.mark.parametrize('synced', [True, False])
async def test_clean_home_prefetches_once(pair, monkeypatch, synced):
    arm = pair.old
    card: dict = recording(
        'card',
        DAY,
        2,
        recording=False,
        v3_pending=False,
        v3_recording_ids=['source'],
        v3_derived=True,
        deleted=False,
        discarded=False,
        structured={'title': 'Colors'},
        has_sync_speech=synced,
        has_sync_speech_revision=1,
        sync_content_revision=1,
    )
    if synced:
        card['transcript_segments'][0]['speaker_id_scope'] = 'sync:unit'
    arm.coll.document('card').set(card)
    arm.coll.document('source').set(recording('source', DAY, 2, claims=[span(0, 14, 'card')]))
    copies = media_disclosure.copies
    read = conversations.get_conversations_without_photos
    finished = []

    def page(*args, **kwargs):
        result = read(*args, **kwargs)
        finished.append(True)
        return result

    def after_page(*args, **kwargs):
        assert finished
        return original(*args, **kwargs)

    monkeypatch.setattr(conversations, 'get_conversations_without_photos', page)
    original = copies.probe
    probe = Mock(side_effect=after_page)
    markers = Mock(wraps=media_disclosure.has_markers)
    monkeypatch.setattr(copies, 'probe', probe)
    monkeypatch.setattr(media_disclosure, 'has_markers', markers)
    for name in ('budgeted_get_all', 'visible_cards'):
        monkeypatch.setattr(media_disclosure, name, Mock(side_effect=AssertionError(name)))
    async with client_for(arm.user.id, monkeypatch) as client:
        response = await client.get('/v1/conversations?limit=50')
    assert response.status_code == 200
    assert [row['id'] for row in response.json()] == ['card']
    assert sorted(call.args[1] for call in probe.call_args_list) == sorted(copies.PROBE_FIELDS)
    assert 'has_sync_speech' not in response.json()[0]
    markers.assert_called_once()


@pytest.mark.parametrize('case', ['untrusted', 'erased', 'source_marker'])
def test_home_keeps_withdrawal_checks(pair, monkeypatch, case):
    arm = pair.old
    row: dict = recording(
        'card', DAY, 3, recording=False, v3_pending=False, v3_derived=True, v3_recording_ids=['source']
    )
    if case == 'untrusted':
        row['capture_time_trust'] = 'untrusted'
        monkeypatch.setattr(media_disclosure.pairing, 'resolve_pairing_anchor', lambda *a, **kw: None)
    else:
        marker = 'source' if case == 'source_marker' else 'other'
        arm.user.collection('deleted_conversations').document(marker).set({'id': marker})
    arm.coll.document('source').set(
        recording(
            'source',
            DAY,
            3,
            v3_pending=False,
            claims=[span(8, 22, 'card'), span(0, 8, 'neighbor')],
            deleted=case == 'erased',
            v3_audio_erased=case == 'erased',
        )
    )
    probes = dict.fromkeys(media_disclosure.copies.PROBE_FIELDS, [])
    views = media_disclosure.page_views(
        arm.user.id, [row], None, Mock(), prefetched={**probes, 'markers': case != 'untrusted'}
    )
    assert views == {'card': None}


@pytest.mark.asyncio
async def test_home_checks_deletion_committed_after_page_read(pair, monkeypatch):
    arm = pair.old
    row: dict = recording(
        'card',
        DAY,
        3,
        recording=False,
        v3_pending=False,
        v3_derived=True,
        v3_recording_ids=['source'],
        deleted=False,
        discarded=False,
        structured={'title': 'Colors'},
    )
    arm.coll.document('card').set(row)
    arm.coll.document('source').set(
        recording('source', DAY, 3, v3_pending=False, claims=[span(8, 22, 'card'), span(0, 8, 'neighbor')])
    )

    gate = routes.history_gate.HistoryGate

    def delete_neighbor(uid):
        # Opened after the page rows are read and before their disclosure.
        arm.user.collection('deleted_conversations').document('neighbor').set({'id': 'neighbor'})
        return gate(uid)

    async with client_for(arm.user.id, monkeypatch) as client:
        monkeypatch.setattr(routes.history_gate, 'HistoryGate', delete_neighbor)
        response = await client.get('/v1/conversations?limit=50')
    assert response.status_code == 200
    [card] = response.json()
    assert [s['id'] for s in card['transcript_segments']] == ['card-s1', 'card-s2']


def test_home_incomplete_copy_evidence_reloads_and_omits_cut(pair, monkeypatch):
    arm = pair.old
    uid = arm.user.id
    later = DAY + timedelta(days=3)
    words = 'Synthetic words about the meeting time and where we park'
    arm.user.collection('deleted_conversations').document('old-part').set(
        {'delete_scope': 'conversation', 'erases_voice_samples': True, 'deleted_at': DAY}
    )
    arm.user.collection('deleted_conversations').document('part').set(
        {'delete_scope': 'conversation', 'erases_voice_samples': True, 'deleted_at': later}
    )
    c0: dict = recording('c0', DAY, 2, recording=False, v3_pending=False, sync_content_revision=1)
    c1: dict = recording('c1', later, 2, recording=False, v3_pending=False, sync_content_revision=1)
    c1['transcript_segments'][0].update(text=words, speaker_id_scope='sync:wal')
    for row in (c0, c1):
        arm.coll.document(row['id']).set(row)
    unrelated = recording('unrelated', DAY, 1, v3_pending=False, deleted=True, deleted_spans=[span(0, 8, 'old-part')])
    arm.coll.document('unrelated').set(unrelated)
    blocked: dict = recording(
        'blocked',
        later,
        2,
        v3_pending=False,
        deleted=True,
        send_blocked_spans=[{'start': later, 'end': later + timedelta(seconds=10), 'conversation_id': 'part'}],
    )
    blocked['transcript_segments'][0].update(text=words, speaker_id_scope='socket:0')
    arm.coll.document('blocked').set(blocked)
    rows = [dict(c0), dict(c1)]
    for row in rows:
        row.pop('transcript_segments')
    copies = media_disclosure.copies
    query_cls = type(arm.coll.where(filter=FieldFilter('started_at', '>=', DAY)))
    stream = query_cls.stream
    failed_once = False

    def flaky_stream(self, *args, **kwargs):
        nonlocal failed_once
        if (
            not failed_once
            and self._limit == 65
            and any(f.field.field_path == media_disclosure.SEND_BLOCKED for f in self._field_filters)
        ):
            failed_once = True
            raise TimeoutError('transient cut query failure')
        return stream(self, *args, **kwargs)

    evidence = Mock(wraps=copies.evidence)
    monkeypatch.setattr(query_cls, 'stream', flaky_stream)
    monkeypatch.setattr(copies, 'evidence', evidence)
    load = Mock(side_effect=lambda ids: conversations.get_conversations_by_id_without_photos(uid, ids))
    views = media_disclosure.page_views(uid, rows, None, load)
    assert failed_once
    assert evidence.call_count == 2
    assert set(load.call_args.args[0]) == {'c0', 'c1'}
    assert [s['id'] for s in views['c1']['transcript_segments']] == ['c1-s1']
