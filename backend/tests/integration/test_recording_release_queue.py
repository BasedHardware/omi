"""Recording obligations use the public card and source paths on loopback."""

from contextlib import contextmanager
from datetime import timedelta

from database import session_audio_purge_jobs as later

import pytest
from google.cloud import firestore

from database import conversation_batch_purge_jobs as jobs, conversation_tombstones, merged_sources, legal_holds
from database import conversation_merge_jobs, conversations_v3 as store
from tests.integration.test_card_delete_atomic_firestore import _card, _claim
from tests.integration.test_conversation_batch_purge_emulator import plane, route  # noqa: F401
from tests.integration.test_session_audio_purge_emulator import _row, _store, _listing, bucket  # noqa: F401
from utils import cloud_tasks
from utils.conversations.v3 import service
from utils.conversations import deletion_batch_purge
from utils.sync.assignment import _donor_redirect_patch

pytestmark = pytest.mark.integration


@pytest.fixture
def release(plane, bucket, route, monkeypatch):
    monkeypatch.setenv('RECORDING_RELEASE_FROM', '2020-01-01T00:00:00+00:00')
    monkeypatch.setattr(service.batch_pipeline_purge, 'purge_batch_owner', lambda *a, **kw: None)
    monkeypatch.setattr(service.batch_go_privacy, 'close_conversation', lambda *_: True)
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    root = _row(plane, 'rec')
    root.set(
        dict(
            recording=True,
            status='completed',
            claims=[_claim('card', 0, 30)],
            sync_merged_from=['source'],
            unresolved_source_ids=['second'],
            transcript_segments=[{'text': 'synthetic'}],
        )
    )
    _row(plane, 'card').set(_card('card', 0, 30))
    for name in ('source', 'second'):
        _row(plane, name).set(
            {**_donor_redirect_patch({}, 'rec'), 'recording': True, 'transcript_segments': [{'text': 'synthetic'}]}
        )
    audio = {name: _store(plane, bucket, name) for name in ('rec', 'source', 'second')}
    conversation_tombstones.record_deletion(plane.uid, 'card')
    plane.root, plane.audio = root, audio
    return plane


def debts(w):
    return {
        d.get('owed_source'): d.reference
        for d in w.client.collection(jobs.COLLECTION).stream()
        if (d.to_dict() or {}).get('source_owner') == w.uid
    }


def run(w, cid):
    ref = debts(w)[cid]
    ref.update({'dispatched_at': jobs._now(), 'release_generation': 1})
    return deletion_batch_purge.run_source(ref.id, 1)


def test_release(release):
    w = release
    service.purge_audio(w.uid, 'rec')
    assert not w.audio['rec'].exists() and not w.root.get().get('v3_audio_purge_pending')
    assert set(debts(w)) == {'source', 'second'}
    for cid in ('source', 'second'):
        assert run(w, cid) == 'erased'
        assert not w.audio[cid].exists()
        assert _row(w, cid).get().get('transcript_segments')
    assert w.root.get().get('transcript_segments') and not debts(w)


@pytest.mark.parametrize('field', merged_sources.LISTS)
def test_independent_sources(release, field):
    w = release
    other = _row(w, 'other')
    other.set(_listing(field, 'source'))
    service.purge_audio(w.uid, 'rec')
    assert run(w, 'source') == 'undecided' and w.audio['source'].exists()
    assert run(w, 'second') == 'erased'
    assert not w.audio['second'].exists() and not w.audio['rec'].exists()
    assert set(debts(w)) == {'source'}
    other.delete()
    assert run(w, 'source') == 'erased' and not w.audio['source'].exists()


@pytest.mark.parametrize('field', merged_sources.LISTS)
def test_recording_listing(release, field):
    w = release
    _row(w, 'other').set(_listing(field, 'rec'))
    with pytest.raises(conversation_tombstones.SourcesUndecided):
        service.purge_audio(w.uid, 'rec')
    assert w.audio['rec'].exists() and not debts(w)


def test_earlier_cut(release):
    w = release
    mark = w.client.collection('users').document(w.uid).collection('deleted_conversations').document('card')
    mark.update({'recording_release_at': firestore.DELETE_FIELD, 'deleted_at': jobs._now() - timedelta(days=365)})
    conversation_tombstones.record_deletion(w.uid, 'card')
    assert service.purge_audio(w.uid, 'rec') == 'prior'
    assert not debts(w) and all(blob.exists() for blob in w.audio.values())


