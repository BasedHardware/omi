"""Exercise admission, claim transfer, cleanup and the three readers on loopback Firestore."""

import asyncio
import json

import pytest
from fastapi import BackgroundTasks, HTTPException, Request, Response

from database import conversation_tombstones, conversations
from models.conversation import MergeConversationsRequest
from routers import conversations as routes
from services.users import data_export
from tests.integration.test_merge_own_audio_firestore import world  # noqa: F401

pytestmark = pytest.mark.integration


def merge(world, *ids):
    tasks = BackgroundTasks()
    request = MergeConversationsRequest(conversation_ids=list(ids), reprocess=False)
    result = routes.merge_conversations(request, tasks, world.uid)
    asyncio.run(tasks())
    assert all(not world.documents.document(cid).get().exists for cid in ids)
    return result.merged_conversation_id


def seed(world):
    world.documents.parent.set({'data_protection_level': 'standard', 'time_zone': 'UTC'})
    world.ordinary('prior', (-500, 10, 1))
    world.v3('later', 'rec', 0, 60, 7)
    world.seed()


def test_merged_speech(world, monkeypatch):
    seed(world)
    uid = world.uid
    cid = merge(world, 'prior', 'later')
    doc = world.documents.document(cid)
    notes = {'title': 'Both parts', 'overview': 'Both notes'}
    doc.update({'visibility': 'shared', 'structured': notes})
    monkeypatch.setattr(routes.redis_db, 'get_conversation_uid', lambda _: uid)
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda _: False)

    def check(expected, title, overview):
        req = Request({'type': 'http', 'method': 'GET', 'path': '/', 'headers': [], 'query_string': b''})
        detail = routes.get_conversation_by_id(cid, None, None, uid, False, None, Response(), req, BackgroundTasks())
        if hasattr(detail, 'body'):
            detail = json.loads(detail.body)
        shared = routes.get_shared_conversation_by_id(cid, Response()).model_dump()
        export = json.loads(''.join(data_export.iter_user_data_export(uid)))
        exported = next(c for c in export['conversations'] if c['id'] == cid)
        for row in (detail, shared, exported):
            assert [s['text'] for s in row['transcript_segments']] == [f'Synthetic line {i}.' for i in expected]
            assert row['structured']['title'] == title
            assert row['structured']['overview'] == overview

    check(['prior', 'later'], **notes)
    world.ordinary('first', (-600, 10, 2))
    world.seed()
    cid = merge(world, 'first', cid)
    world.documents.document(cid).update({'visibility': 'shared', 'structured': notes})
    check(['first', 'prior', 'later'], **notes)
    conversation_tombstones.record_deletion(uid, 'prior')
    check(['first', 'later'], '', '')


def test_deleted_before_admission(world):
    seed(world)
    conversation_tombstones.record_deletion(world.uid, 'prior')
    with pytest.raises(HTTPException) as exc:
        merge(world, 'prior', 'later')
    assert exc.value.status_code == 404
    assert not (conversations.get_conversation(world.uid, 'later').get('external_data') or {}).get('merge_metadata')


def test_rollback_restores_sources_without_granting_the_target(world, monkeypatch):
    seed(world)

    def fail(*args, **kwargs):
        raise RuntimeError('notes failed')

    monkeypatch.setattr('utils.conversations.process_conversation.process_conversation', fail)
    tasks = BackgroundTasks()
    request = MergeConversationsRequest(conversation_ids=['prior', 'later'], reprocess=True)
    result = routes.merge_conversations(request, tasks, world.uid)
    asyncio.run(tasks())
    assert not world.documents.document(result.merged_conversation_id).get().exists
    for cid in request.conversation_ids:
        assert world.documents.document(cid).get().to_dict()['status'] == 'completed'
    assert world.documents.document('rec').get().to_dict()['claims'][0]['conversation_id'] == 'later'
