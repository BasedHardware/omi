"""Owner and external responses backed by loopback source documents."""

from datetime import datetime, timedelta, timezone
import time
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable
import pytest

from database import conversation_sources
from database.conversation_markers import ConversationMarkersUnavailable
from database._client import get_firestore_client
from routers import action_items, conversations, folders, users
from testing.firestore_read_budget import snapshot_reads, delta_reads
from tests.integration.test_merge_own_audio_firestore import world as world
from tests.integration.test_realtime_disclosure_emulator import delivery as delivery
from tests.integration.test_recording_intervals_emulator import DAY, recording, span
from tests.integration.test_search_chat_disclosure_firestore import save
from utils import entity_pages, review
from utils.action_item_visibility import visible_action_items
from utils.conversations import media_disclosure
from utils.mcp_server.handlers import other
from utils.other.account_gate_app import register_account_gate_handlers
from utils.other.list_budget import ListReadBudget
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
        # The six sparse withdrawal fields each need an independent range query.
        assert delta_reads(before).reads <= baseline + 12


@pytest.fixture
def recap_api(world):
    app = FastAPI()
    register_account_gate_handlers(app)
    app.include_router(users.router)
    app.dependency_overrides[users.auth.get_current_user_uid] = lambda: world.uid
    with TestClient(app) as client:
        yield client


def test_recap_page_checks_live_recording_changes(world, recap_api, monkeypatch):
    recaps = world.documents.parent.collection('daily_summaries')
    for i in range(31):
        key = f'card{i}'
        store(world, key, derived=True)
        refs = [{'id': key}, {'id': 'shared'}]
        recaps.document(key).set(
            dict(id=key, date=(DAY - timedelta(days=i)).date().isoformat(), conversation_refs=refs)
        )
    store(world, 'shared', derived=True)
    client = get_firestore_client()
    original = client.get_all
    transcripts = []

    def read(refs, **kwargs):
        if 'transcript_segments' in (kwargs.get('field_paths') or ()):
            transcripts.extend(ref.id for ref in refs)
        return original(refs, **kwargs)

    monkeypatch.setattr(client, 'get_all', read)

    def page():
        transcripts.clear()
        response = recap_api.get('/v1/users/daily-summaries?limit=30&offset=0')
        assert response.status_code == 200
        return [row['id'] for row in response.json()['summaries']]

    before = snapshot_reads()
    assert page() == [f'card{i}' for i in range(30)]
    assert delta_reads(before).reads <= 30 + 13
    store(world, 'older', v3_audio_erased=DAY)
    assert page() == [f'card{i}' for i in range(30)]
    assert not transcripts
    backing = world.documents.document('audio-card0')
    backing.update({'is_locked': True})
    assert page() == [f'card{i}' for i in range(1, 31)]
    backing.update({'is_locked': False, 'v3_text_erased': DAY})
    before = snapshot_reads()
    assert page() == [f'card{i}' for i in range(1, 31)]
    assert delta_reads(before).reads < 60
    assert set(transcripts) == {'card0', 'card30', 'shared'}

    markers = world.documents.parent.collection('deleted_conversations')
    markers.document('old').set({'deleted': True})
    assert page() == [f'card{i}' for i in range(1, 31)]
    assert set(transcripts) == {'card0', 'card30', 'shared'}
    world.documents.document('audio-card1').update({'claims': [span(0, 20, 'card1'), span(0, 20, 'old')]})
    world.documents.document('card2').update({'id': 'old'})
    assert page() == [f'card{i}' for i in range(3, 31)]
    assert set(transcripts) == {'card0', 'card1', 'card2', 'card30', 'shared'}
    markers.document('audio-shared').set({'deleted': True})
    assert page() == []


