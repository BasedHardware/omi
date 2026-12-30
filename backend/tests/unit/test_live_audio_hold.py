"""Live audio must survive a deletion that temporarily blocks the account's storage writes (SCA-10543).

The gate, tombstone and account-marker rows are real documents in an in-memory store, read by
the production fences. Only the Firestore and GCS clients are fakes.
"""

import asyncio
import hashlib
import json
import logging
import re
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml
from google.api_core.exceptions import PermissionDenied, ServiceUnavailable

from config.refactor_modes import live_audio_hold_enabled
from database import _client, conversation_merge_jobs, conversation_tombstones
from database.legal_holds import LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION, DestructiveOperationInProgress
from routers.listen.receiver import ListenReceiver
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_audio_durable_outbox import Blob, Bucket
from utils.other import live_audio_archive, live_audio_hold as hold, storage
from utils.other.audio_outbox_metrics import UNRECEIPTED_SESSIONS
from utils.other.live_audio_archive import LiveAudioArchive
from utils.other.live_audio_hold import SESSION_SECONDS
from utils.pusher_protocol import AudioBackpressure

RATE = 16000


class FaultyBlob(Blob):
    def upload_from_string(self, data, **kwargs):
        self.bucket.before_upload(self.name)
        super().upload_from_string(data, **kwargs)


class FaultyBucket(Bucket):
    """A test sets ``before_upload`` to fail an upload or to change the world just before it."""

    before_upload = staticmethod(lambda name: None)

    def blob(self, name, generation=None):
        if name not in self.blobs:
            self.blobs[name] = FaultyBlob(name)
            self.blobs[name].bucket = self
        return super().blob(name, generation)


class FaultyRows(dict):
    """Documents under an ``unreadable`` collection fail to read."""

    unreadable = None

    def get(self, path, default=None):
        if self.unreadable in path:
            raise ServiceUnavailable('down')
        return super().get(path, default)


@pytest.fixture
def world(monkeypatch):
    bucket, store = FaultyBucket(), StrictFirestore()
    store.rows = FaultyRows()
    monkeypatch.delenv('LIVE_AUDIO_HOLD_ENABLED', raising=False)
    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', 'true')
    monkeypatch.setenv('AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED', 'false')
    monkeypatch.setattr(live_audio_archive.record_projection_rebuild, 'mark_due', MagicMock())
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: bucket))
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', bucket.name)
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: 'standard')
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: True)  # Run the real owner fence.
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: store)
    monkeypatch.setattr(conversation_tombstones, 'db', store)
    merged = set()  # Sources that a merge deleted. The lookup itself is tested in test_conversation_merge_jobs.
    lookups = []

    def merged_away(uid, cid):
        lookups.append(cid)
        return cid in merged

    monkeypatch.setattr(conversation_merge_jobs, 'merged_away', merged_away)
    # Expiry cancels the asyncio task, but a storage thread can still be between
    # media and manifest writes. Join it before monkeypatch swaps out the bucket.
    with ThreadPoolExecutor() as pool:
        monkeypatch.setattr(live_audio_archive, 'storage_executor', pool)
        yield SimpleNamespace(bucket=bucket, rows=store.rows, merged=merged, lookups=lookups)


@pytest.fixture
def quick(monkeypatch):
    """Short retries, plus any other limit a test needs to reach."""

    def limits(**values):
        for name, value in values.items():
            monkeypatch.setattr(hold, name, value)

    limits(RETRY_FIRST_SECONDS=0.01, RETRY_MAX_SECONDS=0.02)
    return limits


def gate_up(world, uid, kind='audio_conversation_deletion'):
    world.rows[('legal_hold_deletion_gates', uid)] = {
        'schema_version': LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION,
        'uid': uid,
        'kind': kind,
        'token': 'gate-token',
        'state': 'running',
        'started_at': datetime.now(timezone.utc),
        'finished_at': None,
    }


def gate_down(world, uid):
    world.rows[('legal_hold_deletion_gates', uid)]['state'] = 'completed'


def delete_conversation(world, uid, conversation_id):
    world.rows[('users', uid, 'deleted_conversations', conversation_id)] = {'conversation_id': conversation_id}


def host(uid='owner', platform='ios', query=None):
    result = SimpleNamespace(
        private_cloud_sync_enabled=True,
        client_device_context=SimpleNamespace(platform=platform),
        request=SimpleNamespace(
            uid=uid,
            codec='pcm16',
            sample_rate=RATE,
            source='omi',
            client_device_context=None,
            websocket=SimpleNamespace(headers={}, query_params={'audio_custody': '1'} if query is None else query),
        ),
        events=[],
    )
    result.spawn = lambda coro, **kw: asyncio.create_task(coro)
    result.send_event = result.events.append
    return result


def second(index):
    return struct.pack('<h', index + 1) * RATE


async def speak(archive, first, count, conversation='recording'):
    for index in range(first, first + count):
        await archive.append(second(index), conversation, 1000 + index, RATE)


def stored(world, uid='owner'):
    """Capture seconds in committed manifests, in order. A duplicate second appears twice."""
    starts = []
    for blob in world.bucket.list_blobs(f'audio-outbox/{uid}/'):
        manifest = json.loads(blob.data)
        assert world.bucket.blob(manifest['media']['path']).data is not None
        starts += [frame['start'] - 1000 for frame in manifest['frames']]
    return sorted(starts)


def acknowledged(h):
    return sorted(frame['start'] - 1000 for event in h.events for frame in event.frames)


class Account:
    """Settled seconds for one platform since construction."""

    def __init__(self, platform='ios'):
        self.platform, self.before = platform, self.read(platform)

    @staticmethod
    def read(platform):
        return {
            labels: child._value.get() for labels, child in SESSION_SECONDS._metrics.items() if labels[0] == platform
        }

    def delta(self):
        after = self.read(self.platform)
        return {
            # Rounded: the counters are floats that other tests have already added to.
            (outcome if outcome != 'discarded' else reason): round(
                value - self.before.get((platform, outcome, reason), 0), 6
            )
            for (platform, outcome, reason), value in after.items()
            if value != self.before.get((platform, outcome, reason), 0)
        }


async def settled(archive, seconds=5):
    await asyncio.wait_for(archive._settler, seconds)


def test_switch_defaults_on_and_off_restores_the_previous_path(monkeypatch):
    monkeypatch.delenv('LIVE_AUDIO_HOLD_ENABLED', raising=False)
    assert live_audio_hold_enabled() and LiveAudioArchive(host()).hold
    monkeypatch.setenv('LIVE_AUDIO_HOLD_ENABLED', 'off')
    assert not live_audio_hold_enabled() and not LiveAudioArchive(host()).hold
    monkeypatch.delenv('LIVE_AUDIO_HOLD_ENABLED')
    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', 'false')
    assert not LiveAudioArchive(host()).hold


@pytest.mark.asyncio
async def test_gate_held_five_real_seconds_across_a_flush_a_close_and_both(world):
    """Production timing, so the real backoff is what recovers. The three run side by side."""

    async def across_flush():
        account, h = Account('ios'), host('flush', 'ios')
        archive = LiveAudioArchive(h)
        await speak(archive, 0, 59)
        gate_up(world, 'flush')
        await speak(archive, 59, 30)  # The window closes behind the gate and frames keep coming.
        await asyncio.sleep(5)
        assert stored(world, 'flush') == [] and h.events == []
        gate_down(world, 'flush')
        await speak(archive, 89, 5)
        await archive.leave()
        return archive, account, h, 94

    async def across_close():
        account, h = Account('android'), host('close', 'android')
        archive = LiveAudioArchive(h)
        await speak(archive, 0, 30)
        gate_up(world, 'close')
        await archive.leave()
        await asyncio.sleep(5)
        assert stored(world, 'close') == [] and h.events == []
        gate_down(world, 'close')
        return archive, account, h, 30

    async def across_both():
        account, h = Account('macos'), host('both', 'macos')
        archive = LiveAudioArchive(h)
        await speak(archive, 0, 59)
        gate_up(world, 'both')
        await speak(archive, 59, 11)
        await archive.leave()
        await asyncio.sleep(5)
        assert stored(world, 'both') == [] and h.events == []
        gate_down(world, 'both')
        return archive, account, h, 70

    for archive, account, h, seconds in await asyncio.gather(across_flush(), across_close(), across_both()):
        await settled(archive, 10)
        everything = [float(index) for index in range(seconds)]
        assert stored(world, h.request.uid) == acknowledged(h) == everything
        assert account.delta() == {'received': seconds, 'committed': seconds}
        assert not archive.uncommitted and not archive.frames and not archive._charged


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome', ['expired', 'recovered', 'deleted', 'projection_failed'])
async def test_receipt_alert_waits_for_held_packs_to_settle(world, quick, monkeypatch, outcome):
    quick(HOLD_SECONDS=0.3)
    archive = LiveAudioArchive(host())
    if outcome == 'projection_failed':
        monkeypatch.setattr(live_audio_archive, 'projection_debt_enabled', lambda: True)
        monkeypatch.setattr(live_audio_archive.record_projection_rebuild, 'mark_due', MagicMock(side_effect=OSError))
    else:
        gate_up(world, 'owner')

    def total():
        return sum(s.value for s in UNRECEIPTED_SESSIONS.collect()[0].samples if s.name.endswith('_total'))

    before = total()
    gate = UNRECEIPTED_SESSIONS.labels('deletion_gate', 'private')
    previous = gate._value.get()
    for channel in range(2):
        await archive.append(second(0), 'recording', 1000, RATE, channel)
    await archive.leave()
    assert archive.uncommitted and total() == before
    if outcome == 'recovered':
        gate_down(world, 'owner')
    elif outcome == 'deleted':
        delete_conversation(world, 'owner', 'recording')
    await settled(archive)
    assert not archive._windows
    expected = int(outcome == 'expired')
    assert total() == before + expected
    assert gate._value.get() == previous + expected


