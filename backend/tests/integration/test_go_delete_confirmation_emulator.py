"""Deletion intent on the two Go delivery paths, using only a loopback Firestore emulator."""

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import batch_go_privacy as wire
from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from database import go_conversation_purge as notices
from database import privacy_check_metrics as metrics
from tests.integration.test_conversation_batch_purge_emulator import _quick, _reconcile, plane, route
from tests.integration.test_session_audio_purge_emulator import bucket

pytestmark = pytest.mark.integration


@pytest.fixture
def sent(monkeypatch, bucket):
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://workerd.invalid')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic')
    monkeypatch.setattr(wire, 'in_privacy_scope', lambda uid: True)
    deliveries = []

    def send(target, body, **kwargs):
        assert target[0].endswith('/internal/batch/privacy/conversation-delete')
        deliveries.append(body['conversation_id'])

    monkeypatch.setattr(wire, '_send', send)
    return deliveries


def _rows(plane):
    return [
        snap.to_dict() for snap in plane.client.collection(jobs.COLLECTION).stream() if 'go_owner' in snap.to_dict()
    ]


def _drain(plane, monkeypatch, delayed):
    past = jobs._now() - timedelta(seconds=1)
    for snap in plane.client.collection(jobs.COLLECTION).stream():
        job = snap.to_dict()
        if job.get('uid') == plane.uid and bool(job.get('post_window')) is delayed:
            started = {'post_window_started_at': past - timedelta(days=2)} if delayed else {}
            snap.reference.update({**jobs._schedule(job, past), **started})
    results = [_quick(job, generation) for job, generation in _reconcile(monkeypatch)]
    assert results == ['purged']


@pytest.mark.parametrize('bound', [False, True])
@pytest.mark.parametrize(
    'actor,headers,cascade,person',
    [
        ('app', {'x-app-platform': 'ios'}, False, True),
        ('app', {'x-app-platform': 'android'}, True, True),
        ('app', {'x-app-platform': 'windows'}, True, False),
        ('app', {'x-app-platform': 'windows', 'x-delete-intent': 'person'}, False, True),
        ('developer', {}, False, False),
        ('developer', {'x-app-platform': 'ios'}, False, False),
        ('developer', {'x-delete-intent': 'person'}, False, True),
    ],
)
def test_route_and_both_queues(plane, route, sent, monkeypatch, bound, actor, headers, cascade, person):
    uid, cid = plane.uid, 'recording'
    ref = plane.client.document(f'users/{uid}/conversations/{cid}')
    ref.set({'id': cid, 'status': 'completed', **({notices.GO_SESSION_BINDING: 's'} if bound else {})})
    if actor == 'developer':
        from routers import developer

        monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
        monkeypatch.setattr(developer.vector_db, 'delete_vector', MagicMock())
        monkeypatch.setattr(developer.vector_db, 'delete_transcript_chunk_vectors', MagicMock())
        app = FastAPI()
        app.include_router(developer.router)
        app.dependency_overrides[developer.get_auth_for_conversation_delete] = lambda: developer.ApiKeyAuth(
            uid=uid, scopes=['conversations:write']
        )
        path, expected = f'/v1/dev/user/conversations/{cid}', 200
    else:
        app, path, expected = route.app, f'/v1/conversations/{cid}', 204
    with TestClient(app) as client:
        response = client.delete(path, headers=headers, params={'cascade': cascade})
    assert response.status_code == expected
    assert not ref.get().exists
    marker = tombstones.deletion_of(plane.client, uid, cid)
    assert marker['erases_voice_samples'] is (person and cascade)
    [notice] = _rows(plane)
    notices.reconcile()
    for delayed in (False, True):
        _drain(plane, monkeypatch, delayed)
    assert sent == ([cid] * 3 if person else [])
    assert marker['deleted_by_person'] is person
    assert ('go_notice_due_at' in notice) is person
    assert ('go_waiting_since' in notice) is not person
    assert 'go_legacy_waiting_since' not in notice
    assert notices.reconcile() == 0
    assert _rows(plane) == ([] if person else [notice])