@pytest.mark.parametrize('cause', ['DeadlineExceeded', 'KeyError', 'short_once'])
def test_recap_recording_batch_retry(world, recap_api, monkeypatch, caplog, cause):
    store(world, 'one', derived=True)
    world.documents.parent.collection('daily_summaries').document('one').set(
        dict(id='one', date=DAY.date().isoformat(), conversation_refs=[{'id': 'one'}])
    )
    client = get_firestore_client()
    original = client.get_all
    attempts = []

    def read(refs, **kwargs):
        if any(ref.id == 'audio-one' for ref in refs):
            attempts.append(kwargs['timeout'])
            if cause == 'DeadlineExceeded':
                raise DeadlineExceeded('private provider detail')
            if cause != 'short_once' or len(attempts) == 1:
                return []
        return original(refs, **kwargs)

    monkeypatch.setattr(client, 'get_all', read)
    response = recap_api.get('/v1/users/daily-summaries?limit=30&offset=0')
    assert attempts == [2, 2]
    if cause == 'short_once':
        assert response.status_code == 200
        assert [row['id'] for row in response.json()['summaries']] == ['one']
        return
    assert response.status_code == 503
    assert f'recap recording batch unavailable cause={cause}' in caplog.messages
    assert 'private provider detail' not in caplog.text and 'audio-one' not in caplog.text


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
    for i in range(31):
        key = f'c{i}'
        store(world, key, derived=True)
        rows.append({'conversation_id': key})
    world.documents.document('c0').update({field: [span(0, 6)] if field.endswith('spans') else True})
    assert conversation_sources.visible_records(world.uid, rows, client=get_firestore_client()) == rows[1:]


def test_sparse_failure_still_checks_sources(world, monkeypatch):
    from google.cloud.firestore_v1.query import Query

    rows = []
    for i in range(31):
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
    for i in range(31):
        store(world, str(i), derived=True)
        rows.append(dict(conversation_id=str(i)))
    world.documents.parent.collection('deleted_conversations').document('audio-0').set({'deleted': True})
    assert conversation_sources.visible_records(world.uid, rows, client=get_firestore_client()) == rows[1:]


@pytest.mark.parametrize(
    'case',
    [
        'neighbor',
        'own',
        'alias',
        'missing',
        'unclaimed',
        'reclaimed',
        'owner',
        'decode',
        'v3_audio_erased',
        'v3_text_erased',
        'is_deleted',
        'v3_recording_text_erased',
        'v3_owner_deleted',
        'v3_audio_purge_pending',
    ],
)
def test_batch_agrees_with_single_source(world, api, case):
    keys = [f'note{i}' for i in range(12)]
    for key in keys:
        store(world, key, derived=True)
    first = keys[0]
    card = world.documents.document(first)
    backing = world.documents.document('audio-' + first)
    if case in ('neighbor', 'own', 'alias'):
        world.documents.parent.collection('deleted_conversations').document('gone').set({'deleted': True})
        if case == 'neighbor':
            backing.update({'claims': [span(0, 20, first), span(0, 20, 'gone')]})
        elif case == 'own':
            card.update({'claims': [span(0, 20, 'gone')]})
        else:
            card.update({'id': 'gone'})
    elif case == 'missing':
        backing.delete()
    elif case in ('unclaimed', 'reclaimed'):
        backing.update({'claims': [] if case == 'unclaimed' else [span(0, 20, 'other')]})
    elif case == 'owner':
        card.update({'owner_uid': 'other'})
    elif case == 'decode':
        card.update({'transcript_segments': b'invalid', 'transcript_segments_compressed': True})
    else:
        card.update({case: DAY})

    rows = [dict(conversation_id=key) for key in keys]
    for subset in (rows[:1], rows):
        assert conversation_sources.visible_records(world.uid, subset, client=get_firestore_client()) == subset[1:]
        assert visible_action_items(world.uid, subset) == subset[1:]
    assert set(entity_pages._entity_page_conversation_page(world.uid)[0]) == set(keys[1:])
    cards = api.get('/v1/folders/sample/conversations').json()
    assert {c['id'] for c in cards} == set(keys[1:])


