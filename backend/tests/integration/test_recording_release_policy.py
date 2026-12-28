"""Admission, source ownership and release boundaries on synthetic loopback data."""

import asyncio
from contextlib import contextmanager
from datetime import timedelta
import json

import pytest
from google.cloud import firestore

from database import conversation_batch_purge_jobs as jobs, conversation_tombstones as marks
from database import conversations_v3 as store, legal_holds
from database.conversation_headroom import account_deletion_document
from tests.integration.test_recording_release_queue import (
    _card,
    _claim,
    _row,
    release,
    plane,
    route,
    bucket,
    run,
    debts,
    merged_sources,
)  # noqa: F401
from utils.conversations.v3 import service

pytestmark = pytest.mark.integration
START = 'RECORDING_RELEASE_FROM'


def mark(w, cid):
    return w.client.document(f'users/{w.uid}/deleted_conversations/{cid}')


@pytest.mark.parametrize('accept', [True, False])
def test_first_owner_mark(release, accept):
    w = release
    _row(w, 'merged').set(_card('merged', 0, 1))
    marks.record_deletion(w.uid, 'merged', kept_by_merge=True)
    assert 'recording_release_at' not in mark(w, 'merged').get().to_dict()
    _row(w, 'new').set(_card('new', 1, 2))
    (marks.accept_deletion if accept else marks.record_deletion)(w.uid, 'new')
    snap = mark(w, 'new').get()
    assert snap.get('recording_release_at') <= snap.create_time
    marks.record_deletion(w.uid, 'new')
    assert mark(w, 'new').get().get('recording_release_at') == snap.get('recording_release_at')


@pytest.mark.parametrize('field', ['deleted_spans', 'v3_backfill_deleted_copies', 'recording_cut_ids'])
def test_all_cuts_required(release, field):
    w = release
    mark(w, 'older').set({'deleted_at': jobs._now()})
    w.root.update({field: firestore.ArrayUnion([_claim('older', 1, 2) if field == 'deleted_spans' else 'older'])})
    assert service.purge_audio(w.uid, 'rec') == 'prior'
    assert w.audio['rec'].exists() and not debts(w)


def test_undated_cut_by_id(release):
    w = release
    other = _row(w, 'undated')
    other.set(dict(recording=True, status='completed', claims=[dict(conversation_id='c', start=None, end=None)]))
    _row(w, 'c').set(dict(_card('c', 0, 5, 'undated'), started_at=None, finished_at=None))
    marks.record_deletion(w.uid, 'c')
    assert other.get().get('recording_cut_ids') == ['c']
    service.purge_audio(w.uid, 'undated')
    assert other.get().get('v3_audio_erased')


@pytest.mark.parametrize('case', ['earlier', 'independent', 'donor', 'stale', 'account', 'hold'])
def test_ownership_before_close(release, case):
    w = release
    service.purge_audio(w.uid, 'rec')
    ref = debts(w)['source']
    debt = ref.get()
    error = marks.SourcesUndecided
    if case == 'earlier':
        _row(w, 'source').update({'deleted_spans': [_claim('older', 1, 3)]})
    if case == 'independent':
        mark(w, 'source').set({'deleted_at': jobs._now()})
    if case == 'donor':
        _row(w, 'source').update({store.MERGE_TARGET_FIELD: 'other'})
    if case == 'stale':
        ref.update({'release_generation': 5})
    if case == 'account':
        account_deletion_document(w.uid, firestore_client=w.client).set({'wipe_status': 'running'})
        error = ValueError
    if case == 'hold':
        legal_holds.place_legal_hold(w.uid, issuer='admin', active=True)
        error = legal_holds.LegalHoldActive
    with pytest.raises(error):
        store.check_recording_source(w.uid, 'rec', 'source', close=True, debt=debt)
    assert w.audio['source'].exists() and ref.get().exists


@pytest.mark.parametrize('cid', ['source', 'rec'])
def test_shared_original(release, bucket, cid, monkeypatch):
    w = release
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    _row(w, 'alive').set({'id': 'alive', 'status': 'completed'})
    upload = bucket.blob(f'raw-sync/{w.uid}/shared.wav')
    upload.metadata = {'conversation_id': 'alive', 'conversation_ids': json.dumps(['alive', cid])}
    upload.upload_from_string(b'synthetic')
    service.purge_audio(w.uid, 'rec')
    assert run(w, 'source') == 'erased'
    assert upload.exists() and not w.audio[cid].exists()