@pytest.mark.parametrize('proof', [None, False, 'true', True])
def test_old_notices_retain_the_original_age_and_accept_a_later_tap(plane, sent, proof):
    uid, cid = plane.uid, 'prior'
    ref = plane.client.document(f'users/{uid}/deleted_conversations/{cid}')
    now = jobs._now()
    since = now - timedelta(hours=3)
    ref.set({'deleted_at': since, **({'erases_voice_samples': proof} if proof is not None else {})})
    notices._notice(plane.client, uid, cid).set({'go_owner': uid, 'conversation_id': cid, 'go_notice_due_at': now})
    assert notices.reconcile() == 0 and sent == []
    [row] = _rows(plane)
    assert row['go_waiting_since'] == since and 'go_notice_due_at' not in row
    assert row['go_legacy_waiting_since'] == since
    ref.update({'deleted_at': now})
    notices.defer_unconfirmed(plane.client, uid, cid, ref.get().to_dict())
    assert _rows(plane) == [row]
    metrics.observe_go_deletes(plane.client.collection(jobs.COLLECTION), now)
    assert metrics.GO_DELETE_WAITING._value.get() == 1
    assert metrics.GO_DELETE_AGE._value.get() == 10800
    tombstones.accept_deletion(uid, cid, deleted_by_person=True, firestore_client=plane.client)
    tombstones.record_deletion(uid, cid)
    assert 'go_legacy_waiting_since' not in _rows(plane)[0]
    assert notices.reconcile() == 1
    assert sent == [cid]
    assert not _rows(plane)
    metrics.observe_go_deletes(plane.client.collection(jobs.COLLECTION), now)
    assert metrics.GO_DELETE_WAITING._value.get() == metrics.GO_DELETE_AGE._value.get() == 0


@pytest.mark.parametrize('leader', ['confirmed', 'legacy'])
def test_one_delayed_scan_checks_each_conversation(plane, route, sent, leader):
    now = jobs._now()
    refs = {}
    for cid, flag in [
        ('confirmed', {'deleted_by_person': True}),
        ('legacy', {}),
        ('donor', {'kept_by_merge': True, 'erases_voice_samples': True}),
    ]:
        plane.client.document(f'users/{plane.uid}/deleted_conversations/{cid}').set({'deleted_at': now, **flag})
        ref, fields = jobs.post_window_job(plane.client, plane.uid, cid)
        ref.set(fields, merge=True)
        ref.update(
            {'post_window_due_at': now - timedelta(minutes=5), 'post_window_started_at': now - timedelta(days=2)}
        )
        refs[cid] = ref
    job = refs[leader].id
    generation, _ = jobs.claim_dispatch(job, firestore_client=plane.client)
    assert _quick(job, generation) == 'purged'
    assert sent == ['confirmed']
    assert not any(ref.get().exists for ref in refs.values())
    debts = _rows(plane)
    assert sorted(row['conversation_id'] for row in debts) == ['donor', 'legacy']
    assert all('go_notice_due_at' not in row and row['go_waiting_since'] == now for row in debts)


def test_account_hold_defers_even_a_confirmed_notice(plane, sent, monkeypatch):
    from database import legal_holds

    ref = plane.client.document(f'users/{plane.uid}/conversations/live')
    ref.set({'id': 'live'})
    tombstones.accept_deletion(plane.uid, 'live', deleted_by_person=True, firestore_client=plane.client)

    def held(_uid):
        raise legal_holds.LegalHoldActive('held')

    with monkeypatch.context() as patch:
        patch.setattr(legal_holds, 'assert_account_deletion_permitted', held)
        assert notices.reconcile() == 0
        assert sent == []
    pending = notices._notice(plane.client, plane.uid, 'live')
    assert pending.get().get('deleted_by_person') is True
    pending.update({'go_notice_due_at': jobs._now()})
    assert notices.reconcile() == 1 and sent == ['live']