@pytest.mark.parametrize('case', ['clean', 'donor', 'lock', 'marker', 'markers'])
def test_history_cost(world, api, case):
    rows = []
    for i in range(50):
        key = f'card{i}'
        store(world, key, derived=True)
        rows.append(add_task(world, key))
    if case in ('marker', 'markers'):
        for key in ['old'] if case == 'marker' else ['old', 'older']:
            world.documents.parent.collection('deleted_conversations').document(key).set({'deleted': True})
    elif case == 'donor':
        store(world, 'old', deleted=True, sync_merged_into='card1', folder_id=None)
    elif case == 'lock':
        store(world, 'old', is_locked=True, folder_id=None)
    marked = case in ('marker', 'markers')
    for read, ceiling in (
        (lambda: api.get('/v1/action-items?limit=50').json()['action_items'], 165 if marked else 69),
        (
            lambda: conversation_sources.visible_records(world.uid, rows, client=get_firestore_client()),
            110 if marked else 16,
        ),
        (lambda: api.get('/v1/folders/sample/conversations').json(), 110),
        (lambda: entity_pages._entity_page_conversation_page(world.uid)[0], 110),
    ):
        before = snapshot_reads()
        assert len(read()) == 50
        assert delta_reads(before).reads <= ceiling


def test_projection_and_locked_donor(world, api):
    from utils.action_item_visibility import visible_projection

    store(world, 'primary')
    store(world, 'other', send_blocked_spans=[span(0, 6)])
    store(world, 'survivor', is_locked=True)
    store(world, 'donor', deleted=True, is_locked=True, sync_merged_into='survivor')
    locked = add_task(world, 'donor', is_locked=True)
    refs = [dict(kind='conversation', id=k) for k in ('primary', 'other')]
    mixed = dict(conversation_id='primary', provenance=refs, evidence_refs=refs, source_conversation_id='other')
    expected = dict(conversation_id='primary', provenance=refs[:1], evidence_refs=refs[:1])
    assert api.get('/v1/action-items/donor').status_code == 402
    assert not visible_action_items(world.uid, [locked])
    assert visible_projection(world.uid, [locked, mixed, dict(mixed, conversation_id='other')], []) == (
        [locked, expected],
        [],
        False,
    )
    candidate = dict(candidate_id='suggestion', evidence_refs=refs)
    assert visible_projection(world.uid, [candidate], [])[0] == [dict(candidate, evidence_refs=refs[:1])]
    world.documents.document('survivor').update({'v3_audio_erased': DAY})
    assert api.get('/v1/action-items/donor').status_code == 404


@pytest.mark.parametrize(
    'flag',
    [
        'v3_audio_erased',
        'v3_text_erased',
        'v3_owner_deleted',
        'v3_recording_text_erased',
        'is_deleted',
        'v3_audio_purge_pending',
    ],
)
def test_sparse_withdrawal_types(world, flag):
    from database.generation_sources import clean_account, flagged

    for value in (False, None, True, DAY):
        store(world, 'primary', **{flag: value})
        assert clean_account(world.uid) is (not value)
        assert flagged(world.uid, client=get_firestore_client()) == ({'primary'} if value else set())


