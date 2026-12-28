"""Per-card list admission and source membership on loopback Firestore."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from threading import Barrier
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import InvalidArgument
from google.cloud import firestore

from database import conversation_batch_purge_jobs as jobs
from database import card_list_review, conversation_merge_jobs, conversations
from database import _client, conversation_tombstones as tombstones, conversations_v3 as store
from database import conversations_v3_rederive as rederive
from database.conversations_v3_sync_repair import repair
from routers import conversations as routes, developer, conversation_tasks, recording_speakers
from tests.integration import test_conversations_v3_sync_custody_firestore as custody
from utils.sync.assignment import assign_in_transaction
from tests.integration.test_conversations_v3_unchanged_writes_firestore import projection_pass, projection_rows
from tests.integration.test_list_projection_firestore import page as page, seed
from tests.integration.test_integration_deleted_pieces_emulator import _row, _claim
from tests.integration.test_smart_merge_deleted_marker_emulator import EARLIER, NEWER, pair as pair
from utils.conversations import media_disclosure
from utils.enrichment.admission import ConversationAbsorbed
from utils.home_feed import list_transcript

FIELD = 'v3_list_review'


def fail_first_commit(monkeypatch):
    commit = getattr(tombstones, '_in_transaction')
    attempts = []

    def limited(*args, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            raise InvalidArgument('maximum entity size is 1048576 bytes')
        return commit(*args, **kwargs)

    monkeypatch.setattr(tombstones, '_in_transaction', limited)


def check_routes(user, http, monkeypatch):
    detail = http.get('/v1/conversations/card')
    assert detail.status_code in (200, 404)
    expected = [detail.json()['transcript_segments']] if detail.status_code == 200 else []

    def check(rows):
        assert [row['transcript_segments'] for row in rows if row['id'] == 'card'] == expected

    for mode in ('legacy', 'indexed'):
        for version in ('0', list_transcript.VERSION):
            response = http.get(
                '/v1/conversations',
                headers={
                    routes.list_page_headers.HOME_MODE_HEADER: mode,
                    list_transcript.HEADER: version,
                },
            )
            assert response.status_code == 200, response.text
            check(response.json())
    for url in ('folders/f/conversations', 'conversations?starred=true', 'conversations?include_discarded=true'):
        response = http.get('/v1/' + url)
        assert response.status_code == 200, response.text
        check(response.json())
    monkeypatch.setattr(routes.vector_db, 'index', object())
    monkeypatch.setattr(routes, 'search_transcript_conversation_ids', AsyncMock(return_value=['card']))
    for vector in (False, True):
        monkeypatch.setattr(routes, 'pinecone_enabled', lambda: vector)
        monkeypatch.setattr(
            routes,
            'search_conversations',
            lambda **kwargs: dict(
                items=[] if vector else [dict(id='card')], current_page=1, total_pages=1, per_page=10
            ),
        )
        response = http.post('/v1/conversations/search', json={'query': 'retained'})
        assert response.status_code == 200, response.text
        check(response.json()['items'])


@pytest.mark.parametrize(
    'case', ['shared', 'held', 'unclaimed', 'transferred', 'missing', 'redirect', 'alias', 'capacity']
)
def test_atomic_membership(page, monkeypatch, case):
    user, http = page
    seed(user, 0, 1, 10)
    rows = user.collection('conversations')
    source, card, other = (rows.document(key) for key in ('source', 'card', 'other'))
    original = source.get().to_dict()
    claims = original['claims']
    claims[1]['start'] = claims[0]['start']
    source.update({'claims': claims})
    if case == 'unclaimed':
        source.update({'claims': claims[:1]})
    if case == 'transferred':
        other.update({'v3_claims_transferred_to': 'card'})
    if case == 'missing':
        source.delete()
    if case == 'redirect':
        rows.document('canonical').set({**original, 'id': 'canonical', 'sync_merged_from': ['source']})
        source.update({'claims': [], 'deleted': True, 'sync_merged_into': 'canonical'})
        card.update({'v3_recording_ids': ['canonical']})
    if case == 'alias':
        rows.document('canonical').set(
            {**original, 'id': 'canonical', 'sync_merged_from': ['source'], 'claims': claims[:1]}
        )
        source.update({'claims': [], 'deleted': True, 'sync_merged_into': 'canonical'})
        other.update({'v3_recording_ids': ['canonical']})
    if case == 'capacity':
        fail_first_commit(monkeypatch)
        tombstones.record_deletion(user.id, 'other')
        assert [c['conversation_id'] for c in source.get().get('claims')] == ['card']
    else:
        tombstones.accept_deletion(user.id, 'other', legal_hold_deferred=case == 'held', arm_erasure=case != 'held')
    marker = user.collection('deleted_conversations').document('other').get()
    if case == 'capacity':
        finish(user)
    else:
        assert card.get().update_time == marker.update_time
    assert card.get().to_dict().get(FIELD) is True
    assert 'updated_at' not in card.get().to_dict()
    if case == 'alias':
        source = rows.document('canonical')
    if case not in ('missing', 'capacity'):
        assert source.get().get(FIELD) and source.get().update_time == marker.update_time
    if case in ('shared', 'held'):
        assert not source.get().to_dict().get('send_blocked_spans')
    check_routes(user, http, monkeypatch)


@pytest.mark.parametrize('shape', ['lines', 'empty', 'wide'])
def test_fill_after_review(page, monkeypatch, shape):
    user, http = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    card = rows.document('card')
    good = card.get().to_dict()
    for index in (1, 2):
        key = f'good{index}'
        rows.document(key).set(
            {
                **good,
                'id': key,
                'created_at': good['created_at'] - timedelta(minutes=index),
                'v3_recording_ids': ['different'],
            }
        )
    tombstones.record_deletion(user.id, 'other')
    if shape == 'lines':
        card.update({'transcript_segments': b'invalid'})
    elif shape == 'wide':
        monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '100')
        card.update({'v3_recording_ids': ['source', *(str(i) for i in range(101))]})
    else:
        rows.document('source').update({'v3_audio_erased': True})
    for size in [1, 50, 100]:
        for endpoint in ['conversations', 'folders/f/conversations', 'conversations?include_discarded=true']:
            for mode in ('legacy', 'indexed'):
                headers = {'X-Omi-Home-Page-Mode': mode, list_transcript.HEADER: list_transcript.VERSION}
                url = '/v1/' + endpoint + ('&' if '?' in endpoint else '?') + f'limit={size}'
                result = http.get(url, headers=headers)
                assert result.status_code == 200, result.text
                assert [item['id'] for item in result.json()] == ['good1', 'good2'][:size]
                if size == 1:
                    if endpoint.startswith('folders'):
                        params = {'offset': 1}
                    elif mode == 'indexed' and endpoint == 'conversations':
                        params = {'cursor': result.headers['X-Omi-Next-Cursor']}
                    else:
                        params = {'offset': int(result.headers['X-Omi-Conversation-Page-Size'])}
                    second = http.get(
                        url,
                        headers=headers,
                        params={
                            **params,
                            'limit': size,
                            **({'include_discarded': True} if 'include_discarded' in url else {}),
                        },
                    )
                    assert [item['id'] for item in second.json()] == ['good2']


def test_unmarked_page_does_no_source_work(page, monkeypatch):
    user, http = page
    seed(user, 0, 2, 10)
    user.collection('deleted_conversations').document('different').set({'id': 'different'})
    monkeypatch.setattr(media_disclosure, '_load', lambda *args, **kw: pytest.fail('unexpected read'))
    assert len(http.get('/v1/conversations').json()) == 2


@pytest.mark.parametrize('first', ['projection', 'accept'])
def test_projection_order_and_rebuild(page, first):
    user, _ = page
    seed(user, 0, 2, 10)
    client = _client.get_firestore_client()
    row = {**projection_rows(1)[0], 'v3_recording_ids': ['source']}
    ref = user.collection('conversations').document(row['id'])
    if first == 'projection':
        projection_pass((client, user), [row], [], ['source'])
    tombstones.accept_deletion(user.id, 'other')
    projection_pass((client, user), [row], [], ['source'])
    assert ref.get().to_dict().get(FIELD) is True
    projection_pass((client, user), [{**row, FIELD: False}], [], ['source'])
    assert ref.get().to_dict().get(FIELD) is True
    prior = ref.get().to_dict()
    prior.pop(FIELD)
    ref.update({'v3_rederive_live_run': 'run'})
    entry = {'id': ref.id, 'raw': prior, 'baseline': rederive.owner_surface(ref.get().to_dict())}
    rederive.undo_live_rederive(user.id, [], 'run', [entry], firestore_client=client)
    assert ref.get().to_dict().get(FIELD) is True


def test_manual_transfer_after_acceptance(page):
    user, _ = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    tombstones.accept_deletion(user.id, 'other')
    target = rows.document('target')
    target.set({'id': 'target', 'v3_recording_ids': []})
    store.transfer_claims(user.id, [rows.document('card').get().to_dict()], target.get().to_dict())
    assert target.get().to_dict().get(FIELD) is True


def test_smart_absorb_leaves_ordinary_survivor_unmarked(pair):
    pair.row(NEWER).update({FIELD: True, 'v3_recording_ids': ['source']})
    with pytest.raises(ConversationAbsorbed):
        pair.finish()
    row = pair.stored()[EARLIER]
    assert not row.get(FIELD)


def test_sync_repair_and_rollback(page):
    user, _ = page
    client = _client.get_firestore_client()
    rows = user.collection('conversations')
    custody.seed((client, user, rows))
    late, early = rows.document('late'), rows.document('early')
    late.update({'deleted': True, 'discarded': True, 'sync_merged_into': 'early'})
    early.update(
        {
            'sync_merged_from': ['late'],
            'transcript_segments': [
                *early.get().to_dict()['transcript_segments'],
                {**late.get().to_dict()['transcript_segments'][0], 'start': 180, 'end': 200},
            ],
        }
    )
    rows.document('late').update({FIELD: True})
    receipt = repair(client, user.id, 'late')['receipt']
    assert repair(client, user.id, 'late', mode='apply', receipt=receipt)['outcome'] == 'applied'
    assert rows.document('card').get().to_dict().get(FIELD) is True
    assert early.get().get(FIELD)
    assert repair(client, user.id, 'late', mode='rollback', receipt=receipt)['outcome'] == 'rolled_back'
    assert rows.document('card').get().to_dict().get(FIELD) is True


def test_late_settlement_and_foreign_row(page, monkeypatch):
    user, http = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    card = rows.document('card')
    card.update({'record_lane_owner': 'go'})
    rows.document('source').update({'claims': [], 'v3_audio_purge_pending': True})
    assert store.claim_audio_purge(user.id, 'source')
    assert card.get().to_dict().get(FIELD) is True
    assert all(item['id'] != 'card' for item in http.get('/v1/conversations').json())
    check_routes(user, http, monkeypatch)


def test_two_intents_and_single_card_revision(page):
    user, _ = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    card = rows.document('card')
    rows.document('next').set({**card.get().to_dict(), 'id': 'next'})
    tombstones.accept_deletion(user.id, 'other')
    first = card.get()
    tombstones.record_deletion(user.id, 'next')
    assert card.get().to_dict().get(FIELD) is True
    assert card.get().update_time == first.update_time


def test_more_than_one_window_and_retry(page, monkeypatch):
    user, _ = page
    seed(user, 0, 2, 10)
    client = _client.get_firestore_client()
    rows = user.collection('conversations')
    card = rows.document('card').get().to_dict()
    batch = client.batch()
    for n in range(90):
        batch.set(rows.document(f'row-{n}'), {**card, 'id': f'row-{n}'})
    batch.commit()
    tombstones.accept_deletion(user.id, 'other')
    work = jobs.job_ref(client, user.id, 'other')
    assert len(work.get().get('review_cards')) == 11
    _, _, token = jobs.begin_run(work.id, 0, firestore_client=client)
    with monkeypatch.context() as patch:
        patch.setattr(card_list_review, 'resume', MagicMock(side_effect=TimeoutError))
        assert jobs.finish_run(work.id, 0, token, 'completed', firestore_client=client) is None
    retry = work.get().to_dict()
    assert len(retry['review_cards']) == 11 and retry['due_at'] and retry['run_token'] is None
    assert not jobs.finish_run(work.id, 0, token, 'completed', firestore_client=client)
    finish(user)
    assert not work.get().exists
    assert all(rows.document(f'row-{n}').get().to_dict().get(FIELD) is True for n in range(90))


def test_sync_assignment_carries_source_membership(page):
    user, _ = page
    rows = user.collection('conversations')
    client = _client.get_firestore_client()
    begin, _ = custody.seed((client, user, rows))
    rows.document('late').update({FIELD: True})
    text = 'Unrelated synthetic speech about the weather.'
    rows.document('bridge').set(custody.source('bridge', begin, text))

    @firestore.transactional
    def merge(tx):
        return assign_in_transaction(
            tx,
            user,
            custody.source('bridge', begin + timedelta(seconds=90), text),
            candidate_id='late',
            decode=deepcopy,
            encode=deepcopy,
            invalidate=lambda payload: None,
        )

    merge(client.transaction())
    assert rows.document('card').get().to_dict().get(FIELD) is True
    assert rows.document('bridge').get().get(FIELD)


def test_merge_recovery_keeps_source_membership(page):
    user, _ = page
    seed(user, 0, 2, 10)
    client = _client.get_firestore_client()
    card = user.collection('conversations').document('card')
    job = client.collection(conversation_merge_jobs.COLLECTION).document()
    card.update({'status': 'merging', 'merge_job_id': job.id})
    job.set(
        {
            'uid': user.id,
            'kind': conversation_merge_jobs.KIND,
            'merge_target_id': 'merged',
            'conversation_ids': ['card'],
            'phase': 'recovering',
            'lease_epoch': 1,
        }
    )
    try:
        tombstones.accept_deletion(user.id, 'other')
        assert conversation_merge_jobs.finish_recovery(job.id, 1, firestore_client=client)
        data = card.get().to_dict()
        assert data['status'] == 'completed' and data.get(FIELD) is True
    finally:
        job.delete()


def test_imported_batch_retains_bulk_delete(page, monkeypatch):
    user, _ = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    rows.document('other').update({'source': 'limitless', 'imported': True})
    rows.document('ordinary').set({'source': 'limitless', 'imported': True})
    monkeypatch.setattr(conversations, '_delete_conversation_search_index', MagicMock())
    result = conversations.delete_imported_limitless_conversations(user.id)
    assert result['full_deleted_ids'] == []
    assert set(result['batch_deleted_ids']) == {'ordinary', 'other'}
    assert not rows.document('card').get().to_dict().get(FIELD)


def test_developer_delete_marks_linked_cards(page, monkeypatch):
    user, _ = page
    seed(user, 0, 2, 10)
    app = FastAPI()
    app.include_router(developer.router)
    app.dependency_overrides[developer.get_auth_for_conversation_delete] = lambda: developer.ApiKeyAuth(
        uid=user.id, scopes=['conversations:write']
    )
    for name in (
        'utils.other.storage.delete_owner_prompt_embedding_cache',
        'utils.other.storage.delete_privacy_conversation_audio',
        'utils.screen_frames.store.delete_conversation_screen_frames',
    ):
        monkeypatch.setattr(name, MagicMock())
    for name in ('delete_vector', 'delete_transcript_chunk_vectors'):
        monkeypatch.setattr(developer.vector_db, name, MagicMock())
    with TestClient(app) as client:
        answer = client.delete('/v1/dev/user/conversations/other')
    assert answer.status_code == 200, answer.text
    assert user.collection('conversations').document('card').get().to_dict().get(FIELD) is True


def test_simultaneous_acceptance(page, monkeypatch):
    user, _ = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    rows.document('next').set({**rows.document('other').get().to_dict(), 'id': 'next'})
    monkeypatch.setattr(tombstones, 'DELETE_RETRY_SECONDS', 60)
    ready = Barrier(2)

    def accept(key):
        ready.wait(timeout=10)
        tombstones.accept_deletion(user.id, key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(accept, ('other', 'next')))
    assert rows.document('card').get().to_dict().get(FIELD) is True
    assert all(user.collection('deleted_conversations').document(key).get().exists for key in ('other', 'next'))


def test_source_windows_and_claim_only_members(page):
    user, _ = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    keys = [f'source-{i:03d}' for i in range(102)]
    rows.document('other').update({'v3_recording_ids': keys})
    rows.document('card').update({'v3_recording_ids': [keys[-1]]})
    rows.document('linked').set({'id': 'linked'})
    rows.document(keys[-1]).set(rows.document('source').get().to_dict())
    rows.document(keys[0]).set({'recording': True, 'claims': [{'conversation_id': 'linked'}]})
    tombstones.accept_deletion(user.id, 'other')
    assert rows.document('linked').get().to_dict().get(FIELD) is True
    assert rows.document('card').get().to_dict().get(FIELD) is True
    assert rows.document(keys[0]).get().get(FIELD) and rows.document(keys[-1]).get().get(FIELD)


def test_deferred_marking_and_late_interval(page, monkeypatch):
    user, http = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    card = rows.document('card')
    with monkeypatch.context() as patch:
        fail_first_commit(patch)
        tombstones.accept_deletion(user.id, 'other')
    assert not card.get().to_dict().get(FIELD)
    finish(user)
    assert card.get().get(FIELD)
    later = rows.document('later')
    later.set({**card.get().to_dict(), 'id': 'later', FIELD: False})
    tombstones.record_deletion(user.id, 'other')
    assert rows.document('source').get().to_dict()['deleted_spans']
    assert later.get().to_dict().get(FIELD) is True
    check_routes(user, http, monkeypatch)


def finish(user):
    client = _client.get_firestore_client()
    work = jobs.job_ref(client, user.id, 'other')
    state, _, token = jobs.begin_run(work.id, 0, firestore_client=client)
    assert state == 'run' and token
    assert jobs.finish_run(work.id, 0, token, 'completed', firestore_client=client)
    assert not work.get().exists


@pytest.mark.parametrize('query', [None, '', 'withdrawn'])
def test_selected_phone_cards(page, monkeypatch, query):
    user, http = page
    seed(user, 0, 2, 10)
    tombstones.record_deletion(user.id, 'other')
    if query is None:
        response = http.post('/v1/conversations/search', json={'query': '', 'speaker_id': 'user'})
    else:
        app = FastAPI()
        app.include_router(conversation_tasks.router)
        for route in app.routes:
            for dependency in getattr(getattr(route, 'dependant', None), 'dependencies', []):
                app.dependency_overrides[dependency.call] = lambda: user.id
        monkeypatch.setattr(
            conversation_tasks.conversation_task_links,
            'linked_task_presence',
            lambda uid, ids, **kwargs: {key: True for key in ids},
        )
        response = TestClient(app).post('/v1/conversations/with-tasks/page', json={'query': query, 'limit': 20})
    assert response.status_code == 200, response.text
    (card,) = response.json()['items']
    assert card['id'] == 'card'
    assert not any(card['structured'].get(key) for key in ('title', 'overview', 'action_items'))
    assert all(line['text'] != 'withdrawn' for line in card.get('transcript_segments') or [])


def test_one_recording_fills_the_owner_page(page, monkeypatch):
    user, http = page
    rows = user.collection('conversations')
    claims = [_claim(str(i), i * 10, i * 10 + 10) for i in range(60)]
    batch = _client.get_firestore_client().batch()
    for i in range(60):
        batch.set(rows.document(str(i)), _row(str(i), i, v3_recording_ids=['r'], v3_derived=True, folder_id='f'))
    batch.set(rows.document('r'), _row('r', 0, recording=True, claims=claims))
    batch.commit()
    tombstones.record_deletion(user.id, '59')
    load = MagicMock(wraps=media_disclosure._load)
    monkeypatch.setattr(media_disclosure, '_load', load)
    for url in ('conversations', 'folders/f/conversations'):
        response = http.get('/v1/' + url, params={'limit': 100})
        assert [row['id'] for row in response.json()] == [str(i) for i in reversed(range(59))]
        assert load.call_count == 1
        load.reset_mock()


def test_omission_and_short_page_retry(page, monkeypatch):
    user, http = page
    seed(user, 0, 2, 10)
    tombstones.record_deletion(user.id, 'other')
    user.collection('conversations').document('card').update({'transcript_segments': b'invalid'})
    counter = MagicMock()
    monkeypatch.setattr(card_list_review, 'OMITTED', counter)
    monkeypatch.setattr(conversations, '_HIDDEN_ROW_PAGE_SKIP_CAP', 1)
    response = http.get('/v1/conversations', params={'limit': 100})
    assert response.status_code == 503
    counter.inc.assert_called_once_with()


@pytest.mark.parametrize('include_discarded', [False, True])
def test_budget_stops_before_unchecked_card(page, monkeypatch, include_discarded):
    user, http = page
    rows = user.collection('conversations')
    batch = _client.get_firestore_client().batch()
    for i in range(40):
        key = str(i)
        links = ['r' + key, 's' + key]
        batch.set(rows.document(key), _row(key, i, v3_recording_ids=links, v3_derived=True, v3_list_review=True))
    batch.commit()
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '100')
    seen = []
    for _ in range(4):
        response = http.get(
            '/v1/conversations', params={'limit': 40, 'offset': len(seen), 'include_discarded': include_discarded}
        )
        assert response.status_code == 200, response.text
        seen.extend(row['id'] for row in response.json())
        if response.headers['X-Omi-Has-More'] == 'false':
            break
        assert 0 < len(seen) < 40
    assert seen == [str(i) for i in reversed(range(40))]


def test_speaker_picker_shares_detail_words(page):
    user, http = page
    seed(user, 0, 2, 10)
    tombstones.record_deletion(user.id, 'other')
    app = FastAPI()
    app.include_router(recording_speakers.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: user.id
    response = TestClient(app).get('/v1/conversations/card/recording-speakers')
    assert response.status_code == 200
    (card,) = response.json()['conversations']
    assert [line['text'] for line in card['transcript_segments']] == ['retained']
    assert http.get('/v1/conversations/card').json()['transcript_segments'][0]['text'] == 'retained'


def test_folder_visible_offset_covers_marked_prefix(page):
    user, http = page
    rows = user.collection('conversations')
    batch = _client.get_firestore_client().batch()
    for i in range(120):
        batch.set(rows.document(str(i)), _row(str(i), i, v3_recording_ids=['r'], v3_list_review=True, folder_id='f'))
    batch.set(rows.document('r'), _row('r', 0, recording=True, claims=[_claim(str(i), 0, 10) for i in range(120)]))
    batch.commit()
    pages = [
        http.get('/v1/folders/f/conversations', params={'limit': 50, 'offset': offset}).json()
        for offset in (0, 50, 100)
    ]
    assert list(map(len, pages)) == [50, 50, 20]
    assert [row['id'] for rows in pages for row in rows] == [str(i) for i in reversed(range(120))]