@pytest.mark.parametrize('source_tapped', [False, True])
@pytest.mark.parametrize('already_queued', [False, True])
def test_recording_purge_respects_each_sources_own_confirmation(plane, sent, source_tapped, already_queued):
    from database import conversations_v3

    db, uid = plane.client, plane.uid
    source = db.document(f'users/{uid}/conversations/source')
    source.set({'id': 'source', 'status': 'completed', notices.GO_SESSION_BINDING: 'go'})
    if already_queued:
        tombstones.accept_deletion(uid, 'source', deleted_by_person=source_tapped, firestore_client=db)
    else:
        db.document(f'users/{uid}/deleted_conversations/source').set({'deleted_by_person': source_tapped})
    source.update({'deleted': True, 'discarded': True, 'sync_merged_into': 'parent'})
    db.document(f'users/{uid}/conversations/parent').set(
        {
            'recording': True,
            'status': 'completed',
            'claims': [],
            'v3_audio_purge_pending': True,
            'sync_merged_from': ['source'],
        }
    )
    # The parent deliberately has the opposite proof.
    db.document(f'users/{uid}/deleted_conversations/parent').set({'deleted_by_person': not source_tapped})
    assert conversations_v3.claim_audio_purge(uid, 'parent', go_closed={'source', 'parent'}, firestore_client=db)
    rows = {job['conversation_id']: job for job in _rows(plane)}
    ready, waiting = ('source', 'parent') if source_tapped else ('parent', 'source')
    assert rows[ready]['deleted_by_person'] is True and 'go_notice_due_at' in rows[ready]
    assert 'go_waiting_since' in rows[waiting] and 'go_notice_due_at' not in rows[waiting]
    assert notices.reconcile() == 1 and notices.reconcile() == 0
    assert sent == [ready]
    assert _rows(plane) == [rows[waiting]]


@pytest.mark.parametrize('action', ['accept', 'record', 'delete_document'])
def test_unconfirmed_cleanup_never_overwrites_a_confirmed_job(plane, sent, action):
    db, uid, cid = plane.client, plane.uid, 'prior'
    ref = db.document(f'users/{uid}/conversations/{cid}')
    ref.set({'id': cid, 'status': 'completed', notices.GO_SESSION_BINDING: 'session'})
    tombstones.accept_deletion(uid, cid, deleted_by_person=True, firestore_client=db)
    prior = notices._notice(db, uid, cid).get()
    # The job is the remaining independent evidence when the marker lacks it.
    db.document(f'users/{uid}/deleted_conversations/{cid}').set({'deleted_at': jobs._now()})
    if action == 'accept':
        tombstones.accept_deletion(uid, cid, firestore_client=db)
    elif action == 'record':
        tombstones.record_deletion(uid, cid)
    else:
        notices.delete_document(db, ref, uid, cid)
    assert prior.reference.get().update_time == prior.update_time
    assert notices.reconcile() == 1 and notices.reconcile() == 0
    assert sent == [cid]