@pytest.mark.asyncio
@pytest.mark.parametrize('consumer', [False, True])
@pytest.mark.parametrize('claimed', [False, True])
async def test_live_cost_and_mask(world, delivery, monkeypatch, consumer, claimed):
    from database import conversations as storage
    from routers import pusher
    from utils import app_integrations, webhooks

    app, post = delivery
    app.uid = world.uid
    if not consumer:
        monkeypatch.setattr(app_integrations, 'get_available_apps', lambda *a, **kw: [])
        monkeypatch.setattr(webhooks, 'user_webhook_status_db', lambda *_: False)
    store(world, 'live', recording=claimed, claims=[span(0, 6, 'preview')] if claimed else [])
    lookup = Mock(wraps=storage.get_conversation_raw_snapshot)
    monkeypatch.setattr(storage, 'get_conversation_raw_snapshot', lookup)
    before = snapshot_reads()
    await pusher._dispatch_transcript_item(world.uid, [{'text': ' continuing'}], 'live')
    assert post.await_count == (2 if consumer else 0)
    if consumer:
        lookup.assert_called_once()
        mask = lookup.call_args.kwargs['field_paths']
        assert 'claims' in mask and 'transcript_segments' not in mask
    else:
        assert delta_reads(before).reads == 0
        lookup.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case',
    [
        'is_deleted',
        'v3_owner_deleted',
        'v3_text_erased',
        'v3_recording_text_erased',
        'v3_audio_erased',
        'v3_audio_purge_pending',
        'pre_pairing_quarantined',
        'is_locked',
        'deleted',
        'owner_time',
        'audio_time',
        'text_time',
        'deleted_spans',
        'send_blocked_spans',
        'hidden',
        'untrusted',
        'donor',
        'alias',
        'backing_marker',
        'backing_cut',
        'backing_erased',
        'neighbor',
        'own',
        'malformed',
    ],
)
async def test_live_restricted_batches(world, delivery, case):
    from routers import pusher

    app, post = delivery
    app.uid = world.uid
    store(world, 'live', derived=True)
    doc = world.documents.document('live')
    source = world.documents.document('audio-live')
    markers = world.documents.parent.collection('deleted_conversations')
    if case in ('neighbor', 'alias', 'own', 'backing_marker'):
        markers.document('audio-live' if case == 'backing_marker' else 'removed').set({'deleted': True})
    if case == 'neighbor':
        source.update({'claims': [span(0, 20, 'live'), span(0, 20, 'removed')]})
    elif case == 'own':
        doc.update({'claims': [span(0, 20, 'removed')]})
    elif case == 'alias':
        doc.update({'id': 'removed'})
    elif case == 'backing_cut':
        source.update({'deleted_spans': [span(0, 6)]})
    elif case == 'backing_erased':
        source.update({'v3_text_erased': True})
    elif case == 'untrusted':
        world.documents.parent.set({'created_at': DAY + timedelta(days=1)}, merge=True)
        doc.update({'capture_time_trust': 'untrusted'})
    elif case == 'donor':
        store(world, 'target')
        doc.update({'deleted': True, 'sync_merged_into': 'target'})
    elif case != 'backing_marker':
        changes = {
            'owner_time': {'v3_owner_deleted': DAY},
            'audio_time': {'v3_audio_erased': DAY},
            'text_time': {'v3_text_erased': DAY},
            'deleted_spans': {'deleted_spans': [span(0, 6)]},
            'send_blocked_spans': {'send_blocked_spans': [span(0, 6)]},
            'hidden': {'home_hidden_reason': 'pre_account_untrusted_capture'},
            'malformed': {'deleted_spans': 'invalid'},
        }
        doc.update(changes.get(case, {case: True}))
    await pusher._dispatch_transcript_item(world.uid, [dict(id='fragment', text='words', start=0, end=1)], 'live')
    post.assert_not_awaited()


@pytest.mark.parametrize('case', ['neighbor', 'own', 'alias', 'timestamp', 'lock', 'donor'])
def test_large_page_checks_sparse_exceptions(world, case):
    rows = [dict(conversation_id=f'note{i}') for i in range(50)]
    for row in rows:
        store(world, row['conversation_id'], derived=True)
    note = world.documents.document('note0')
    backing = world.documents.document('audio-note0')
    if case in ('neighbor', 'own', 'alias'):
        world.documents.parent.collection('deleted_conversations').document('gone').set({'deleted': True})
    if case == 'neighbor':
        backing.update({'claims': [span(0, 20, 'note0'), span(0, 20, 'gone')]})
    elif case == 'own':
        note.update({'claims': [span(0, 20, 'gone')]})
    elif case == 'alias':
        note.update({'id': 'gone'})
    elif case == 'timestamp':
        backing.update({'v3_text_erased': DAY})
    elif case == 'lock':
        backing.update({'is_locked': True})
    else:
        store(world, 'survivor', is_locked=True)
        note.update({'deleted': True, 'sync_merged_into': 'survivor'})
    assert conversation_sources.visible_records(world.uid, rows, client=get_firestore_client()) == rows[1:]
    assert visible_action_items(world.uid, rows) == rows[1:]


