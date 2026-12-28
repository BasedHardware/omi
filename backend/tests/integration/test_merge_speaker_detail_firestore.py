"""A merge must keep the speaker identities the owner could see on both source cards."""

import asyncio
from datetime import timedelta
from inspect import signature
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from database import conversations
from routers import conversations as routes
from tests.integration.test_conversations_v3_locked_closure_cost_firestore import ROOT, one_pass, owner  # noqa: F401
from utils import notification_dispatch
from utils.conversations import merge_conversations

pytestmark = pytest.mark.integration


def test_owner_reads_the_same_people_after_merging_two_cards_from_one_recording(owner, monkeypatch):  # noqa: F811
    client, user = owner
    user.set(dict(data_protection_level='standard', timezone='UTC', name='Test'))
    monkeypatch.setattr(routes, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(routes, 'require_generated_compute', lambda *args: None)
    monkeypatch.setattr(routes, 'record_product_event', lambda *args, **kwargs: None)
    # This recording has no audio objects. Keep cloud storage and push notifications
    # outside the emulator while exercising the real merge job and claim transfer.
    monkeypatch.setattr(merge_conversations, '_copy_audio_chunks_for_merge', lambda *args, **kwargs: [])
    monkeypatch.setattr(merge_conversations, 'delete_conversation_audio_files', Mock())
    monkeypatch.setattr(merge_conversations, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    completed = Mock()
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', completed)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: user.id
    app.dependency_overrides[signature(routes.merge_conversations).parameters['uid'].default.dependency] = (
        lambda: user.id
    )
    http = TestClient(app)
    records = user.collection('conversations')
    for person in ('first', 'second'):
        user.collection('people').document(person).set(dict(id=person, name=person, created_at=ROOT, updated_at=ROOT))
    # The builder splits this recording into cards. Half a second of silence
    # separates successive lines, including across the split.
    lines = [
        dict(
            id=f'line-{i}',
            text=f'We will finish the synthetic project together on day {i}.',
            start=i * 4.0,
            end=i * 4.0 + 3.5,
            speaker='SPEAKER_00',
            speaker_id=0,
            is_user=False,
            person_id='first' if i < 1800 else 'second',
        )
        for i in range(5500)
    ]
    row = dict(
        id='recording',
        uid=user.id,
        started_at=ROOT,
        created_at=ROOT,
        finished_at=ROOT + timedelta(seconds=22000),
        status='completed',
        language='en',
        recording=True,
        v3_pending=True,
        v3_pending_since=ROOT,
        claims=[],
        visibility='private',
        source='omi',
        discarded=False,
        deleted=False,
        has_content=True,
        sync_batch_session_id='session',
        data_protection_level='standard',
        structured=dict(title='Synthetic recording', overview='Meeting'),
        transcript_segments=lines,
    )
    records.document('recording').set(
        conversations.encode_conversation_for_write(user.id, row, 'standard', allow_offload=False)
    )
    build = asyncio.run(one_pass(client, user, outline_every=None))
    cards = sorted(
        [snap.to_dict() for snap in records.stream() if snap.to_dict().get('v3_derived')],
        key=lambda card: card['started_at'],
    )
    assert len(cards) >= 2, build['result']
    for card in cards[:2]:
        if card['status'] == 'processing':
            assert routes.lifecycle_service.complete(user.id, card['id'])

    def detail(cid):
        response = http.get(f'/v1/conversations/{cid}')
        assert response.status_code == 200
        return response.json()['transcript_segments']

    ids = [card['id'] for card in cards[:2]]
    before = [(line['id'], line['person_id']) for cid in ids for line in detail(cid)]
    assert {person for _, person in before} == {'first', 'second'}
    assert len({line_id for line_id, _ in before}) == len(before)
    response = http.post('/v1/conversations/merge', json=dict(conversation_ids=ids, reprocess=False))
    assert response.status_code == 200
    target = response.json()['merged_conversation_id']
    completed.assert_called_once_with(user.id, target, ids)
    stored = conversations.get_conversation(user.id, target)
    assert stored['status'] == 'completed'
    assert [(line['id'], line['person_id']) for line in stored['transcript_segments']] == before
    shown = detail(target)
    assert [(line['id'], line['person_id']) for line in shown] == before
    assert [line['speaker_id'] for line in shown] == [line['speaker_id'] for line in stored['transcript_segments']]
