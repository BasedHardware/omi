"""Exercise card ownership, independent schedules and bounded recovery on loopback."""

import asyncio
from datetime import timedelta

import pytest

from database import conversation_tombstones as marks, session_audio_purge_jobs as later
from database.conversation_headroom import account_deletion_document
from tests.integration.test_recording_release_policy import START, mark
from tests.integration.test_recording_release_queue import (
    _card,
    _claim,
    _row,
    debts,
    jobs,
    release,
    plane,
    route,
    bucket,
    run,
    store,
)  # noqa: F401
from utils.conversations import delayed_purges, merge_conversations_job
from utils.conversations.v3 import service

pytestmark = pytest.mark.integration


def passes(w):
    return {
        tuple(d.get('conversation_ids')): d.reference
        for d in w.client.collection(jobs.SESSION_AUDIO_COLLECTION).stream()
        if d.get('uid') == w.uid
    }


def test_card_pass_survives_clear(release, monkeypatch):
    w = release
    _row(w, 'c').set(_card('c', 0, 5, 'r'))
    _row(w, 'r').set(dict(recording=True, status='completed', claims=[_claim('c', 0, 5)]))
    with marks.defer_batch_purges(w.uid):
        marks.record_deletion(w.uid, 'c')
    card = passes(w)[('c',)].get()
    service.purge_audio(w.uid, 'r')
    monkeypatch.delenv(START)
    assert card.reference.get().update_time == card.update_time
    due = jobs.due_jobs(collection=jobs.SESSION_AUDIO_COLLECTION, now=jobs._now() + timedelta(days=2))
    assert [d.id for d in due] == [card.id]


@pytest.mark.parametrize('before', [True, False])
def test_cleanup_inherits_owner_time(release, monkeypatch, before):
    w = release
    _row(w, 'r').set(dict(recording=True, status='completed', claims=[_claim('s', 0, 5)]))
    _row(w, 's').set(dict(_card('s', 0, 5, 'r'), merge_job_id='job'))
    _row(w, 'm').set(_card('m', 0, 5, 'r'))
    if before:
        monkeypatch.delenv(START)
    marks.accept_deletion(w.uid, 'm')
    original = mark(w, 'm').get().to_dict().get('recording_release_at')
    monkeypatch.setenv(START, jobs._now().isoformat())
    merge_conversations_job._delete_sources(
        dict(uid=w.uid, merge_target_id='m', conversation_ids=['s'], job_id='job', lease_epoch=1)
    )
    marks.record_deletion(w.uid, 's')
    assert mark(w, 's').get().to_dict().get('recording_release_at') == original
    assert service.purge_audio(w.uid, 'r') == 'prior'


@pytest.mark.parametrize('field', ['sync_merged_into', 'transcript_corrections_moved_to', 'deleted'])
def test_non_owner_mark(release, field):
    w = release
    _row(w, 'former').set({**_card('former', 0, 1), field: 'other' if field != 'deleted' else True})
    marks.record_deletion(w.uid, 'former')
    assert 'recording_release_at' not in mark(w, 'former').get().to_dict()


def test_separate_census_and_clocks(release, monkeypatch):
    w = release
    service.purge_audio(w.uid, 'rec')
    ref = passes(w)[('rec',)]
    ref.update({'release_generation': 5})
    later.run(ref.id, 5, erase=lambda *args: None)
    row = ref.get().to_dict()
    assert 'release_due' in row and 'release_overdue_at' in row
    assert not {'due_at', 'overdue_at', 'source_due'}.intersection(row)
    assert 'release_owed_at' in debts(w)['source'].get().to_dict()
    now = jobs._now() + timedelta(days=31)
    monkeypatch.delenv(START)
    for collection in (jobs.COLLECTION, jobs.SESSION_AUDIO_COLLECTION):
        assert not jobs.due_jobs(now=now, collection=collection)
    assert jobs.OLD_SOURCE_DEBTS._value.get() == 0
    assert jobs.OLDEST_SOURCE_WAIT._value.get() == 0
    assert jobs.release_counts(w.client) == (2, 1)


def test_source_dispatch_boundaries(release, monkeypatch):
    w = release
    service.purge_audio(w.uid, 'rec')
    ref = debts(w)['source']
    assert ref.id.startswith('source-release-')
    ref.update({'dispatched_at': jobs._now(), 'release_generation': 1})
    assert jobs.run_source(ref.id, 1, erase=pytest.fail) == 'undecided'
    assert not delayed_purges.deletes_are_waiting([ref.get()], [], page=1, now=jobs._now())
    monkeypatch.delenv(START)
    assert not jobs.due_jobs(now=jobs._now() + timedelta(days=2))