def test_workstream_responses_use_filtered_rows(world):
    from database.workstreams import _task_responses_from_snapshots

    store(world, 'primary')
    store(world, 'secondary', v3_owner_deleted=True)
    store(world, 'paid', is_locked=True)
    refs = [dict(kind='conversation', id=k, scope='canonical') for k in ('primary', 'secondary')]
    add_task(world, 'primary', provenance=refs)
    paid = add_task(world, 'paid')
    items, _, incomplete = _task_responses_from_snapshots(
        world.documents.parent.collection('action_items').stream(),
        uid=world.uid,
        client=get_firestore_client(),
        events=[],
        context='workstream',
    )
    assert not incomplete
    shown = {item.id: item for item in items}
    assert [ref.id for ref in shown['primary'].provenance] == ['primary']
    assert shown['paid'].is_locked and shown['paid'].description == paid['description'][:70] + '...'


def test_analytics_checks_document_marker_with_different_stored_id(world, api):
    store(world, 'note', id='legacy')
    url = '/v1/conversations/note/analytics'
    assert api.get(url).status_code == 200
    world.documents.parent.collection('deleted_conversations').document('note').set({'id': 'note'})
    assert api.get(url).status_code == 404


def test_plain_locked_folder_keeps_only_title(world, api):
    store(world, 'locked', is_locked=True, user_overview='Private notes')
    response = api.get('/v1/folders/sample/conversations')
    assert response.status_code == 200
    card = response.json()[0]
    assert card['structured']['title'] == 'Title locked'
    assert not card['structured']['overview'] and not card.get('user_overview')
    assert not card['transcript_segments']


def test_deferred_entity_page_row_is_withheld(world):
    store(world, 'ordinary')
    store(world, 'deferred', processing_deferred=True)
    kept, withheld = entity_pages._entity_page_conversation_page(world.uid)
    assert 'ordinary' in kept
    assert 'deferred' not in kept and 'deferred' in withheld


def test_deleted_secondary_evidence_without_primary(world):
    store(world, 'kept')
    world.documents.parent.collection('deleted_conversations').document('removed').set({'id': 'removed'})
    refs = [dict(kind='conversation', id=key) for key in ('kept', 'removed')]
    row = dict(source_conversation_id='removed', provenance=refs, evidence_refs=refs)
    assert visible_action_items(world.uid, [row]) == [dict(provenance=refs[:1], evidence_refs=refs[:1])]


def test_receiptless_person_checks_account_even_for_one_sample(world, monkeypatch):
    person = dict(speech_sample_transcripts=['legacy'])
    monkeypatch.setattr(other.users_db, 'get_people', lambda uid: [person])

    def quotes():
        return other.get_people(world.uid, {})['people'][0]['speech_sample_transcripts']

    assert quotes() == ['legacy']
    person['speech_sample_transcripts'] = [str(n) for n in range(7)]
    assert quotes() == ['0', '1', '2', '3', '4']
    store(world, 'restricted', is_locked=True)
    assert not quotes()


def test_star_with_blank_title_and_no_structured_notes(world, api, monkeypatch):
    row = store(world, 'note', user_title='')
    row.pop('structured')
    world.documents.document('note').set(row)
    monkeypatch.setattr(conversations.conversations_db, '_sync_conversation_search_index', Mock())
    response = api.patch('/v1/conversations/note/starred?starred=true')
    assert response.status_code == 200
    assert response.json()['conversation']['structured']['title'] == ''