def test_ordinary_owner_completes_source(release):
    w = release
    _row(w, 'other').set({'id': 'other', 'status': 'completed', 'sync_merged_from': ['source']})
    _row(w, 'source').update({'sync_merged_into': 'other'})
    service.purge_audio(w.uid, 'rec')
    assert run(w, 'source') == 'undecided'
    marks.record_deletion(w.uid, 'other')
    assert merged_sources.claim(w.uid, 'other', ['source']) == ['source']
    marks.record_deletion(w.uid, 'source')
    _row(w, 'source').delete()
    _row(w, 'other').delete()
    assert run(w, 'source') == 'erased' and 'source' not in debts(w)


@pytest.mark.parametrize('change', ['claim', 'list', 'clear'])
def test_last_read_inside_recording_gate(release, monkeypatch, change):
    w = release
    gate = service.storage.audio_purge_gate

    @contextmanager
    def changed(uid):
        with gate(uid) as token:
            if change == 'claim':
                w.root.update({'claims': [_claim('new', 1, 3)]})
            elif change == 'list':
                w.root.update({'sync_merged_from': ['another']})
            else:
                monkeypatch.delenv(START)
            yield token

    monkeypatch.setattr(service.storage, 'audio_purge_gate', changed)
    with pytest.raises(marks.SourcesUndecided):
        service.purge_audio(w.uid, 'rec')
    assert w.audio['rec'].exists() and w.root.get().get('v3_audio_purge_pending')


def test_retained_donor_has_own_decision(release):
    w = release
    _row(w, 'retained').set({'deleted': True, 'recording': True})
    w.root.update({store.RETAINED_DONORS_FIELD: ['retained']})
    with pytest.raises(service.AudioPurgeIntakesPending):
        service.purge_audio(w.uid, 'rec')
    assert set(debts(w)) == {'source', 'second', 'retained'}
    assert run(w, 'retained') == 'erased'


def test_go_close_before_source(release, monkeypatch):
    w = release
    service.purge_audio(w.uid, 'rec')
    _row(w, 'source').update({store.go_conversation_purge.GO_SESSION_BINDING: 'session'})
    monkeypatch.setattr(service.batch_go_privacy, 'close_conversation', lambda *_: False)
    assert run(w, 'source') == 'go_waiting'
    assert w.audio['source'].exists() and not mark(w, 'source').get().exists


def test_release_clocks_and_later_pass(release, monkeypatch):
    w = release
    service.purge_audio(w.uid, 'rec')
    ref = debts(w)['source']
    now = jobs._now() + timedelta(hours=2)
    assert ref.id in {d.id for d in jobs.due_jobs(now=now)}
    generation, _ = jobs.claim_dispatch(ref.id, now=now)
    row = ref.get().to_dict()
    assert row['release_generation'] == generation
    assert not {'source_generation', 'source_due', 'due_at', 'generation'}.intersection(row)
    assert jobs.run_source(ref.id, generation - 1, erase=pytest.fail) == 'superseded'
    assert run(w, 'source') == 'erased'
    monkeypatch.delenv(START)
    assert run(w, 'second') == 'paused'
    assert w.audio['second'].exists()
    later = next(
        doc.reference
        for doc in w.client.collection(jobs.SESSION_AUDIO_COLLECTION).stream()
        if doc.get('conversation_ids') == ['source']
    )
    later.update({'release_generation': 7, 'armed_at': now - timedelta(days=4)})
    assert store.session_audio_purge_jobs.run(later.id, 7, erase=pytest.fail) == 'kept'
    assert later.get().get('waiting_ids') == ['source']


def test_daily_review_and_resume(release, monkeypatch):
    w = release
    mark(w, 'card').update({'recording_release_at': firestore.DELETE_FIELD})
    now = jobs._now()
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    saved = {}

    class Cursor:
        get = saved.get

        def set(self, key, value, **kw):
            saved[key] = value

        def delete(self, key):
            saved.pop(key, None)

    monkeypatch.setattr(service.recovery_sweep, '_sweep_redis', Cursor)
    monkeypatch.setattr(service.recovery_sweep, 'AUDIO_PAGE', 1)
    monkeypatch.setattr(service.recovery_sweep, 'AUDIO_PAGES', 1)
    _row(w, 'z').set(
        {
            'recording': True,
            'status': 'completed',
            'deleted_spans': [_claim('last', 1, 3)],
            'v3_audio_purge_pending': True,
        }
    )
    mark(w, 'last').set({'recording_release_at': now})
    for i in range(4):
        asyncio.run(service._sweep_audio_purges(w.client, now + timedelta(minutes=i)))
        if i == 0:
            assert list(saved.values()) == [w.root.path]
        if i == 1:
            assert _row(w, 'z').get().get('v3_audio_erased')
        if i == 2:
            assert not saved
    assert w.root.get().get('recording_check_after') == now + timedelta(days=1)
    assert w.audio['rec'].exists()