def test_upload_cancel_waits_on_the_phone_without_creating_a_notice_debt(plane, route, sent, monkeypatch):
    from prometheus_client import REGISTRY
    from routers import sync
    from utils.sync import owner_cancel_endpoint

    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setattr(owner_cancel_endpoint, 'admit_sync_job_poll', lambda uid: True)
    monkeypatch.delenv('SYNC_JOB_OWNER_CANCEL_ENABLED', raising=False)
    route.app.include_router(sync.router)
    queue = plane.client.collection(jobs.COLLECTION)
    cid = 'confirmed'
    ref = plane.client.document(f'users/{plane.uid}/conversations/{cid}')
    ref.set({'id': cid, 'status': 'completed', notices.GO_SESSION_BINDING: 'upload'})
    notices._notice(plane.client, plane.uid, 'other').set(
        {'go_owner': plane.uid, 'conversation_id': 'other', 'go_waiting_since': jobs._now()}
    )

    def waiting_on_phone():
        return REGISTRY.get_sample_value('omi_sync_owner_cancel_total', {'queue': 'go', 'outcome': 'in_progress'}) or 0

    before = waiting_on_phone()
    headers = {'x-app-platform': 'ios', 'x-delete-intent': 'person'}
    with TestClient(route.app) as client:
        for attempt in range(2):
            response = client.delete('/v2/sync-local-files/bp_go_' + 'a' * 64, headers=headers)
            assert response.status_code == 409 and response.headers['Retry-After'] == '300', response.text
            assert response.json()['detail'] == 'sync_job_processing'
            assert waiting_on_phone() == before + attempt + 1
            metrics.observe_go_deletes(queue, jobs._now())
            assert metrics.GO_DELETE_WAITING._value.get() == 1
            assert [row['conversation_id'] for row in _rows(plane)] == ['other']
            if attempt == 0:
                assert client.delete('/v1/conversations/confirmed?cascade=false', headers=headers).status_code == 204
                ready = notices._notice(plane.client, plane.uid, cid).get().to_dict()
                assert ready['deleted_by_person'] is True and 'go_waiting_since' not in ready
                assert notices.reconcile() == 1
    assert sent == [cid]
    assert waiting_on_phone() == before + 2


@pytest.mark.parametrize('own_proof', [False, True])
def test_claim_sources_commits_the_mark_and_notice_together_on_retry(plane, sent, monkeypatch, own_proof):
    from database import _client, merged_sources

    uid, db = plane.uid, plane.client
    monkeypatch.setattr(_client, 'db', db)
    user = db.collection('users').document(uid)
    marks = user.collection(tombstones.COLLECTION)
    sources = ['first', 'second']
    for source in sources:
        user.collection('conversations').document(source).set(
            {'deleted': True, 'sync_merged_into': 'parent', notices.GO_SESSION_BINDING: 'upload'}
        )
    # A confirmed job can outlive its original proof on the source.
    marks.document('second').set({'deleted_by_person': own_proof})
    ready = notices._notice(db, uid, 'second')
    ready.set(
        {'go_owner': uid, 'conversation_id': 'second', 'deleted_by_person': True, 'go_notice_due_at': jobs._now()}
    )
    prior = ready.get().update_time
    first = marks.document('first')
    transaction = type(db.transaction())
    create = transaction.create

    def interrupt(tx, ref, payload):
        create(tx, ref, payload)
        if ref.path == first.path:
            raise RuntimeError('before commit')

    with monkeypatch.context() as patch, pytest.raises(RuntimeError, match='before commit'):
        patch.setattr(transaction, 'create', interrupt)
        merged_sources.claim(uid, 'parent', sources)
    assert not first.get().exists and not notices._notice(db, uid, 'first').get().exists
    assert ready.get().update_time == prior
    assert merged_sources.claim(uid, 'parent', sources) == sources
    assert merged_sources.claim(uid, 'parent', sources) == sources
    assert first.get().get(notices.ERASED_WITH) == 'parent'
    assert marks.document('second').get().get('deleted_by_person') is own_proof
    if not own_proof:
        assert ready.get().update_time == prior
    assert ready.get().get('deleted_by_person') is True
    waiting = notices._notice(db, uid, 'first').get().to_dict()
    assert 'go_waiting_since' in waiting and 'go_notice_due_at' not in waiting
    assert notices.reconcile() == 1 and notices.reconcile() == 0
    assert sent == ['second']