def test_owner_list_checks_recordings_across_batches(world, api, monkeypatch):
    keys = [f'card{i:03}' for i in range(100)]
    for key in keys:
        store(world, key, derived=True)
        add_task(world, key)
    markers = world.documents.parent.collection('deleted_conversations')
    markers.document('alias').set({'deleted': True})
    world.documents.document(keys[0]).update({'id': 'alias'})
    world.documents.document('audio-' + keys[49]).update({'v3_audio_erased': DAY})
    world.documents.document('audio-' + keys[50]).update({'claims': []})
    expected = set(keys) - {keys[0], keys[49], keys[50]}
    client = get_firestore_client()
    original = client.get_all
    transcripts = []

    def read(refs, **kwargs):
        if 'transcript_segments' in (kwargs.get('field_paths') or ()):
            transcripts.extend(ref.id for ref in refs)
        return original(refs, **kwargs)

    monkeypatch.setattr(client, 'get_all', read)
    ids = api.get('/v1/action-items/ids?completed=false')
    assert ids.status_code == 200 and set(ids.json()['ids']) == expected
    assert set(transcripts) == set(keys) - expected
    # All clocks overlap. A new cut makes every card without a negative
    # sync hint require its lines, even on the next poll of the same IDs.
    transcripts.clear()
    world.documents.document(keys[99]).update({'send_blocked_spans': [span(0, 6)]})
    expected.remove(keys[99])
    ids = api.get('/v1/action-items/ids?completed=false')
    assert ids.status_code == 200 and set(ids.json()['ids']) == expected
    assert set(keys) <= set(transcripts)
    page = api.get('/v1/action-items?limit=100&completed=false')
    assert page.status_code == 200 and not page.json()['truncated']
    assert {row['id'] for row in page.json()['action_items']} == expected


@pytest.mark.parametrize('failure', ['damaged_deletion_evidence', 'short_read', 'timeout'])
def test_unreadable_deletion_evidence_only_permits_partial_task_display(world, caplog, monkeypatch, failure):
    user = world.documents.parent
    user.collection('deleted_conversations').document('part').set({'deleted_at': DAY})
    synced = store(world, 'phone')
    segments = synced['transcript_segments']
    assert isinstance(segments, list)
    for segment in segments:
        segment['speaker_id_scope'] = 'sync:wal-1'
    world.documents.document('phone').set(synced)
    store(world, 'other')
    rid = '11223344-0000-4000-8000-000000000000'
    damaged = recording(
        rid,
        DAY,
        3,
        v3_pending=False,
        deleted=True,
        deleted_spans=[span(0, 22)],
        transcript_segments=b'synthetic',
        transcript_segments_compressed=True,
    )
    world.documents.document(rid).set(damaged)
    safe = {'conversation_id': 'other'}
    rows = [safe, {'conversation_id': 'phone'}, dict(safe, evidence=[{'conversation_id': 'phone'}])]
    client = get_firestore_client()
    get_all = client.get_all

    def read(refs, **kwargs):
        if [ref.id for ref in refs] == [rid] and 'transcript_segments' in (kwargs.get('field_paths') or ()):
            if failure == 'timeout':
                raise DeadlineExceeded('private provider message')
            if failure == 'short_read':
                return []
        return get_all(refs, **kwargs)

    monkeypatch.setattr(client, 'get_all', read)
    for budget in (None, ListReadBudget.for_request(None, route='memories')):
        with pytest.raises(ConversationMarkersUnavailable, match='Conversation sources unavailable'):
            conversation_sources.visible_records(world.uid, rows, client=client, budget=budget)
    budget = ListReadBudget.for_request(None, route='action-items')
    assert visible_action_items(world.uid, [safe, rows[1]], client=client, budget=budget, owner=True) == [safe]
    assert [r.getMessage() for r in caplog.records if r.name == 'database.memory_source_diagnostics'] == [
        f'memory source verification failure={failure} conversation_id={rid}'
    ]
    assert budget.truncated