def test_closed_root_required_to_finish(release):
    w = release
    claim = store.claim_release(w.uid, 'rec')
    w.root.update({'v3_audio_erased': False})
    with pytest.raises(marks.SourcesUndecided):
        store.check_release(w.uid, 'rec', claim, finish=True)
    assert w.root.get().get('v3_audio_purge_pending')


@pytest.mark.parametrize('other', [False, True])
def test_missing_source_ownership(release, other):
    w = release
    service.purge_audio(w.uid, 'rec')
    mark(w, 'source').set({'deleted_at': jobs._now(), **({'recording_source': 'other'} if other else {})})
    _row(w, 'source').delete()
    assert run(w, 'source') == ('undecided' if other else 'erased')
    assert ('source' in debts(w)) == other
    assert w.audio['source'].exists()


def test_completed_wipe(release):
    w = release
    service.purge_audio(w.uid, 'rec')
    account_deletion_document(w.uid, firestore_client=w.client).set({'uid': w.uid, 'wipe_status': 'completed'})
    assert run(w, 'source') == 'wiped'


def test_undecided_waits_one_day(release):
    w = release
    now = jobs._now()
    _row(w, 'n').set({'unresolved_source_ids': ['rec']})
    asyncio.run(service._sweep_audio_purges(w.client, now))
    snap = w.root.get()
    assert snap.get('recording_check_after') == now + timedelta(days=1)
    asyncio.run(service._sweep_audio_purges(w.client, now + timedelta(hours=23)))
    assert w.root.get().update_time == snap.update_time


def test_older_until_date_changes(release, monkeypatch):
    w = release
    now = jobs._now()
    monkeypatch.setenv(START, (now + timedelta(days=2)).isoformat())
    asyncio.run(service._sweep_audio_purges(w.client, now))
    snap = w.root.get()
    asyncio.run(service._sweep_audio_purges(w.client, now + timedelta(hours=25)))
    assert w.root.get().update_time == snap.update_time
    monkeypatch.setenv(START, '2020-01-01T00:00:00Z')
    asyncio.run(service._sweep_audio_purges(w.client, now + timedelta(hours=26)))
    assert not w.audio['rec'].exists()


def test_covered_cut_still_linked(release, monkeypatch):
    w = release
    _row(w, 'r').set(dict(recording=True, status='completed', claims=[_claim('old', 0, 3), _claim('new', 0, 5)]))
    for cid in ('old', 'new'):
        _row(w, cid).set(_card(cid, 0, 5, 'r'))
    with monkeypatch.context() as m:
        m.delenv(START)
        marks.record_deletion(w.uid, 'old')
    marks.record_deletion(w.uid, 'new')
    assert service.purge_audio(w.uid, 'r') == 'undecided'
    _row(w, 'old').delete()
    assert service.purge_audio(w.uid, 'r') == 'prior'
    assert not _row(w, 'r').get().to_dict().get('v3_audio_erased')


def test_budget_resumes_at_next_recording(release, monkeypatch):
    w = release
    now = jobs._now()
    monkeypatch.setattr(service.recovery_sweep, 'AUDIO_READS', 96, raising=False)
    w.root.update({'recording_cut_ids': [f'cut{i}' for i in range(120)]})
    for i in range(120):
        mark(w, f'cut{i}').set({'recording_release_at': now})
    _row(w, 'z').set(
        dict(recording=True, status='completed', deleted_spans=[_claim('card', 0, 5)], v3_audio_purge_pending=True)
    )
    position = service.recovery_sweep.AudioPosition()
    position.after = position.key = None
    monkeypatch.setattr(service.recovery_sweep, 'AudioPosition', lambda: position)
    api = w.client._firestore_api
    get = api.batch_get_documents
    reads = []

    def count(request, *args, **kw):
        reads.extend(request['documents'])
        return get(request, *args, **kw)

    monkeypatch.setattr(api, 'batch_get_documents', count)
    asyncio.run(service._sweep_audio_purges(w.client, now))
    assert 0 < len(reads) <= 94 and position.after == w.root.path
    monkeypatch.setattr(service.recovery_sweep, 'AUDIO_READS', 3000)
    asyncio.run(service._sweep_audio_purges(w.client, now + timedelta(minutes=30)))
    assert _row(w, 'z').get().get('v3_audio_erased')
    assert w.audio['rec'].exists()
