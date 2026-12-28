"""Owner list checkpoints and publication obligations on loopback Firestore."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import FailedPrecondition, InvalidArgument, ServiceUnavailable

from database import batch_pipeline_conversation_purge_scans as scans
from database import _client, card_list_review, conversations, legal_holds, merged_sources, rpc_deadline
from database import (
    conversation_batch_purge_jobs as jobs,
    conversation_tombstones as tombstones,
    conversations_v3 as store,
)
from tests.integration import test_card_delete_atomic_firestore as atomic
from tests.integration.test_integration_deleted_pieces_emulator import _claim, _row
from tests.integration.test_list_projection_firestore import page as page, seed
from utils.conversations import media_disclosure
from utils.home_feed import list_transcript
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

FIELD = card_list_review.FIELD


def test_recording_capacity_and_redrive(page, monkeypatch):
    user, _ = page
    client = _client.get_firestore_client()
    seed(user, 0, 2, 10)
    source = getattr(atomic, '_fill')(monkeypatch, SimpleNamespace(client=client, uid=user.id), 'source')
    job = jobs.job_ref(client, user.id, 'other')
    job.set({**jobs.arm_fields(user.id, 'other'), 'review_sources': [source.id]})
    with rpc_deadline.rpc_deadline(rpc_deadline.now() + 10):
        assert jobs.run_job(job.id, 0, firestore_client=client) == 'marks_owed'
    assert job.get().get('review_sources') == [source.id]
    assert user.collection('conversations').document('card').get().get(FIELD)
    source.update({'transcript': ''})
    assert jobs.run_job(job.id, 0, firestore_client=client) == 'no_tombstone'
    assert source.get().get(FIELD) and not job.get().exists


def test_batch_member_keeps_its_obligation(page):
    user, _ = page
    client = _client.get_firestore_client()
    leader, member = (jobs.job_ref(client, user.id, key) for key in ('leader', 'member'))
    leader.set(jobs.arm_fields(user.id, 'leader'))
    fields = jobs.arm_fields(user.id, 'member')
    member.set({**fields, 'review_cards': ['card']})
    _, _, token = jobs.begin_run(leader.id, 0, firestore_client=client)
    leader.update({'owner_batch': {member.id: fields}})
    assert jobs.finish_run(leader.id, 0, token, 'completed', firestore_client=client)
    assert not leader.get().exists
    assert member.get().get('review_cards') == ['card']
    assert jobs.run_job(member.id, 0, firestore_client=client) == 'no_tombstone'


def test_intake_settlement_composes_with_publication(page, monkeypatch):
    user, _ = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    rows.document('source').update(
        {'claims': [], 'v3_audio_purge_pending': True, store.AUDIO_PURGE_INTAKES_FIELD: 'inline'}
    )
    monkeypatch.setattr(card_list_review, 'LIMIT', 1)
    assert store.claim_audio_purge(user.id, 'source', defer_intake_purge=True)
    job = jobs.job_ref(_client.get_firestore_client(), user.id, 'source')
    assert job.get().get('review_cards') == ['other']
    assert rows.document('card').get().get(FIELD)


def test_independent_card_validation(page, monkeypatch):
    user, _ = page
    cards = [
        _row(key, 0, v3_list_review=True, v3_recording_ids=[key + '-source']) for key in ('first', 'middle', 'last')
    ]
    load = getattr(media_disclosure, '_load')

    def read(client, owner, keys, **options):
        if 'middle-source' in keys:
            raise InvalidArgument('invalid reference')
        return load(client, owner, keys, **options)

    monkeypatch.setattr(media_disclosure, '_load', read)
    assert media_disclosure.ListReview(user.id).rows(cards) == [cards[0], cards[2]]


def test_canonical_and_former_recordings(page):
    user, _ = page
    rows = user.collection('conversations')
    rows.document('redirect').set({'recording': True, 'sync_merged_into': 'target'})
    rows.document('target').set({'recording': True, 'sync_merged_from': ['former']})
    rows.document('card').set({'v3_recording_ids': ['former']})
    owed = card_list_review.resume(
        _client.get_firestore_client(), user, dict(conversation_id='other', review_sources=['redirect'])
    )
    assert not any(owed.values())
    assert rows.document('target').get().get(FIELD)
    assert rows.document('card').get().get(FIELD)


def test_publication_tracks_recording_revision(page, monkeypatch):
    user, _ = page
    client = _client.get_firestore_client()
    source = user.collection('conversations').document('source')
    source.set({'recording': True})
    update = type(source).update

    def concurrent_write(ref, *args, **kwargs):
        update(ref, {'revision': 2})
        return update(ref, *args, **kwargs)

    monkeypatch.setattr(type(source), 'update', concurrent_write)
    owed = card_list_review.resume(client, user, dict(conversation_id='other', review_sources=[source.id]))
    assert owed['review_sources'] == [source.id]
    assert not source.get().to_dict().get(FIELD)


def test_compact_page_rechecks_membership(page, monkeypatch):
    user, http = page
    seed(user, 0, 2, 10)
    tombstones.record_deletion(user.id, 'other')
    card_ref = user.collection('conversations').document('card')
    card_ref.update({FIELD: False})
    load = conversations.budgeted_get_all
    changed = []

    def refresh(client, refs, *args, **kwargs):
        if not changed and any(ref.id == 'card' for ref in refs):
            changed.append(True)
            card_ref.update({FIELD: True})
        return load(client, refs, *args, **kwargs)

    monkeypatch.setattr(conversations, 'budgeted_get_all', refresh)
    response = http.get(
        '/v1/conversations', params={'limit': 1}, headers={list_transcript.HEADER: list_transcript.VERSION}
    )
    assert changed and response.status_code == 200
    card = next(row for row in response.json() if row['id'] == 'card')
    assert not card['structured']['title']


def test_donor_publication_under_contention(page, monkeypatch):
    user, _ = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    rows.document('other').update({'sync_merged_into': 'survivor', 'deleted': True})
    stage = card_list_review.stage

    def contended(*args, **kwargs):
        if not kwargs['defer']:
            raise FailedPrecondition('revision changed')
        return stage(*args, **kwargs)

    monkeypatch.setattr(card_list_review, 'stage', contended)
    assert merged_sources.claim(user.id, 'survivor', ['other']) == ['other']
    client = _client.get_firestore_client()
    job = jobs.job_ref(client, user.id, 'other')
    assert job.get().get('review_sources') == ['source']
    _, _, token = jobs.begin_run(job.id, 0, firestore_client=client)
    assert jobs.finish_run(job.id, 0, token, 'completed', firestore_client=client)
    assert rows.document('card').get().get(FIELD)


@pytest.mark.parametrize('held,unavailable', [(True, False), (True, True), (False, True), (False, False)])
def test_publication_before_gate(page, monkeypatch, held, unavailable):
    user, _ = page
    client = _client.get_firestore_client()
    seed(user, 0, 2, 10)
    marker = user.collection(jobs.TOMBSTONES).document('other')
    marker.set({'legal_hold_deferred': held})
    job = jobs.job_ref(client, user.id, 'other')
    job.set({**jobs.arm_fields(user.id, 'other'), 'review_cards': ['card']})
    card = user.collection('conversations').document('card')
    before = card.get().to_dict()
    monkeypatch.setenv(scans.SWITCH, 'true')
    sibling = jobs.job_ref(client, user.id, 'sibling')
    sibling.set(jobs.arm_fields(user.id, 'sibling'))
    user.collection(jobs.TOMBSTONES).document('sibling').set({'deleted': True})
    deadlines = []
    publish = card_list_review.resume

    def timed(*args):
        deadlines.append(rpc_deadline.remaining())
        if unavailable:
            raise ServiceUnavailable('busy')
        return publish(*args)

    monkeypatch.setattr(card_list_review, 'resume', timed)
    purge = MagicMock()
    monkeypatch.setattr('database.batch_pipeline_conversation_purge.purge_conversation', purge)
    monkeypatch.setattr('database.batch_go_privacy.push_conversation_deletion', MagicMock(return_value=True))

    def gate(uid):
        assert len(deadlines) == 1
        assert job.get().get('review_cards') == ['card']
        assert card.get().to_dict() == (before if unavailable else {**before, FIELD: True})
        if held:
            raise legal_holds.LegalHoldActive('held')

    monkeypatch.setattr(jobs, 'assert_account_deletion_permitted', gate)
    expected = 'held' if held else 'marks_owed' if unavailable else 'purged'
    assert scans.run_job(job.id, 0, firestore_client=client) == expected
    assert 0 < deadlines[0] <= 5
    assert not sibling.get().to_dict().get('scan_epoch')
    assert purge.call_count == int(not held)
    assert marker.get().to_dict() == {'legal_hold_deferred': held}
    assert len(deadlines) == (1 if held else 2)
    if held or unavailable:
        assert job.get().get('review_cards') == ['card']
    else:
        assert not job.get().exists


def test_wide_card_on_owner_surfaces(page):
    user, http = page
    rows = user.collection('conversations')
    batch = _client.get_firestore_client().batch()
    sources = [str(i) for i in range(200)]
    batch.set(
        rows.document('card'),
        _row(
            'card',
            1,
            v3_derived=True,
            v3_recording_ids=sources,
            v3_list_review=True,
            folder_id='f',
            home_list_visible=True,
        ),
    )
    for key in sources:
        batch.set(rows.document(key), _row(key, 0, recording=True, claims=[_claim('card', 0, 10)]))
    batch.commit()
    for endpoint in ('conversations', 'folders/f/conversations'):
        assert [row['id'] for row in http.get('/v1/' + endpoint).json()] == ['card']
    search = http.post('/v1/conversations/search', json={'query': 'retained'})
    assert [row['id'] for row in search.json()['items']] == ['card']


@pytest.mark.parametrize('limit', [50, 100])
def test_claim_allowance_advances_cursor(page, monkeypatch, limit):
    user, http = page
    rows = user.collection('conversations')
    batch = _client.get_firestore_client().batch()
    for i in range(12):
        key, source = str(i), f's{i}'
        batch.set(
            rows.document(key),
            _row(key, i, v3_derived=True, v3_recording_ids=[source], v3_list_review=True, home_list_visible=True),
        )
        claims = [_claim(key, 0, 10), *[_claim(f'{key}-{j}', 20 + j, 21 + j) for j in range(40)]]
        batch.set(rows.document(source), _row(source, 0, recording=True, claims=claims))
    batch.commit()
    if limit == 50:
        monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '100')
    headers = {'X-Omi-Home-Page-Mode': 'indexed', list_transcript.HEADER: list_transcript.VERSION}
    params = {'limit': limit}
    seen = []
    while len(seen) < 12:
        response = http.get('/v1/conversations', headers=headers, params=params)
        assert response.status_code == 200 and response.json()
        seen.extend(row['id'] for row in response.json())
        if len(seen) < 12:
            assert limit == 50
            assert response.headers['X-Omi-List-Truncated'] == 'true'
            assert response.headers['X-Omi-Has-More'] == 'true'
            cursor = response.headers['X-Omi-Next-Cursor']
            assert cursor != params.get('cursor')
            params['cursor'] = cursor
    assert seen == [str(i) for i in reversed(range(12))]


@pytest.mark.parametrize('speaker', [True, False])
def test_sparse_filter_returns_verified_prefix(page, monkeypatch, speaker):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from database import conversation_scan, conversation_task_links
    from routers import conversation_tasks

    user, http = page
    seed(user, 0, 2, 10)
    tombstones.record_deletion(user.id, 'other')
    rows = user.collection('conversations')
    batch = _client.get_firestore_client().batch()
    for i in range(150):
        card = _row(str(i), -i, v3_derived=True)
        card.update(transcript_segments=[], transcript_segments_compressed=False)
        batch.set(rows.document(card['id']), card)
    batch.commit()
    if speaker:
        monkeypatch.setattr(conversation_scan, 'CONVERSATION_SCAN_MAX_DOCUMENTS', 60)
        response = http.post('/v1/conversations/search', json={'query': '', 'speaker_id': 'user'})
        assert response.headers['X-Omi-List-Truncated'] == 'true'
    else:
        app = FastAPI()
        app.include_router(conversation_tasks.router)
        for route in app.routes:
            for dependency in getattr(getattr(route, 'dependant', None), 'dependencies', []):
                app.dependency_overrides[dependency.call] = lambda: user.id
        deadlines = []

        def presence(uid, ids, *, budget):
            deadlines.append(budget.elapsed_seconds + budget.remaining_seconds)
            return {key: key == 'card' for key in ids}

        monkeypatch.setattr(conversation_task_links, 'linked_task_presence', presence)
        monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '120')
        monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '10')
        response = TestClient(app).post('/v1/conversations/with-tasks/page', json={'query': '', 'limit': 20})
        assert response.status_code == 200
        assert deadlines[0] == pytest.approx(9, abs=0.01)
        assert response.json()['partial'] and response.json()['next_cursor']
    (item,) = response.json()['items']
    assert item['id'] == 'card' and not item['structured']['title']


def test_only_prepare_sources_within_allowance(page, monkeypatch):
    user, _ = page
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '4')
    budget = ListReadBudget.for_request(None, route='conversations', max_documents=2, seconds=3)
    review = media_disclosure.ListReview(user.id, budget)
    assert review.budget.max_documents == 4
    assert review.budget.remaining_seconds == pytest.approx(budget.remaining_seconds, abs=0.01)
    cards = [_row(str(i), i, v3_recording_ids=[f's{i}'], v3_list_review=True) for i in range(3)]
    review.cleared(cards)
    prepare = MagicMock(side_effect=lambda row: row)
    checked = review.batch(cards, prepare)
    assert prepare.call_count == 2
    assert review.take(checked, cards[0]) and review.take(checked, cards[1])
    with pytest.raises(ListReadBudgetExhausted):
        review.take(checked, cards[2])
