"""Check admission costs and resume each durable step using the real transaction client."""

import asyncio
from datetime import timedelta

import pytest

from database import conversation_batch_purge_jobs as jobs, conversation_tombstones as marks, conversations_v3 as store
from tests.integration.test_recording_release_queue import (
    _card,
    _row,
    release,
    plane,
    route,
    bucket,
    run,
    debts,
)  # noqa: F401
from utils.conversations.v3 import service

pytestmark = pytest.mark.integration
START = 'RECORDING_RELEASE_FROM'


@pytest.mark.parametrize('value', [None, 'invalid', '2026-01-01T00:00:00', '2026-02-31T00:00:00Z'])
def test_disabled_delete_read_set(plane, monkeypatch, value):
    w = plane
    if value is None:
        monkeypatch.delenv(START, raising=False)
    else:
        monkeypatch.setenv(START, value)
    assert service.recording_release_from() is None
    _row(w, 'rec').set(dict(recording=True, claims=[dict(conversation_id='new')], status='completed'))
    _row(w, 'new').set(dict(_card('new', 0, 1), started_at=None, finished_at=None))
    reads = []
    api = w.client._firestore_api
    read = api.batch_get_documents

    def count(request, *args, **kw):
        reads.extend(name.split('/')[-2] for name in request['documents'])
        return read(request, *args, **kw)

    monkeypatch.setattr(api, 'batch_get_documents', count)
    marks.record_deletion(w.uid, 'new')
    assert sorted(reads) == [
        'conversations',
        'conversations',
        'deleted_conversations',
        'deleted_conversations',
        'legal_holds',
    ]
    assert 'recording_release_at' not in w.client.document(f'users/{w.uid}/deleted_conversations/new').get().to_dict()
    assert 'recording_cut_ids' not in _row(w, 'rec').get().to_dict()
    assert 'recording_check_after' not in _row(w, 'rec').get().to_dict()


@pytest.mark.parametrize('mode', ['off', 'bad', 'later', 'older'])
@pytest.mark.parametrize('paused', ['true', 'false'])
def test_ordinary_sweep_rule(release, monkeypatch, mode, paused):
    w = release
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', paused)
    if mode == 'off':
        monkeypatch.delenv(START)
    elif mode == 'bad':
        monkeypatch.setenv(START, 'unreadable')
    elif mode == 'later':
        monkeypatch.setenv(START, (jobs._now() + timedelta(days=1)).isoformat())
    else:
        w.client.document(f'users/{w.uid}/deleted_conversations/card').set({'deleted_at': jobs._now()})
    reads = []
    original = store.takes_release

    def admission(*args):
        reads.append(args)
        return original(*args)

    monkeypatch.setattr(store, 'takes_release', admission)
    if paused == 'false' or mode in ('older', 'later'):
        asyncio.run(service._sweep_audio_purges(w.client, jobs._now()))
    else:
        phases = []

        async def phase(name, fn):
            phases.append(name)
            return 0

        monkeypatch.setattr(service.recovery_sweep, 'run_phase', phase)
        asyncio.run(service.sweep())
        assert 'audio_purges' not in phases
    assert bool(reads) == (mode in ('older', 'later'))
    assert w.audio['rec'].exists() == (paused == 'true')
    assert not debts(w)


@pytest.mark.parametrize('step', ['claim', 'parent_audio', 'completion', 'source_close', 'intake', 'source_audio'])
def test_resume_after_step(release, monkeypatch, step):
    w = release
    method = {'claim': 'claim_release', 'completion': 'check_release', 'source_close': 'check_recording_source'}.get(
        step
    )
    erase = service.storage.delete_privacy_conversation_audio

    def after_commit(*args, **kw):
        result = commit(*args, **kw)
        if step == 'claim' or kw.get('finish') or kw.get('close'):
            raise RuntimeError('stop')
        return result

    def after_audio(uid, cid, **kw):
        erase(uid, cid, **kw)
        if (step, cid) in (('parent_audio', 'rec'), ('source_audio', 'source')):
            raise RuntimeError('stop')

    def after_intake(*args, **kw):
        if step == 'intake':
            raise RuntimeError('stop')

    source = step in ('source_close', 'intake', 'source_audio')
    if source:
        service.purge_audio(w.uid, 'rec')
    with monkeypatch.context() as m:
        if method:
            commit = getattr(store, method)
            m.setattr(store, method, after_commit)
        m.setattr(service.storage, 'delete_privacy_conversation_audio', after_audio)
        m.setattr(service.batch_pipeline_purge, 'purge_batch_owner', after_intake)
        with pytest.raises(RuntimeError, match='stop'):
            run(w, 'source') if source else service.purge_audio(w.uid, 'rec')
    assert set(debts(w)) == {'source', 'second'}
    if w.root.get().get('v3_audio_purge_pending'):
        service.purge_audio(w.uid, 'rec')
    for cid in ('source', 'second'):
        assert run(w, cid) == 'erased'
    assert not debts(w) and not any(blob.exists() for blob in w.audio.values())


@pytest.mark.parametrize('event', ['absent', 'superseded'])
def test_later_pass_requires_its_owner_and_generation(release, event, monkeypatch):
    from contextlib import contextmanager

    w = release
    service.purge_audio(w.uid, 'rec')
    assert run(w, 'source') == 'erased'
    ref = next(
        doc.reference
        for doc in w.client.collection(jobs.SESSION_AUDIO_COLLECTION).stream()
        if doc.get('conversation_ids') == ['source']
    )
    ref.update({'release_generation': 2, 'armed_at': jobs._now() - timedelta(days=4)})
    later = store.session_audio_purge_jobs
    gate = later.destructive_operation_gate

    @contextmanager
    def changed(*args, **kwargs):
        with gate(*args, **kwargs):
            if event == 'absent':
                _row(w, 'source').delete()
                w.client.document(f'users/{w.uid}/deleted_conversations/source').delete()
            else:
                ref.update({'release_generation': 3})
            yield

    monkeypatch.setattr(later, 'destructive_operation_gate', changed)
    outcome = later.run(ref.id, 2, erase=pytest.fail)
    assert outcome == ('kept' if event == 'absent' else 'superseded')
    assert ref.get().exists