@pytest.mark.asyncio
async def test_switch_off_reproduces_the_loss_and_reports_it(world, monkeypatch):
    monkeypatch.setenv('LIVE_AUDIO_HOLD_ENABLED', 'off')
    account, h = Account(), host()
    archive = LiveAudioArchive(h)
    await speak(archive, 0, 59)
    gate_up(world, 'owner')
    await speak(archive, 59, 1)
    await asyncio.gather(*archive.inflight, return_exceptions=True)
    with pytest.raises(Exception, match='blocked by destructive operation'):
        await speak(archive, 60, 1)
    with pytest.raises(Exception, match='blocked by destructive operation'):
        await archive.leave()
    assert stored(world) == [] and h.events == []
    # The 61st second was refused before it was kept at all.
    assert account.delta() == {'received': 61, 'storage_refused': 60, 'interrupted': 1}


@pytest.mark.asyncio
@pytest.mark.parametrize('query, reason', [({'audio_custody': '1'}, 'hold_expired_client_copy'), ({}, 'hold_expired')])
async def test_past_the_bound_the_audio_is_counted_and_never_acknowledged(world, quick, query, reason):
    quick(HOLD_SECONDS=0.2)
    account, h = Account(), host(query=query)
    archive = LiveAudioArchive(h)
    published = AsyncMock()
    await speak(archive, 0, 60)
    await archive.close()
    kept = 60 if query else 0
    assert len(acknowledged(h)) == kept
    gate_up(world, 'owner')
    await speak(archive, 60, 20)
    await archive.defer_ack('recording', published)
    failures = hold.HOLD_EVENTS.labels('expired')._value.get()
    await archive.leave()
    await settled(archive)
    gate_down(world, 'owner')
    assert stored(world) == [float(index) for index in range(60)]
    assert account.delta() == {'received': 80, 'committed': 60, reason: 20}
    assert hold.HOLD_EVENTS.labels('expired')._value.get() == failures + 1
    assert len(acknowledged(h)) == kept
    published.assert_not_awaited()
    # Later callers must not read an empty queue as proof of storage.
    with pytest.raises(TimeoutError):
        await archive.close()
    with pytest.raises(RuntimeError):
        await archive.defer_ack('recording', published)


@pytest.mark.asyncio
async def test_deleting_the_recorded_conversation_during_the_wait_drops_only_its_audio(world, quick):
    account, h = Account(), host()
    archive = LiveAudioArchive(h)
    published = AsyncMock()
    gate_up(world, 'owner')
    await speak(archive, 0, 20)
    await archive.defer_ack('recording', published)
    await speak(archive, 20, 10, conversation='next')  # The boundary queues the first recording.
    await asyncio.sleep(0.1)
    assert archive.uncommitted
    delete_conversation(world, 'owner', 'recording')
    await asyncio.sleep(0.1)  # Dropped even while the gate is still up.
    assert not any(pack.conversation_id == 'recording' for pack, _ in archive.uncommitted.values())
    gate_down(world, 'owner')
    await archive.leave()
    await settled(archive)
    assert stored(world) == acknowledged(h) == [float(index) for index in range(20, 30)]
    assert not world.bucket.list_blobs('raw-live/owner/recording/')
    assert account.delta() == {'received': 30, 'committed': 10, 'user_deleted': 20}
    published.assert_not_awaited()
    with pytest.raises(RuntimeError):
        await archive.defer_ack('recording', published)


@pytest.mark.asyncio
async def test_audio_of_a_recording_merged_away_after_the_session_is_counted_as_lost(world, quick):
    """A merge leaves no tombstone, so storage alone would accept the write and keep it out of reach."""
    account, h = Account(), host()
    archive = LiveAudioArchive(h)
    gate_up(world, 'owner')
    await speak(archive, 0, 20)
    await speak(archive, 20, 10, conversation='next')
    await archive.leave()
    await until(lambda: not archive.inflight)  # A write that already looked would be allowed to finish.
    world.merged.add('recording')
    gate_down(world, 'owner')
    await settled(archive)
    assert stored(world) == acknowledged(h) == [float(index) for index in range(20, 30)]
    assert not world.bucket.list_blobs('raw-live/owner/recording/')
    assert account.delta() == {'received': 30, 'committed': 10, 'merged_away': 20}


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', [ServiceUnavailable('down'), TimeoutError('lookup timed out')])
@pytest.mark.parametrize('merged', [False, True])
async def test_a_failed_merge_lookup_never_drops_audio(world, quick, monkeypatch, failure, merged):
    account, archive, answer = Account(), LiveAudioArchive(host()), []

    def lookup(uid, cid):
        world.lookups.append(cid)
        if not answer:
            raise failure
        return answer[0]

    monkeypatch.setattr(conversation_merge_jobs, 'merged_away', lookup)
    gate_up(world, 'owner')
    await speak(archive, 0, 10)
    await archive.leave()
    gate_down(world, 'owner')  # Storage is ready; only the lookup fails.
    await until(lambda: len(world.lookups) > 3)
    assert archive.uncommitted and stored(world) == [] and account.delta() == {}
    answer.append(merged)
    await settled(archive)
    assert stored(world) == ([] if merged else [float(index) for index in range(10)])
    assert account.delta() == {'received': 10, 'merged_away' if merged else 'committed': 10}


@pytest.mark.asyncio
async def test_only_a_late_retry_looks_for_a_merge(world, quick):
    archive = LiveAudioArchive(host())
    await speak(archive, 0, 65)
    await archive.leave()
    assert len(stored(world)) == 65
    archive = LiveAudioArchive(host())
    gate_up(world, 'owner')
    await speak(archive, 0, 65)
    await until(lambda: archive.failed and not archive.inflight)
    gate_down(world, 'owner')
    await until(lambda: not archive.uncommitted)  # Retried while connected.
    assert world.lookups == []
    await archive.leave()


@pytest.mark.asyncio
async def test_one_refused_object_does_not_end_the_wait_for_the_others(world, quick):
    """The older pack would succeed, so it has to land before the conversation completes."""
    archive = LiveAudioArchive(host())
    gate_up(world, 'owner')
    await speak(archive, 0, 60)
    await until(lambda: archive.failed and not archive.inflight)
    await speak(archive, 60, 5)

    def refuse_the_tail(name):
        if f'{archive.capture_session_id}/60' in name:
            raise ServiceUnavailable('this object only')

    world.bucket.before_upload = refuse_the_tail
    gate_down(world, 'owner')
    await archive.leave()
    assert stored(world) == [float(index) for index in range(60)] and archive.uncommitted
    world.bucket.before_upload = lambda name: None
    await settled(archive)
    assert len(stored(world)) == 65


@pytest.mark.asyncio
async def test_deleting_another_conversation_keeps_this_one(world, quick):
    account, h = Account(), host()
    archive = LiveAudioArchive(h)
    gate_up(world, 'owner')
    delete_conversation(world, 'owner', 'another')
    await speak(archive, 0, 65)
    await archive.leave()
    await asyncio.sleep(0.1)
    gate_down(world, 'owner')
    await settled(archive)
    assert stored(world) == [float(index) for index in range(65)]
    assert account.delta() == {'received': 65, 'committed': 65}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'status, dropped', [('running', True), ('pending_deletion', False), ('cancelled', False), ('', False)]
)
async def test_account_deletion_drops_audio_only_once_it_cannot_be_cancelled(world, quick, status, dropped):
    account = Account()
    archive = LiveAudioArchive(host())
    world.rows[('account_deletions', 'owner')] = {'wipe_status': status}
    await speak(archive, 0, 10)
    await archive.leave()
    await asyncio.sleep(0.1)
    if status in ('pending_deletion', ''):
        assert archive.uncommitted and stored(world) == []
        world.rows[('account_deletions', 'owner')] = {'wipe_status': 'cancelled'}
        await settled(archive)
    assert stored(world) == ([] if dropped else [float(index) for index in range(10)])
    assert account.delta() == {'received': 10, 'user_deleted' if dropped else 'committed': 10}