@pytest.mark.parametrize('prior', ['none', 'confirmed', 'inherited'])
def test_claim_preserves_the_sources_own_legacy_decision(plane, sent, monkeypatch, prior):
    from database import _client, merged_sources

    uid, db = plane.uid, plane.client
    monkeypatch.setattr(_client, 'db', db)
    monkeypatch.setattr(tombstones, 'db', db)
    user = db.collection('users').document(uid)
    ref = user.collection('conversations').document('source')
    ref.set({'deleted': True, 'sync_merged_into': 'parent', notices.GO_SESSION_BINDING: 'upload'})
    mark = user.collection(tombstones.COLLECTION).document('source')
    if prior == 'confirmed':
        mark.set({'erases_voice_samples': True, 'deleted_by_person': True})
    if prior == 'inherited':
        mark.set({'erases_voice_samples': True, notices.ERASED_WITH: 'parent'})
    assert merged_sources.claim(uid, 'parent', ['source']) == ['source']
    tombstones.record_deletion(uid, 'source', voice_samples_too=True)
    notices.delete_document(db, ref, uid, 'source')
    fields = mark.get().to_dict()
    assert fields[notices.ERASED_WITH] == 'parent' and fields['erases_voice_samples'] is True
    assert notices.reconcile() == int(prior == 'confirmed')
    assert sent == (['source'] if prior == 'confirmed' else [])
    if prior != 'confirmed':
        [waiting] = _rows(plane)
        assert 'go_waiting_since' in waiting and 'go_notice_due_at' not in waiting


def _late_scan(plane, cid):
    ref, fields = jobs.post_window_job(plane.client, plane.uid, cid)
    ref.set(fields, merge=True)
    now = jobs._now()
    ref.update({'post_window_due_at': now - timedelta(minutes=5), 'post_window_started_at': now - timedelta(days=2)})
    generation, _ = jobs.claim_dispatch(ref.id, firestore_client=plane.client)
    assert _quick(ref.id, generation) == 'purged'


def test_legacy_sample_choice_without_its_own_proof_waits_in_both_queues(plane, sent):
    uid, cid = plane.uid, 'legacy'
    now = jobs._now()
    marker = plane.client.document(f'users/{uid}/deleted_conversations/{cid}')
    marker.set({'deleted_at': now - timedelta(days=2), 'erases_voice_samples': True})
    notice = notices._notice(plane.client, uid, cid)
    notice.set({'go_owner': uid, 'conversation_id': cid, 'go_notice_due_at': now})
    _late_scan(plane, cid)
    notices.reconcile()
    assert sent == []
    assert notice.get().get('go_waiting_since') == marker.get().get('deleted_at')


def test_account_erasure_retires_only_that_owners_notices(plane, sent):
    from database import owner_data_registry as registry

    client, uid = plane.client, plane.uid
    for user in (uid, 'other'):
        for cid, field in (('waiting', 'go_waiting_since'), ('ready', 'go_notice_due_at')):
            notices._notice(client, user, cid).set({'go_owner': user, 'conversation_id': cid, field: jobs._now()})
    # A normal batch still has its own job, which the notice sweep must not consume.
    batch = client.collection(jobs.COLLECTION).document('batch')
    batch.set({'uid': uid, 'conversation_id': 'ordinary'})
    assert jobs.COLLECTION in registry.remaining_owner_records(uid, client)
    registry.erase_owner_records(uid, client, MagicMock())
    assert jobs.COLLECTION not in registry.remaining_owner_records(uid, client)
    assert sorted(row['go_owner'] for row in _rows(plane)) == ['other', 'other']
    assert batch.get().exists
    assert sent == []


