"""Only the writer of a committed, unmarked pack may restore playback debt."""

import asyncio
from unittest.mock import Mock

import pytest

from database import listen_audio_writers as writers, record_projection_rebuild as jobs
from database.record_projection_rebuild import mark_due
from database.batch_pipeline_privacy import privacy_owner_key
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_live_audio_hold import (
    delete_conversation,
    gate_up,
    host,
    quick as quick,
    settled,
    speak,
    stored,
    world as world,
)
from utils.other import live_audio_archive as live, live_audio_hold as hold

UID, CID = 'owner', 'recording'
SOURCE = ('users', UID, 'conversations', CID)
MARKER = (jobs.COLLECTION, jobs.marker_id(UID, CID))


@pytest.fixture
def db(world, monkeypatch):
    store = StrictFirestore()
    store.rows = world.rows
    store.rows['users', UID] = {'private_cloud_sync_enabled': True}
    store.rows[SOURCE] = {'private_cloud_sync_enabled': True, **writers.initial('first')}
    monkeypatch.setattr(writers, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(jobs, 'mark_due', mark_due)
    return store


@pytest.mark.parametrize(
    'refusal',
    [
        'deleted',
        'deleted_spans',
        'send_blocked_spans',
        'v3_audio_purge_pending',
        'v3_audio_erased',
        'tombstone',
        'discarded',
        'record_audio_removal_pending',
        'sync_merged_into',
        'account_off',
        'account_unknown',
        'recording_off',
        'missing_setting',
        'user_gone',
        'blocked',
        'deleting',
        'gate',
    ],
)
def test_new_privacy_state_prevents_mark_but_writer_drains(db, refusal):
    if refusal == 'tombstone':
        delete_conversation(db, UID, CID)
    elif refusal == 'gate':
        gate_up(db, UID)
    elif refusal == 'deleting':
        db.rows['account_deletions', UID] = {'wipe_status': 'pending'}
    elif refusal == 'blocked':
        db.rows['batch_pipeline_privacy', privacy_owner_key(UID)] = {'blocked': True}
    elif refusal == 'account_off':
        db.rows['users', UID]['private_cloud_sync_enabled'] = False
    elif refusal == 'account_unknown':
        db.rows['users', UID].pop('private_cloud_sync_enabled')
    elif refusal == 'recording_off':
        db.rows[SOURCE]['private_cloud_sync_enabled'] = False
    elif refusal == 'missing_setting':
        db.rows[SOURCE].pop('private_cloud_sync_enabled')
    elif refusal == 'user_gone':
        del db.rows['users', UID]
    else:
        db.rows[SOURCE][refusal] = True
    assert not writers.settle(UID, CID, 'first', retry_projection=True)
    assert MARKER not in db.rows
    assert db.rows[SOURCE][writers.WRITERS] == {}


def test_only_the_owning_process_can_restore_once(db):
    assert not writers.settle(UID, CID, 'other', retry_projection=True)
    assert MARKER not in db.rows
    assert writers.settle(UID, CID, 'first', retry_projection=True)
    assert db.rows.pop(MARKER)['kind'] == jobs.KIND
    assert not writers.settle(UID, CID, 'first', retry_projection=True)
    assert MARKER not in db.rows


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['storage', 'before_mark', 'after_mark', 'deleted', 'settlement', 'recovered'])
async def test_only_unconfirmed_marker_is_retried_at_finish(db, world, quick, monkeypatch, failure):
    quick(HOLD_SECONDS=0.3)
    archive = live.LiveAudioArchive(host())
    db.rows[SOURCE]['id'] = CID
    archive.seed_writer(db.rows[SOURCE])
    token = archive._writers[CID][0]
    monkeypatch.setattr(live, 'projection_debt_enabled', lambda: True)
    fallback = Mock()
    monkeypatch.setattr(live, 'record_fallback', fallback)
    calls = []

    def mark(uid, cid, **kwargs):
        if 'transaction' in kwargs:
            if failure == 'settlement':
                raise OSError
            return mark_due(uid, cid, **kwargs)
        calls.append(cid)
        if failure == 'deleted':
            delete_conversation(world, uid, cid)
        if failure != 'after_mark' and not (failure == 'recovered' and len(calls) > 1):
            raise OSError

    monkeypatch.setattr(jobs, 'mark_due', mark)
    if failure == 'after_mark':
        archive.host.send_event = Mock(side_effect=OSError)
    if failure == 'storage':
        monkeypatch.setattr(live, 'commit_capture', Mock(side_effect=OSError))
    await speak(archive, 0, 1)
    await archive.leave()
    await settled(archive)
    await hold.drain_writer_settlements(3)
    assert (MARKER in db.rows) == (failure == 'before_mark')
    assert (token in db.rows[SOURCE][writers.WRITERS]) == (failure == 'settlement')
    assert stored(world) == ([] if failure == 'storage' else [0])
    assert bool(archive.host.events) == (failure == 'recovered')
    assert [call.kwargs['to_mode'] for call in fallback.call_args_list if call.kwargs['outcome'] == 'recovered'] == (
        ['writer_settlement'] if failure == 'before_mark' else []
    )