@pytest.mark.asyncio
async def test_unreadable_tombstone_is_not_proof_of_deletion(world, quick):
    archive = LiveAudioArchive(host())
    gate_up(world, 'owner')
    world.rows.unreadable = 'deleted_conversations'
    await speak(archive, 0, 10)
    await archive.leave()
    await asyncio.sleep(0.1)
    gate_down(world, 'owner')
    await asyncio.sleep(0.1)
    assert archive.uncommitted and stored(world) == []
    world.rows.unreadable = None
    await settled(archive)
    assert len(stored(world)) == 10


@pytest.mark.asyncio
async def test_reconnect_during_the_wait_stores_every_second_once(world, quick):
    account = Account()
    first, reconnected = LiveAudioArchive(host()), LiveAudioArchive(host())
    gate_up(world, 'owner')
    await speak(first, 0, 70)
    await first.leave()
    await speak(reconnected, 70, 70)
    await reconnected.leave()
    assert first.uncommitted and reconnected.uncommitted
    gate_down(world, 'owner')
    await asyncio.gather(settled(first), settled(reconnected))
    assert stored(world) == [float(index) for index in range(140)]
    assert account.delta() == {'received': 140, 'committed': 140}


@pytest.mark.asyncio
async def test_partial_store_then_gate_reuses_the_same_objects(world, quick, monkeypatch):
    """Media lands, the manifest is refused, and the encoder would now pick other bytes."""
    archive = LiveAudioArchive(host())
    refused = []

    def refuse_first_manifest(name):
        if name.startswith('audio-outbox/') and not refused:
            refused.append(name)
            gate_up(world, 'owner')
            raise ServiceUnavailable('manifest upload interrupted by the gate')

    world.bucket.before_upload = refuse_first_manifest
    encodings = []
    encoded = live_audio_archive.CapturePack.encoded

    def changing(self, **kwargs):
        raw, metadata = encoded(self, **kwargs)
        encodings.append(True)
        return raw + b'\0\0' * (len(encodings) - 1), metadata

    monkeypatch.setattr(live_audio_archive.CapturePack, 'encoded', changing)
    await speak(archive, 0, 10)
    await archive.leave()
    await asyncio.sleep(0.05)
    assert archive.uncommitted and not archive.host.events
    gate_down(world, 'owner')
    await settled(archive)
    assert len(world.bucket.list_blobs('raw-live/owner/')) == len(world.bucket.list_blobs('audio-outbox/owner/')) == 1
    assert len(archive.host.events) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'fault', [ServiceUnavailable('storage down'), TimeoutError('read timed out'), PermissionDenied('not allowed')]
)
async def test_a_fault_that_is_not_a_gate_ends_the_socket_without_losing_the_frame(world, quick, fault):
    """The fault can belong to this pod, so the client must be able to move, even after a gate."""
    account = Account()
    archive = LiveAudioArchive(host())
    gate_up(world, 'owner')
    error = [None]

    def fail(name):
        if error[0] is not None:
            raise error[0]

    world.bucket.before_upload = fail
    await speak(archive, 0, 60)
    await asyncio.sleep(0.1)
    await speak(archive, 60, 5)  # Still accepted: every pod would refuse this account.
    error[0] = fault
    gate_down(world, 'owner')
    await until(lambda: archive._refusal is not None)
    with pytest.raises(type(fault)):
        await speak(archive, 65, 1)
    with pytest.raises(type(fault)):
        await archive.close()  # A caller that needs proof of storage gets the real reason at once.
    error[0] = None
    await archive.leave()
    await settled(archive)
    assert stored(world) == [float(index) for index in range(66)]
    assert account.delta() == {'received': 66, 'committed': 66}


@pytest.mark.asyncio
async def test_a_second_fault_closes_the_socket_even_if_storage_recovers_first(world, quick, caplog):
    archive, attempts = LiveAudioArchive(host()), []

    def fail_twice(name):
        attempts.append(name)
        if len(attempts) <= 2:
            raise ServiceUnavailable('storage down')

    world.bucket.before_upload = fail_twice
    await speak(archive, 0, 60)
    await until(lambda: not archive.uncommitted and not archive.failed)  # Recovered while no frame arrived.
    with pytest.raises(ServiceUnavailable):
        await speak(archive, 60, 1)
    await archive.leave()
    assert len(stored(world)) == 61
    assert 'outcome=closing stage=storage' in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize('failures, survives', [(1, True), (2, False)])
async def test_the_first_audio_note_of_a_batch_session_gets_one_retry(world, quick, monkeypatch, failures, survives):
    results = [ServiceUnavailable('down')] * failures + [True]
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', MagicMock(side_effect=results))
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', lambda *args, **kwargs: True)
    quick(RETRY_MAX_SECONDS=0)
    h = host()
    h.server_batch_only = True
    archive = LiveAudioArchive(h)
    await speak(archive, 0, 1)
    if survives:
        await speak(archive, 1, 1)
        assert archive._server_audio_marked == {'recording'}
    else:
        with pytest.raises(ServiceUnavailable):
            await speak(archive, 1, 1)
    await archive.leave()
    assert stored(world) == [0, 1]


@pytest.mark.asyncio
async def test_one_fault_that_passes_keeps_the_socket(world, quick):
    archive, attempts = LiveAudioArchive(host()), []

    def fail_once(name):
        attempts.append(name)
        if len(attempts) == 1:
            raise ServiceUnavailable('storage down')

    world.bucket.before_upload = fail_once
    await speak(archive, 0, 60)
    await until(lambda: not archive.uncommitted)
    await speak(archive, 60, 5)
    await archive.leave()
    assert stored(world) == [float(index) for index in range(65)] and not archive._faulted


@pytest.mark.asyncio
@pytest.mark.parametrize('limit, accepted', [('SESSION_HELD_BYTES', 61), ('PROCESS_HELD_BYTES', 61)])
async def test_full_memory_ends_intake_and_keeps_every_accepted_frame(world, quick, limit, accepted):
    quick(**{limit: 60 * (2 * 2 * RATE + hold.FRAME_OVERHEAD_BYTES) + 2 * RATE})
    account = Account()
    archive = LiveAudioArchive(host())
    gate_up(world, 'owner')
    await speak(archive, 0, 60)
    while not archive.failed:
        await asyncio.sleep(0.01)
    await speak(archive, 60, accepted - 61)
    with pytest.raises(AudioBackpressure):
        await speak(archive, accepted - 1, 1)
    await archive.leave()
    gate_down(world, 'owner')
    await settled(archive)
    assert stored(world) == [float(index) for index in range(accepted)]
    assert account.delta() == {'received': accepted, 'committed': accepted}
    assert not archive._charged


@pytest.fixture
def stalled(monkeypatch):
    """Storage writes that hang until the test sets ``release``. ``peak`` is the most at once."""
    state = SimpleNamespace(release=threading.Event(), entered=0, running=0, peak=0)
    commit, lock = live_audio_archive.commit_capture, threading.Lock()

    def hung(*args, **kwargs):
        with lock:
            state.entered += 1
            state.running += 1
            state.peak = max(state.peak, state.running)
        try:
            state.release.wait(30)
            return commit(*args, **kwargs)
        finally:
            with lock:
                state.running -= 1

    monkeypatch.setattr(live_audio_archive, 'commit_capture', hung)
    yield state
    state.release.set()


@pytest.mark.asyncio
async def test_a_gate_does_not_end_the_wait_for_a_write_that_already_passed_it(world, quick, monkeypatch):
    commit, release, calls = live_audio_archive.commit_capture, threading.Event(), []

    def write(uid, raw, name, *args, **kwargs):
        pack = name.rsplit('/', 1)[1]
        calls.append(pack)
        if pack == '60' or calls.count('0') == 1:
            raise DestructiveOperationInProgress('gate')
        release.wait(10)  # Past the gate and still uploading.
        return commit(uid, raw, name, *args, **kwargs)

    monkeypatch.setattr(live_audio_archive, 'commit_capture', write)
    archive = LiveAudioArchive(host())
    await speak(archive, 0, 65)
    await until(lambda: calls.count('0') == 2)
    leaving = asyncio.create_task(archive.leave())
    await until(lambda: calls.count('60') >= 2)
    await asyncio.sleep(0.1)
    assert not leaving.done()
    release.set()
    await leaving
    assert stored(world) == [float(index) for index in range(60)]
    monkeypatch.setattr(live_audio_archive, 'commit_capture', commit)
    await settled(archive)


@pytest.mark.asyncio
async def test_the_wait_at_session_end_has_its_own_limit(world, quick, stalled, monkeypatch):
    """With STT recovery off, the runtime awaits teardown without a deadline."""
    monkeypatch.setattr(live_audio_archive, 'LEAVE_SECONDS', 0.2)
    archive = LiveAudioArchive(host())
    gate_up(world, 'owner')
    stalled.release.set()
    await speak(archive, 0, 60)
    await until(lambda: archive.failed and not archive.inflight)
    stalled.release.clear()
    started = time.monotonic()
    await archive.leave()
    assert time.monotonic() - started < 2 and archive.uncommitted
    gate_down(world, 'owner')
    stalled.release.set()
    await settled(archive)
    assert len(stored(world)) == 60