@pytest.mark.parametrize('actor', ['app', 'developer'])
def test_late_person_tap_after_the_primary_row_is_gone(plane, route, sent, actor):
    uid, cid = plane.uid, 'again'
    ref = plane.client.document(f'users/{uid}/conversations/{cid}')
    ref.set({'id': cid, 'status': 'completed'})
    with TestClient(route.app) as client:
        response = client.delete(f'/v1/conversations/{cid}', headers={'x-app-platform': 'windows'})
        assert response.status_code == 204
    assert not ref.get().exists
    assert notices.reconcile() == 0 and 'go_waiting_since' in _rows(plane)[0]
    app, path, status = route.app, f'/v1/conversations/{cid}', 204
    headers = {'x-app-platform': 'ios'}
    if actor == 'developer':
        from routers import developer

        app = FastAPI()
        app.include_router(developer.router)
        app.dependency_overrides[developer.get_auth_for_conversation_delete] = lambda: developer.ApiKeyAuth(
            uid=uid, scopes=['conversations:write']
        )
        path, status = f'/v1/dev/user/conversations/{cid}', 200
        headers = {'x-delete-intent': 'person'}
    with TestClient(app) as client:
        assert client.delete(path, headers=headers, params={'cascade': False}).status_code == status
        assert notices.reconcile() == 1
        assert client.delete(path, headers=headers, params={'cascade': False}).status_code == status
    assert notices.reconcile() == 0 and sent == [cid]
    marker = tombstones.deletion_of(plane.client, uid, cid)
    assert marker['deleted_by_person'] is True and marker['erases_voice_samples'] is False
    assert not jobs.erasure_job_ref(plane.client, uid, cid).get().exists


def test_interrupted_merge_keeps_its_source_parent(plane, sent, monkeypatch):
    from database import conversations
    from utils.conversations import merge_conversations_job as merges

    uid, cid = plane.uid, 'source'
    ref = plane.client.document(f'users/{uid}/conversations/{cid}')
    ref.set({'id': cid, 'merge_job_id': 'job', 'transcript_corrections_moved_to': 'parent'})
    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', lambda *_: ref.get().to_dict())
    job = {'uid': uid, 'job_id': 'job', 'merge_target_id': 'parent', 'conversation_ids': [cid]}
    merges._delete_sources(job)
    ref.delete()
    marker = plane.client.document(f'users/{uid}/deleted_conversations/{cid}').get().to_dict()
    assert marker.get(notices.ERASED_WITH) == 'parent'
    assert not notices.confirmed(marker)
    assert 'go_waiting_since' in _rows(plane)[0]
    assert notices.reconcile() == 0 and sent == []


def test_interrupted_merge_checks_the_source_again_before_marking_it(plane, sent, monkeypatch):
    from database import conversations
    from utils.conversations import merge_conversations_job as merges

    uid, cid = plane.uid, 'rebound'
    ref = plane.client.document(f'users/{uid}/conversations/{cid}')
    observed = {'id': cid, 'merge_job_id': 'job', 'transcript_corrections_moved_to': 'parent'}
    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', lambda *_: observed)
    ref.set({**observed, 'transcript_corrections_moved_to': 'other'})
    job = {'uid': uid, 'job_id': 'job', 'merge_target_id': 'parent', 'conversation_ids': [cid]}
    with pytest.raises(tombstones.ConversationDeleteTargetChanged):
        merges._delete_sources(job)
    assert not plane.client.document(f'users/{uid}/deleted_conversations/{cid}').get().exists
    assert not _rows(plane) and sent == []


@pytest.mark.parametrize('finish', ['confirmed', 'wiped'])
def test_late_batch_cannot_recreate_an_obsolete_notice(plane, sent, monkeypatch, finish):
    from database import batch_pipeline_conversation_purge as purge

    uid, cid = plane.uid, 'overlap'
    marker = plane.client.document(f'users/{uid}/deleted_conversations/{cid}')
    marker.set({'deleted_at': jobs._now(), 'deleted_by_person': False})
    original = purge.purge_conversations

    def finish_elsewhere(*args, **kwargs):
        result = original(*args, **kwargs)
        if finish == 'wiped':
            marker.delete()
        else:
            tombstones.accept_deletion(uid, cid, deleted_by_person=True, firestore_client=plane.client)
            assert notices.reconcile() == 1 and sent == [cid]
        return result

    monkeypatch.setattr(purge, 'purge_conversations', finish_elsewhere)
    _late_scan(plane, cid)
    assert sent == ([cid] if finish == 'confirmed' else [])
    assert not _rows(plane)
