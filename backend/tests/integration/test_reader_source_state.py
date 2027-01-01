"""Owner and external responses backed by loopback source documents."""

from datetime import datetime, timedelta, timezone
import time
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable
import pytest

from database import conversation_sources
from database._client import get_firestore_client
from routers import action_items, conversations, folders
from testing.firestore_read_budget import snapshot_reads, delta_reads
from tests.integration.test_merge_own_audio_firestore import world as world
from tests.integration.test_recording_intervals_emulator import DAY, recording, span
from tests.integration.test_search_chat_disclosure_firestore import save
from utils import entity_pages, review
from utils.action_item_visibility import visible_action_items
from utils.conversations import media_disclosure
from utils.mcp_server.handlers import other
from utils.summary_context import composer_default_context as composer, composer_default_context_io as context
from utils.sync.assignment import _donor_redirect_patch


@pytest.fixture
def api(world, monkeypatch):
    app = FastAPI()
    for module in (action_items, conversations, folders):
        app.include_router(module.router)
    for route in app.routes:
        for dep in getattr(getattr(route, 'dependant', None), 'dependencies', []):
            if dep.name == 'uid':
                app.dependency_overrides[dep.call] = lambda: world.uid
    monkeypatch.setattr(folders.folders_db, 'get_folder', lambda *_: True)
    with TestClient(app) as client:
        yield client


def store(world, key, *, derived=False, **fields):
    if derived:
        source = 'audio-' + key
        world.documents.document(source).set(recording(source, DAY, 2, claims=[span(0, 20, key)], v3_pending=False))
        fields.update(v3_derived=True, v3_recording_ids=[source])
    row = recording(
        key,
        DAY,
        2,
        recording=False,
        v3_pending=False,
        discarded=False,
        folder_id='sample',
        structured={'title': 'Title ' + key, 'overview': 'Notes'},
    )
    row.update(fields)
    world.documents.document(key).set(row)
    return row


def add_task(world, key, **kwargs):
    now = datetime.now(timezone.utc)
    row = dict(
        id=key,
        description='Example ' * 14,
        conversation_id=key,
        completed=False,
        created_at=now,
        updated_at=now,
        deleted=False,
        **kwargs,
    )
    world.documents.parent.collection('action_items').document(key).set(row)
    return row


@pytest.mark.parametrize('case', ['redirect', 'recording', 'processing_deferred'])
def test_retained_source(world, api, case):
    row = save(world)
    task = add_task(world, 'note')
    target = 'note'
    if case == 'redirect':
        target = 'survivor'
        store(world, target)
        world.documents.document('note').update(_donor_redirect_patch(row, target))
    else:
        world.documents.document('note').update({case: True})

    def read():
        return conversation_sources.visible_records(world.uid, [task], client=get_firestore_client())

    assert read() == [task] and visible_action_items(world.uid, [task]) == [task]
    assert api.get('/v1/action-items/note').status_code == 200
    world.documents.document(target).update({'send_blocked_spans': [span(0, 6)]})
    assert not read() and not visible_action_items(world.uid, [task])
    assert api.get('/v1/action-items/note').status_code == 404


def test_redirect_cycle(world):
    store(world, 'a', deleted=True, sync_merged_into='b')
    store(world, 'b', deleted=True, sync_merged_into='a')
    assert not visible_action_items(world.uid, [{'conversation_id': 'a'}])


def test_owner_lock(world, api):
    store(world, 'locked', is_locked=True)
    task = add_task(world, 'locked', is_locked=True)
    response = api.get('/v1/action-items?limit=50')
    assert response.status_code == 200
    assert response.json()['action_items'][0]['description'] == task['description'][:70] + '...'
    assert api.get('/v1/action-items/locked').status_code == 402
    assert not visible_action_items(world.uid, [task])
    assert visible_action_items(world.uid, [dict(task, conversation_id=None)]) == [
        dict(id='locked', completed=False, is_locked=True, description='')
    ]
    world.documents.document('locked').update({'deleted_spans': [span(0, 6)]})
    assert api.get('/v1/action-items/locked').status_code == 404


def test_secondary_evidence(world):
    store(world, 'primary')
    store(world, 'other', send_blocked_spans=[span(0, 6)])
    refs = [dict(kind='conversation', id=k) for k in ('primary', 'other')]
    item = dict(conversation_id='primary', provenance=refs, evidence_refs=refs)
    assert visible_action_items(world.uid, [item]) == [dict(item, provenance=refs[:1], evidence_refs=refs[:1])]
    assert not visible_action_items(world.uid, [dict(item, conversation_id='other')])


def test_folder_title(world, api):
    store(world, 'locked', is_locked=True)
    store(world, 'card', derived=True)
    rows = api.get('/v1/folders/sample/conversations').json()
    card = next(row for row in rows if row['id'] == 'locked')
    assert card['structured']['title'] == 'Title locked'
    assert not card['transcript_segments'] and not card['structured']['overview']