@pytest.mark.asyncio
async def test_a_queued_first_write_after_the_session_also_looks_for_a_merge(world, quick, stalled, monkeypatch):
    """Four slow writes hold every slot, so the fifth pack is first tried after completion."""
    quick(SETTLE_WAIT_SECONDS=0.05)
    archive = LiveAudioArchive(host())
    for index in range(5):
        await speak(archive, index * 10, 10, conversation=f'recording-{index}')
    monkeypatch.setattr(live_audio_archive, 'LEAVE_SECONDS', 0.1)
    await archive.leave()
    assert stalled.entered == 4 and not archive.failed
    world.merged.add('recording-4')
    stalled.release.set()
    await settled(archive)
    assert stored(world) == [float(index) for index in range(40)]
    assert not world.bucket.list_blobs('raw-live/owner/recording-4/')


@pytest.mark.asyncio
@pytest.mark.parametrize('limit', ['SESSION_HELD_BYTES', 'PROCESS_HELD_BYTES'])
async def test_a_write_that_hangs_without_an_error_ends_intake_at_the_limit(world, quick, stalled, limit):
    pack = 60 * (2 * 2 * RATE + hold.FRAME_OVERHEAD_BYTES)  # Raw and encoded.
    quick(**{limit: 6 * pack + (hold._held_bytes if limit == 'PROCESS_HELD_BYTES' else 0)})
    account, archive, accepted = Account(), LiveAudioArchive(host()), 0
    with pytest.raises(AudioBackpressure):
        for index in range(10 * 60):
            accepted += 1  # The frame that reaches the limit is kept too.
            await speak(archive, index, 1)
    assert not archive.failed and accepted <= 6 * 60 + 1
    stalled.release.set()
    await archive.leave()
    await settled(archive)  # It reports the totals.
    assert stored(world) == [float(index) for index in range(accepted)]
    assert account.delta() == {'received': accepted, 'committed': accepted}


async def until(condition, seconds=5):
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.005)