@pytest.mark.parametrize('case', ['pause', 'claim', 'living', 'hold', 'pending', 'backfill', 'mark', 'move'])
def test_source_recheck(release, case, monkeypatch):
    w = release
    service.purge_audio(w.uid, 'rec')
    source = _row(w, 'source')
    if case == 'pause':
        monkeypatch.delenv('RECORDING_RELEASE_FROM')
    elif case == 'hold':
        legal_holds.place_legal_hold(w.uid, issuer='admin', active=True)
    elif case in ('mark', 'move'):
        _row(w, 'next').set({'recording': True})
        if case == 'mark':
            w.client.collection('users').document(w.uid).collection('deleted_conversations').document('source').set(
                {'sync_merged_into': 'next'}
            )
        else:
            source.update({'sync_merged_into': 'next'})
    else:
        source.update(
            {
                'claim': {'claims': [_claim('other', 0, 1)]},
                'living': {'deleted': False},
                'pending': {'v3_pending': True},
                'backfill': {'v3_backfill_run': 'open'},
            }[case]
        )
    assert run(w, 'source') in ('undecided', 'paused', 'held')
    assert w.audio['source'].exists() and 'source' in debts(w)


def test_last_read(release, monkeypatch):
    w = release
    service.purge_audio(w.uid, 'rec')

    def intake(*args, **kwargs):
        _row(w, 'source').update({'deleted': False})

    monkeypatch.setattr(service.batch_pipeline_purge, 'purge_batch_owner', intake)
    assert run(w, 'source') == 'undecided'
    assert w.audio['source'].exists() and 'source' in debts(w)


@pytest.mark.parametrize('phase', ['held', 'copying'])
def test_an_open_merge_protects_only_its_source(release, phase):
    w = release
    job = w.client.collection(conversation_merge_jobs.COLLECTION).document()
    job.set(
        dict(uid=w.uid, kind=conversation_merge_jobs.KIND, phase=phase, status='leased', conversation_ids=['source'])
    )
    service.purge_audio(w.uid, 'rec')
    assert run(w, 'source') in ('held_merge', 'undecided')
    assert run(w, 'second') == 'erased'
    assert w.audio['source'].exists() and not w.audio['rec'].exists()
    job.delete()
    assert run(w, 'source') == 'erased'


def test_lineage_can_change_while_waiting(release):
    w = release
    other = _row(w, 'other')
    other.set({'recording': True, 'unresolved_source_ids': ['source']})
    service.purge_audio(w.uid, 'rec')
    assert run(w, 'source') == 'undecided'
    target = _row(w, 'target')
    target.set({'recording': True, 'sync_merged_from': ['other']})
    other.update(_donor_redirect_patch({}, 'target'))
    assert run(w, 'source') == 'undecided'
    target.update({'deleted': True})
    assert run(w, 'source') == 'erased'


def test_pending_parent_covers_interruption(release, monkeypatch):
    w = release
    owe = store.owe_source

    def stop(tx, client, uid, owner, source, **kw):
        if 'source' in source:
            raise RuntimeError('retry')
        return owe(tx, client, uid, owner, source, **kw)

    with monkeypatch.context() as m:
        m.setattr(store, 'owe_source', stop)
        with pytest.raises(RuntimeError):
            service.purge_audio(w.uid, 'rec')
    assert not debts(w) and w.root.get().get('v3_audio_purge_pending')
    service.purge_audio(w.uid, 'rec')
    assert set(debts(w)) == {'source', 'second'} and not w.root.get().get('v3_audio_purge_pending')


def test_later_pass_rechecks_under_gate(release, bucket, monkeypatch):

    w = release
    service.purge_audio(w.uid, 'rec')
    assert run(w, 'source') == 'erased'
    again = _store(w, bucket, 'source')
    ref = next(
        d.reference
        for d in w.client.collection(jobs.SESSION_AUDIO_COLLECTION).stream()
        if (d.to_dict() or {}).get('conversation_ids') == ['source']
    )
    ref.update({'release_generation': 2, 'armed_at': jobs._now() - timedelta(days=4)})
    gate = later.destructive_operation_gate

    @contextmanager
    def changed(*args, **kwargs):
        with gate(*args, **kwargs):
            _row(w, 'other').set(_listing(merged_sources.LISTS[-1], 'source'))
            yield

    monkeypatch.setattr(later, 'destructive_operation_gate', changed)
    assert deletion_batch_purge.run_session_audio(ref.id, 2) == 'kept'
    assert again.exists() and ref.get().get('waiting_ids') == ['source']
