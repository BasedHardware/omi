"""Exercise admission, claim transfer, cleanup and the three readers on loopback Firestore."""

import asyncio
from datetime import timedelta
import json

import pytest
from fastapi import BackgroundTasks, HTTPException, Request, Response

from google.cloud import firestore

from database import conversation_merge_jobs, conversation_tombstones, conversations, legal_holds
from database._client import get_firestore_client
from models.conversation import MergeConversationsRequest
from routers import conversations as routes
from services.users import data_export
from tests.integration.test_merge_own_audio_firestore import world  # noqa: F401
from utils.conversations import media_disclosure, merge_conversations_job

pytestmark = pytest.mark.integration


def merge(world, *ids, go_source=None):
    tasks = BackgroundTasks()
    request = MergeConversationsRequest(conversation_ids=list(ids), reprocess=False)
    result = routes.merge_conversations(request, tasks, world.uid)
    asyncio.run(tasks())
    for cid in ids:
        source = world.documents.document(cid).get()
        if cid == go_source:
            redirect = source.to_dict()
            assert redirect['deleted'] and redirect['sync_batch_session_id'] == cid
            assert redirect['sync_merged_into'] == result.merged_conversation_id
        else:
            assert not source.exists
    return result.merged_conversation_id


def seed(world):
    world.documents.parent.set({'data_protection_level': 'standard', 'time_zone': 'UTC'})
    world.ordinary('prior', (-500, 10, 1))
    world.v3('later', 'rec', 0, 60, 7)
    world.seed()


@pytest.mark.parametrize('go_source', [None, 'prior'])
def test_merged_speech(world, monkeypatch, go_source):
    seed(world)
    uid = world.uid
    if go_source:
        world.documents.document(go_source).update({'sync_batch_session_id': go_source})
    cid = merge(world, 'prior', 'later', go_source=go_source)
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


def test_source_removed_between_admission_and_worker(world):
    seed(world)
    job = conversation_merge_jobs.admit(world.uid, ['prior', 'later'], False)
    conversation_tombstones.record_deletion(world.uid, 'prior')
    outcome = asyncio.run(merge_conversations_job.run(job['job_id'], job['dispatch_generation']))
    assert outcome != 'completed'
    assert not world.documents.document(job['merge_target_id']).get().exists
    assert world.documents.document('rec').get().to_dict()['claims'][0]['conversation_id'] == 'later'


def projected_lines(world, cid):
    row = conversations.get_conversation(world.uid, cid)
    for owner in (True, False):
        view = media_disclosure.read_card(world.uid, cid, row, owner=owner).view
        yield [s['text'] for s in view['transcript_segments']] if view else None
    export = media_disclosure.project_card(world.uid, cid, row)
    yield [s['text'] for s in export['transcript_segments']] if export else None


def test_hold_after_merge_preserves_owner_text(world):
    seed(world)
    world.documents.document('emptied').set(
        dict(id='emptied', recording=True, claims=[], deleted=False, status='completed')
    )
    world.documents.document('later').update({'v3_recording_ids': firestore.ArrayUnion(['emptied'])})
    cid = merge(world, 'prior', 'later')
    ref = get_firestore_client().collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(world.uid)
    ref.set(
        dict(
            schema_version=legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
            issuer=sorted(legal_holds._AUTHORIZED_ISSUERS)[0],
            active=True,
        )
    )
    try:
        assert list(projected_lines(world, cid)) == [['Synthetic line prior.', 'Synthetic line later.'], None, None]
    finally:
        ref.delete()


@pytest.mark.parametrize('finish', [None, 0, 1])
def test_overlapping_parts_checked_before_grant(world, finish):
    world.documents.parent.set({'data_protection_level': 'standard', 'time_zone': 'UTC'})
    world.ordinary('wide', (-500, 60, 1))
    world.ordinary('short', (-480, 10, 2))
    world.v3('later', 'rec', 0, 60, 7)
    world.seed()
    short = world.documents.document('short')
    source = short.get().to_dict()
    start = source['started_at']
    if finish:
        # Place the line after the shorter span and inside the wider span.
        short.update({'transcript_segments': [{**source['transcript_segments'][0], 'start': 2, 'end': 5}]})
    short.update({'finished_at': None if finish is None else start + timedelta(seconds=finish)})
    cid = merge(world, 'wide', 'short', 'later')
    conversation_tombstones.record_deletion(world.uid, 'short')
    assert list(projected_lines(world, cid)) == [['Synthetic line later.']] * 3