@pytest.mark.asyncio
@pytest.mark.parametrize('limit', ['SESSION_HELD_BYTES', 'PROCESS_HELD_BYTES'])
async def test_running_writes_and_their_encoded_copies_count_toward_both_limits(world, quick, stalled, limit):
    """Four hung writes used to hold half as much again as the limit, with no check at all."""
    pack = 60 * (2 * 2 * RATE + hold.FRAME_OVERHEAD_BYTES)  # Raw and encoded.
    room = 9 * pack // 4
    before = hold._held_bytes
    quick(**{limit: room + (before if limit == 'PROCESS_HELD_BYTES' else 0)})
    account, archive, accepted = Account(), LiveAudioArchive(host()), 0
    with pytest.raises(AudioBackpressure):
        for index in range(10 * 60):
            accepted += 1
            await speak(archive, index, 1)
            if accepted % 60 == 0:
                await until(lambda: stalled.entered == accepted // 60)  # Encoded and handed to storage.
    assert accepted < 3 * 60 and len(archive.running) == 2
    assert hold._held_bytes - before <= room + 2 * RATE + hold.FRAME_OVERHEAD_BYTES
    stalled.release.set()
    await archive.leave()
    await settled(archive)  # It reports the totals.
    assert stored(world) == [float(index) for index in range(accepted)]
    assert account.delta() == {'received': accepted, 'committed': accepted}
    assert hold._held_bytes == before


@pytest.mark.asyncio
async def test_sockets_that_close_while_the_process_is_full_are_not_held(world, quick, stalled):
    second_held = 2 * 2 * RATE + hold.FRAME_OVERHEAD_BYTES
    before = hold._held_bytes
    limit = before + 5 * second_held // 2
    quick(PROCESS_HELD_BYTES=limit, SETTLE_WAIT_SECONDS=0.1)
    account, archives = Account(), [LiveAudioArchive(host()) for _ in range(6)]
    for index, archive in enumerate(archives):
        await speak(archive, index, 1)
        await archive.leave()
    await until(lambda: sum(bool(archive.uncommitted) for archive in archives) == 2)
    assert hold._held_bytes <= limit
    assert account.delta() == {'received': 4, 'hold_expired_client_copy': 4}
    stalled.release.set()
    await asyncio.gather(*(settled(archive) for archive in archives))
    assert [len(acknowledged(archive.host)) for archive in archives] == [1, 1, 0, 0, 0, 0]
    assert account.delta() == {'received': 6, 'committed': 2, 'hold_expired_client_copy': 4}
    assert hold._held_bytes == before


@pytest.mark.asyncio
async def test_one_failing_object_does_not_cost_the_pack_that_was_never_tried(world, quick, monkeypatch):
    """The short wait of a full process, with one object that always times out."""
    now = 100.0
    monkeypatch.setattr(live_audio_archive, 'time', SimpleNamespace(monotonic=lambda: now, time=time.time))
    minute = 60 * (2 * 2 * RATE + hold.FRAME_OVERHEAD_BYTES)
    # The open last second fits, and closing it passes the limit.
    quick(PROCESS_HELD_BYTES=hold._held_bytes + minute + 3 * RATE + hold.FRAME_OVERHEAD_BYTES, SETTLE_WAIT_SECONDS=0.3)
    account, archive = Account(), LiveAudioArchive(host(query={}))
    attempts = []

    def refuse_the_first_object(name):
        if f'{archive.capture_session_id}/0' in name:
            attempts.append(name)
            raise TimeoutError('this object only')

    world.bucket.before_upload = refuse_the_first_object
    await speak(archive, 0, 61)
    await until(lambda: archive.failed)
    # Give both packs their handover attempt before advancing the archive clock.
    await asyncio.wait_for(archive.leave(), timeout=5)
    assert archive._ends_at == now + hold.SETTLE_WAIT_SECONDS
    now += hold.SETTLE_WAIT_SECONDS
    await settled(archive)
    assert len(attempts) > 1 and stored(world) == [60]
    assert account.delta() == {'received': 61, 'committed': 1, 'hold_expired': 60}


@pytest.mark.asyncio
async def test_oldest_hold_starts_at_handover_and_clears_on_last_pack(world, quick, monkeypatch):
    now = 100.0
    monkeypatch.setattr(hold, 'time', SimpleNamespace(monotonic=lambda: now))
    first, second_queue = LiveAudioArchive(host('first')), LiveAudioArchive(host('second'))
    gate_up(world, 'first')
    gate_up(world, 'second')
    await speak(first, 0, 61)
    await until(lambda: first.failed)
    now += 400
    assert hold._oldest_close_age() == 0  # Still connected.
    first.hand_over()
    now += 30
    first.hand_over()  # Re-entry cannot reset the timer.
    await speak(second_queue, 0, 2)
    second_queue.hand_over()
    now += 5
    assert hold._oldest_close_age() == 35
    timer = first._close_watch
    gate_down(world, 'first')
    await settled(first)
    assert timer.cancelled() and hold._oldest_close_age() == 5
    gate_down(world, 'second')
    await settled(second_queue)
    assert hold._oldest_close_age() == 0
    assert stored(world, 'first') == list(range(61))
    assert stored(world, 'second') == [0, 1]


@pytest.mark.asyncio
async def test_warning_is_once_per_closed_queue_and_does_not_release_audio(world, quick, caplog):
    assert hold.CLOSE_WARNING_SECONDS == 180 < hold.HOLD_SECONDS
    quick(CLOSE_WARNING_SECONDS=0.02)
    warning = hold.HOLD_EVENTS.labels('close_wait_warning')
    before = warning._value.get()
    archive = LiveAudioArchive(host())
    gate_up(world, 'owner')
    await speak(archive, 0, 3)
    archive.hand_over()
    deadline = archive._ends_at
    await until(lambda: warning._value.get() > before)
    archive.hand_over()
    assert archive._ends_at == deadline and not stored(world) and not archive.host.events
    gate_down(world, 'owner')
    await settled(archive)
    assert stored(world) == [0, 1, 2]
    assert warning._value.get() == before + 1
    assert caplog.text.count('outcome=waiting_after_close') == 1
    assert not hold._closing


@pytest.mark.asyncio
async def test_no_write_starts_after_the_deadline(world, quick, caplog):
    """After the one retry at session end, the next pause is longer than the time that is left."""
    quick(HOLD_SECONDS=0.1, RETRY_FIRST_SECONDS=1.0, RETRY_MAX_SECONDS=1.0)
    account, archive, attempts = Account(), LiveAudioArchive(host()), []

    def fail_twice(name):
        attempts.append(name)
        if len(attempts) <= 2:
            raise ServiceUnavailable('storage down')

    world.bucket.before_upload = fail_twice
    await speak(archive, 0, 5)
    await archive.leave()
    await settled(archive)
    await asyncio.sleep(0.05)
    assert not hold._closing
    assert len(attempts) == 2 and stored(world) == [] and archive.host.events == []
    assert attempts[0] == attempts[1] and attempts[0] not in caplog.text
    assert f'route_hash={expiry_route_hash(attempts[0])} receipt_observed=0 receipt_hash=unknown' in caplog.text
    assert account.delta() == {'received': 5, 'hold_expired_client_copy': 5}


@pytest.mark.asyncio
@pytest.mark.parametrize('by', ['deadline', 'drain'])
async def test_giving_up_on_a_running_write_is_final(world, quick, stalled, by, caplog):
    """The write returns after the session gave up: no receipt, and the counts stay as reported."""
    before = hold._held_bytes
    quick(SETTLE_WAIT_SECONDS=0.05)
    if by == 'deadline':
        quick(HOLD_SECONDS=0.2)
    else:
        quick(DRAIN_FLOOR_SECONDS=0.05, drain_elapsed=lambda: hold.DRAIN_SECONDS_AFTER_SIGTERM)
    account, h = Account(), host()
    archive = LiveAudioArchive(h)
    await speak(archive, 0, 10)
    await archive.leave()
    await until(lambda: stalled.running == 1)
    if by == 'drain':
        await hold.drain_held_audio()
    await asyncio.wait({archive._settler}, timeout=2)
    reported = {'received': 10, 'hold_expired_client_copy': 10}
    assert account.delta() == reported
    assert not archive.uncommitted and not archive.running and hold._held_bytes == before
    stalled.release.set()
    await until(lambda: stalled.running == 0)
    await asyncio.sleep(0.05)
    assert h.events == [] and archive.audio.committed == 0
    assert account.delta() == reported and hold._held_bytes == before
    # The worker was stopped before it had a destination. A late success cannot rewrite this observation.
    assert caplog.text.count('route_hash=unknown receipt_observed=0 receipt_hash=unknown') == 1


@pytest.mark.asyncio
async def test_retries_never_run_a_fifth_write(world, quick, stalled):
    archive = LiveAudioArchive(host())
    for index in range(6 * 60):
        await speak(archive, index, 1)
    archive.hand_over()
    await until(lambda: stalled.running >= 4)
    archive.failed = True  # A refusal of any pack starts the retry rounds.
    archive._retry_now.set()
    await asyncio.sleep(0.2)
    assert stalled.peak == 4 and len(archive.uncommitted) == 6
    stalled.release.set()
    await settled(archive)
    assert stalled.peak == 4 and stored(world) == [float(index) for index in range(360)]


@pytest.mark.asyncio
async def test_a_full_process_stops_a_session_at_the_frame_that_closes_its_first_pack(world, quick):
    """Many sessions closing their first pack together must not each skip the process limit."""
    account, before = Account(), hold._held_bytes
    quick(PROCESS_HELD_BYTES=before)
    archive = LiveAudioArchive(host())
    await speak(archive, 0, 59)  # An open pack alone is never refused.
    with pytest.raises(AudioBackpressure):
        await speak(archive, 59, 1)
    await archive.leave()
    await settled(archive)
    assert stored(world) == [float(index) for index in range(60)]
    assert account.delta() == {'received': 60, 'committed': 60} and hold._held_bytes == before


@pytest.mark.asyncio
async def test_open_packs_of_other_sessions_count_toward_the_process_limit(world, quick):
    """Many sessions can close their packs at once, so the limit must already include them."""
    before = hold._held_bytes
    others = [LiveAudioArchive(host(uid)) for uid in ('one', 'two')]
    for other in others:
        await speak(other, 0, 40)
    archive = LiveAudioArchive(host())
    gate_up(world, 'owner')
    await speak(archive, 0, 60)
    while not archive.failed:
        await asyncio.sleep(0.01)
    quick(PROCESS_HELD_BYTES=hold._held_bytes)
    with pytest.raises(AudioBackpressure):
        await speak(archive, 60, 1)
    gate_down(world, 'owner')
    for each in (archive, *others):
        await each.leave()
        if each._settler:
            await settled(each)
    assert stored(world) == [float(index) for index in range(61)]
    assert hold._held_bytes == before


@pytest.mark.asyncio
async def test_drain_accounts_for_a_session_that_is_still_connected(world, quick, caplog):
    quick(DRAIN_FLOOR_SECONDS=0.05)
    quick(drain_elapsed=lambda: hold.DRAIN_SECONDS_AFTER_SIGTERM)
    account, archive = Account(), LiveAudioArchive(host())
    gate_up(world, 'owner')
    await speak(archive, 0, 60)
    while not archive.failed:
        await asyncio.sleep(0.01)
    with caplog.at_level(logging.ERROR):
        await hold.drain_held_audio()
    assert 'outcome=expired' in caplog.text
    await archive.leave()
    assert account.delta() == {'received': 60, 'hold_expired_client_copy': 60}


@pytest.mark.asyncio
async def test_switch_off_counts_every_pack_even_when_an_id_is_reused(world, monkeypatch):
    monkeypatch.setenv('LIVE_AUDIO_HOLD_ENABLED', 'off')
    account, archive = Account(), LiveAudioArchive(host())
    await speak(archive, 0, 60)
    await archive.close()
    assert not archive._committed
    await archive.leave()
    assert account.delta() == {'received': 60, 'committed': 60}


@pytest.mark.asyncio
@pytest.mark.parametrize('released', [True, False])
async def test_process_drain_waits_for_held_audio_and_accounts_for_the_rest(world, quick, released):
    quick(DRAIN_FLOOR_SECONDS=0.4)
    quick(drain_elapsed=lambda: hold.DRAIN_SECONDS_AFTER_SIGTERM)
    account, h = Account(), host()
    archive = LiveAudioArchive(h)
    gate_up(world, 'owner')
    await speak(archive, 0, 65)
    await archive.leave()
    drain = asyncio.create_task(hold.drain_held_audio())
    await asyncio.sleep(0.1)
    assert not drain.done()
    if released:
        gate_down(world, 'owner')
    started = time.monotonic()
    await asyncio.wait_for(drain, 3)
    assert archive._settler.done() and time.monotonic() - started < 2
    outcome = 'committed' if released else 'hold_expired_client_copy'
    assert account.delta() == {'received': 65, outcome: 65}
    assert len(stored(world)) == len(acknowledged(h)) == (65 if released else 0)


@pytest.mark.asyncio
async def test_expiry_log_feeds_the_alert_that_survives_a_stopped_scrape(world, quick, caplog):
    """A pod in shutdown is not scraped, so the drain's losses alert through this log line."""
    directory = Path(__file__).resolve().parents[2] / 'deploy' / 'monitoring'
    metric = json.loads((directory / 'live-audio-expired.metric.json').read_text())
    alert = json.loads((directory / 'live-audio-expired.alert.json').read_text())
    pattern = re.search(r'textPayload =~ "([^"]+)"', metric['filter']).group(1)
    label = re.search(r'"(.+)"', metric['labelExtractors']['reason']).group(1)
    assert f'user/{metric["name"]}"' in alert['conditions'][0]['conditionThreshold']['filter']
    quick(HOLD_SECONDS=0.05)
    gate_up(world, 'owner')
    archive = LiveAudioArchive(host())
    await speak(archive, 0, 5)
    with caplog.at_level(logging.INFO):
        await archive.leave()
        await settled(archive)
    lines = [record.getMessage() for record in caplog.records if re.search(pattern, record.getMessage())]
    assert [re.search(label, line).group(1) for line in lines] == ['hold_expired_client_copy']
    # The scrape that would have carried the seconds is gone too, so the line names the length.
    assert [re.search(r' lost_seconds=(\S+)', line).group(1) for line in lines] == ['5.0']
    details = [r.getMessage() for r in caplog.records if 'outcome=pack_expired ' in r.getMessage()]
    assert len(details) == 1
    assert re.fullmatch(
        r'event=live_audio_hold outcome=pack_expired route_hash=[0-9a-f]{64} receipt_observed=0 receipt_hash=unknown '
        r'channel=0 first_sequence=0 last_sequence=4 frame_count=5',
        details[0],
    )


def expiry_route_hash(path):
    key = hashlib.sha256(path.removesuffix('.enc').encode()).hexdigest()
    return hashlib.sha256(key.encode()).hexdigest()


def allow_link(world, monkeypatch, uid='owner', cid='recording'):
    store = StrictFirestore()
    store.rows = world.rows
    store.rows['users', uid] = {'private_cloud_sync_enabled': True}
    store.rows['users', uid, 'conversations', cid] = {'private_cloud_sync_enabled': True}
    monkeypatch.setattr(live_audio_archive.listen_audio_writers, 'get_firestore_client', lambda: store)


@pytest.mark.asyncio
@pytest.mark.parametrize('stage', ['batch_refused', 'batch_metadata', 'projection_due'])
@pytest.mark.parametrize('custody', [True, False])
async def test_retry_link_before_moving_reuses_the_stored_original(world, quick, monkeypatch, stage, custody):
    uploads = []
    world.bucket.before_upload = uploads.append
    account, h = Account(), host(query={'audio_custody': '1'} if custody else {})
    h.server_batch_only = True
    allow_link(world, monkeypatch)
    archive = LiveAudioArchive(h)
    monkeypatch.setattr(live_audio_archive, 'projection_debt_enabled', lambda: True)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', lambda *args: True)
    last_wait = []
    wait = live_audio_archive.wait_for_event

    async def observe_backoff(event, timeout):
        if event is archive._retry_now and archive._link_retries:
            last_wait.append(timeout > 0 and not event.is_set())
        return await wait(event, timeout)

    monkeypatch.setattr(live_audio_archive, 'wait_for_event', observe_backoff)
    attempts = []

    def link(*args):
        assert not h.events  # An immutable receipt alone is not enough to release the client.
        attempts.append(args)
        if len(attempts) < 3:
            if stage == 'batch_refused':
                return False
            raise ServiceUnavailable('retry')
        return True

    if stage == 'projection_due':
        monkeypatch.setattr(live_audio_archive.record_projection_rebuild, 'mark_due', link)
        monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', lambda *args: True)
    else:
        monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', link)
    await speak(archive, 0, 60)
    await until(lambda: not archive.uncommitted)
    await archive.leave()
    assert last_wait == [True]
    assert len(attempts) == 3 and len(set(attempts)) == 1
    assert [path.split('/')[0] for path in uploads] == ['raw-live', 'audio-outbox']
    if stage != 'projection_due':
        live_audio_archive.record_projection_rebuild.mark_due.assert_called_once_with('owner', 'recording')
    assert not archive._marked and not archive._link_retries
    assert archive._moving is None
    assert stored(world) == list(range(60))
    assert acknowledged(h) == (list(range(60)) if custody else [])
    assert account.delta() == {'received': 60, 'committed': 60}


@pytest.mark.asyncio
@pytest.mark.parametrize('prefix', ['raw-live', 'audio-outbox'])
@pytest.mark.parametrize('change', ['missing', 'generation', 'digest'])
async def test_link_retry_never_replaces_an_unverifiable_object(world, quick, monkeypatch, prefix, change):
    quick(HOLD_SECONDS=0.5)
    h = host()
    h.server_batch_only = True
    allow_link(world, monkeypatch)
    archive = LiveAudioArchive(h)
    uploads, notes = [], []
    world.bucket.before_upload = uploads.append
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', lambda *args: True)

    def refuse_once(*args):
        notes.append(args)
        if len(notes) > 1:
            return True
        (blob,) = world.bucket.list_blobs(prefix + '/')
        if change == 'missing':
            blob.data = None
        elif change == 'generation':
            blob.generation += 1
        else:
            blob.stored_metadata['sha256'] = 'different'
        return False

    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', refuse_once)
    await speak(archive, 0, 60)
    await until(lambda: archive._moving is not None or not archive.uncommitted)
    await archive.leave()
    await settled(archive)
    assert len(uploads) == 2 and len(notes) == 1
    assert not h.events and not archive._committed


@pytest.mark.asyncio
@pytest.mark.parametrize('fence', ['deleted', 'gate', 'merged'])
async def test_last_link_retry_rechecks_owner_and_merge_before_receipting(world, quick, monkeypatch, fence):
    h = host()
    h.server_batch_only = True
    allow_link(world, monkeypatch)
    archive = LiveAudioArchive(h)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', lambda *args: True)
    attempts = []

    def refused(*args):
        attempts.append(args)
        if len(attempts) == 2:
            if fence == 'gate':
                gate_up(world, 'owner')
            elif fence == 'deleted':
                delete_conversation(world, 'owner', 'recording')
            else:
                world.merged.add('recording')
                world.rows['users', 'owner', 'conversations', 'recording']['sync_merged_into'] = 'target'
        return len(attempts) > 2

    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', refused)
    await speak(archive, 0, 60)
    if fence == 'gate':
        await until(lambda: any(w.reason == 'deletion_gate' for w in archive._windows.values()))
        assert len(attempts) == 2 and not h.events
        gate_down(world, 'owner')
    if fence == 'merged':
        await until(lambda: archive._moving is not None)
    await archive.leave()
    await until(lambda: not archive.uncommitted)
    if fence != 'merged':
        assert archive._moving is None
    assert len(attempts) == (3 if fence == 'gate' else 2)
    assert acknowledged(h) == (list(range(60)) if fence == 'gate' else [])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'change', ['tombstone', 'sync_merged_into', 'merge_job_id', 'is_locked', 'pre_pairing_quarantined', 'account_off']
)
@pytest.mark.parametrize('recover_on', [2, 3])
async def test_retry_does_not_ack_a_source_withdrawn_during_link(world, quick, monkeypatch, change, recover_on):
    quick(HOLD_SECONDS=0.25)
    h = host()
    h.server_batch_only = True
    allow_link(world, monkeypatch)
    archive = LiveAudioArchive(h)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', lambda *args: True)
    attempts = []

    def change_source(*args):
        attempts.append(args)
        if len(attempts) < recover_on:
            return False
        if change == 'tombstone':
            delete_conversation(world, 'owner', 'recording')
        elif change == 'account_off':
            world.rows['users', 'owner']['private_cloud_sync_enabled'] = False
        else:
            world.rows['users', 'owner', 'conversations', 'recording'][change] = True
        return True

    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', change_source)
    await speak(archive, 0, 60)
    await until(lambda: archive._moving is not None or not archive.uncommitted)
    await archive.leave()
    await settled(archive)
    assert len(attempts) == recover_on
    assert not h.events and not archive.uncommitted and not archive._link_retries


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'policy,batch,allowed',
    [
        ('default_account', True, True),
        ('default_account', False, True),
        ('custom', False, True),
        ('custom', True, False),
        ('batch_custom', False, False),
        ('removed_before', False, True),
        ('blocked_after', False, True),
        ('overlap', False, False),
        ('blocked_during_retry', False, False),
        ('bad_span', False, False),
        ('account_null', False, False),
        ('no_owner', False, False),
        ('no_recording_setting', False, False),
    ],
)
async def test_retry_marker_on_a_still_permitted_pack(world, quick, monkeypatch, policy, batch, allowed):
    quick(HOLD_SECONDS=0.5)
    h = host()
    h.server_batch_only = batch
    allow_link(world, monkeypatch)
    user = world.rows['users', 'owner']
    row = world.rows['users', 'owner', 'conversations', 'recording']
    archive = LiveAudioArchive(h)
    monkeypatch.setattr(live_audio_archive, 'projection_debt_enabled', lambda: True)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', lambda *args: True)
    note = MagicMock(return_value=True)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', note)
    calls = []

    def span(start, end):
        return {'start': datetime.fromtimestamp(start, timezone.utc), 'end': datetime.fromtimestamp(end, timezone.utc)}

    def mark(*args):
        calls.append(args)
        if len(calls) == 1:
            if policy == 'default_account':
                user.pop('private_cloud_sync_enabled')
            elif policy == 'account_null':
                user['private_cloud_sync_enabled'] = None
            elif policy == 'no_owner':
                del world.rows['users', 'owner']
            elif policy == 'no_recording_setting':
                row.pop('private_cloud_sync_enabled')
            elif policy in ('custom', 'batch_custom'):
                row['uses_custom_stt'] = True
                if policy == 'batch_custom':
                    row['record_lane_owner'] = 'batch_live_v1'
            elif policy == 'removed_before':
                row['deleted_spans'] = [span(900, 1000)]
            elif policy == 'blocked_after':
                row['send_blocked_spans'] = [span(1060, 1100)]
            elif policy == 'overlap':
                row['deleted_spans'] = [span(999, 1000.000001)]
            elif policy == 'bad_span':
                row['send_blocked_spans'] = [{'end': 999}]
            raise ServiceUnavailable('marker unavailable')
        if policy == 'blocked_during_retry':
            row['send_blocked_spans'] = [span(1059.999999, 1090)]

    monkeypatch.setattr(live_audio_archive.record_projection_rebuild, 'mark_due', mark)
    await speak(archive, 0, 60)
    await until(lambda: archive._moving is not None or not archive.uncommitted)
    await archive.leave()
    await settled(archive)
    assert len(calls) == (2 if allowed or policy == 'blocked_during_retry' else 1)
    assert note.call_count == int(allowed and batch)
    assert acknowledged(h) == (list(range(60)) if allowed else [])
    assert stored(world) == list(range(60))