@pytest.mark.asyncio
async def test_old_success_cannot_clear_a_newer_receipt(db, quick, monkeypatch):
    quick(HOLD_SECONDS=0.3)
    archive = live.LiveAudioArchive(host())
    db.rows[SOURCE]['id'] = CID
    archive.seed_writer(db.rows[SOURCE])
    monkeypatch.setattr(live, 'projection_debt_enabled', lambda: True)
    started, newer_failed = asyncio.Event(), asyncio.Event()
    run = live.run_blocking

    async def delay_first(pool, fn, *args, **kwargs):
        if fn is not jobs.mark_due:
            return await run(pool, fn, *args, **kwargs)
        if started.is_set():
            newer_failed.set()
            raise OSError
        started.set()
        await asyncio.wait_for(newer_failed.wait(), 5)

    monkeypatch.setattr(live, 'run_blocking', delay_first)
    await speak(archive, 0, 1)
    await archive.flush(0)
    await asyncio.wait_for(started.wait(), 5)
    await speak(archive, 1, 1)
    await archive.flush(0)
    await asyncio.wait_for(newer_failed.wait(), 5)
    await archive.leave()
    await settled(archive)
    await hold.drain_writer_settlements(3)
    assert db.rows[MARKER]['kind'] == jobs.KIND


@pytest.mark.asyncio
@pytest.mark.parametrize('refusal', ['marker', 'bounds'])
async def test_preclose_recovery_does_not_refresh_a_confirmed_marker_at_settlement(
    db, world, quick, monkeypatch, refusal
):
    h = host()
    h.server_batch_only = True
    archive = live.LiveAudioArchive(h)
    db.rows[SOURCE]['id'] = CID
    archive.seed_writer(db.rows[SOURCE])
    calls, notes = [], []
    monkeypatch.setattr(live, 'projection_debt_enabled', lambda: True)
    monkeypatch.setattr(live, 'note_server_batch_audio_received', lambda *args: True)

    def mark(uid, cid, **kwargs):
        calls.append('finish' if 'transaction' in kwargs else 'direct')
        if refusal == 'marker' and len(calls) <= 2:
            raise OSError
        if 'transaction' in kwargs:
            return mark_due(uid, cid, **kwargs)
        # StrictFirestore implements transaction.set but not the direct DocumentReference.set.
        db.rows[MARKER] = {'kind': jobs.KIND, 'requested_at': len(calls)}

    def note(*args, **kwargs):
        notes.append(args)
        return refusal != 'bounds' or len(notes) > 2

    monkeypatch.setattr(jobs, 'mark_due', mark)
    monkeypatch.setattr(live, 'note_server_batch_audio', note)
    await speak(archive, 0, 60)
    await asyncio.wait_for(archive._wait_settled(), 5)
    assert not archive._unmarked
    version = db.rows[MARKER]['requested_at']
    await archive.leave()
    await hold.drain_writer_settlements(3)
    assert db.rows[SOURCE][writers.WRITERS] == {}
    assert db.rows[MARKER]['requested_at'] == version
    assert calls == ['direct'] * (3 if refusal == 'marker' else 1)
    assert len(notes) == (3 if refusal == 'bounds' else 1)
    assert stored(world) == list(range(60)) and len(h.events) == 1
    assert not archive._moving and not archive._marked and not archive._link_retries


@pytest.mark.parametrize("change", ["lost_writer", "owner_off", "missing_source", "pending_merge", "consent_off"])
def test_stored_pack_needs_its_authorized_source_to_issue_a_receipt(db, change):
    assert writers.retry_link_allowed(UID, CID, 'first', start=1000, end=1060, server_batch=True)
    if change == 'lost_writer':
        db.rows[SOURCE][writers.WRITERS] = {}
    elif change == 'owner_off':
        db.rows['users', UID]['private_cloud_sync_enabled'] = False
    elif change == 'missing_source':
        del db.rows[SOURCE]
    elif change == 'pending_merge':
        db.rows[SOURCE]['merge_job_id'] = 'pending'
    else:
        db.rows[SOURCE]['private_cloud_sync_enabled'] = False
    assert not writers.retry_link_allowed(UID, CID, 'first', start=1000, end=1060, server_batch=True)
    assert MARKER not in db.rows


@pytest.mark.parametrize('start,end', [(1000, 1000), (1001, 1000), (float('nan'), 1000), (1000, float('inf'))])
def test_retry_requires_a_known_pack_window(db, start, end):
    assert not writers.retry_link_allowed(UID, CID, 'first', start=start, end=end, server_batch=False)
