"""An owner's delete that met an unfinished recording, from the request to the erased sound, on the Firestore emulator.

The real delete request, claim release, sweep phases, purge claim and legal hold. The bucket is local storage. Run
as ``test_conversation_batch_purge_emulator.py`` says.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import pytest

from database import conversation_tombstones, conversations_v3 as store, conversations_v3_leases as leases
from database import legal_holds, recording_deletions
from tests.integration.test_conversation_batch_purge_emulator import plane, route  # noqa: F401
from tests.integration.test_session_audio_purge_emulator import _purge_world, _row, _store, bucket  # noqa: F401
from utils import cloud_tasks
from utils.conversations.v3 import Conflict, deletion_finish, service

pytestmark = pytest.mark.integration
SOON, NEXT_DAY = timedelta(minutes=16), timedelta(hours=25)
START = datetime.now(timezone.utc) - timedelta(hours=1)


def _card(plane, cid, minute, recordings=('recording',)):
    begin, end = START + timedelta(minutes=minute), START + timedelta(minutes=minute + 10)
    card = {'v3_derived': True, 'v3_recording_ids': list(recordings), 'started_at': begin, 'finished_at': end}
    _row(plane, cid).set({'id': cid, 'status': 'completed', **card})
    return {'conversation_id': cid, 'start': begin, 'end': end}


def _said(*minutes):
    return [{'text': f'synthetic minute {m}', 'start': m * 60 + 1, 'end': m * 60 + 50} for m in minutes]


def _record(plane, claims, rid='recording', **fields):
    row = {'id': rid, 'recording': True, 'status': 'in_progress', 'started_at': START, 'claims': claims}
    _row(plane, rid).set({**row, 'transcript_segments': _said(*range(10)), **fields})


@pytest.fixture
def world(plane, route, bucket, monkeypatch):  # noqa: F811  (pytest fixtures)
    _purge_world(plane, monkeypatch)
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setattr(
        route.routes, 'delete_conversation_and_frame_evidence', lambda _uid, cid: _row(plane, cid).delete()
    )
    monkeypatch.setattr(deletion_finish, '_due', lambda *_: True)
    return plane


def _delete(route, cid):  # noqa: F811
    with TestClient(route.app) as client:
        assert client.delete(f'/v1/conversations/{cid}?cascade=false').status_code == 204


def _sweep(plane, after):  # noqa: F811
    """The two sweep phases as ``service.sweep`` orders them, ``after`` from now."""
    now, failures = datetime.now(timezone.utc) + after, []

    async def phases():
        await deletion_finish.sweep(plane.client, now, lambda error: failures.append(error) or 1)
        await service._sweep_audio_purges(plane.client, now)

    asyncio.run(phases())
    assert failures == []


def _waits(plane):  # noqa: F811
    user = plane.client.collection('users').document(plane.uid)
    return {doc.id for doc in user.collection(recording_deletions.WAITS).stream()}


@pytest.mark.parametrize(
    'at_delete, later, after',
    [
        ({}, {'status': 'completed'}, SOON),
        ({'status': 'completed', 'v3_pending': True}, {'v3_pending': False}, SOON),
        ({}, {}, NEXT_DAY),
        ({'v3_pending': True}, {}, NEXT_DAY),
        ({'status': 'failed'}, {}, NEXT_DAY),
    ],
)
def test_the_sound_goes_once_the_recording_is_finished_or_abandoned(
    world, route, bucket, at_delete, later, after  # noqa: F811
):
    _record(world, [_card(world, 'card', 0)], **at_delete)
    sound, other = _store(world, bucket, 'recording'), _store(world, bucket, 'unrelated')
    _delete(route, 'card')
    _sweep(world, timedelta(0))
    assert sound.exists() and _waits(world) == {'recording'}  # Today it would stay for good from here.
    if later:
        _row(world, 'recording').update(later)
    _sweep(world, after)
    assert not sound.exists() and other.exists()
    row = _row(world, 'recording').get().to_dict()
    assert row['v3_audio_erased'] is True and row['v3_audio_purge_pending'] is False
    _sweep(world, after)
    assert _waits(world) == set()


def test_words_outside_the_card_another_card_a_merge_and_an_old_row_all_stay(world, route, bucket):  # noqa: F811
    _record(world, [_card(world, 'a', 0, ['words'])], 'words')
    _record(world, [_card(world, 'b', 0, ['shared']), _card(world, 'keep', 10, ['shared'])], 'shared')
    span = {'conversation_id': 'gone', 'start': START, 'end': START + timedelta(minutes=10)}
    _record(world, [], 'old', deleted_spans=[span], v3_audio_purge_pending=False)
    world.client.document(f'users/{world.uid}/deleted_conversations/gone').set({'conversation_id': 'gone'})
    _record(world, [_card(world, 'donor', 0, ['merged'])], 'merged')
    kept = [_store(world, bucket, rid) for rid in ('words', 'shared', 'old', 'merged')]
    for cid in ('a', 'b'):
        _delete(route, cid)
    conversation_tombstones.record_deletion(world.uid, 'donor')  # As a merge removes a source: nobody asked for it.
    assert _row(world, 'merged').get().to_dict()['deleted_spans'] and _waits(world) == {'words', 'shared'}
    _row(world, 'words').update({'status': 'completed', 'transcript_segments': _said(*range(10), 25)})
    _row(world, 'shared').update({'status': 'completed'})
    before = _row(world, 'old').get()
    for after in (SOON, NEXT_DAY, timedelta(days=20)):
        _sweep(world, after)
    assert all(blob.exists() for blob in kept) and _waits(world) == {'words', 'shared'}
    now = _row(world, 'old').get()
    assert now.update_time == before.update_time and now.to_dict() == before.to_dict()


def test_a_hold_placed_between_the_delete_and_the_finish_keeps_everything(world, route, bucket):  # noqa: F811
    _record(world, [_card(world, 'card', 0)])
    sound = _store(world, bucket, 'recording')
    _delete(route, 'card')
    legal_holds.place_legal_hold(world.uid, issuer='admin', firestore_client=world.client)
    before = _row(world, 'recording').get().update_time
    _sweep(world, NEXT_DAY)
    assert sound.exists() and _row(world, 'recording').get().update_time == before
    legal_holds.place_legal_hold(world.uid, issuer='admin', active=False, firestore_client=world.client)
    _sweep(world, NEXT_DAY)
    assert not sound.exists()


def test_concurrent_sweeps_arm_once_and_read_every_page(world, route, monkeypatch):  # noqa: F811
    rids = [f'r{i}' for i in range(5)]
    for rid in rids:
        _record(world, [_card(world, f'card-{rid}', 0, [rid])], rid)
        _delete(route, f'card-{rid}')
    monkeypatch.setattr(deletion_finish, 'PAGE', 2)
    now = datetime.now(timezone.utc) + NEXT_DAY

    def one(_):
        return asyncio.run(deletion_finish.sweep(world.client, now, lambda _error: 1))

    with ThreadPoolExecutor(3) as pool:
        assert list(pool.map(one, range(3))) == [0, 0, 0]
    rows = [_row(world, rid).get().to_dict() for rid in rids]
    assert all(row['v3_audio_purge_pending'] is True and row['status'] == 'completed' for row in rows)


def _block_builder(plane, reason):  # noqa: F811
    lease = {'v3_blocked_reason': reason, 'v3_blocked_count': 40, 'v3_backoff_until': START + timedelta(days=400)}
    plane.client.document(f'users/{plane.uid}/conversation_v3_leases/builder').set(lease)


@pytest.mark.parametrize('reason', ['target_deleted', 'document_too_large', 'v3_derived_budget'])
def test_a_blocked_builder_does_not_keep_deleted_sound(world, route, bucket, reason):  # noqa: F811
    """``v3_pending`` never clears for these people. The finish asks the recording, never the builder."""
    pending = {'status': 'completed', 'v3_pending': True, 'v3_pending_since': START}
    _block_builder(world, reason)
    _record(world, [_card(world, 'alone', 0, ['r1'])], 'r1', **pending)
    _record(world, [_card(world, 'one', 0, ['r2']), _card(world, 'living', 10, ['r2'])], 'r2', **pending)
    owed = {**pending, 'transcript_segments': _said(*range(10), 12)}
    _record(world, [_card(world, 'first', 0, ['r3'])], 'r3', **owed)
    gone, living, unplaced = (_store(world, bucket, rid) for rid in ('r1', 'r2', 'r3'))
    for cid in ('alone', 'one', 'first'):
        _delete(route, cid)
    _sweep(world, SOON)
    assert gone.exists()  # The builder may still be on its way.
    _sweep(world, NEXT_DAY)
    assert not gone.exists() and living.exists() and unplaced.exists()
    # Speech no card shows yet stays owed to the builder, for the day it runs again.
    for rid in ('r2', 'r3'):
        row = _row(world, rid).get().to_dict()
        assert row['v3_pending'] is True and row['transcript_segments'] and not row['v3_audio_purge_pending']


def _builder_pass(plane):  # noqa: F811
    """What an unblocked builder read, and the commit it makes of it later."""
    snapshot = _row(plane, 'recording').get()
    source = {**snapshot.to_dict(), '_v3_revision': snapshot.update_time}
    token = leases.acquire(plane.uid, 'builder', firestore_client=plane.client)

    def commit():
        try:
            store.commit_projection(plane.uid, token, {'recording': source}, {}, [], [], firestore_client=plane.client)
        finally:
            leases.release(plane.uid, 'builder', token, firestore_client=plane.client)

    return commit


@pytest.mark.parametrize('builder_first', [True, False])
def test_a_builder_that_comes_back_meets_the_finish_in_either_order(world, route, bucket, builder_first):  # noqa: F811
    _record(world, [_card(world, 'card', 0)], status='completed', v3_pending=True, v3_pending_since=START)
    sound = _store(world, bucket, 'recording')
    _delete(route, 'card')
    commit = _builder_pass(world)
    if builder_first:
        commit()  # It places nothing and arms the purge itself.
        _sweep(world, NEXT_DAY)
    else:
        _sweep(world, NEXT_DAY)
        with pytest.raises(Conflict, match='source_changed'):
            commit()  # It read the recording before the finish. It may not write what it planned from that.
    row = _row(world, 'recording').get().to_dict()
    assert row['v3_audio_erased'] is True and row['v3_pending'] is False and row['claims'] == []
    assert not sound.exists()