@pytest.mark.asyncio
@pytest.mark.parametrize('barrier', ['close', 'finish', 'leave_then_close'])
async def test_link_timeout_moves_intake_without_failing_a_pending_flush(world, quick, monkeypatch, barrier):
    quick(LINK_RETRY_SECONDS=0.6)
    h = host()
    h.server_batch_only = True
    allow_link(world, monkeypatch)
    archive = LiveAudioArchive(h)
    entered, resume = asyncio.Event(), asyncio.Event()
    run = live_audio_archive.run_blocking
    note = MagicMock(side_effect=[False, False, True])

    async def pause(pool, fn, *args, **kwargs):
        if fn is note and note.call_count == 2:
            entered.set()
            await resume.wait()
        return await run(pool, fn, *args, **kwargs)

    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', lambda *args: True)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', note)
    monkeypatch.setattr(live_audio_archive, 'run_blocking', pause)
    await speak(archive, 0, 60)
    await asyncio.wait_for(entered.wait(), 3)
    if barrier == 'leave_then_close':
        await archive.leave(within=0)
    task = asyncio.create_task(archive.finish_recording('recording') if barrier == 'finish' else archive.close())
    try:
        await until(lambda: archive._moving is not None)
        with pytest.raises(RuntimeError):
            archive._check_hold()
        assert not h.events
        assert not task.done() and archive._refusal is None
    finally:
        resume.set()
        await task
        await archive.leave()
        await settled(archive)
    assert note.call_count == 3
    assert len(h.events) == 1
    assert acknowledged(h) == stored(world) == list(range(60))