def test_owner_title(world, api, monkeypatch):
    store(world, 'note', derived=True, deleted_spans=[span(0, 6)])
    monkeypatch.setattr(conversations.conversations_db, '_sync_conversation_search_index', Mock())
    for suffix in ('title?title=My+name', 'starred?starred=true'):
        response = api.patch('/v1/conversations/note/' + suffix)
        assert response.status_code == 200
        assert response.json()['conversation']['structured']['title'] == 'My name'
        assert 'Notes' not in response.text


@pytest.mark.parametrize('derived', [True, False])
def test_prior_notes(world, derived):
    store(
        world,
        'past',
        derived=derived,
        sync_content_revision=1,
        manual_speaker_assignments={'speakers': {'0': {'person_id': 'person', 'speaker_id': 0, 'generation': 1}}},
    )
    start = DAY + timedelta(days=1)

    def prior():
        return context.prior(
            world.uid,
            [dict(id='new', started_at=start, finished_at=start + timedelta(hours=1))],
            ['person'],
            composer.ReadBudget(time.monotonic() + 8),
            firestore_client=get_firestore_client(),
        )

    assert [r['title'] for r in prior()] == ['Title past']
    world.documents.document('past').update({'deleted_spans': [span(0, 6)]})
    assert prior() == []


def test_review_incomplete(world, monkeypatch):
    store(world, 'note', derived=True)
    monkeypatch.setattr(media_disclosure, '_load', Mock(side_effect=ServiceUnavailable('offline')))
    status = {}
    assert review._review_conversation(world.uid, 'note', status) is None
    assert status['incomplete']


def test_multiple_samples(world, monkeypatch):
    store(world, 'note')
    person = dict(speech_sample_source={'conversation_id': 'note'}, speech_sample_transcripts=['older', 'latest'])
    monkeypatch.setattr(other.users_db, 'get_people', lambda uid: [person])

    def quotes():
        return other.get_people(world.uid, {})['people'][0]['speech_sample_transcripts']

    assert quotes() == ['older', 'latest']
    store(world, 'other', is_locked=True)
    assert quotes() == ['latest']
    world.documents.document('note').update({'v3_text_erased': True})
    assert quotes() == []


def test_sparse_page_cost(world, api):
    rows = []
    for i in range(50):
        key = f'card{i}'
        store(world, key, derived=True)
        rows.append(add_task(world, key))
    for read, baseline in (
        (lambda: api.get('/v1/action-items?limit=50').json()['action_items'], 54),
        (lambda: conversation_sources.visible_records(world.uid, rows, client=get_firestore_client()), 1),
        (lambda: api.get('/v1/folders/sample/conversations?limit=50').json(), 101),
        (lambda: entity_pages._entity_page_conversation_page(world.uid)[0], 101),
    ):
        before = snapshot_reads()
        assert len(read()) == 50
        assert delta_reads(before).reads <= baseline + 10


@pytest.mark.parametrize(
    'field',
    [
        'is_locked',
        'is_deleted',
        'v3_owner_deleted',
        'v3_text_erased',
        'v3_audio_erased',
        'v3_recording_text_erased',
        'pre_pairing_quarantined',
        'deleted_spans',
        'send_blocked_spans',
    ],
)
def test_sparse_fallback(world, field):
    rows = []
    for i in range(10):
        key = f'c{i}'
        store(world, key, derived=True)
        rows.append({'conversation_id': key})
    world.documents.document('c0').update({field: [span(0, 6)] if field.endswith('spans') else True})
    assert conversation_sources.visible_records(world.uid, rows, client=get_firestore_client()) == rows[1:]


def test_sparse_failure_still_checks_sources(world, monkeypatch):
    from google.cloud.firestore_v1.query import Query

    rows = []
    for i in range(10):
        store(world, str(i), is_locked=i == 0)
        rows.append(dict(conversation_id=str(i)))
    real = Query.stream

    def fail_sparse(query, *args, **kwargs):
        if query._parent.id == 'conversations':
            raise ServiceUnavailable('offline')
        return real(query, *args, **kwargs)

    monkeypatch.setattr(Query, 'stream', fail_sparse)
    assert conversation_sources.visible_records(world.uid, rows, client=get_firestore_client()) == rows[1:]


def test_sparse_underlying_recording_removed(world):
    rows = []
    for i in range(10):
        store(world, str(i), derived=True)
        rows.append(dict(conversation_id=str(i)))
    world.documents.parent.collection('deleted_conversations').document('audio-0').set({'deleted': True})
    assert conversation_sources.visible_records(world.uid, rows, client=get_firestore_client()) == rows[1:]