@pytest.mark.asyncio
async def test_account_gate_pauses_both_waiting_channel_timeouts(world, quick, monkeypatch):
    quick(RETRY_MAX_SECONDS=1)  # Let both channels finish their second attempt before a third can start.
    h = host()
    h.server_batch_only = True
    h.is_multi_channel = True
    allow_link(world, monkeypatch)
    archive = LiveAudioArchive(h)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', lambda *args: True)
    notes = MagicMock(side_effect=[False] * 4 + [True, True])
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', notes)
    arm = archive._arm_link_timeout

    def block_both(*args):
        arm(*args)
        if len(archive._link_retries) == 2 and notes.call_count == 4:
            gate_up(world, 'owner')

    monkeypatch.setattr(archive, '_arm_link_timeout', block_both)
    for channel in (0, 1):
        await archive.append(second(channel), 'recording', 1000 + channel, RATE, channel=channel)
        await archive.flush(channel)
    try:
        await until(lambda: any(timer.cancelled() for timer in archive._link_retries.values()))
        assert len(archive._link_retries) == 2
        assert all(timer.cancelled() for timer in archive._link_retries.values())
        assert not h.events and not archive._moving
    finally:
        monkeypatch.setattr(archive, '_arm_link_timeout', arm)
        gate_down(world, 'owner')
        await archive.leave()
        await settled(archive)
    assert acknowledged(h) == stored(world) == [0, 1]
    assert not archive._moving and not archive._link_retries


@pytest.mark.asyncio
async def test_gate_does_not_remove_timeout_on_resumed_link(world, quick, monkeypatch):
    quick(LINK_RETRY_SECONDS=0.5)
    h = host()
    h.server_batch_only = True
    allow_link(world, monkeypatch)
    archive = LiveAudioArchive(h)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', lambda *args: True)
    notes = MagicMock(side_effect=[False, False, True])
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', notes)
    entered, resume = asyncio.Event(), asyncio.Event()
    run = live_audio_archive.run_blocking

    async def pause(pool, fn, *args, **kwargs):
        if fn is notes and notes.call_count == 2:
            entered.set()
            await resume.wait()
        result = await run(pool, fn, *args, **kwargs)
        if fn is notes and notes.call_count == 2:
            gate_up(world, 'owner')
        return result

    monkeypatch.setattr(live_audio_archive, 'run_blocking', pause)
    await speak(archive, 0, 60)
    await until(lambda: any(t.cancelled() for t in archive._link_retries.values()))
    assert not archive._moving
    gate_down(world, 'owner')
    try:
        await asyncio.wait_for(entered.wait(), 3)
        await until(lambda: archive._moving is not None, seconds=2)
        assert not h.events
    finally:
        resume.set()
        await archive.leave()
        await settled(archive)
    assert notes.call_count == 3
    assert not archive._link_retries


@pytest.mark.asyncio
@pytest.mark.parametrize('shutdown', [True, False])
async def test_stuck_last_link_cannot_extend_pod_drain_or_delay_reconnect(world, quick, monkeypatch, shutdown):
    h = host()
    h.server_batch_only = True
    allow_link(world, monkeypatch)
    archive = LiveAudioArchive(h)
    quick(DRAIN_FLOOR_SECONDS=0.5, drain_elapsed=lambda: hold.DRAIN_SECONDS_AFTER_SIGTERM)
    quick(LINK_RETRY_SECONDS=30 if shutdown else 0.5)
    entered, resume = asyncio.Event(), asyncio.Event()
    run = live_audio_archive.run_blocking
    link = MagicMock(side_effect=[False, False, True])

    async def slow(executor, fn, *args, **kwargs):
        if fn is link and link.call_count == 2:
            entered.set()
            await resume.wait()
        return await run(executor, fn, *args, **kwargs)

    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', lambda *args: True)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', link)
    monkeypatch.setattr(live_audio_archive, 'run_blocking', slow)
    await speak(archive, 0, 60)
    await asyncio.wait_for(entered.wait(), 3)
    (timer,) = archive._link_retries.values()
    if not shutdown:
        await until(lambda: archive._moving is not None)
        with pytest.raises(RuntimeError):
            archive._check_hold()
    await asyncio.wait_for(hold.drain_held_audio(), 3)
    resume.set()
    await archive.leave()
    assert link.call_count == 2 and not h.events
    assert timer.cancelled() and not archive._link_retries and not archive.uncommitted
    assert stored(world) == list(range(60))


@pytest.mark.asyncio
@pytest.mark.parametrize('stage', ['batch_refused', 'projection_due'])
@pytest.mark.parametrize('broken_trace', [False, True])
async def test_post_commit_failure_stage_without_logging_identity(
    world, quick, monkeypatch, caplog, stage, broken_trace
):
    """Both failures close intake with RuntimeError after storage. Only the new phase distinguishes them."""
    quick(HOLD_SECONDS=0.25)
    if broken_trace:
        trace = MagicMock(side_effect=ValueError('private-detail'))
        monkeypatch.setattr(live_audio_archive, 'pack_trace', trace)
    account, h = Account(), host('private-test-owner')
    h.server_batch_only = True
    allow_link(world, monkeypatch, h.request.uid, 'private-test-recording')
    archive = LiveAudioArchive(h)
    monkeypatch.setattr(live_audio_archive, 'projection_debt_enabled', lambda: True)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', lambda *args: True)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', lambda *args: False)
    if stage == 'projection_due':
        monkeypatch.setattr(
            live_audio_archive.record_projection_rebuild,
            'mark_due',
            MagicMock(side_effect=RuntimeError('private-detail')),
        )
    with caplog.at_level(logging.WARNING):
        await speak(archive, 0, 60, conversation='private-test-recording')
        await until(lambda: archive._moving is not None)
        with pytest.raises(RuntimeError):
            await speak(archive, 60, 1, conversation='private-test-recording')
        await archive.leave()
        await settled(archive)

    assert stored(world, h.request.uid) == list(range(61))
    assert acknowledged(h) == []
    assert account.delta() == {'received': 61, 'committed': 61}
    lines = [r.getMessage() for r in caplog.records if 'event=live_audio_hold ' in r.getMessage()]
    assert any('lost_packs=0 unlinked_packs=2' in line for line in lines)
    assert any(f'outcome=waiting reason=other type=RuntimeError stage={stage}' in line for line in lines)
    assert any(f'outcome=closing stage={stage}' in line for line in lines)
    assert not any('private-' in line or archive.capture_session_id in line or 'uid=' in line for line in lines)
    traces = [line.split('pack_trace=')[1] for line in lines if f'outcome=stored_unsettled stage={stage} ' in line]
    if broken_trace:
        assert trace.call_count == 2 and not traces
    else:
        assert len(traces) == len(set(traces)) == 2
    # Exact allowlist: no paths, identities, raw digests, exception details or frame payloads.
    expected = []
    for blob in world.bucket.list_blobs(f'audio-outbox/{h.request.uid}/'):
        if not broken_trace:
            _, _, _, _, channel, session, sequence, _ = blob.name.split('/')
            assert live_audio_archive.pack_trace(session, int(channel), int(sequence)) in traces
        manifest = json.loads(blob.data)
        media, frames = manifest['media'], manifest['frames']
        route = expiry_route_hash(media['path'])
        receipt = hashlib.sha256(f"{route}:{media['generation']}:{blob.generation}".encode()).hexdigest()
        expected.append(
            f'event=live_audio_hold outcome=pack_expired route_hash={route} receipt_observed=1 receipt_hash={receipt} '
            f"channel=0 first_sequence={frames[0]['sequence']} last_sequence={frames[-1]['sequence']} frame_count={len(frames)}"
        )
        for value in (
            media['path'],
            media['bucket'],
            blob.name,
            media['sha256'],
            blob.metadata['sha256'],
            frames[0]['sha256'],
        ):
            assert value not in caplog.text
    assert len(expected) == 2
    assert sorted(line for line in lines if 'outcome=pack_expired ' in line) == sorted(expected)
    assert not archive.uncommitted and not archive._windows


@pytest.mark.asyncio
async def test_expiry_log_failure_does_not_retain_packs(world, quick, monkeypatch):
    quick(HOLD_SECONDS=0.15)
    before = hold._held_bytes
    account, archive = Account(), LiveAudioArchive(host())
    gate_up(world, 'owner')
    await speak(archive, 0, 61)
    await until(lambda: archive.failed)
    error = MagicMock(side_effect=OSError('log unavailable'))
    warning = MagicMock(side_effect=OSError('log unavailable'))
    monkeypatch.setattr(live_audio_archive.logger, 'error', error)
    monkeypatch.setattr(live_audio_archive.logger, 'warning', warning)
    await archive.leave()
    await settled(archive)
    assert error.call_count == 1 and warning.call_count == 2
    assert account.delta() == {'received': 61, 'hold_expired_client_copy': 61}
    assert not archive.uncommitted and not archive._windows and not archive.frames
    assert hold._held_bytes == before


@pytest.mark.asyncio
async def test_expiry_diagnostics_cannot_block_storage_or_ack(world, quick, monkeypatch):
    broken = MagicMock(side_effect=ValueError('unavailable'))
    monkeypatch.setattr(live_audio_archive.LiveAudioWindow, 'expect_path', broken)
    monkeypatch.setattr(live_audio_archive.LiveAudioWindow, 'observe_receipt', broken)
    archive = LiveAudioArchive(host())
    await speak(archive, 0, 3)
    await archive.leave()
    await settled(archive)
    assert broken.call_count == 2
    assert stored(world) == acknowledged(archive.host) == [0, 1, 2]
    assert not archive.uncommitted and not archive._windows


def test_shutdown_waits_for_held_audio_within_the_pods_grace():
    """preStop, this wait and the steps after it must fit the chart, or the pod is killed mid-write."""
    charts = Path(__file__).resolve().parents[2] / 'charts' / 'backend-listen'
    for environment in ('dev', 'prod'):
        values = yaml.safe_load((charts / f'{environment}_omi_backend_listen_values.yaml').read_text())
        command = values['lifecycle']['preStop']['exec']['command']
        before_sigterm = int(command[command.index('-m') + 1])
        after_sigterm = values['terminationGracePeriodSeconds'] - before_sigterm
        # At their limits: stragglers and writers 3 s, batch serving 8, cap-held audio 28, background tasks 10,
        # spend ledger 1, metrics 2, last writers 2.
        assert hold.DRAIN_SECONDS_AFTER_SIGTERM + 54 <= after_sigterm
        assert hold.DRAIN_SECONDS_AFTER_SIGTERM > 60  # Longer than uvicorn's own graceful shutdown.


@pytest.mark.asyncio
@pytest.mark.parametrize('since_sigterm,waits', [(10, 75), (60, 25), (80, 8), (200, 8)])
async def test_the_wait_counts_from_sigterm_and_keeps_a_last_attempt(monkeypatch, since_sigterm, waits):
    drain_packs = AsyncMock()
    monkeypatch.setattr(hold, 'drain_elapsed', lambda: since_sigterm)
    monkeypatch.setattr(hold, '_drain_packs', drain_packs)
    monkeypatch.setattr(hold, '_holding', {})
    await hold.drain_held_audio()
    drain_packs.assert_not_awaited()
    monkeypatch.setattr(hold, '_holding', {object(): None})
    await hold.drain_held_audio()
    drain_packs.assert_awaited_once_with(waits)


@pytest.mark.asyncio
async def test_failed_acknowledgement_does_not_stop_the_retries_of_other_audio(world, quick):
    archive = LiveAudioArchive(host())
    gate_up(world, 'owner')
    await speak(archive, 0, 65)
    refused = AsyncMock(side_effect=RuntimeError('socket closed'))
    await archive.defer_ack('recording', refused)
    await archive.leave()
    gate_down(world, 'owner')
    await settled(archive)
    refused.assert_awaited_once()
    assert len(stored(world)) == 65 and not archive.uncommitted


@pytest.mark.asyncio
async def test_cancelled_session_still_hands_its_audio_over(world, quick):
    archive = LiveAudioArchive(host())
    await speak(archive, 0, 10)
    entered, release = asyncio.Event(), asyncio.Event()
    real = archive._write

    async def slow(*args):
        entered.set()
        await release.wait()
        return await real(*args)

    archive._write = slow
    leaving = asyncio.create_task(archive.leave())
    await entered.wait()
    leaving.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leaving
    release.set()
    await settled(archive)
    assert len(stored(world)) == 10


@pytest.mark.asyncio
async def test_batch_close_retries_after_disconnect_cancels_commit_and_settler(world, quick, monkeypatch):
    allow_link(world, monkeypatch)
    before = hold._held_bytes
    account, h = Account(), host()
    h.server_batch_only = True
    archive = LiveAudioArchive(h)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio_received', lambda *args: True)
    linked = MagicMock(return_value=True)
    monkeypatch.setattr(live_audio_archive, 'note_server_batch_audio', linked)
    entered = asyncio.Event()
    run = live_audio_archive.run_blocking

    async def interrupt_link(executor, fn, *args, **kwargs):
        if fn is linked and not entered.is_set():
            entered.set()
            await asyncio.Event().wait()
        return await run(executor, fn, *args, **kwargs)

    monkeypatch.setattr(live_audio_archive, 'run_blocking', interrupt_link)
    await speak(archive, 0, 1)
    archive.hand_over()
    await asyncio.wait_for(entered.wait(), 2)
    tasks = [archive._settler, *archive.inflight]
    for task in tasks:
        task.cancel()
    await asyncio.wait(tasks, timeout=2)
    assert all(task.cancelled() for task in tasks)
    assert not h.events and not archive.audio.settled
    await archive.close()
    linked.assert_called_once_with('owner', 'recording', 1000, 1001)
    assert stored(world) == acknowledged(h) == [0]
    assert account.delta() == {'received': 1, 'committed': 1}
    assert hold._held_bytes == before


@pytest.mark.asyncio
async def test_recording_close_waits_for_its_own_audio_only(world, quick):
    quick(SETTLE_WAIT_SECONDS=0.2)
    archive = LiveAudioArchive(host())
    await speak(archive, 0, 10)
    await archive.append(second(10), 'successor', 1010, RATE, channel=1)
    gate_up(world, 'owner')
    with pytest.raises(TimeoutError):
        await archive.finish_recording('recording')
    assert archive.uncommitted and list(archive.packs) == [1]
    gate_down(world, 'owner')
    await archive.finish_recording('recording')
    assert stored(world) == [float(index) for index in range(10)] and list(archive.packs) == [1]
    await archive.leave()


@pytest.mark.asyncio
async def test_consent_off_audio_is_received_but_never_held(world):
    account, h = Account(), host()
    h.private_cloud_sync_enabled = False
    archive = LiveAudioArchive(h)
    await speak(archive, 0, 10)
    await archive.leave()
    assert not archive.uncommitted and stored(world) == []
    assert account.delta() == {'received': 10, 'consent_off': 10}


@pytest.mark.asyncio
@pytest.mark.parametrize('switch', ['on', 'off'])
async def test_receive_loop_survives_the_gate_only_with_the_switch_on(world, quick, monkeypatch, switch):
    """The reported failure, through the real receiver: gate up before the flush and through close."""
    monkeypatch.setenv('LIVE_AUDIO_HOLD_ENABLED', switch)
    clock = [1000.0]
    account, h = Account(), host()
    frames = [second(index) for index in range(65)]

    async def receive():
        await asyncio.sleep(0.002)
        while len(frames) == 4 and not receiver.raw_archive.failed:
            await asyncio.sleep(0.002)  # The first window is refused before the next frame arrives.
        if not frames:
            return {'type': 'websocket.disconnect', 'code': 1000}
        clock[0] += 1
        return {'bytes': frames.pop(0)}

    h.request.websocket.receive = receive
    h.state = SimpleNamespace(
        active=True,
        close_code=1001,
        current_conversation_id='recording',
        first_audio_byte_timestamp=None,
        last_usage_record_timestamp=None,
        audio_ring_buffer=None,
    )
    h.limits = SimpleNamespace(ws_receive_timeout=1.0)
    h.is_multi_channel, h.use_custom_stt, h.audio_bytes_send = False, True, None
    h.start_live_transcription, h.stt_service = lambda: None, 'soniox'
    receiver = ListenReceiver(h, [], {})
    receiver.capture_timeline = None
    monkeypatch.setattr(receiver, '_teardown_body', AsyncMock())
    monkeypatch.setattr(
        'routers.listen.receiver.time', SimpleNamespace(time=lambda: clock[0], monotonic=time.monotonic)
    )
    gate_up(world, 'owner')
    await receiver.receive_data()
    if switch == 'off':
        assert h.state.close_code == 1011 and frames and stored(world) == []
        return
    assert h.state.close_code == 1000 and not frames and h.events == []
    gate_down(world, 'owner')
    await settled(receiver.raw_archive)
    assert len(stored(world)) == len(acknowledged(h)) == 65
    assert account.delta() == {'received': 65, 'committed': 65}


def test_platform_labels_match_the_shared_bound():
    from utils.observability.transcription import _PLATFORMS

    assert set(hold._PLATFORMS) == _PLATFORMS | {'unknown'}
