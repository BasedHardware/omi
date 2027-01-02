"""Fault injection for the capture -> immutable receipt custody boundary."""

from utils import pusher_audio_projection
from utils import speaker_learning_jobs
from utils.batch_pipeline import record_projection_rebuild as projection_rebuild
import asyncio
from concurrent.futures import Future
from collections import deque
from contextlib import nullcontext
from datetime import datetime, timezone
import hashlib
import io
import json
import logging
from pathlib import Path
import struct
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import google.auth
import pytest
from starlette.websockets import WebSocketState
from fastapi.websockets import WebSocketDisconnect
from google.api_core.exceptions import InvalidArgument, PreconditionFailed
from google.auth.exceptions import DefaultCredentialsError
from google.rpc.error_details_pb2 import ErrorInfo
from google.cloud.exceptions import NotFound

from config.audio_outbox import enabled
from utils.other import storage, live_audio_archive, audio_outbox
from utils.other import audio_outbox_metrics
from utils.other.audio_outbox import AudioReceipt, commit_pcm, read_pcm
from routers.listen import coverage
from routers.listen.runtime import ListenSessionRuntime
from utils.other.live_audio_archive import LiveAudioArchive
from utils.other.raw_audio import CapturePack, AudioSegment, decode_capture
from utils.other.raw_audio_read import list_packs, read_pack
from database.audio_timeline import span_blob_metadata
from database import _client, sync_ledger
from utils.other import local_storage
from utils.other.audio_chunks import iter_audio_chunk_pcm
from utils.pusher_protocol import (
    AudioBackpressure,
    ByteBudget,
    PUSHER_AUDIO_CUSTODY_ACK_OPCODE,
    append_bounded,
    bound_private_pending,
    extend_bounded,
)
import routers.pusher as pusher
from database import record_audio as record_audio_db
from database.record_audio import seal_record_audio, set_record_upload_pending, mark_record_upload_failed
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.pusher_record_barrier import PusherRecordBarrier
import utils.pusher_record_barrier as barrier_module
import utils.pusher_record_finish as finish_module


class Blob:
    def __init__(self, name):
        self.name = name
        self.metadata = {}
        self.stored_metadata = {}
        self.data = None
        self.generation = None

    @property
    def size(self):
        return len(self.data or b'')

    def upload_from_string(self, data, *, if_generation_match, **kwargs):
        assert if_generation_match == 0
        if self.data is not None:
            raise PreconditionFailed('immutable')
        self.data = data
        self.stored_metadata = dict(self.metadata)
        self.generation = 17

    def exists(self, **kwargs):
        return self.data is not None

    def open(self, mode, *, if_generation_match=None, **kwargs):
        blob = self

        class Writer(io.BytesIO):
            def close(self):
                if not self.closed:
                    blob.upload_from_string(self.getvalue(), if_generation_match=if_generation_match or 0)
                super().close()

        return Writer()

    def reload(self, **kwargs):
        if self.data is None:
            raise NotFound('missing')
        self.metadata = dict(self.stored_metadata)

    def download_as_bytes(self, **kwargs):
        if kwargs.get('if_generation_match', self.generation) != self.generation:
            raise PreconditionFailed('generation changed')
        return self.data

    def delete(self, *, if_generation_match, **kwargs):
        assert if_generation_match == self.generation
        self.data = None


class Bucket:
    name = 'test-audio-outbox'

    def __init__(self):
        self.blobs = {}

    def blob(self, name, generation=None):
        blob = self.blobs.setdefault(name, Blob(name))
        if generation is not None and blob.generation != generation:
            raise NotFound('pinned generation missing')
        return blob

    def get_blob(self, name, **kwargs):
        blob = self.blobs.get(name)
        return blob if blob is not None and blob.data is not None else None

    def copy_blob(
        self, source, bucket, name, *, if_generation_match, retry, if_source_generation_match=None, timeout=60
    ):
        if if_source_generation_match not in (None, source.generation):
            raise PreconditionFailed('source generation changed')
        copy = bucket.blob(name)
        copy.metadata = dict(source.stored_metadata)
        copy.upload_from_string(source.data, if_generation_match=if_generation_match)

    def list_blobs(self, prefix, **kwargs):
        return [blob for name, blob in self.blobs.items() if name.startswith(prefix) and blob.data is not None]


@pytest.fixture
def remote(monkeypatch):
    monkeypatch.setattr(pusher, 'PusherMergeWriter', lambda uid: AsyncMock())
    monkeypatch.setenv('PUSHER_AUDIO_FILE_INCREMENTAL_ENABLED', '0')
    monkeypatch.setattr(pusher_audio_projection.record_projection_rebuild, 'mark_many', MagicMock())
    monkeypatch.setattr(live_audio_archive.record_projection_rebuild, 'mark_due', MagicMock())
    monkeypatch.setattr(pusher_audio_projection.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **kw: {})
    bucket = Bucket()
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', MagicMock(return_value='not_batch_owner'))
    monkeypatch.setattr(record_audio_db, 'mark_record_upload_failed', MagicMock(return_value=True))
    monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', MagicMock(return_value=True))
    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', 'true')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: bucket))
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', bucket.name)
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: 'standard')
    monkeypatch.setattr(storage, 'owner_storage_write_gate', lambda *a: nullcontext())
    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda *a: False)
    return bucket


def host():
    result = SimpleNamespace(
        private_cloud_sync_enabled=True,
        request=SimpleNamespace(
            uid='owner',
            codec='pcm16',
            sample_rate=16000,
            source='omi',
            client_device_context=None,
            websocket=SimpleNamespace(headers={}, query_params={'audio_custody': '1'}),
        ),
        events=[],
    )
    result.spawn = lambda coro, **kw: asyncio.create_task(coro)
    result.send_event = result.events.append
    return result


def test_default_on_and_only_explicit_emergency_rollback(monkeypatch):
    monkeypatch.delenv('AUDIO_DURABLE_OUTBOX_ENABLED', raising=False)
    assert enabled()
    for value in ('', 'garbage', '0', 'true'):
        monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', value)
        assert enabled()
    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', 'false')
    assert not enabled()


def test_first_refusal_before_first_scrape_has_an_alert_timestamp(monkeypatch):
    monkeypatch.setattr(audio_outbox_metrics, 'time', SimpleNamespace(time=lambda: 1234567))
    audio_outbox_metrics.record_would_drop('pusher_queue')
    assert audio_outbox_metrics.LAST_RISK._value.get() == 1234567
    audio_outbox_metrics.record_failure('commit')
    assert audio_outbox_metrics.LAST_RISK._value.get() == 1234567


def test_full_queue_keeps_old_and_new_unacknowledged():
    queue = deque([b'old'] * 20, maxlen=20)
    with pytest.raises(AudioBackpressure) as error:
        append_bounded(queue, b'new', 'private_cloud')
    assert error.value.pending == b'new'
    assert list(queue) == [b'old'] * 20


def test_20_mib_budget_does_not_reject_or_truncate_new_frame():
    budget = ByteBudget(20 * 1024 * 1024)
    retained = bytearray()
    extend_bounded(retained, b'a' * budget.limit, 'private_cloud_buffer', budget)
    with pytest.raises(AudioBackpressure) as error:
        extend_bounded(retained, b'new-frame', 'private_cloud_buffer', budget)
    assert error.value.pending == b'new-frame'
    assert len(retained) == budget.limit == budget.used


def test_pending_overflow_never_removes_conversation():
    pending = {str(i): {'data': b'frame'} for i in range(20)}
    budget = ByteBudget(1000)
    budget.reserve(100)
    with pytest.raises(AudioBackpressure):
        bound_private_pending(pending, budget)
    assert len(pending) == 20 and pending['0']['data'] == b'frame' and budget.used == 100


def test_receipt_survives_pod_loss_and_playback_checks_actual_bytes(remote):
    pcm = struct.pack('<160h', *range(160))
    original = commit_pcm('owner', pcm, 'conversation', 1000, 16000, 'root', 0)
    # Only a serialized receipt and remote objects cross the process boundary.
    restored = AudioReceipt(**json.loads(json.dumps(original.to_dict())))
    assert restored.generation == '17' and restored.manifest_generation == '17'
    assert read_pcm('owner', restored) == pcm
    manifest = json.loads(remote.blob(restored.manifest_path).data)
    assert manifest['frames'][0]['samples'] == 160
    assert manifest['media']['generation'] == '17'
    assert manifest['capture_end_checkpoint']['sequence'] == 0
    indexed = list_packs(remote, 'owner', 'conversation')
    assert indexed and read_pack(remote, indexed[0]['path'], 'owner') == pcm
    # Exercise the production playback read path after losing process state,
    # rather than treating object existence or a receipt alone as acceptance.
    assert storage.download_audio_chunks_and_merge('owner', 'conversation', [1000]) == pcm
    # Same logical commit is immutable and retry-safe after a lost ACK.
    assert commit_pcm('owner', pcm, 'conversation', 1000, 16000, 'root', 0) == restored
    remote.blob(restored.path).generation = 18
    with pytest.raises(NotFound):
        read_pcm('owner', restored)


def test_manifest_failure_never_issues_receipt(remote, monkeypatch):
    real = storage.archive_capture_bytes

    def write(uid, raw, prefix, *args, **kwargs):
        if prefix == 'audio-outbox':
            raise OSError('manifest unavailable')
        return real(uid, raw, prefix, *args, **kwargs)

    monkeypatch.setattr(storage, 'archive_capture_bytes', write)
    with pytest.raises(OSError):
        commit_pcm('owner', b'\x01\x00' * 160, 'conversation', 1000, 16000, 'root', 0)
    assert len(remote.list_blobs('raw-live/owner/conversation/')) == 1


def test_one_sample_commits_exact_pcm_even_when_encoder_is_unavailable(remote, monkeypatch):
    encoder = MagicMock(side_effect=RuntimeError('encoder unavailable'))
    monkeypatch.setattr(AudioSegment, 'export', encoder)
    receipt = commit_pcm('owner', b'\x01\x00', 'conversation', 1000, 16000, 'root', 0)
    assert remote.blob(receipt.path).data == b'\x01\x00'
    assert read_pcm('owner', receipt) == b'\x01\x00'
    encoder.assert_not_called()


def test_unsigned_pcm8_original_and_decoded_sample_count_are_preserved():
    pack = CapturePack('pcm8', 16000)
    pack.append(b'\x00\x80\xff', 'conversation', 1000, 3)
    raw, metadata = pack.encoded(preserve_pcm=True)
    assert raw == b'\x00\x80\xff'
    assert decode_capture(raw, metadata) == struct.pack('<3h', -32768, 0, 32512)


@pytest.mark.asyncio
async def test_legacy_client_gets_no_unsolicited_audio_receipt(remote):
    h = host()
    h.request.websocket.query_params = {}
    archive = LiveAudioArchive(h)
    await archive.append(b'\x01\x00', 'conversation', 1000, 1)
    await archive.close()
    assert not h.events and remote.list_blobs('audio-outbox/owner/')


@pytest.mark.asyncio
async def test_retired_archive_drain_commits_original_without_flushing_successor(remote):
    h = host()
    archive = LiveAudioArchive(h)
    await archive.append(b'\x01\x00', 'conversation', 1000, 1)
    await archive.append(b'\x02\x00', 'successor', 1001, 1, channel=1)
    await archive.finish_recording('conversation')
    assert not archive.uncommitted
    assert len(h.events) == 1
    assert read_pcm('owner', AudioReceipt(**h.events[0].receipt)) == b'\x01\x00'
    assert bytes(archive.packs[1].data) == b'\x02\x00'
    await archive.close()


@pytest.mark.asyncio
async def test_cancelled_retired_archive_drain_retains_commit_and_only_copy(remote, monkeypatch):
    archive = LiveAudioArchive(host())
    entered, release = asyncio.Event(), asyncio.Event()
    write = archive._write

    async def blocked(*args):
        entered.set()
        await release.wait()
        return await write(*args)

    monkeypatch.setattr(archive, '_write', blocked)
    await archive.append(b'\x01\x00', 'conversation', 1000, 1)
    draining = asyncio.create_task(archive.finish_recording('conversation'))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        draining.cancel()
        with pytest.raises(asyncio.CancelledError):
            await draining
        assert archive.inflight and archive.uncommitted
        assert bytes(next(iter(archive.uncommitted.values()))[0].data) == b'\x01\x00'
    finally:
        release.set()
        await archive.finish_recording('conversation')
    assert not archive.inflight and not archive.uncommitted


def test_conversation_deletion_refuses_new_archive_without_audio_ack(remote, monkeypatch):
    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda *a: True)
    with pytest.raises(storage.audio_packs.CaptureDeleted):
        commit_pcm('owner', b'\x01\x00', 'conversation', 1000, 16000, 'root', 0)
    assert not remote.list_blobs('raw-live/')


def test_enhanced_receipt_verifies_encrypted_media_and_manifest(remote, monkeypatch):
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: 'enhanced')
    pcm = b'\x01\x00' * 160
    receipt = commit_pcm('owner', pcm, 'conversation', 1000, 16000, 'root', 0)
    assert receipt.path.endswith('.enc') and receipt.manifest_path.endswith('.enc')
    assert read_pcm('owner', receipt) == pcm
    remote.blob(receipt.manifest_path).data = b'corrupt'
    with pytest.raises(Exception):
        read_pcm('owner', receipt)


@pytest.mark.asyncio
async def test_relay_cycles_do_not_flush_active_window_or_read_firestore(remote, monkeypatch):
    h = host()
    archive = LiveAudioArchive(h)
    fence = MagicMock(side_effect=lambda *a: nullcontext())
    tombstone = MagicMock(return_value=False)
    protection = MagicMock(return_value='standard')
    monkeypatch.setattr(storage, 'owner_storage_write_gate', fence)
    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', tombstone)
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', protection)
    pcm = b'\x01\x00' * 16000
    for second in range(59):
        await archive.append(pcm, 'conversation', 1000 + second, 16000)
        await archive.ensure_durable()
    assert not h.events and not remote.list_blobs('audio-outbox/')
    fence.assert_not_called()
    tombstone.assert_not_called()
    protection.assert_not_called()
    await archive.append(pcm, 'conversation', 1059, 16000)
    await archive.ensure_durable()
    assert len(h.events) == 1 and len(h.events[0].frames) == 60
    assert len(remote.list_blobs('raw-live/')) == len(remote.list_blobs('audio-outbox/')) == 1
    assert fence.call_count == 2 and protection.call_count == 1
    window_tombstone_reads = tombstone.call_count
    for _ in range(10):
        await archive.ensure_durable()
    assert fence.call_count == 2 and tombstone.call_count == window_tombstone_reads
    assert read_pcm('owner', AudioReceipt(**h.events[0].receipt)) == pcm * 60


@pytest.mark.asyncio
async def test_crash_mid_window_leaves_client_wal_unacknowledged(remote, monkeypatch):
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'serve')
    h = host()
    archive = LiveAudioArchive(h)
    h.receiver = SimpleNamespace(raw_archive=archive)
    ledger = MagicMock()

    async def persist(*args, **kwargs):
        ledger(*args, **kwargs)
        return []

    h.persistence = SimpleNamespace(call=persist)
    await archive.append(b'\x01\x00', 'conversation', 1000, 1)
    await coverage.publish_committed(
        h,
        'conversation',
        {
            'proof': coverage.PROOF_KIND,
            'runs': [{'capture_root': 'source', 'source_frame_start': 0, 'source_frame_end': 1}],
        },
    )
    await archive.ensure_durable()
    assert not h.events and not remote.list_blobs('audio-outbox/')
    ledger.assert_not_called()
    # A process loss discards this object, but has issued no WAL-release ACK.
    assert archive.pending_acks and archive.packs and not archive.inflight


@pytest.mark.asyncio
async def test_empty_consented_archive_never_publishes_audio_backed_coverage(remote, monkeypatch):
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'serve')
    h = host()
    archive = LiveAudioArchive(h)
    h.receiver = SimpleNamespace(raw_archive=archive)
    h.persistence = SimpleNamespace(call=AsyncMock(return_value=[]))
    # A committed transcript proof does not substitute for an audio receipt.
    await coverage.publish_committed(
        h,
        'conversation',
        {
            'proof': coverage.PROOF_KIND,
            'runs': [{'capture_root': 'source', 'source_frame_start': 0, 'source_frame_end': 1}],
        },
    )
    await archive.close()
    h.persistence.call.assert_not_awaited()
    assert not h.events and not archive.pending_acks and not archive.sequence
    assert not remote.list_blobs('raw-live/') and not remote.list_blobs('audio-outbox/')


@pytest.mark.asyncio
@pytest.mark.parametrize('consent', [False, None])
async def test_no_storage_keeps_transcript_receipt_semantics_without_claiming_audio_custody(
    remote, monkeypatch, consent
):
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'serve')
    h = host()
    if consent is None:
        del h.private_cloud_sync_enabled
    else:
        h.private_cloud_sync_enabled = consent
    archive = LiveAudioArchive(h)
    h.receiver = SimpleNamespace(raw_archive=archive)
    event = coverage.CaptureCommittedEvent(
        conversation_id='conversation', capture_root='source', source_start=0, source_end=1
    )
    h.persistence = SimpleNamespace(call=AsyncMock(return_value=[event]))
    await archive.append(b'\x01\x00', 'conversation', 1000, 1)
    # publish_committed is entered only after the durable transcript merge;
    # the transaction failure/success ordering is covered by the integration
    # matrix in test_listen_capture_coverage.py, including consent disabled.
    await coverage.publish_committed(
        h,
        'conversation',
        {
            'proof': coverage.PROOF_KIND,
            'runs': [{'capture_root': 'source', 'source_frame_start': 0, 'source_frame_end': 1}],
        },
    )
    await archive.close()
    h.persistence.call.assert_awaited_once()
    assert h.events == [event]  # Transcript receipt, never AudioCustodyEvent.
    assert 'audio_custody' not in event.to_json()
    assert not archive.pending_acks and not archive.sequence
    assert not remote.list_blobs('raw-live/') and not remote.list_blobs('audio-outbox/')


@pytest.mark.asyncio
@pytest.mark.parametrize('opt_in,multichannel', [(True, False), (False, False), (True, True)])
async def test_listen_wire_binds_only_intersecting_pinned_original_frames(remote, monkeypatch, opt_in, multichannel):
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'serve')
    monkeypatch.setenv('AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED', 'false')
    monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '0')
    h = host()
    h.is_multi_channel = multichannel
    h.client_conversation_id = 'client-capture'
    h.recording_session_id = 'recording'
    h.recording_session_ids_by_conversation = {'conversation': 'recording'}
    if not opt_in:
        h.request.websocket.query_params.clear()
    archive = LiveAudioArchive(h)
    archive.capture_session_id = 'b' * 32
    h.receiver = SimpleNamespace(raw_archive=archive)
    root = '11111111-2222-4333-8444-555555555555'
    other_root = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
    for i, (capture_root, ordinal) in enumerate([(root, 7), (None, None), (other_root, 8), (root, 9)]):
        claim = (
            {'capture_root': capture_root, 'clock_epoch': 2, 'source_frame': ordinal}
            if capture_root is not None
            else None
        )
        await archive.append(bytes([i + 1, 0]) * 160, 'conversation', 1000.0 + i / 100, 160, source_frame=claim)
    event = coverage.CaptureCommittedEvent(
        conversation_id='conversation',
        capture_root=root,
        channel='mono',
        clock_epoch='2',
        recording_session_id='recording',
        source_start=7,
        source_end=9,
    )
    mismatched = event.model_copy(update={'recording_session_id': 'retired'})
    h.persistence = SimpleNamespace(call=AsyncMock(return_value=[event, mismatched]))
    await coverage.publish_committed(h, 'conversation', {'proof': coverage.PROOF_KIND, 'runs': []})
    assert not h.events
    await archive.close()

    runtime = object.__new__(ListenSessionRuntime)
    runtime.state = SimpleNamespace(active=True)
    runtime.request = SimpleNamespace(websocket=SimpleNamespace(send_json=AsyncMock()))
    for emitted in h.events:
        assert await runtime.asend_event(emitted)
    wires = [call.args[0] for call in runtime.request.websocket.send_json.await_args_list]
    assert wires[-1] == mismatched.to_json()
    if not opt_in or multichannel:
        assert wires[-2] == event.to_json()
        assert len(wires) == (3 if opt_in else 2)
        return

    audio, transcript, _ = wires
    fixture = Path(__file__).resolve().parents[3] / 'app/test/fixtures/listen_audio_custody.json'
    assert audio == json.loads(fixture.read_text())
    assert transcript['audio_custody'] == {
        **audio,
        'recording_session_id': 'recording',
        'frames': [audio['frames'][0]],
    }
    original = AudioReceipt(**audio['receipt'])
    assert read_pcm('owner', original) == b''.join(bytes([i, 0]) * 160 for i in range(1, 5))
    manifest = json.loads(remote.blob(original.manifest_path, generation=int(original.manifest_generation)).data)
    assert transcript['audio_custody']['frames'] == [manifest['frames'][0]]


@pytest.mark.asyncio
async def test_disconnect_commits_tail_before_coverage_or_audio_ack(remote, monkeypatch):
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'serve')
    h = host()
    archive = LiveAudioArchive(h)
    h.receiver = SimpleNamespace(raw_archive=archive)
    acknowledged = []

    async def persist(*args, **kwargs):
        # Both immutable objects exist before coverage enters the ledger.
        assert len(remote.list_blobs('audio-outbox/')) == len(remote.list_blobs('raw-live/')) == 1
        acknowledged.append(kwargs)
        return []

    h.persistence = SimpleNamespace(call=persist)
    await archive.append(b'\x01\x00', 'conversation', 1000, 1)
    await coverage.publish_committed(h, 'conversation', {'proof': coverage.PROOF_KIND, 'runs': []})
    await archive.close()
    assert len(h.events) == len(acknowledged) == 1
    assert not archive.pending_acks and not archive.packs and not archive.uncommitted
    assert read_pcm('owner', AudioReceipt(**h.events[0].receipt)) == b'\x01\x00'


@pytest.mark.asyncio
async def test_later_window_cannot_ack_earlier_failed_window(remote, monkeypatch):
    archive = LiveAudioArchive(host())
    real = archive._write
    release = asyncio.Event()
    later_committed = asyncio.Event()
    published = []

    async def blocked(pack, channel):
        if channel == 0:
            await release.wait()
            raise OSError('first window failed')
        await real(pack, channel)
        later_committed.set()

    monkeypatch.setattr(archive, '_write', blocked)
    for channel in range(2):
        await archive.append(b'\x01\x00', 'conversation', 1000, 1, channel)
        await archive.flush(channel)

    async def publish():
        published.append(True)

    await archive.defer_ack('conversation', publish)
    await later_committed.wait()
    assert not published
    tasks = tuple(archive.inflight)
    release.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    assert not published and archive.uncommitted
    monkeypatch.setattr(archive, '_write', real)
    await archive.ensure_durable()
    assert published == [True] and not archive.pending_acks


@pytest.mark.asyncio
async def test_coverage_coalesces_per_conversation_and_queue_refusal_never_acks(remote):
    archive = LiveAudioArchive(host())
    await archive.append(b'\x01\x00', 'conversation', 1000, 1)
    published = []

    async def old():
        published.append('old')

    async def latest():
        published.append('latest')

    await archive.defer_ack('conversation', old)
    await archive.defer_ack('conversation', old)
    await archive.defer_ack('conversation', latest)
    for index in range(31):
        await archive.defer_ack(str(index), old)
    with pytest.raises(RuntimeError, match='queue full'):
        await archive.defer_ack('overflow', old)
    assert not published and len(archive.pending_acks) == 32
    await archive.close()
    assert published.count('latest') == 1 and published.count('old') == 32


@pytest.mark.asyncio
async def test_continuous_transcripts_cannot_starve_committed_window_ack(remote, monkeypatch):
    archive = LiveAudioArchive(host())
    release = asyncio.Event()
    real = archive._write
    published = []

    async def blocked(pack, channel):
        await release.wait()
        await real(pack, channel)

    monkeypatch.setattr(archive, '_write', blocked)

    async def first():
        published.append('first')

    async def latest():
        published.append('latest')

    await archive.append(b'\x01\x00', 'conversation', 1000, 1)
    await archive.defer_ack('conversation', first)
    await archive.flush(0)
    await archive.append(b'\x02\x00', 'conversation', 1001, 1)
    for _ in range(20):
        await archive.defer_ack('conversation', latest)
    assert len(archive.pending_acks['conversation']) == 2
    release.set()
    await archive.ensure_durable()
    assert published == ['first'] and archive.packs
    await archive.close()
    assert published == ['first', 'latest']


@pytest.mark.asyncio
@pytest.mark.parametrize('boundary', ['conversation', 'hour', 'frame_cap'])
async def test_listen_pack_boundary_commits_only_frozen_frames(remote, boundary):
    archive = LiveAudioArchive(host())
    count = 4096 if boundary == 'frame_cap' else 1
    for _ in range(count):
        await archive.append(b'\x01\x00', 'conversation', 1000, 0)
    await archive.append(
        b'\x02\x00',
        'next' if boundary == 'conversation' else 'conversation',
        3600 if boundary == 'hour' else 1000,
        0,
    )
    await archive.ensure_durable()
    assert len(archive.host.events) == 1
    assert len(archive.host.events[0].frames) == count
    assert archive.packs[0].data == b'\x02\x00'
    await archive.close()
    assert len(archive.host.events) == 2


@pytest.mark.asyncio
async def test_raw_upload_failure_keeps_only_copy_and_retries_exact_pack(remote, monkeypatch):
    h = host()
    archive = LiveAudioArchive(h)
    pcm = b'\x01\x00' * 160
    await archive.append(
        pcm,
        'conversation',
        1000,
        160,
        source_frame={
            'capture_root': 'device-root',
            'clock_epoch': 1,
            'source_frame': 7,
        },
    )
    real = live_audio_archive.commit_capture
    monkeypatch.setattr(live_audio_archive, 'commit_capture', MagicMock(side_effect=OSError('offline')))
    with pytest.raises(OSError):
        await archive.close()
    assert not h.events
    assert archive.uncommitted and bytes(next(iter(archive.uncommitted.values()))[0].data) == pcm
    monkeypatch.setattr(live_audio_archive, 'commit_capture', real)
    await archive.close()
    assert not archive.uncommitted
    event = h.events[0]
    assert event.to_json()['type'] == 'audio_custody'
    assert event.frames[0]['source']['source_frame'] == 7
    assert read_pcm('owner', AudioReceipt(**event.receipt)) == pcm


@pytest.mark.asyncio
async def test_four_concurrent_commits_backpressure_fifth_without_clearing(remote, monkeypatch):
    monkeypatch.setenv('LIVE_AUDIO_HOLD_ENABLED', 'off')  # The previous behavior, kept behind the switch.
    h = host()
    archive = LiveAudioArchive(h)
    release = asyncio.Event()
    started = []
    real = archive._write

    async def blocked(pack, channel):
        started.append(channel)
        await release.wait()
        await real(pack, channel)

    monkeypatch.setattr(archive, '_write', blocked)
    for channel in range(4):
        await archive.append(b'\x01\x00', 'conversation', 1000, 1, channel)
        await archive.flush(channel)
    await archive.append(b'\x05\x00', 'conversation', 1000, 1, 4)
    fifth = asyncio.create_task(archive.flush(4))
    await asyncio.sleep(0)
    assert len(archive.inflight) == 4 and not fifth.done()
    assert archive.packs[4].data == b'\x05\x00'
    release.set()
    await fifth
    await archive.close()
    assert len(h.events) == 5 and not archive.uncommitted and not archive.packs


@pytest.mark.asyncio
async def test_cancelled_commit_keeps_frozen_pack_unacknowledged(remote, monkeypatch):
    archive = LiveAudioArchive(host())
    await archive.append(b'\x01\x00', 'conversation', 1000, 1)
    release = asyncio.Event()

    async def blocked(*args):
        await release.wait()

    real = archive._write
    monkeypatch.setattr(archive, '_write', blocked)
    await archive.flush(0)
    task = next(iter(archive.inflight))
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert archive.uncommitted and not archive.host.events
    monkeypatch.setattr(archive, '_write', real)
    await archive.ensure_durable()
    assert not archive.uncommitted and archive.host.events


@pytest.mark.asyncio
async def test_spawn_refusal_keeps_pack_and_next_barrier_retries(remote, monkeypatch):
    monkeypatch.setenv('LIVE_AUDIO_HOLD_ENABLED', 'off')  # The previous behavior, kept behind the switch.
    h = host()
    archive = LiveAudioArchive(h)
    await archive.append(b'\x01\x00', 'conversation', 1000, 1)

    def refused(*args, **kwargs):
        raise RuntimeError('supervisor closing')

    h.spawn = refused
    with pytest.raises(RuntimeError):
        await archive.flush(0)
    assert archive.uncommitted and not h.events and not archive.running
    await archive.ensure_durable()
    assert not archive.uncommitted and h.events


@pytest.mark.asyncio
async def test_retry_snapshot_skips_pack_committed_while_another_retry_awaited(remote, monkeypatch):
    h = host()
    archive = LiveAudioArchive(h)
    await archive.append(b'\x01\x00', 'conversation', 1000, 1, 0)
    await archive.append(b'\x02\x00', 'conversation', 1000, 1, 1)
    release_second = asyncio.Event()
    attempts = []
    second_task = None
    real_write = archive._write

    async def interleaved_write(pack, channel):
        attempts.append(channel)
        if channel == 0 and attempts.count(0) == 1:
            raise OSError('first pack needs retry')
        if channel == 0:
            release_second.set()
            assert second_task is not None
            await second_task
        elif attempts.count(1) == 1:
            await release_second.wait()
        await real_write(pack, channel)

    monkeypatch.setattr(archive, '_write', interleaved_write)
    await archive.flush(0)
    first_task = next(iter(archive.inflight))
    await archive.flush(1)
    second_task = next(task for task in archive.inflight if task is not first_task)
    await asyncio.gather(first_task, return_exceptions=True)
    await archive.ensure_durable()
    assert attempts == [0, 1, 0]
    assert len(h.events) == 2 and all(event.frames for event in h.events)
    assert not archive.uncommitted


class Socket:
    def __init__(self, frames):
        self.frames = deque(frames)
        self.sent = []
        self.client_state = WebSocketState.CONNECTED
        self.close_code = None

    async def accept(self):
        pass

    async def send_bytes(self, data):
        self.sent.append(data)

    async def receive_bytes(self):
        await asyncio.sleep(0)
        if self.frames:
            return self.frames.popleft()
        raise WebSocketDisconnect(1000)

    async def close(self, code, **kwargs):
        self.close_code = code
        self.client_state = WebSocketState.DISCONNECTED


@pytest.mark.asyncio
async def test_real_pusher_more_than_20_chunks_and_projection_failure_still_has_receipts(remote, monkeypatch):
    monkeypatch.setattr(pusher, 'get_audio_bytes_webhook_seconds', lambda uid: None)
    monkeypatch.setattr(pusher, 'is_audio_bytes_app_enabled', lambda uid: False)
    monkeypatch.setattr(pusher.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', MagicMock(side_effect=OSError('projection unavailable')))
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_SYNC_PROCESS_INTERVAL', 0.001)
    frames = [struct.pack('<I', 103) + b'conversation']
    payloads = [struct.pack('<160h', *[n] * 160) for n in range(25)]
    frames.extend(struct.pack('<Id', 101, 1000 + n * 0.01) + pcm for n, pcm in enumerate(payloads))
    sock = Socket(frames)
    # Force a projection flush after each receipt, hold the first hydration,
    # then fill all 20 queue slots. The next frame can commit but cannot
    # enqueue; observe actual queue pressure rather than assuming how many
    # receipts the consumer drained before its first hydration awaited.
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_CHUNK_DURATION', 0)
    release = threading.Event()
    hydration_started = asyncio.Event()
    pressured = asyncio.Event()
    loop = asyncio.get_running_loop()
    real_read = pusher.read_pcm
    real_would_drop = pusher.record_would_drop
    real_receive = sock.receive_bytes
    received = 0

    async def gate_after_first_audio():
        nonlocal received
        if received == 2:  # Conversation binding plus the first PCM frame.
            await hydration_started.wait()
        frame = await real_receive()
        received += 1
        return frame

    monkeypatch.setattr(sock, 'receive_bytes', gate_after_first_audio)

    def observe_pressure(stage):
        real_would_drop(stage)
        if stage == 'pusher_queue':
            pressured.set()

    monkeypatch.setattr(pusher, 'record_would_drop', observe_pressure)

    def blocked_read(*args):
        loop.call_soon_threadsafe(hydration_started.set)
        if not release.wait(30):
            raise TimeoutError('test projection release not signalled')
        return real_read(*args)

    monkeypatch.setattr(pusher, 'read_pcm', blocked_read)
    task = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
    try:
        await asyncio.wait_for(pressured.wait(), 30)
        assert 20 < len(sock.sent) < len(payloads) and not task.done()
        assert len(sock.frames) == len(payloads) - len(sock.sent)
    finally:
        release.set()
    await task
    receipts = [AudioReceipt(**json.loads(frame[4:])['receipt']) for frame in sock.sent]
    assert len(receipts) == 25
    assert [read_pcm('owner', receipt) for receipt in receipts] == payloads
    assert pusher.upload_audio_chunks_batch.call_count >= 1


@pytest.mark.asyncio
async def test_apps_and_webhooks_receive_the_end_of_a_recording(monkeypatch):
    monkeypatch.setattr(pusher, 'get_audio_bytes_webhook_seconds', lambda uid: 1)
    monkeypatch.setattr(pusher, 'is_audio_bytes_app_enabled', lambda uid: True)
    monkeypatch.setattr(pusher.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: False)
    app, webhook = AsyncMock(), AsyncMock()
    monkeypatch.setattr(pusher, 'trigger_realtime_audio_bytes', app)
    monkeypatch.setattr(pusher, 'send_audio_bytes_developer_webhook', webhook)
    seconds = [struct.pack('<h', n) * 16000 for n in (1, 2)] + [struct.pack('<h', 3) * 8000]
    sock = Socket([struct.pack('<Id', 101, 1000 + n) + pcm for n, pcm in enumerate(seconds)])

    await pusher._websocket_util_trigger(sock, 'owner', 16000)

    assert [call.args for call in webhook.await_args_list] == [('owner', 16000, pcm) for pcm in seconds]
    assert [call.args for call in app.await_args_list] == [('owner', 16000, b''.join(seconds))]


@pytest.mark.asyncio
async def test_reconnect_recovers_receipts_after_pusher_process_state_is_lost(remote, monkeypatch):
    monkeypatch.setattr(pusher, 'get_audio_bytes_webhook_seconds', lambda uid: None)
    monkeypatch.setattr(pusher, 'is_audio_bytes_app_enabled', lambda uid: False)
    monkeypatch.setattr(pusher.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', MagicMock(side_effect=OSError('projection unavailable')))
    frames = [struct.pack('<I', 103) + b'conversation', struct.pack('<Id', 101, 1000) + b'\x01\x00' * 160]
    first = Socket(frames)
    await pusher._websocket_util_trigger(first, 'owner', 16000, audio_custody=1)
    receipt = json.loads(first.sent[0][4:])['receipt']
    del first
    # A replacement producer may send DIFFERENT bytes for the same projected
    # clock. Custody preserves both generations rather than trusting the clock
    # or overwriting the earlier capture.
    second = Socket([frames[0], struct.pack('<Id', 101, 1000) + b'\x02\x00' * 160])
    await pusher._websocket_util_trigger(second, 'owner', 16000, audio_custody=1)
    assert read_pcm('owner', AudioReceipt(**receipt)) == b'\x01\x00' * 160
    assert read_pcm('owner', AudioReceipt(**json.loads(second.sent[0][4:])['receipt'])) == b'\x02\x00' * 160


@pytest.mark.asyncio
async def test_real_queue_backpressure_keeps_every_receipt_after_projection_failure(remote, monkeypatch):
    monkeypatch.setattr(pusher, 'get_audio_bytes_webhook_seconds', lambda uid: None)
    monkeypatch.setattr(pusher, 'is_audio_bytes_app_enabled', lambda uid: False)
    monkeypatch.setattr(pusher.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', MagicMock(side_effect=OSError('projection unavailable')))
    # A slow worker tick makes the queue fill deterministically: all six
    # windows commit before the projector's first drain, so the fourth put
    # observes a full queue instead of racing a 1 ms consumer.
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_SYNC_PROCESS_INTERVAL', 1.0)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_CHUNK_DURATION', 1000000)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_BATCH_MAX_AGE', 1000000)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_QUEUE_MAX_SIZE', 3)
    stages = []
    real_would_drop = pusher.record_would_drop

    def observe(stage):
        stages.append(stage)
        real_would_drop(stage)

    monkeypatch.setattr(pusher, 'record_would_drop', observe)
    # One window per conversation across more conversations than the shared
    # queue bound: with window-level references the durable queue is the
    # producer-facing backpressure stage (the pending-map overflow the
    # per-message flow reached now sits behind it defensively), and every
    # receipt must still survive a failing projection.
    payloads = [struct.pack('<h', value) * 160 for value in range(6)]
    frames = []
    for index, pcm in enumerate(payloads):
        frames += [
            struct.pack('<I', 103) + f'conversation-{index}'.encode(),
            struct.pack('<Id', 101, 1000 + index) + pcm,
        ]
    sock = Socket(frames)
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_timeline=2, audio_custody=1)
    receipts = [
        AudioReceipt(**json.loads(frame[4:])['receipt'])
        for frame in sock.sent
        if struct.unpack('<I', frame[:4])[0] == 203
    ]
    assert 'pusher_queue' in stages
    assert [receipt.conversation_id for receipt in receipts] == [f'conversation-{index}' for index in range(6)]
    assert [read_pcm('owner', receipt) for receipt in receipts] == payloads
    assert pusher.upload_audio_chunks_batch.call_count >= 1


@pytest.mark.asyncio
async def test_pusher_projects_verified_receipts_in_capture_order(remote, monkeypatch):
    monkeypatch.setattr(pusher, 'get_audio_bytes_webhook_seconds', lambda uid: None)
    monkeypatch.setattr(pusher, 'is_audio_bytes_app_enabled', lambda uid: False)
    monkeypatch.setattr(pusher.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    uploaded = []

    def project(chunks, *args, **kwargs):
        uploaded.extend(chunks)
        return ['projected']

    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', project)
    monkeypatch.setattr(pusher_audio_projection.conversations_db, 'create_audio_files_from_chunks', lambda *a: [])
    payloads = [b'\x01\x00' * 160, b'\x02\x00' * 160]
    frames = [struct.pack('<I', 103) + b'conversation']
    frames.extend(struct.pack('<Id', 101, 1000 + i * 0.01) + pcm for i, pcm in enumerate(payloads))
    sock = Socket(frames)
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_timeline=2, audio_custody=1)
    # One window: both messages commit as one custody pair and project as one
    # contiguous span covering exactly their samples.
    assert [chunk['data'] for chunk in uploaded] == [b''.join(payloads)]
    assert [chunk['span']['samples'] for chunk in uploaded] == [320]
    assert len(sock.sent) == 2  # Timeline negotiation, then one window receipt.


@pytest.mark.asyncio
async def test_legacy_arrival_jitter_keeps_one_spanless_projection_and_exact_receipts(remote, monkeypatch):
    monkeypatch.setattr(pusher, 'get_audio_bytes_webhook_seconds', lambda uid: None)
    monkeypatch.setattr(pusher, 'is_audio_bytes_app_enabled', lambda uid: False)
    monkeypatch.setattr(pusher.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    uploaded = []

    def project(chunks, *args, **kwargs):
        uploaded.append(chunks)
        assert len(chunks) == 1 and 'span' not in chunks[0]
        blob = remote.blob('chunks/owner/conversation/1000.000.batch.bin')
        blob.data = chunks[0]['data']

    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', project)
    monkeypatch.setattr(pusher_audio_projection.conversations_db, 'create_audio_files_from_chunks', lambda *a: [])
    payloads = [struct.pack('<16000h', *[value] * 16000) for value in (1, 2, 3)]
    frames = [struct.pack('<I', 103) + b'conversation']
    frames += [struct.pack('<Id', 101, start) + pcm for start, pcm in zip((1000, 1001.02, 1002.01), payloads)]
    sock = Socket(frames)
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    assert len(uploaded) == 1 and uploaded[0] == [{'data': b''.join(payloads), 'timestamp': 1000}]
    receipts = [AudioReceipt(**json.loads(frame[4:])['receipt']) for frame in sock.sent]
    # One window receipt covers the accepted stream; jitter cannot split it.
    assert [read_pcm('owner', receipt) for receipt in receipts] == [b''.join(payloads)]
    assert all(remote.blob(receipt.path).metadata['clock_source'] == 'arrival_estimate' for receipt in receipts)
    # Estimated clocks never fabricate positioned raw fallback or duplicate
    # the legacy projection. Originals still recover by pinned receipts.
    assert not list_packs(remote, 'owner', 'conversation')
    chunks = storage.list_audio_chunks('owner', 'conversation')
    assert len(chunks) == 1 and chunks[0]['path'].startswith('chunks/')
    assert storage.download_audio_chunk_pcm('owner', chunks[0]['path']) == b''.join(payloads)


@pytest.mark.asyncio
async def test_pusher_upload_failure_never_audio_acknowledges(remote, monkeypatch):
    monkeypatch.setattr(pusher, 'get_audio_bytes_webhook_seconds', lambda uid: None)
    monkeypatch.setattr(pusher, 'is_audio_bytes_app_enabled', lambda uid: False)
    monkeypatch.setattr(pusher.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    monkeypatch.setattr(pusher, 'commit_pcm_window', MagicMock(side_effect=OSError('archive unavailable')))
    sock = Socket([struct.pack('<I', 103) + b'conversation', struct.pack('<Id', 101, 1000) + b'\x01\x00'])
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    # The window's only boundary is shutdown; the tail commit fails there and
    # the producer still never sees an ack — and gets the 1011 replay signal.
    assert not sock.sent and sock.close_code == 1011


def _observe_custody_signals(monkeypatch):
    """Record the custody signals the socket router emits.

    ``backend/utils/other/audio_outbox.commit_pcm_window`` owns the failure
    counter for a dispatch fault it raised and records it before re-raising, so
    these spies must see no second failure for the same disposition.
    """
    failures, would_drops = [], []
    real_failure, real_would_drop = pusher.record_failure, pusher.record_would_drop

    def observe_failure(stage, reason='other'):
        failures.append((stage, reason))
        real_failure(stage, reason)

    def observe_would_drop(stage):
        would_drops.append(stage)
        real_would_drop(stage)

    monkeypatch.setattr(pusher, 'record_failure', observe_failure)
    monkeypatch.setattr(pusher, 'record_would_drop', observe_would_drop)
    return {'failures': failures, 'would_drops': would_drops}


def _dispositions(caplog):
    """Terminal dispositions recorded for this socket, in emission order."""
    return [
        record.getMessage().split('disposition=')[1].split()[0]
        for record in caplog.records
        if 'event=durable_custody_commit_disposition' in record.getMessage()
    ]


def _error_tracebacks(caplog):
    """Pusher ERROR records carrying a traceback (Error Reporting events)."""
    return [
        record
        for record in caplog.records
        if record.name == 'routers.pusher' and record.levelno >= logging.ERROR and record.exc_info
    ]


@pytest.mark.asyncio
async def test_one_failed_durable_commit_settles_once_and_the_tail_never_raises(inline_session, monkeypatch, caplog):
    """A live dispatch failure closes the fence once.

    The shutdown tail must observe that disposition instead of rerunning the
    unknown storage operation or raising a second, unhandled error (SCA-2668).
    """
    client, path, barrier, projected = inline_session
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_CHUNK_DURATION', 0)
    attempts = []

    def fail(*args, **kwargs):
        attempts.append('commit')
        raise OSError('synthetic dispatch failure')

    monkeypatch.setattr(pusher, 'commit_pcm_window', MagicMock(side_effect=fail))
    signals = _observe_custody_signals(monkeypatch)
    with caplog.at_level(logging.WARNING, logger='routers.pusher'):
        sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160, b'\x02\x00' * 160]))
        await asyncio.wait_for(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1), 5)
    # The failing live dispatch is the only storage attempt: the teardown tail
    # never reruns the unknown operation and never raises again.
    assert attempts == ['commit']
    assert len(sock.frames) == 1, 'the socket fails closed on the first unknown outcome'
    assert not sock.sent and not projected
    assert sock.close_code == 1011
    assert signals['failures'] == [], 'the settlement never owns the dispatch failure counter'
    assert signals['would_drops'] == ['commit'], 'one disposition, one pre-durability loss signal'
    assert _dispositions(caplog) == ['unresolved']
    assert not _error_tracebacks(caplog), 'later tails must not log an unhandled exception record'
    assert 'conversation' in barrier.failed_recordings
    assert client.rows[path]['record_upload_sessions'], 'the producer token stays held for WAL replay'
    assert not client.rows[path]['record_audio_closed']


@pytest.mark.asyncio
async def test_cancelled_durable_commit_settles_once_and_the_tail_never_reruns(inline_session, monkeypatch, caplog):
    """A cancelled dispatch has an unknown outcome: fence it once, then stop."""
    client, path, barrier, projected = inline_session
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_CHUNK_DURATION', 0)
    started = asyncio.Event()
    calls = []
    receive_tasks = []
    create = pusher.create_named_task

    def creating(*args, **kwargs):
        task = create(*args, **kwargs)
        if kwargs.get('name', '').endswith(':receive'):
            receive_tasks.append(task)
        return task

    async def cancelled_dispatch(**kwargs):
        calls.append(kwargs['tail'])
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(pusher, '_commit_durable_audio_window', cancelled_dispatch)
    monkeypatch.setattr(pusher, 'create_named_task', creating)
    signals = _observe_custody_signals(monkeypatch)
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160, b'\x02\x00' * 160]))
    with caplog.at_level(logging.WARNING, logger='routers.pusher'):
        handler = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
        await asyncio.wait_for(started.wait(), 5)
        receive_tasks[0].cancel()  # Pod shutdown cancels the in-flight dispatch.
        await asyncio.wait_for(handler, 5)
    assert calls == [False], 'the teardown tail never starts a second dispatch'
    assert not sock.sent and not projected
    assert sock.close_code == 1000
    assert signals['failures'] == [], 'a cancelled dispatch is a disposition, not a second failure'
    assert signals['would_drops'] == ['commit']
    assert _dispositions(caplog) == ['unresolved']
    assert not _error_tracebacks(caplog)
    assert 'conversation' in barrier.failed_recordings
    assert client.rows[path]['record_upload_sessions']
    assert not client.rows[path]['record_audio_closed']


@pytest.mark.asyncio
async def test_refused_durable_tail_retains_the_fence_without_raising(inline_session, monkeypatch, caplog):
    """A refusal is a known non-commit: retain the window, never raise."""
    client, path, barrier, projected = inline_session
    tails = []

    async def refuse(**kwargs):
        tails.append(kwargs['tail'])
        return None

    monkeypatch.setattr(pusher, '_commit_durable_audio_window', refuse)
    signals = _observe_custody_signals(monkeypatch)
    with caplog.at_level(logging.WARNING, logger='routers.pusher'):
        sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
        await asyncio.wait_for(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1), 5)
    assert tails == [True], 'only the shutdown boundary was reached'
    assert not sock.sent and not projected
    assert sock.close_code == 1000, 'a refusal selects no error close'
    assert signals['failures'] == [] and signals['would_drops'] == []
    assert _dispositions(caplog) == []
    assert not _error_tracebacks(caplog)
    assert 'conversation' in barrier.failed_recordings
    assert client.rows[path]['record_upload_sessions']
    assert not client.rows[path]['record_audio_closed']


@pytest.mark.asyncio
async def test_normal_durable_tail_commits_once_without_a_disposition(inline_session, monkeypatch, caplog):
    """The healthy path is unchanged: one tail commit, one receipt, no record."""
    client, path, barrier, projected = inline_session
    tails = []
    real = pusher._commit_durable_audio_window

    async def observe(**kwargs):
        tails.append(kwargs['tail'])
        return await real(**kwargs)

    monkeypatch.setattr(pusher, '_commit_durable_audio_window', observe)
    signals = _observe_custody_signals(monkeypatch)
    pcm = b'\x01\x00' * 160
    with caplog.at_level(logging.WARNING, logger='routers.pusher'):
        sock = Socket(_audio_frames('conversation', [pcm]))
        await asyncio.wait_for(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1), 5)
    assert tails == [True]
    assert [read_pcm('owner', receipt) for receipt in _sent_receipts(sock)] == [pcm]
    assert client.rows[path]['record_audio_closed'] is True
    assert signals['failures'] == [] and signals['would_drops'] == []
    assert _dispositions(caplog) == []
    assert 'conversation' not in barrier.failed_recordings
    assert not _error_tracebacks(caplog)


def _custody_counter_value(stage):
    return audio_outbox_metrics.CUSTODY_FAILURES.labels(stage=stage, reason='other')._value.get()


def _would_drop_value(stage):
    return audio_outbox_metrics.WOULD_DROP.labels(stage=stage)._value.get()


@pytest.mark.asyncio
@pytest.mark.parametrize('live_flush', [True, False], ids=['live', 'tail'])
async def test_real_storage_failure_counts_one_commit_failure_and_settles_once(
    inline_session, monkeypatch, caplog, live_flush
):
    """A real helper failure owns the counter once; the settlement never doubles it.

    Review F1: ``commit_pcm_window`` already records stage="commit" before
    re-raising, so the socket settlement must add only the pre-durability loss
    signal. This drives the real helper instead of replacing it.
    """
    client, path, barrier, projected = inline_session
    if live_flush:
        monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_CHUNK_DURATION', 0)
    real_archive = storage.archive_capture_bytes
    manifest_attempts = []

    def fail_manifest(uid, payload, prefix, *args, **kwargs):
        if prefix == 'audio-outbox':
            manifest_attempts.append(prefix)
            raise OSError('manifest unavailable')
        return real_archive(uid, payload, prefix, *args, **kwargs)

    monkeypatch.setattr(storage, 'archive_capture_bytes', fail_manifest)
    stage = 'commit' if live_flush else 'window_tail'
    before_commit = _custody_counter_value('commit')
    before_tail = _custody_counter_value('window_tail')
    before_loss = _would_drop_value(stage)
    signals = _observe_custody_signals(monkeypatch)
    with caplog.at_level(logging.WARNING, logger='routers.pusher'):
        sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160, b'\x02\x00' * 160]))
        await asyncio.wait_for(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1), 5)
    assert manifest_attempts == ['audio-outbox'], 'the unknown storage operation is never retried'
    assert _custody_counter_value('commit') == before_commit + 1, 'one failed commit is one failure record'
    assert _custody_counter_value('window_tail') == before_tail, 'the tail adds no second failure series'
    assert _would_drop_value(stage) == before_loss + 1
    assert signals['failures'] == [], 'failure-counter ownership stays with the storage helper'
    assert signals['would_drops'] == [stage]
    assert _dispositions(caplog) == ['unresolved']
    assert not _error_tracebacks(caplog)
    assert not sock.sent and not projected
    assert sock.close_code == 1011
    assert 'conversation' in barrier.failed_recordings
    assert client.rows[path]['record_upload_sessions']
    assert not client.rows[path]['record_audio_closed']


@pytest.mark.parametrize('stage', ['raw-live', 'audio-outbox'])
def test_deletion_during_upload_removes_the_new_generation_before_receipt(remote, monkeypatch, stage):
    deleted = False
    real_upload = Blob.upload_from_string

    def upload(blob, data, **kwargs):
        nonlocal deleted
        if blob.name.startswith(stage + '/'):
            deleted = True
            # Privacy purge sees only objects committed before this upload.
            for existing in remote.blobs.values():
                existing.data = None
        real_upload(blob, data, **kwargs)

    monkeypatch.setattr(Blob, 'upload_from_string', upload)
    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda *a: deleted)
    with pytest.raises(storage.audio_packs.CaptureDeleted):
        commit_pcm('owner', b'\x01\x00' * 160, 'conversation', 1000, 16000, 'root', 0)
    assert not any(blob.data is not None for blob in remote.blobs.values())


@pytest.mark.asyncio
async def test_outbox_is_the_sole_custody_kill_and_legacy_live_applies_after_rollback(remote, monkeypatch):
    monkeypatch.setenv('AUDIO_ARCHIVE_LIVE_ENABLED', 'false')
    monkeypatch.delenv('AUDIO_DURABLE_OUTBOX_ENABLED', raising=False)
    durable = LiveAudioArchive(host())
    await durable.append(b'\x01\x00', 'conversation', 1000, 1)
    await durable.close()
    assert durable.host.events
    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', 'false')
    legacy = LiveAudioArchive(host())
    await legacy.append(b'\x02\x00', 'conversation', 1000, 1)
    await legacy.close()
    assert not legacy.packs and not legacy.host.events


@pytest.mark.asyncio
async def test_v2_projection_trims_replays_and_custody_windows_hold_the_accepted_stream(remote, monkeypatch):
    monkeypatch.setattr(pusher, 'get_audio_bytes_webhook_seconds', lambda uid: None)
    monkeypatch.setattr(pusher, 'is_audio_bytes_app_enabled', lambda uid: False)
    monkeypatch.setattr(pusher.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    projected = []
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', lambda chunks, *a, **kw: projected.extend(chunks))
    monkeypatch.setattr(pusher_audio_projection.conversations_db, 'create_audio_files_from_chunks', lambda *a: [])
    first = b'\x01\x00' * 16000
    replay = b'\x09\x00' * 8000 + b'\x02\x00' * 8000
    frames = [struct.pack('<I', 103) + b'conversation']
    frames += [
        struct.pack('<Id', 101, start) + data for start, data in ((1000, first), (1000.5, replay), (1000, first))
    ]
    sock = Socket(frames)
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_timeline=2, audio_custody=1)
    # The conflicting replay overlap is trimmed before acceptance, and the
    # window commits exactly the accepted stream: first, then the replay's
    # verified-new tail; the exact duplicate replays nothing. Projection and
    # custody therefore carry identical bytes from one window receipt.
    assert [chunk['data'] for chunk in projected] == [first + replay[16000:]]
    assert [chunk['timestamp'] for chunk in projected] == [1000]
    receipts = [
        AudioReceipt(**json.loads(frame[4:])['receipt'])
        for frame in sock.sent
        if struct.unpack('<I', frame[:4])[0] == 203
    ]
    assert [read_pcm('owner', receipt) for receipt in receipts] == [first + replay[16000:]]


def _legacy_chunk(remote, start, pcm, name=None, *, is_batch=True):
    extension = 'batch.bin' if is_batch else 'bin'
    blob = remote.blob(f'chunks/owner/conversation/{name or f"{start:.3f}"}.{extension}')
    blob.metadata = {
        **span_blob_metadata({'start': start, 'samples': len(pcm) // 2, 'sample_rate': 16000}),
        'pcm_sha256': hashlib.sha256(pcm).hexdigest(),
    }
    blob.upload_from_string(pcm, if_generation_match=0)


# Sixty real immutable packs plus full-minute readback is a stress proof; the
# surrounding small-pack tests keep the same custody boundaries in fast CI.
@pytest.mark.slow
def test_sixty_custody_packs_and_projected_minute_publish_one_audio_file(remote):
    pcm = b'\x01\x00' * 16000
    for sequence in range(60):
        commit_pcm('owner', pcm, 'conversation', 1000 + sequence, 16000, 'root', sequence)
    _legacy_chunk(remote, 1000, pcm * 60, '1000.000-1059.000')
    chunks = storage.list_audio_chunks('owner', 'conversation')
    assert len(chunks) == 1 and chunks[0]['span']['samples'] == 60 * 16000
    files = pusher_audio_projection.conversations_db.create_audio_files_from_chunks('owner', 'conversation')
    assert len(files) == 1 and files[0].duration == 60
    assert storage.download_audio_chunks_and_merge('owner', 'conversation', [1000]) == pcm * 60


def test_partial_raw_overlap_serves_only_uncovered_bytes_and_keeps_legacy_identity(remote):
    parts = [bytes([value, 0]) * 16000 for value in (1, 2, 3)]
    commit_pcm('owner', b''.join(parts), 'conversation', 1000, 16000, 'root', 0)
    accepted_middle = b'\x09\x00' * 16000
    _legacy_chunk(remote, 1001, accepted_middle)
    chunks = storage.list_audio_chunks('owner', 'conversation')
    assert [chunk['timestamp'] for chunk in chunks] == [1000, 1001, 1002]
    files = pusher_audio_projection.conversations_db.create_audio_files_from_chunks('owner', 'conversation')
    assert len(files) == 1 and files[0].duration == 3
    expected = parts[0] + accepted_middle + parts[2]
    assert storage.download_audio_chunks_and_merge('owner', 'conversation', [1000, 1001, 1002]) == expected
    decoded = iter_audio_chunk_pcm('owner', 'conversation', lambda *a: True)
    assert b''.join(pcm for _, pcm in decoded) == expected


@pytest.mark.parametrize('is_batch', [False, True])
def test_submillisecond_raw_fragments_cannot_replace_rounded_legacy_audio(remote, is_batch):
    prefix, original_middle, suffix = b'\x01\x00' * 4, b'\x02\x00' * 16000, b'\x03\x00' * 4
    receipt = commit_pcm('owner', prefix + original_middle + suffix, 'conversation', 1000, 16000, 'root', 0)
    accepted_middle = b'\x09\x00' * 16000
    _legacy_chunk(remote, 1000.00025, accepted_middle, is_batch=is_batch)
    chunks = storage.list_audio_chunks('owner', 'conversation')
    expected = prefix + accepted_middle + suffix
    timestamps = [chunk['timestamp'] for chunk in chunks]

    def same_pcm(actual, wanted):
        assert len(actual) == len(wanted)
        assert hashlib.sha256(actual).digest() == hashlib.sha256(wanted).digest()

    same_pcm(storage.download_audio_chunks_and_merge('owner', 'conversation', timestamps), expected)
    assert timestamps == pytest.approx([1000, 1000.00025, 1001.00025])
    loader = lambda path: storage.download_audio_chunk_pcm('owner', path)
    same_pcm(
        storage.download_audio_chunks_and_merge(
            'owner', 'conversation', timestamps, listed_chunks=chunks, chunk_loader=loader
        ),
        expected,
    )
    same_pcm(b''.join(pcm for _, pcm in iter_audio_chunk_pcm('owner', 'conversation', lambda *a: True)), expected)
    # Previously persisted AudioFiles can still request the millisecond key.
    same_pcm(storage.download_audio_chunks_and_merge('owner', 'conversation', [1000]), accepted_middle)
    assert read_pcm('owner', receipt) == prefix + original_middle + suffix


@pytest.mark.parametrize('is_batch', [False, True])
@pytest.mark.parametrize('raw_start', [1000, 999.99975])
def test_persisted_fingerprinted_audio_file_survives_precise_source_aliases(remote, monkeypatch, is_batch, raw_start):
    from copy import deepcopy
    from utils.other.playback_identity import source_fingerprint, validate_sources, retain_aliases
    from utils.other.raw_audio_read import invalidate_pack_index
    from utils.sync import playback

    accepted = b'\x09\x00' * 16000
    _legacy_chunk(remote, 1000.00025, accepted, is_batch=is_batch)
    invalidate_pack_index(remote, 'owner', 'conversation')
    # Explicitly construct the historical filename-clock stamp. New identity
    # listings stay on the sample clock even before any raw fragment exists.
    legacy_sources = [
        {**chunk, 'timestamp': chunk.get('legacy_timestamp', chunk['timestamp'])}
        for chunk in storage.list_audio_chunks('owner', 'conversation', source_identity=True)
    ]
    old_file = pusher_audio_projection.conversations_db._finalize_audio_file_group(
        'owner', 'conversation', legacy_sources, []
    ).model_dump()
    assert old_file['chunk_timestamps'] == [1000] and old_file['source_fingerprint']
    count = round((1000.00025 - raw_start) * 16000)
    prefix = b'\x01\x00' * count
    commit_pcm('owner', prefix + b'\x02\x00' * 16000 + b'\x03\x00' * 4, 'conversation', raw_start, 16000, 'root', 0)
    chunks = storage.list_audio_chunks('owner', 'conversation', source_identity=True)
    validate_sources([old_file], chunks)

    class PcmExport:
        def __init__(self, data, **kwargs):
            self.data = data

        def export(self, stream, **kwargs):
            stream.write(self.data)

    # Exercise the actual artifact builder and both source guards; only the
    # final MP3 encoder is replaced with a PCM canary for exact-byte assertions.
    monkeypatch.setattr(playback, 'AudioSegment', PcmExport)
    monkeypatch.setattr(playback, 'list_audio_chunks', storage.list_audio_chunks)
    monkeypatch.setattr(playback, 'download_audio_chunks_and_merge', storage.download_audio_chunks_and_merge)
    built = playback.build_playback_artifact(
        'owner', 'conversation', old_file['chunk_timestamps'], source_fingerprint=old_file['source_fingerprint']
    )
    assert len(built) == len(accepted) and hashlib.sha256(built).digest() == hashlib.sha256(accepted).digest()
    built, _ = playback.build_conversation_playback_artifact(
        'owner', 'conversation', [old_file], 1000, strict_sources=True
    )
    assert len(built) == len(accepted) and hashlib.sha256(built).digest() == hashlib.sha256(accepted).digest()
    raw_prefix = next(chunk for chunk in chunks if chunk['timestamp'] == raw_start)
    built = playback.build_playback_artifact(
        'owner', 'conversation', [raw_start], source_fingerprint=source_fingerprint([raw_prefix])
    )
    assert built == prefix
    current = [
        item.model_dump()
        for item in pusher_audio_projection.conversations_db.create_audio_files_from_chunks('owner', 'conversation')
    ]
    assert old_file['id'] in retain_aliases(current, [old_file])[0]['legacy_ids']
    replaced = deepcopy(chunks)
    next(chunk for chunk in replaced if chunk['path'].startswith('chunks/'))['generation'] = 18
    with pytest.raises(RuntimeError, match='source manifest changed'):
        validate_sources([old_file], replaced)
    with pytest.raises(RuntimeError, match='source manifest changed'):
        validate_sources([old_file], [chunk for chunk in chunks if not chunk['path'].startswith('chunks/')])


def _window_harness(remote, monkeypatch, *, chunk_duration=60):
    """Common pusher-harness setup for window-commit tests."""
    monkeypatch.setattr(pusher, 'get_audio_bytes_webhook_seconds', lambda uid: None)
    monkeypatch.setattr(pusher, 'is_audio_bytes_app_enabled', lambda uid: False)
    monkeypatch.setattr(pusher.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', MagicMock(side_effect=OSError('projection unavailable')))
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_SYNC_PROCESS_INTERVAL', 0.001)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_CHUNK_DURATION', chunk_duration)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_BATCH_MAX_AGE', 0.001)


def _audio_frames(conversation, payloads, start=1000.0, step=0.01):
    frames = [struct.pack('<I', 103) + conversation.encode()]
    frames.extend(struct.pack('<Id', 101, start + index * step) + pcm for index, pcm in enumerate(payloads))
    return frames


def _sent_receipts(sock):
    return [AudioReceipt(**json.loads(frame[4:])['receipt']) for frame in sock.sent]


@pytest.fixture
def inline_session(remote, monkeypatch):
    registry = barrier_module._ProcessRecordTokens()
    monkeypatch.setattr(barrier_module, '_process_record_tokens', lambda: registry)
    _window_harness(remote, monkeypatch)
    client = StrictFirestore()
    path = ('users', 'owner', 'conversations', 'conversation')
    client.rows[path] = {'record_lane_owner': 'batch_live_v1'}
    monkeypatch.setattr(record_audio_db, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', seal_record_audio)
    monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', set_record_upload_pending)
    monkeypatch.setattr(record_audio_db, 'mark_record_upload_failed', mark_record_upload_failed)
    monkeypatch.setattr(pusher_audio_projection.conversations_db, 'create_audio_files_from_chunks', lambda *a: [])
    barrier = PusherRecordBarrier('owner')
    monkeypatch.setattr(pusher, 'PusherRecordBarrier', lambda _: barrier)
    projected = []
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', lambda *a, **kw: projected.append(a))
    return client, path, barrier, projected


@pytest.mark.asyncio
async def test_external_104_seals_a_durable_tail_after_finalization(inline_session, remote, monkeypatch):
    client, path, barrier, _ = inline_session
    finalizer = AsyncMock()
    monkeypatch.setattr(pusher, 'process_conversation_task', finalizer)
    offered_tail, completed, sealed, disconnect = (asyncio.Event() for _ in range(4))
    notice = struct.pack('<I', 104) + b'{"conversation_id":"conversation","finalization_route":"external"}'

    class HeldSocket(Socket):
        async def receive_bytes(self):
            if self.frames:
                return await super().receive_bytes()
            if not offered_tail.is_set():
                offered_tail.set()
                await completed.wait()
                return notice
            await disconnect.wait()
            raise WebSocketDisconnect(1000)

    sock = HeldSocket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    finish_recording = barrier.finish_recording

    async def finish(cid):
        assert completed.is_set()
        assert remote.list_blobs('raw-live/') and remote.list_blobs('audio-outbox/')
        assert len(_sent_receipts(sock)) == 1
        finished = await finish_recording(cid)
        if finished:
            sealed.set()
        return finished

    monkeypatch.setattr(barrier, 'finish_recording', finish)
    handler = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
    try:
        await asyncio.wait_for(offered_tail.wait(), 5)
        assert client.rows[path]['record_upload_sessions']
        assert not sock.sent and not remote.list_blobs('raw-live/')
        # Model backend-sync completing while this socket still owns its tail.
        client.rows[path]['status'] = 'completed'
        completed.set()
        await asyncio.wait_for(sealed.wait(), 5)
        assert client.rows[path]['record_audio_closed']
        assert client.rows[path]['record_upload_sessions'] == {}
        assert [struct.unpack('<I', frame[:4])[0] for frame in sock.sent] == [203]
        finalizer.assert_not_called()
    finally:
        completed.set()
        disconnect.set()
        await asyncio.wait_for(handler, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize('enabled', [None, 'false'])
async def test_inline_finish_waits_for_projection_and_kill_switch_keeps_background(
    inline_session, monkeypatch, enabled
):
    client, path, barrier, projected = inline_session
    if enabled is None:
        monkeypatch.delenv('RECORD_BARRIER_INLINE_FINISH', raising=False)
    else:
        monkeypatch.setenv('RECORD_BARRIER_INLINE_FINISH', enabled)
    finish_tasks = []
    original = barrier.finish_recording

    async def finish(cid):
        assert projected, 'metadata must follow the existing projection drain'
        finish_tasks.append(asyncio.current_task().get_name())
        return await original(cid)

    monkeypatch.setattr(barrier, 'finish_recording', finish)
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160] * 50))
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    assert finish_tasks == [f'ws:owner:{"receive" if enabled is None else "private_cloud"}']
    assert client.rows[path]['record_audio_closed'] is True
    assert client.rows[path]['record_upload_sessions'] == {}
    # Fifty frames share one producer begin; neither inline nor background
    # closure introduces frame-frequency Firestore reads. The fourth
    # transaction is the post-seal ledger write, not a per-frame read.
    assert len(client.transactions) == 4  # begin, token clear, seal, ledger


@pytest.mark.asyncio
async def test_failed_tail_never_runs_inline_or_background_finish(inline_session, monkeypatch):
    client, path, barrier, projected = inline_session
    finish = AsyncMock(wraps=barrier.finish_recording)
    monkeypatch.setattr(barrier, 'finish_recording', finish)
    monkeypatch.setattr(pusher, 'commit_pcm_window', MagicMock(side_effect=OSError('synthetic tail failure')))
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    finish.assert_not_awaited()
    assert client.rows[path]['record_upload_sessions']
    assert not client.rows[path].get('record_upload_failed')
    assert 'conversation' in barrier.failed_recordings
    assert client.rows[path]['record_audio_closed'] is False
    assert not projected and not sock.sent and sock.close_code == 1011


@pytest.mark.asyncio
async def test_shutdown_ack_departure_still_delivers_projection_and_finishes(inline_session, remote, monkeypatch):
    client, path, barrier, projected = inline_session
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    sock.send_bytes = AsyncMock(side_effect=WebSocketDisconnect(1006))
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    assert remote.list_blobs('raw-live/') and remote.list_blobs('audio-outbox/')
    assert not client.rows[path]['record_upload_sessions']
    assert not client.rows[path].get('record_upload_failed')
    assert not barrier.failed_recordings
    assert client.rows[path]['record_audio_closed'] is True
    assert projected and sock.close_code == 1006


@pytest.mark.asyncio
@pytest.mark.parametrize('committed_before_failure', [False, True])
async def test_later_socket_reclears_only_receipt_proven_shutdown_tail(
    inline_session, monkeypatch, committed_before_failure
):
    client, path, earlier, projected = inline_session
    monkeypatch.setattr(pusher, 'BG_DRAIN_TIMEOUT', 0.5)
    owners = []
    start = finish_module.start_background_task

    def track(coro, **kwargs):
        owner = start(coro, **kwargs)
        owners.append(owner)
        return owner

    monkeypatch.setattr(finish_module, 'start_background_task', track)
    real_commit = pusher.commit_pcm_window
    first = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    if committed_before_failure:
        first.send_bytes = AsyncMock(side_effect=WebSocketDisconnect(1006))
    else:
        monkeypatch.setattr(pusher, 'commit_pcm_window', MagicMock(side_effect=OSError('synthetic tail failure')))
    await pusher._websocket_util_trigger(first, 'owner', 16000, audio_custody=1)
    held = earlier.upload_sessions.get('conversation')
    if committed_before_failure:
        # ACK departure no longer strands an owned projection at shutdown.
        assert held is None and client.rows[path]['record_audio_closed']
        assert client.rows[path]['record_upload_sessions'] == {}
    else:
        assert held is not None
        assert set(client.rows[path]['record_upload_sessions']) == {held}
        assert not client.rows[path]['record_audio_closed']

    monkeypatch.setattr(pusher, 'commit_pcm_window', real_commit)
    later = PusherRecordBarrier('owner')
    monkeypatch.setattr(pusher, 'PusherRecordBarrier', lambda _: later)
    # This is new audio, not a replay of the held window. It can only release
    # the old producer if that exact tail already obtained an immutable receipt.
    second = Socket(_audio_frames('conversation', [b'\x02\x00' * 160], start=2000.0))
    try:
        await pusher._websocket_util_trigger(second, 'owner', 16000, audio_custody=1)
        assert projected
        assert client.rows[path]['record_audio_closed'] is committed_before_failure
        assert set(client.rows[path]['record_upload_sessions']) == (set() if committed_before_failure else {held})
        if not committed_before_failure:
            assert later.close_failures and later.close_retry_at
            assert len(owners) == 1 and not owners[0].done()
        else:
            assert not owners
    finally:
        for owner in owners:
            owner.cancel()
        await asyncio.gather(*owners, return_exceptions=True)


@pytest.mark.asyncio
async def test_projection_failure_while_inline_waits_keeps_token(inline_session, monkeypatch):
    client, path, barrier, projected = inline_session
    monkeypatch.setattr(
        pusher, 'upload_audio_chunks_batch', MagicMock(side_effect=OSError('synthetic projection failure'))
    )
    finish = AsyncMock(wraps=barrier.finish_recording)
    monkeypatch.setattr(barrier, 'finish_recording', finish)
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    finish.assert_not_awaited()
    assert client.rows[path]['record_upload_sessions']
    assert client.rows[path]['record_upload_failed'] is True
    assert client.rows[path]['record_audio_closed'] is False


@pytest.mark.asyncio
async def test_invalid_argument_projection_keeps_custody_and_allows_seal(inline_session, monkeypatch, caplog):
    monkeypatch.setenv('PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED', 'false')
    client, path, barrier, projected = inline_session
    fail = AsyncMock(wraps=barrier.fail_recording)
    monkeypatch.setattr(barrier, 'fail_recording', fail)
    audio_file = SimpleNamespace(model_dump=lambda: {'id': 'synthetic-audio'})
    monkeypatch.setattr(
        pusher_audio_projection.conversations_db, 'create_audio_files_from_chunks', lambda *a: [audio_file]
    )
    sensitive = 'A' * 28 + ' person@example.test conversations/private-conversation/jobs/private-job'
    rejection = InvalidArgument(sensitive, error_info=ErrorInfo(reason=sensitive))
    update = MagicMock(side_effect=rejection)
    monkeypatch.setattr(pusher_audio_projection.conversations_db, 'update_conversation', update)
    before = audio_outbox_metrics.CUSTODY_FAILURES.labels(stage='projection', reason='invalid_argument')._value.get()
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    with caplog.at_level(logging.INFO, logger='routers.pusher'):
        await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    fail.assert_not_awaited()
    assert not barrier.failed_recordings and not barrier.record_upload_failed
    assert not client.rows[path].get('record_upload_failed')
    assert client.rows[path]['record_audio_closed'] is True
    assert update.call_count == 1, 'deterministic rejection drops refs without retry'
    assert (
        audio_outbox_metrics.CUSTODY_FAILURES.labels(stage='projection', reason='invalid_argument')._value.get()
        == before + 1
    )
    messages = [record.getMessage() for record in caplog.records]
    assert any('grpc_code=INVALID_ARGUMENT' in message for message in messages)
    assert 'Durable audio projection rejected; archive receipt retained' in messages
    assert all(
        sensitive not in message and 'person@example.test' not in message and 'private-conversation' not in message
        for message in messages
    )
    assert _sent_receipts(sock) and projected


def test_projection_grpc_code_never_serializes_untrusted_reason_or_code():
    rejection = InvalidArgument('secret message', error_info=ErrorInfo(reason='A' * 28))
    assert pusher._projection_grpc_code(rejection) == 'INVALID_ARGUMENT'
    rejection.grpc_status_code = 'person@example.test/private-job'
    assert pusher._projection_grpc_code(rejection) == 'UNKNOWN'
    assert pusher._projection_grpc_code(ValueError('private/path')) == 'UNKNOWN'


@pytest.mark.asyncio
async def test_inline_projection_timeout_keeps_background_close(inline_session, monkeypatch):
    client, path, barrier, projected = inline_session
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    timed_out = asyncio.Event()
    timeouts = []
    real_timeout = asyncio.timeout
    real_info = pusher.logger.info
    finish_tasks = []
    original = barrier.finish_recording

    def capture_timeout(delay):
        timeout = real_timeout(delay)
        timeouts.append(timeout)
        return timeout

    def expire_budget():
        # The blocked projection expires its own handler budget explicitly;
        # healthy CI work never races a tiny real-clock deadline.
        timeouts[-1].reschedule(loop.time() - 1)

    def info(message, *args, **kwargs):
        if message == 'event=record_inline_finish outcome=timeout':
            timed_out.set()
        real_info(message, *args, **kwargs)

    def project(*args, **kwargs):
        loop.call_soon_threadsafe(entered.set)
        loop.call_soon_threadsafe(expire_budget)
        assert release.wait(5)
        projected.append(args)

    async def finish(cid):
        assert projected
        finish_tasks.append(asyncio.current_task().get_name())
        return await original(cid)

    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', project)
    monkeypatch.setattr(pusher.asyncio, 'timeout', capture_timeout)
    monkeypatch.setattr(pusher.logger, 'info', info)
    monkeypatch.setattr(barrier, 'finish_recording', finish)
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    task = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        await asyncio.wait_for(timed_out.wait(), 5)
        assert client.rows[path]['record_upload_sessions']
        assert not finish_tasks
    finally:
        release.set()
        await asyncio.wait_for(task, 5)
    assert finish_tasks == ['ws:owner:private_cloud']
    assert client.rows[path]['record_audio_closed'] is True


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome', ['success', 'failure', 'shutdown'])
async def test_closed_socket_retains_real_drain_past_both_deadlines(inline_session, monkeypatch, outcome):
    client, path, barrier, projected = inline_session
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    owners = []
    start = finish_module.start_background_task

    def track(coro, **kwargs):
        owner = start(coro, **kwargs)
        owners.append(owner)
        return owner

    def project(*args, **kwargs):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(10)
        if outcome == 'failure':
            raise OSError('synthetic projection failure')
        projected.append(args)

    monkeypatch.setattr(finish_module, 'start_background_task', track)
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', project)
    monkeypatch.setattr(pusher, 'RECORD_INLINE_FINISH_TIMEOUT', 0.5)
    monkeypatch.setattr(pusher, 'BG_DRAIN_TIMEOUT', 0.5)
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    handler = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        await asyncio.wait_for(handler, 5)
        assert sock.client_state == WebSocketState.DISCONNECTED
        assert len(owners) == 1 and finish_module._closed_record_drains
        assert client.rows[path]['record_upload_sessions']
        assert not client.rows[path]['record_audio_closed']
        if outcome == 'shutdown':
            # Pusher lifespan cancels tracked owners on SIGTERM. Cancellation
            # cannot certify an executor operation that may still be running.
            owners[0].cancel()
        else:
            release.set()
        await asyncio.gather(*owners, return_exceptions=True)
        assert not finish_module._closed_record_drains
        if outcome == 'success':
            assert projected and client.rows[path]['record_audio_closed']
            assert client.rows[path]['record_upload_sessions'] == {}
        else:
            assert client.rows[path]['record_upload_sessions']
            assert not client.rows[path]['record_audio_closed']
    finally:
        release.set()
        await asyncio.wait_for(handler, 5)
        for owner in owners:
            if not owner.done():
                owner.cancel()
        await asyncio.gather(*owners, return_exceptions=True)


@pytest.mark.asyncio
async def test_later_recording_does_not_starve_earlier_close(inline_session, monkeypatch):
    client, path, barrier, projected = inline_session
    later_path = (*path[:-1], 'later')
    client.rows[later_path] = {'record_lane_owner': 'batch_live_v1'}
    first_upload = asyncio.Event()
    later_queued = threading.Event()
    first_finished = asyncio.Event()
    first_finished_thread = threading.Event()
    loop = asyncio.get_running_loop()
    real_finish = barrier.finish_recording

    async def finish(cid):
        result = await real_finish(cid)
        if cid == 'conversation':
            assert client.rows[path]['record_audio_closed']
            first_finished.set()
            first_finished_thread.set()
        return result

    def project(*args, **kwargs):
        if args[2] == 'conversation':
            loop.call_soon_threadsafe(first_upload.set)
            assert later_queued.wait(5)
        else:
            assert first_finished_thread.wait(5), 'later projection must not gate the earlier close'
        projected.append(args)

    class OpenSocket(Socket):
        async def receive_bytes(self):
            if len(self.frames) == 2:
                await asyncio.wait_for(first_upload.wait(), 5)
            if not self.frames:
                later_queued.set()
                # Keep the socket open while the earlier recording closes.
                await asyncio.wait_for(first_finished.wait(), 5)
            return await super().receive_bytes()

    monkeypatch.setattr(barrier, 'finish_recording', finish)
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', project)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_CHUNK_DURATION', 0)
    frames = _audio_frames('conversation', [b'\x01\x00' * 160]) + _audio_frames('later', [b'\x02\x00' * 160])
    sock = OpenSocket(frames)
    await asyncio.wait_for(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1), 10)
    assert first_finished.is_set()
    assert client.rows[path]['record_upload_sessions'] == {}
    assert client.rows[later_path]['record_audio_closed']
    assert not barrier.failed_recordings


@pytest.mark.asyncio
@pytest.mark.parametrize('stage', ['clear', 'seal'])
async def test_durable_metadata_close_retries_beyond_legacy_budget(inline_session, monkeypatch, stage):
    client, path, barrier, _ = inline_session
    monkeypatch.setattr(barrier_module, 'CLOSE_RETRY_MAX_SECONDS', 0.01)
    original = record_audio_db.set_record_upload_pending
    calls = []

    def pending(uid, cid, token, active, **kwargs):
        if not active and stage == 'clear':
            calls.append(active)
            if len(calls) <= barrier_module.CLOSE_RETRY_BUDGET + 1:
                raise OSError('synthetic metadata outage')
        return original(uid, cid, token, active, **kwargs)

    monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', pending)
    if stage == 'seal':
        original_seal = record_audio_db.seal_record_audio

        def seal(*args, **kwargs):
            calls.append(False)
            if len(calls) <= barrier_module.CLOSE_RETRY_BUDGET + 1:
                raise OSError('synthetic metadata outage')
            return original_seal(*args, **kwargs)

        monkeypatch.setattr(record_audio_db, 'seal_record_audio', seal)
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    await asyncio.wait_for(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1), 5)
    assert len(calls) == barrier_module.CLOSE_RETRY_BUDGET + 2
    assert client.rows[path]['record_upload_sessions'] == {}
    assert client.rows[path]['record_audio_closed']


@pytest.mark.asyncio
@pytest.mark.parametrize('jitter_fraction', [0.0, 1.0])
@pytest.mark.parametrize('stage', ['clear', 'seal'])
async def test_durable_close_backoff_uses_real_barrier(inline_session, monkeypatch, jitter_fraction, stage):
    client, path, barrier, _ = inline_session
    await barrier.begin_recording('conversation')
    barrier.keep_close_pending = True
    clock = [100.0]
    monkeypatch.setattr(barrier_module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(barrier_module.random, 'uniform', lambda low, high: low + (high - low) * jitter_fraction)
    target = 'set_record_upload_pending' if stage == 'clear' else 'seal_record_audio'
    original = getattr(record_audio_db, target)
    failing = MagicMock(side_effect=OSError('synthetic metadata outage'))
    monkeypatch.setattr(record_audio_db, target, failing)
    for attempt in range(1, 11):
        assert not await barrier.finish_recording('conversation')
        assert failing.call_count == attempt
        if stage == 'clear':
            assert client.rows[path]['record_upload_sessions'], 'failed clears must keep the producer fence'
        assert not client.rows[path].get('record_audio_closed')
        ceiling = min(2.0**attempt, 60.0)
        delay = ceiling / 2 + ceiling / 2 * jitter_fraction
        assert barrier.close_retry_at['conversation'] == clock[0] + delay
        clock[0] += delay - 0.01
        for _ in range(10):
            assert not await barrier.finish_recording('conversation')
        assert failing.call_count == attempt, 'worker ticks must not dispatch before the deadline'
        clock[0] += 0.01
    monkeypatch.setattr(record_audio_db, target, original)
    assert await barrier.finish_recording('conversation')
    assert client.rows[path]['record_audio_closed']
    assert client.rows[path]['record_upload_sessions'] == {}
    assert barrier.close_failures == barrier.close_retry_at == {}


@pytest.mark.asyncio
async def test_durable_close_retry_capacity_survives_caller_cancellation(inline_session, monkeypatch):
    client, path, _, _ = inline_session
    count = barrier_module.CLOSE_RETRY_MAX_IN_FLIGHT
    slots = threading.BoundedSemaphore(count)
    monkeypatch.setattr(barrier_module, '_close_retry_slots', slots)
    barriers = [PusherRecordBarrier('owner') for _ in range(count + 1)]
    for barrier in barriers:
        await barrier.begin_recording('conversation')
        barrier.keep_close_pending = True
    original = record_audio_db.set_record_upload_pending
    monkeypatch.setattr(
        record_audio_db, 'set_record_upload_pending', MagicMock(side_effect=OSError('synthetic metadata outage'))
    )
    for barrier in barriers:
        assert not await barrier.finish_recording('conversation')
    clock = [1000.0]
    monkeypatch.setattr(barrier_module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    for barrier in barriers:
        barrier.close_retry_at['conversation'] = clock[0]
    entered = asyncio.Event()
    finished = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    calls = []
    completions = []

    def pending(*args, **kwargs):
        calls.append(True)
        if len(calls) == count:
            loop.call_soon_threadsafe(entered.set)
        assert release.wait(10)
        try:
            return original(*args, **kwargs)
        finally:
            completions.append(True)
            if len(completions) == count:
                loop.call_soon_threadsafe(finished.set)

    monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', pending)
    tasks = [asyncio.create_task(barrier.finish_recording('conversation')) for barrier in barriers[:-1]]
    try:
        await asyncio.wait_for(entered.wait(), 5)
        assert not await barriers[-1].finish_recording('conversation')
        assert len(calls) == count
        tasks[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await tasks[0]
        clock[0] += 60
        assert not await barriers[-1].finish_recording('conversation')
        assert len(calls) == count, 'cancelled caller must not free a running retry slot'
        assert client.rows[path]['record_upload_sessions']
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.wait_for(finished.wait(), 5)
    clock[0] += 60
    assert await barriers[-1].finish_recording('conversation')
    assert client.rows[path]['record_audio_closed']


@pytest.mark.asyncio
async def test_failed_projection_retires_close_retry_entries_before_next_close(inline_session, monkeypatch):
    client, path, barrier, _ = inline_session
    barrier.keep_close_pending = True
    monkeypatch.setattr(barrier_module, 'CLOSE_RETRY_MAX_SECONDS', 0.01)
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', MagicMock(side_effect=OSError('metadata unavailable')))
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', MagicMock(side_effect=OSError('projection unavailable')))
    monkeypatch.setattr(pusher, 'PROJECTION_RETRY_BUDGET', 0)
    # Two real drains prove removal and repeated reuse. Seed the remaining
    # failed-recording capacity below instead of booting the same socket 128
    # times; every removal assertion remains, and the next test separately
    # verifies the 129-entry close-failure map boundary.
    for index in range(2):
        cid = f'synthetic-{index}'
        row = (*path[:-1], cid)
        client.rows[row] = {'record_lane_owner': 'batch_live_v1'}
        assert not await barrier.finish_recording(cid)
        assert cid in barrier.close_failures
        sock = Socket(_audio_frames(cid, [b'\x01\x00' * 160]))
        await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
        assert cid in barrier.failed_recordings
        assert client.rows[row]['record_upload_sessions'], 'failed projection retains its durable fence'
        assert not barrier.close_failures and not barrier.close_retry_at
    barrier.failed_recordings.update(f'synthetic-{index}' for index in range(128))
    assert len(barrier.failed_recordings) == 128
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', seal_record_audio)
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', lambda *a, **kw: None)
    original = record_audio_db.set_record_upload_pending
    clear_calls = []

    def clear(*args, **kwargs):
        if not args[3]:
            clear_calls.append(True)
            if len(clear_calls) == 1:
                raise OSError('metadata unavailable')
        return original(*args, **kwargs)

    monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', clear)
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    await asyncio.wait_for(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1), 5)
    assert len(clear_calls) == 2
    assert client.rows[path]['record_upload_sessions'] == {}
    assert client.rows[path]['record_audio_closed']
    assert not barrier.close_failures and not barrier.close_retry_at


def test_durable_failure_map_capacity_never_retires_a_close():
    barrier = PusherRecordBarrier('owner')
    barrier.keep_close_pending = True
    for index in range(129):
        assert not barrier._close_failed(f'synthetic-{index}', 'finish')
    assert len(barrier.close_failures) == len(barrier.close_retry_at) == 129


@pytest.mark.asyncio
async def test_four_unknown_metadata_calls_allow_fifth_and_safe_late_success(inline_session, monkeypatch):
    client, path, _, _ = inline_session
    count = barrier_module.CLOSE_RETRY_MAX_IN_FLIGHT
    monkeypatch.setattr(barrier_module, '_close_retry_slots', threading.BoundedSemaphore(count))
    monkeypatch.setattr(barrier_module, '_close_outstanding_slots', threading.BoundedSemaphore(12))
    monkeypatch.setattr(barrier_module, 'CLOSE_METADATA_DEADLINE_SECONDS', 0.5)
    barriers = [PusherRecordBarrier('owner') for _ in range(count + 1)]
    for barrier in barriers:
        await barrier.begin_recording('conversation')
        barrier.keep_close_pending = True
    original = record_audio_db.set_record_upload_pending
    stalled = []

    def submit(fn):
        future = Future()
        future.set_running_or_notify_cancel()
        if len(stalled) < count:
            stalled.append((future, fn))
        else:
            future.set_result(fn())
        return future

    monkeypatch.setattr(barrier_module, 'record_barrier_executor', SimpleNamespace(submit=submit))
    before = barrier_module._CLOSE_DEADLINE_COUNTER._value.get()
    results = await asyncio.gather(*(barrier.finish_recording('conversation') for barrier in barriers[:-1]))
    assert results == [False] * count
    assert all(not future.done() for future, _ in stalled)
    assert barrier_module._CLOSE_DEADLINE_COUNTER._value.get() == before + count
    assert len(client.rows[path]['record_upload_sessions']) == count + 1
    assert await barriers[-1].finish_recording('conversation'), 'fifth close must run before any stalled call settles'
    # The four earlier drains already supplied durable proof, so the later
    # producer may also recover their exact ready tokens through the registry.
    assert client.rows[path]['record_upload_sessions'] == {}
    assert client.rows[path]['record_audio_closed']
    # Retry clears the identical tokens. A late success repeats only that
    # removal, never another producer's token or an audio commit.
    for barrier in barriers[:-1]:
        barrier.close_retry_at.clear()
        assert await barrier.finish_recording('conversation')
    original('owner', 'conversation', 'synthetic-new-producer', True)
    for future, fn in stalled:
        future.set_result(fn())
    await asyncio.sleep(0)
    assert not client.rows[path]['record_audio_closed']
    assert set(client.rows[path]['record_upload_sessions']) == {'synthetic-new-producer'}
    original('owner', 'conversation', 'synthetic-new-producer', False)
    assert seal_record_audio('owner', 'conversation') is None


@pytest.mark.asyncio
async def test_abandoned_metadata_calls_are_bounded_and_capacity_recovers(inline_session, monkeypatch):
    _, _, barrier, _ = inline_session
    gauge_before = barrier_module.RECORD_CLOSE_ABANDONED_OUTSTANDING._value.get()
    refusals_before = barrier_module.RECORD_CLOSE_OUTSTANDING_REFUSALS._value.get()
    barrier.keep_close_pending = True
    active = barrier_module.CLOSE_RETRY_MAX_IN_FLIGHT
    outstanding = barrier_module.CLOSE_METADATA_MAX_OUTSTANDING
    slots = threading.BoundedSemaphore(active)
    outstanding_slots = threading.BoundedSemaphore(outstanding)
    monkeypatch.setattr(barrier_module, '_close_retry_slots', slots)
    monkeypatch.setattr(barrier_module, '_close_outstanding_slots', outstanding_slots)
    monkeypatch.setattr(barrier_module, 'CLOSE_METADATA_DEADLINE_SECONDS', 0.5)
    futures = []

    def submit(fn):
        future = Future()
        future.set_running_or_notify_cancel()
        futures.append(future)
        return future

    monkeypatch.setattr(barrier_module, 'record_barrier_executor', SimpleNamespace(submit=submit))
    before = barrier_module._CLOSE_DEADLINE_COUNTER._value.get()
    for _ in range(outstanding // active):
        results = await asyncio.gather(
            *(barrier._close_metadata('conversation', lambda: None) for _ in range(active)), return_exceptions=True
        )
        assert all(isinstance(result, TimeoutError) for result in results)
    with pytest.raises(barrier_module.ExecutorSaturatedError):
        await barrier._close_metadata('conversation', lambda: None)
    assert len(futures) == outstanding
    assert barrier_module._CLOSE_DEADLINE_COUNTER._value.get() == before + outstanding
    assert barrier_module.RECORD_CLOSE_ABANDONED_OUTSTANDING._value.get() == gauge_before + outstanding
    assert barrier_module.RECORD_CLOSE_OUTSTANDING_REFUSALS._value.get() == refusals_before + 1
    # Completion of any abandoned call must permit new admission even if
    # every other call remains stalled after its deadline.
    futures[0].set_result(None)
    assert barrier_module.RECORD_CLOSE_ABANDONED_OUTSTANDING._value.get() == gauge_before + outstanding - 1
    retry = asyncio.create_task(barrier._close_metadata('conversation', lambda: None))
    await asyncio.sleep(0)
    assert len(futures) == outstanding + 1
    futures[-1].set_result(None)
    assert await retry is None
    for future in futures[1:-1]:
        future.set_exception(OSError('late unknown write failure'))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert barrier_module.RECORD_CLOSE_ABANDONED_OUTSTANDING._value.get() == gauge_before
    assert all(slots.acquire(blocking=False) for _ in range(active))
    assert not slots.acquire(blocking=False)
    assert all(outstanding_slots.acquire(blocking=False) for _ in range(outstanding))
    assert not outstanding_slots.acquire(blocking=False)


@pytest.mark.asyncio
async def test_non_record_socket_does_not_consume_closed_drain_capacity(inline_session, monkeypatch):
    client, path, _, _ = inline_session
    client.rows[path]['record_lane_owner'] = 'legacy_final_pass_v1'
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    retain = MagicMock(wraps=pusher.retain_closed_record_drain)

    def project(*args, **kwargs):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)

    monkeypatch.setattr(pusher, 'retain_closed_record_drain', retain)
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', project)
    monkeypatch.setattr(pusher, 'RECORD_INLINE_FINISH_TIMEOUT', 0.5)
    monkeypatch.setattr(pusher, 'BG_DRAIN_TIMEOUT', 0.5)
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    handler = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        await asyncio.wait_for(handler, 5)
        retain.assert_not_called()
        assert not finish_module._closed_record_drains
        assert not client.rows[path].get('record_upload_sessions')
    finally:
        release.set()
        await asyncio.wait_for(handler, 5)


@pytest.mark.asyncio
async def test_closed_drain_capacity_and_early_shutdown_keep_tokens(inline_session, monkeypatch, caplog):
    client, path, barrier, _ = inline_session
    await barrier.begin_recording('conversation')
    release = asyncio.Event()
    owners = []
    start = finish_module.start_background_task

    def track(coro, **kwargs):
        owner = start(coro, **kwargs)
        owners.append(owner)
        return owner

    async def drain():
        await release.wait()
        await barrier.finish_recording('conversation')

    monkeypatch.setattr(finish_module, 'MAX_CLOSED_RECORD_DRAINS', 1)
    monkeypatch.setattr(finish_module, 'start_background_task', track)
    first = asyncio.create_task(drain())
    second = asyncio.create_task(drain())
    with caplog.at_level(logging.INFO, logger='utils.pusher_record_finish'):
        try:
            assert finish_module.retain_closed_record_drain(first)
            assert not finish_module.retain_closed_record_drain(second)
            assert len(finish_module._closed_record_drains) == 1
            # Exercise cancellation before the process owner has started.
            owners[0].cancel()
            second.cancel()
            await asyncio.gather(*owners, return_exceptions=True)
            await asyncio.gather(first, second, return_exceptions=True)
            assert first.cancelled()
            assert not finish_module._closed_record_drains
            assert client.rows[path]['record_upload_sessions']
            assert not client.rows[path]['record_audio_closed']
        finally:
            for task in [first, second, *owners]:
                task.cancel()
            await asyncio.gather(first, second, *owners, return_exceptions=True)
    messages = [r.getMessage() for r in caplog.records if r.name == 'utils.pusher_record_finish']
    assert messages == [
        'event=record_closed_finish outcome=retained',
        'event=record_closed_finish outcome=capacity',
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize('stage', ['upload', 'projection'])
@pytest.mark.parametrize('kill_switch', ['on', 'off'])
@pytest.mark.parametrize('abandon_cap', [0, 4])
async def test_capacity_eviction_abandons_after_late_io_and_preserves_raw_custody(
    inline_session, monkeypatch, stage, kill_switch, abandon_cap
):
    if stage == 'projection':
        monkeypatch.setenv('PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED', 'false')
    client, path, barrier, projected = inline_session
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    owners = []
    start = finish_module.start_background_task
    writes = []
    payload = b'\x01\x00' * 160

    commit = pusher.commit_pcm_window
    custody_threads = []

    def commit_on_shared_storage(*args, **kwargs):
        custody_threads.append(threading.current_thread().name)
        assert custody_threads[-1].startswith('storage')
        return commit(*args, **kwargs)

    monkeypatch.setattr(pusher, 'commit_pcm_window', commit_on_shared_storage)

    def late_io(*args, **kwargs):
        assert threading.current_thread().name.startswith('storage')
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(10)
        writes.append(stage)
        return [] if stage == 'upload' else True

    def track(coro, **kwargs):
        owner = start(coro, **kwargs)
        owners.append(owner)
        return owner

    monkeypatch.setattr(finish_module, 'start_background_task', track)
    monkeypatch.setattr(finish_module, 'MAX_CLOSED_RECORD_DRAINS', 0)
    monkeypatch.setattr(finish_module, 'MAX_ABANDON_RECORD_DRAINS', abandon_cap)
    monkeypatch.setenv('PUSHER_ABANDON_EVICTED_TOKENS', kill_switch)
    monkeypatch.setattr(pusher, 'RECORD_INLINE_FINISH_TIMEOUT', 0.5)
    monkeypatch.setattr(pusher, 'BG_DRAIN_TIMEOUT', 0.5)
    if stage == 'upload':
        monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', late_io)
    else:
        monkeypatch.setattr(pusher_audio_projection.PusherAudioProjection, 'refresh', late_io)
    sock = Socket(_audio_frames('conversation', [payload]))
    handler = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        await asyncio.wait_for(handler, 5)
        assert writes == []
        token = barrier.upload_sessions['conversation']
        assert 'abandoned_at' not in client.rows[path]['record_upload_sessions'][token]
        assert not client.rows[path]['record_audio_closed']
        # The custody bytes are already durable even though the derivative is stuck.
        receipts = _sent_receipts(sock)
        assert receipts and b''.join(read_pcm('owner', receipt) for receipt in receipts) == payload
        assert custody_threads
        release.set()
        if kill_switch == 'on' and abandon_cap:
            await asyncio.wait_for(asyncio.gather(*owners), 5)
            assert 'abandoned_at' in client.rows[path]['record_upload_sessions'][token]
            assert not barrier_module._process_record_tokens().tokens
        else:
            assert not owners
            assert 'abandoned_at' not in client.rows[path]['record_upload_sessions'][token]
        assert not client.rows[path]['record_audio_closed']
    finally:
        release.set()
        await asyncio.wait_for(handler, 5)
        await asyncio.gather(*owners, return_exceptions=True)


@pytest.mark.asyncio
async def test_projection_queue_counts_only_successful_enqueues(remote):
    receipt = commit_pcm('owner', b'\x01\x00' * 160, 'conversation', 1000, 16000, 'root', 0)
    ref = audio_outbox.AudioProjection(receipt, 1000, 0, 160)
    queue = finish_module.RecordProjectionQueue(maxsize=1)
    await queue.put(ref)
    with pytest.raises(asyncio.QueueFull):
        queue.put_nowait(ref)
    blocked = asyncio.create_task(queue.put(ref))
    await asyncio.sleep(0)
    blocked.cancel()
    await asyncio.gather(blocked, return_exceptions=True)
    assert queue.conversations == {'conversation': 1}
    assert queue.has_conversation('conversation')
    assert not queue.has_conversation('later')
    assert queue.get_nowait() is ref
    queue.task_done()
    assert not queue.conversations


@pytest.mark.asyncio
async def test_window_batches_messages_into_one_custody_pair(remote, monkeypatch):
    _window_harness(remote, monkeypatch)
    payloads = [struct.pack('<160h', *[n] * 160) for n in range(50)]
    sock = Socket(_audio_frames('conversation', payloads))
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    receipts = _sent_receipts(sock)
    assert len(receipts) == 1, 'one custody pair for the whole window, committed at shutdown'
    assert read_pcm('owner', receipts[0]) == b''.join(payloads)
    assert receipts[0].samples == sum(len(pcm) // 2 for pcm in payloads)
    manifest = json.loads(remote.blob(receipts[0].manifest_path).data)
    assert len(manifest['frames']) == 50, 'every message stays a pinned frame checkpoint'
    media = [name for name in remote.blobs if name.startswith('raw-live/')]
    manifests = [name for name in remote.blobs if name.startswith('audio-outbox/')]
    assert len(media) == 1 and len(manifests) == 1


@pytest.mark.asyncio
async def test_conversation_switch_commits_the_old_conversations_window(remote, monkeypatch):
    _window_harness(remote, monkeypatch)
    first = [struct.pack('<160h', *[1] * 160) for _ in range(3)]
    second = [struct.pack('<160h', *[2] * 160) for _ in range(2)]
    frames = (
        _audio_frames('conversation-a', first)
        + [struct.pack('<I', 103) + b'conversation-b']
        + [struct.pack('<Id', 101, 2000 + n * 0.01) + pcm for n, pcm in enumerate(second)]
    )
    sock = Socket(frames)
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    receipts = _sent_receipts(sock)
    assert [receipt.conversation_id for receipt in receipts] == ['conversation-a', 'conversation-b']
    assert read_pcm('owner', receipts[0]) == b''.join(first)
    assert read_pcm('owner', receipts[1]) == b''.join(second)


@pytest.mark.asyncio
@pytest.mark.parametrize('live', [True, False], ids=['live', 'tail'])
@pytest.mark.parametrize('blocked_prefix', ['raw-live', 'audio-outbox'])
async def test_gate_after_reservation_retries_same_pcm_before_ack(remote, monkeypatch, caplog, live, blocked_prefix):
    _window_harness(remote, monkeypatch, chunk_duration=0 if live else 60)
    monkeypatch.setattr(pusher, '_PCM_GATE_DELAYS', (0,))
    pcm = b'\x01\x00' * 160
    sock = Socket(_audio_frames('conversation', [pcm]))
    regional = Bucket()
    regional.name = 'regional'
    monkeypatch.setattr(audio_outbox, 'raw_live_regional_bucket', lambda: regional.name)
    monkeypatch.setattr(audio_outbox, 'receipt_bucket', lambda private, name: regional)
    reserve = MagicMock(return_value={'bucket': regional.name})
    publish = MagicMock()
    monkeypatch.setattr(audio_outbox.raw_live_route_writes, 'reserve', reserve)
    monkeypatch.setattr(audio_outbox.raw_live_route_writes, 'publish', publish)
    archive = storage.archive_capture_bytes
    refused = False

    def gate_once(uid, payload, prefix, *args, **kwargs):
        nonlocal refused
        assert not sock.sent
        if prefix == blocked_prefix and not refused:
            refused = True
            raise pusher.DestructiveOperationInProgress('external data write blocked by destructive operation')
        return archive(uid, payload, prefix, *args, **kwargs)

    monkeypatch.setattr(storage, 'archive_capture_bytes', gate_once)
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    (receipt,) = _sent_receipts(sock)
    assert [call.args[2] for call in reserve.call_args_list] == [receipt.path, receipt.path]
    publish.assert_called_once_with('owner', 'conversation', receipt.to_dict())
    assert read_pcm('owner', receipt) == pcm
    assert 'refusals=1 outcome=stored' in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'message, attempts',
    [
        ('external data write blocked by account deletion', 1),
        ('external data write blocked by destructive operation', 2),
    ],
)
async def test_pusher_gate_still_closed_keeps_fence_without_ack(inline_session, monkeypatch, caplog, message, attempts):
    client, path, barrier, projected = inline_session
    monkeypatch.setattr(pusher, '_PCM_GATE_DELAYS', (0,))
    commit = MagicMock(side_effect=pusher.DestructiveOperationInProgress(message))
    monkeypatch.setattr(pusher, 'commit_pcm_window', commit)
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    assert commit.call_count == attempts
    assert not sock.sent and not projected
    assert sock.close_code == 1011
    assert client.rows[path]['record_upload_sessions']
    assert _dispositions(caplog) == ['unresolved']
    assert f'refusals={attempts} outcome=unresolved' in caplog.text


@pytest.mark.asyncio
async def test_shutdown_commit_failure_never_acks_the_uncommitted_window(remote, monkeypatch):
    _window_harness(remote, monkeypatch)
    monkeypatch.setattr(pusher, 'commit_pcm_window', MagicMock(side_effect=OSError('storage unavailable')))
    stages = []
    real_failure = pusher.record_failure
    real_would_drop = pusher.record_would_drop
    monkeypatch.setattr(pusher, 'record_failure', lambda stage: (stages.append(stage), real_failure(stage)))
    monkeypatch.setattr(pusher, 'record_would_drop', lambda stage: (stages.append(stage), real_would_drop(stage)))
    payloads = [struct.pack('<160h', *[n] * 160) for n in range(10)]
    sock = Socket(_audio_frames('conversation', payloads))
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    assert sock.sent == [], 'a window that never committed must never be acknowledged'
    assert 'window_tail' in stages
    media = [name for name in remote.blobs if name.startswith('raw-live/')]
    assert media == [], 'no custody object without a receipt'


@pytest.mark.asyncio
async def test_midstream_commit_failure_fails_closed_without_acks(remote, monkeypatch):
    _window_harness(remote, monkeypatch, chunk_duration=0)
    failing = MagicMock(side_effect=OSError('storage unavailable'))
    monkeypatch.setattr(pusher, 'commit_pcm_window', failing)
    payloads = [struct.pack('<160h', *[n] * 160) for n in range(3)]
    sock = Socket(_audio_frames('conversation', payloads))
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    assert failing.call_count >= 1, 'the mid-session boundary attempted the commit'
    assert sock.sent == [], 'nothing acknowledged that is not committed'
    assert sock.close_code == 1011, 'the session fails closed instead of streaming on'
    media = [name for name in remote.blobs if name.startswith('raw-live/')]
    assert media == []


@pytest.mark.asyncio
async def test_first_conversation_id_commits_pre_id_audio_under_unlinked(remote, monkeypatch):
    _window_harness(remote, monkeypatch)
    pre_id = struct.pack('<160h', *[7] * 160)
    after = struct.pack('<160h', *[8] * 160)
    frames = [
        # Audio BEFORE any conversation id...
        struct.pack('<Id', 101, 1000) + pre_id,
        # ...then the first 103 must commit that window under 'unlinked'
        struct.pack('<I', 103) + b'conversation',
        struct.pack('<Id', 101, 2000) + after,
    ]
    sock = Socket(frames)
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    receipts = _sent_receipts(sock)
    assert [receipt.conversation_id for receipt in receipts] == [None, 'conversation']
    assert [read_pcm('owner', receipt) for receipt in receipts] == [pre_id, after]


@pytest.mark.asyncio
async def test_odd_sized_durable_payload_fails_the_protocol_not_a_zero_sample_window(remote, monkeypatch):
    _window_harness(remote, monkeypatch)
    frames = [struct.pack('<I', 103) + b'conversation', struct.pack('<Id', 101, 1000) + b'\x01']
    sock = Socket(frames)
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    assert sock.sent == []
    assert sock.close_code == 1003
    media = [name for name in remote.blobs if name.startswith('raw-live/')]
    assert media == [], 'no custody object may claim a misaligned payload'


def _projection_harness(remote, monkeypatch, upload, *, chunk_duration=0.001):
    """Pusher harness for projection-failure classification tests.

    ``chunk_duration`` defaults small so windows commit while the socket is
    still live: the retry path only requeues during an active session, so a
    teardown-only commit cannot exercise it. Tests that must observe retries
    deterministically hold the socket open with ``_hold_socket_open``.
    """
    monkeypatch.setattr(pusher, 'get_audio_bytes_webhook_seconds', lambda uid: None)
    monkeypatch.setattr(pusher, 'is_audio_bytes_app_enabled', lambda uid: False)
    monkeypatch.setattr(pusher.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', upload)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_SYNC_PROCESS_INTERVAL', 0.001)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_CHUNK_DURATION', chunk_duration)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_BATCH_MAX_AGE', 0.001)
    failures = []
    real_record = pusher.record_failure

    def observe(stage, reason='other'):
        failures.append((stage, reason))
        real_record(stage, reason)

    monkeypatch.setattr(pusher, 'record_failure', observe)
    return failures


async def _hold_socket_open(sock, release):
    """Serve every buffered frame, then keep the session live until released.

    Without the hold, the drain loop's first projection flush can race the
    receive loop's disconnect and run entirely at teardown, where the
    (correct) no-requeue teardown semantics would make retry tests flaky.
    """
    real_receive = sock.receive_bytes

    async def receive():
        if not sock.frames:
            await release.wait()
            raise WebSocketDisconnect(1000)
        return await real_receive()

    return receive


@pytest.mark.asyncio
async def test_transient_projection_failure_requeues_and_then_lands(remote, monkeypatch):
    payloads = [struct.pack('<160h', *[n] * 160) for n in range(5)]
    attempts = {'upload': 0}
    release = asyncio.Event()

    def flaky_upload(*args, **kwargs):
        attempts['upload'] += 1
        if attempts['upload'] == 1:
            raise OSError('projection unavailable')
        return []

    failures = _projection_harness(remote, monkeypatch, MagicMock(side_effect=flaky_upload))
    audio_files_calls = MagicMock(return_value=[])
    monkeypatch.setattr(pusher_audio_projection.conversations_db, 'create_audio_files_from_chunks', audio_files_calls)
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', MagicMock(return_value=None))
    sock = Socket(_audio_frames('conversation', payloads))
    monkeypatch.setattr(sock, 'receive_bytes', await _hold_socket_open(sock, release))
    task = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
    try:
        for _ in range(4000):  # <= ~20 s at the 5 ms poll cadence
            if attempts['upload'] >= 2:
                break
            await asyncio.sleep(0.005)
        assert attempts['upload'] >= 2, 'the failed projection must be retried, not dropped'
    finally:
        release.set()
    await task
    assert failures == [], 'a retry that lands records no custody failure'
    assert audio_files_calls.call_count >= 1
    assert [read_pcm('owner', receipt) for receipt in _sent_receipts(sock)] == payloads


@pytest.mark.asyncio
async def test_conflict_projection_failure_never_retries_and_withholds_close(remote, monkeypatch):
    flushed_spans: list[float] = []

    def conflict_upload(chunks, *args, **kwargs):
        flushed_spans.extend(chunk['timestamp'] for chunk in chunks)
        raise storage.AudioChunkContentConflict('v2 audio blob content conflict at chunks/owner/conversation/1000.000')

    failures = _projection_harness(remote, monkeypatch, MagicMock(side_effect=conflict_upload))
    seal = MagicMock(return_value=None)
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', seal)
    payloads = [struct.pack('<160h', *[n] * 160) for n in range(5)]
    sock = Socket(_audio_frames('conversation', payloads))
    # v2 keeps one span per receipt, so every projected window stays
    # individually observable however the drain loop batches the refs.
    await pusher._websocket_util_trigger(
        sock, 'owner', 16000, audio_custody=1, audio_timeline=pusher.AUDIO_TIMELINE_PROTOCOL
    )
    assert failures and {reason for _, reason in failures} == {'conflict'}
    assert len(flushed_spans) == len(set(flushed_spans)), 'a conflict never re-uploads the same span'
    assert sorted(flushed_spans) == sorted(1000 + index * 0.01 for index in range(5))
    assert seal.call_count == 0, 'a failed projection withholds the record close'
    custody_acks = [
        AudioReceipt(**json.loads(frame[4:])['receipt'])
        for frame in sock.sent
        if struct.unpack('<I', frame[:4])[0] == PUSHER_AUDIO_CUSTODY_ACK_OPCODE
    ]
    assert [read_pcm('owner', receipt) for receipt in custody_acks] == payloads


@pytest.mark.asyncio
async def test_transient_projection_failure_drops_after_the_retry_budget(remote, monkeypatch, caplog):
    pcm = struct.pack('<160h', *range(160))
    attempts = {'upload': 0}
    release = asyncio.Event()

    def always_unavailable(*args, **kwargs):
        attempts['upload'] += 1
        raise OSError('projection unavailable')

    failures = _projection_harness(remote, monkeypatch, MagicMock(side_effect=always_unavailable))
    seal = MagicMock(return_value=None)
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', seal)
    frames = [struct.pack('<I', 103) + b'conversation', struct.pack('<Id', 101, 1000) + pcm]
    sock = Socket(frames)
    real_receive = sock.receive_bytes

    async def hold_socket_open():
        # Deliver every buffered frame, then keep the session live across the
        # drain loop's retry passes so the budget is exercised
        # deterministically on one batch.
        if not sock.frames:
            await release.wait()
            raise WebSocketDisconnect(1000)
        return await real_receive()

    monkeypatch.setattr(sock, 'receive_bytes', hold_socket_open)
    with caplog.at_level(logging.WARNING, logger='routers.pusher'):
        task = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
        try:
            for _ in range(4000):  # <= ~20 s at the 5 ms poll cadence
                if attempts['upload'] >= 1 + pusher.PROJECTION_RETRY_BUDGET:
                    break
                await asyncio.sleep(0.005)
            assert (
                attempts['upload'] == 1 + pusher.PROJECTION_RETRY_BUDGET
            ), 'the budget must requeue exactly PROJECTION_RETRY_BUDGET times while the session is live'
        finally:
            release.set()
        await task
    assert failures == [('projection', 'transient')], 'exactly one drop after the bounded budget'
    assert seal.call_count == 0, 'an exhausted projection still withholds the record close'
    assert [read_pcm('owner', receipt) for receipt in _sent_receipts(sock)] == [pcm]
    class_lines = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith('Durable audio projection failure class:')
    ]
    assert class_lines == [
        'Durable audio projection failure class: OSError raised by always_unavailable grpc_code=UNKNOWN'
    ] * (
        1 + pusher.PROJECTION_RETRY_BUDGET
    ), 'every failed attempt logs the exception class name and the innermost raising frame, never the message'
    assert not any(
        'projection unavailable' in record.getMessage() for record in caplog.records
    ), 'the exception message must never reach the projection failure logs'


def _firestore_client_with_conversation(exists):
    conversation_doc = SimpleNamespace(get=lambda: SimpleNamespace(exists=exists))
    conversations_col = SimpleNamespace(document=lambda conversation_id: conversation_doc)
    user_doc = SimpleNamespace(collection=lambda name: conversations_col)
    users_col = SimpleNamespace(document=lambda uid: user_doc)
    return SimpleNamespace(collection=lambda name: users_col)


@pytest.mark.asyncio
async def test_notfound_on_tombstoned_conversation_drops_refs_without_custody_failure(remote, monkeypatch, caplog):
    """A purge (user delete, merge, empty-recording cleanup) removes the
    conversation's audio prefix while its receipts still sit in the durable
    queue. A tombstoned owner's NotFound is a gone-owner no-op: the refs drop
    once, with no retry churn, no custody failure, and no failed_recordings
    entry poisoning the session's fail-closed budget."""
    pcm = struct.pack('<160h', *range(160))
    attempts = {'read': 0}
    tombstoned = {'now': False}
    release = asyncio.Event()

    def purged_read(uid, receipt):
        # The tombstone lands between the custody commit and the projection
        # flush: flipping here keeps the write gate (which refuses custody for
        # already-tombstoned conversations) out of the scenario.
        attempts['read'] += 1
        tombstoned['now'] = True
        raise NotFound('pinned generation missing')

    failures = _projection_harness(remote, monkeypatch, MagicMock(return_value=[]))
    monkeypatch.setattr(pusher, 'read_pcm', purged_read)
    monkeypatch.setattr(
        projection_rebuild.conversation_tombstones, 'is_deleted', lambda uid, conv_id: tombstoned['now']
    )
    failure_marker = record_audio_db.mark_record_upload_failed  # the fixture's MagicMock
    sock = Socket([struct.pack('<I', 103) + b'conversation', struct.pack('<Id', 101, 1000) + pcm])
    real_receive = sock.receive_bytes

    async def hold_socket_open():
        if not sock.frames:
            await release.wait()
            raise WebSocketDisconnect(1000)
        return await real_receive()

    monkeypatch.setattr(sock, 'receive_bytes', hold_socket_open)
    with caplog.at_level(logging.INFO, logger='routers.pusher'):
        task = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
        try:
            for _ in range(4000):  # <= ~20 s at the 5 ms poll cadence
                if attempts['read'] and any(
                    record.getMessage() == 'Durable audio projection skipped; conversation gone'
                    for record in caplog.records
                ):
                    break
                await asyncio.sleep(0.005)
            assert attempts['read'] == 1, 'a gone owner must drop its purged refs, never requeue them'
        finally:
            release.set()
        await task
    assert failures == [], 'a gone owner records no custody failure'
    assert failure_marker.call_count == 0, 'no fail_recording: deleted conversations never reach failed_recordings'
    assert [read_pcm('owner', receipt) for receipt in _sent_receipts(sock)] == [pcm]


@pytest.mark.asyncio
async def test_notfound_on_hard_deleted_conversation_doc_drops_refs(remote, monkeypatch, caplog):
    """A hard-deleted row without a tombstone is still a gone owner: the
    conversation doc's absence alone justifies the projection skip."""
    pcm = struct.pack('<160h', *range(160))
    attempts = {'read': 0}
    release = asyncio.Event()

    def purged_read(uid, receipt):
        attempts['read'] += 1
        raise NotFound('pinned generation missing')

    failures = _projection_harness(remote, monkeypatch, MagicMock(return_value=[]))
    monkeypatch.setattr(pusher, 'read_pcm', purged_read)
    # The remote fixture already pins conversation_tombstones.is_deleted to False.
    monkeypatch.setattr(projection_rebuild, 'get_firestore_client', lambda: _firestore_client_with_conversation(False))
    failure_marker = record_audio_db.mark_record_upload_failed
    sock = Socket([struct.pack('<I', 103) + b'conversation', struct.pack('<Id', 101, 1000) + pcm])
    real_receive = sock.receive_bytes

    async def hold_socket_open():
        if not sock.frames:
            await release.wait()
            raise WebSocketDisconnect(1000)
        return await real_receive()

    monkeypatch.setattr(sock, 'receive_bytes', hold_socket_open)
    with caplog.at_level(logging.INFO, logger='routers.pusher'):
        task = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
        try:
            for _ in range(4000):
                if attempts['read'] and any(
                    record.getMessage() == 'Durable audio projection skipped; conversation gone'
                    for record in caplog.records
                ):
                    break
                await asyncio.sleep(0.005)
            assert attempts['read'] == 1, 'a missing conversation doc drops the refs on the first NotFound'
        finally:
            release.set()
        await task
    assert failures == []
    assert failure_marker.call_count == 0
    assert [read_pcm('owner', receipt) for receipt in _sent_receipts(sock)] == [pcm]


@pytest.mark.asyncio
async def test_notfound_on_live_conversation_keeps_transient_retry_and_terminal_paths(remote, monkeypatch, caplog):
    """A live conversation that 404s is never hidden as a gone owner: the
    deletion-intent read says live, so the projection keeps today's bounded
    retry passes and terminal drop, and the class line attributes the
    innermost raising frame without the exception message."""
    pcm = struct.pack('<160h', *range(160))
    attempts = {'read': 0}
    release = asyncio.Event()

    def purged_read(uid, receipt):
        attempts['read'] += 1
        raise NotFound('pinned generation missing')

    failures = _projection_harness(remote, monkeypatch, MagicMock(return_value=[]))
    monkeypatch.setattr(pusher, 'read_pcm', purged_read)
    # The remote fixture already pins conversation_tombstones.is_deleted to False.
    monkeypatch.setattr(projection_rebuild, 'get_firestore_client', lambda: _firestore_client_with_conversation(True))
    seal = MagicMock(return_value=None)
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', seal)
    sock = Socket([struct.pack('<I', 103) + b'conversation', struct.pack('<Id', 101, 1000) + pcm])
    real_receive = sock.receive_bytes

    async def hold_socket_open():
        if not sock.frames:
            await release.wait()
            raise WebSocketDisconnect(1000)
        return await real_receive()

    monkeypatch.setattr(sock, 'receive_bytes', hold_socket_open)
    with caplog.at_level(logging.WARNING, logger='routers.pusher'):
        task = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
        try:
            for _ in range(4000):
                if attempts['read'] >= 1 + pusher.PROJECTION_RETRY_BUDGET:
                    break
                await asyncio.sleep(0.005)
            assert (
                attempts['read'] == 1 + pusher.PROJECTION_RETRY_BUDGET
            ), 'a live conversation keeps the bounded transient retries'
        finally:
            release.set()
        await task
    assert failures == [('projection', 'transient')], 'the terminal path after the budget is unchanged'
    assert seal.call_count == 0, 'an exhausted projection still withholds the record close'
    class_lines = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith('Durable audio projection failure class:')
    ]
    assert class_lines == [
        'Durable audio projection failure class: NotFound raised by purged_read grpc_code=NOT_FOUND'
    ] * (1 + pusher.PROJECTION_RETRY_BUDGET), 'the class line names the innermost raising frame'
    assert not any(
        'pinned generation missing' in record.getMessage() for record in caplog.records
    ), 'the exception message must never reach the projection failure logs'
    assert [read_pcm('owner', receipt) for receipt in _sent_receipts(sock)] == [pcm]


def test_custody_failure_reason_label_is_a_bounded_vocabulary():
    from prometheus_client import REGISTRY

    sample = 'omi_audio_custody_failures_total'

    def value(reason):
        return REGISTRY.get_sample_value(sample, {'stage': 'projection', 'reason': reason})

    assert audio_outbox_metrics.CUSTODY_FAILURE_REASONS == frozenset(
        {'other', 'conflict', 'transient', 'invalid_argument'}
    )
    for reason in ('other', 'conflict', 'transient', 'invalid_argument'):
        assert value(reason) is not None, f'{reason} must have a scraped zero baseline'
    before = value('other')
    audio_outbox_metrics.record_failure('projection', 'free text from an exception message')
    assert value('other') == before + 1, 'unknown reasons coerce to other, never become labels'


@pytest.mark.asyncio
async def test_wrapped_probe_valueerror_is_transient_and_retries(remote, monkeypatch):
    """Luna r1 P1: a failed blob.exists() probe is wrapped as a plain
    ValueError by the uploader; it must retry like any transient failure,
    not be classified as a deterministic conflict."""
    payloads = [struct.pack('<160h', *[n] * 160) for n in range(5)]
    attempts = {'upload': 0}
    release = asyncio.Event()

    def probe_error_then_success(*args, **kwargs):
        attempts['upload'] += 1
        if attempts['upload'] == 1:
            raise ValueError('v2 audio blob existence check failed at chunks/owner/conversation/1000.000')
        return []

    failures = _projection_harness(remote, monkeypatch, MagicMock(side_effect=probe_error_then_success))
    monkeypatch.setattr(
        pusher_audio_projection.conversations_db, 'create_audio_files_from_chunks', MagicMock(return_value=[])
    )
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', MagicMock(return_value=None))
    sock = Socket(_audio_frames('conversation', payloads))
    monkeypatch.setattr(sock, 'receive_bytes', await _hold_socket_open(sock, release))
    task = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
    try:
        for _ in range(4000):
            if attempts['upload'] >= 2:
                break
            await asyncio.sleep(0.005)
        assert attempts['upload'] >= 2, 'a plain-ValueError probe failure must be retried'
    finally:
        release.set()
    await task
    assert failures == [], 'a retry that lands records no failure of either class'
    assert [read_pcm('owner', receipt) for receipt in _sent_receipts(sock)] == payloads


@pytest.mark.asyncio
async def test_projection_retry_budget_resets_after_a_dropped_batch(remote, monkeypatch):
    """Luna r1 P2: exhausting the budget on one batch must not poison a later
    independent batch of the same conversation — and dropped entries must not
    accumulate in the bounded retry map."""
    pcm = struct.pack('<160h', *range(160))
    attempts = {'upload': 0}
    phase_two = asyncio.Event()
    release = asyncio.Event()

    def fail_five_then_succeed(*args, **kwargs):
        attempts['upload'] += 1
        # Three failures exhaust the first batch's budget; two more exercise
        # the second batch's fresh requeues; the sixth attempt lands.
        if attempts['upload'] <= 2 * pusher.PROJECTION_RETRY_BUDGET + 1:
            raise OSError('projection unavailable')
        return []

    failures = _projection_harness(remote, monkeypatch, MagicMock(side_effect=fail_five_then_succeed))
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', MagicMock(return_value=None))
    frames = [struct.pack('<I', 103) + b'conversation', struct.pack('<Id', 101, 1000) + pcm]
    sock = Socket(frames)
    real_receive = sock.receive_bytes
    served = {'n': 0}

    async def scripted_receive():
        if not sock.frames:
            await release.wait()
            raise WebSocketDisconnect(1000)
        if served['n'] == 2:
            # Both pre-scripted frames delivered; hold the socket open until
            # the second batch is due, keeping the session live throughout.
            await phase_two.wait()
        frame = await real_receive()
        served['n'] += 1
        return frame

    monkeypatch.setattr(sock, 'receive_bytes', scripted_receive)
    sock.frames.append(struct.pack('<Id', 101, 5000) + pcm)  # second, later batch
    task = asyncio.create_task(pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1))
    try:
        for _ in range(4000):
            if attempts['upload'] >= 1 + pusher.PROJECTION_RETRY_BUDGET and len(failures) == 1:
                break
            await asyncio.sleep(0.005)
        assert attempts['upload'] == 1 + pusher.PROJECTION_RETRY_BUDGET, 'first batch exhausts its budget'
        phase_two.set()
        for _ in range(4000):
            if attempts['upload'] >= 2 * pusher.PROJECTION_RETRY_BUDGET + 2:
                break
            await asyncio.sleep(0.005)
        assert (
            attempts['upload'] == 2 * pusher.PROJECTION_RETRY_BUDGET + 2
        ), 'the later batch gets a fresh budget: two requeues, then success'
    finally:
        release.set()
    await task
    assert failures == [('projection', 'transient')], 'only the first batch dropped'
    assert [read_pcm('owner', receipt) for receipt in _sent_receipts(sock)] == [pcm, pcm]


@pytest.mark.asyncio
@pytest.mark.parametrize('fast', ['true', 'false'])
async def test_close_defers_only_optional_discovery_after_verified_upload(inline_session, monkeypatch, fast):
    monkeypatch.delenv('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED', raising=False)
    client, path, barrier, projected = inline_session
    monkeypatch.setenv('PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED', fast)
    order = []
    original_upload = pusher.upload_audio_chunks_batch

    def upload(*args, **kwargs):
        order.append('verified_upload')
        return original_upload(*args, **kwargs)

    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', upload)
    original_defer = pusher_audio_projection.PusherAudioProjection.defer_close_refresh

    async def defer(self, cid, paths=None, *, closing=True):
        if order == ['verified_upload', 'debt']:
            return True
        assert order == ['verified_upload']
        assert not client.rows[path].get('record_audio_closed')
        order.append('debt')
        return await original_defer(self, cid, paths, closing=closing)

    monkeypatch.setattr(pusher_audio_projection.PusherAudioProjection, 'defer_close_refresh', defer)
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    assert client.rows[path]['record_audio_closed'] is True
    assert client.rows[path]['record_upload_sessions'] == {}
    assert order == (['verified_upload', 'debt'] if fast == 'true' else ['verified_upload'])


def _parked_at(task) -> str:
    """The chain of awaits a suspended task is parked on, outermost first."""
    chain, awaited = [], task.get_coro()
    while awaited is not None and len(chain) < 12:
        frame = getattr(awaited, 'cr_frame', None) or getattr(awaited, 'gi_frame', None)
        if frame is None:
            chain.append(type(awaited).__name__)
            break
        chain.append(f'{frame.f_code.co_name}:{frame.f_lineno}')
        awaited = getattr(awaited, 'cr_await', None) or getattr(awaited, 'gi_yieldfrom', None)
    return ' <- '.join(chain)


def _supervised_children(handler) -> str:
    # Read the actual supervisor frame before cancellation destroys its waits.
    awaited = handler.get_coro()
    for _ in range(12):
        frame = getattr(awaited, 'cr_frame', None)
        if frame is None:
            break
        if frame.f_code is pusher.supervise_tasks.__code__:
            tasks = [frame.f_locals['receive_task'], *frame.f_locals['bg_tasks']]
            return '\n'.join(
                f'{task.get_name()}: done={task.done()} cancelled={task.cancelled()} {_parked_at(task)}'
                for task in tasks
            )
        awaited = getattr(awaited, 'cr_await', None)
    return 'supervisor frame unavailable'


@pytest.mark.asyncio
async def test_teardown_diagnostic_names_the_blocked_supervised_children():
    receive_gate = asyncio.Event()
    queue = asyncio.Queue()

    async def receive():
        await receive_gate.wait()

    async def upload():
        await queue.get()

    receive_task = asyncio.create_task(receive(), name='diagnostic:receive')
    upload_task = asyncio.create_task(upload(), name='diagnostic:private_cloud')
    handler = asyncio.create_task(
        pusher.supervise_tasks(receive_task=receive_task, bg_tasks=[upload_task], label='diagnostic')
    )
    try:
        await asyncio.sleep(0)  # Park the real supervisor and both child waits.
        snapshot = _supervised_children(handler)
        assert 'diagnostic:receive: done=False cancelled=False receive:' in snapshot
        assert 'diagnostic:private_cloud: done=False cancelled=False upload:' in snapshot
        assert 'wait:' in snapshot and 'get:' in snapshot
        assert 'supervise_tasks:' in _parked_at(handler)
    finally:
        for task in (handler, receive_task, upload_task):
            task.cancel()
        await asyncio.gather(handler, receive_task, upload_task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize('close_path', ['staged_v3', 'finalization', 'rollover'])
async def test_slow_playback_discovery_does_not_hold_ended_record_on_open_stream(
    inline_session, monkeypatch, close_path
):
    client, path, barrier, projected = inline_session
    monkeypatch.setenv('PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED', 'true')
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_CHUNK_DURATION', 0)
    # The durable queue loop sleeps this long between passes; at the real 1 s the
    # handler's shutdown needs several wall-clock seconds and races a loaded runner.
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_SYNC_PROCESS_INTERVAL', 0.001)
    # The proof below concerns closure while the socket stays open. Teardown
    # may take the inline-finish fallback (20 s in production); keep that and
    # the background drain inside this test's unchanged 5 s cleanup deadline.
    monkeypatch.setattr(pusher, 'RECORD_INLINE_FINISH_TIMEOUT', 0.5)
    monkeypatch.setattr(pusher, 'BG_DRAIN_TIMEOUT', 0.5)
    # No path in this test may build a real cloud client: credential discovery
    # probes the network and its duration depends on the runner.
    monkeypatch.setattr(google.auth, 'default', MagicMock(side_effect=DefaultCredentialsError('hermetic unit test')))
    entered = asyncio.Event()
    sealed = asyncio.Event()
    disconnect = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def slow_refresh(self, *args, **kwargs):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return True

    monkeypatch.setattr(pusher_audio_projection.PusherAudioProjection, 'refresh', slow_refresh)
    original = record_audio_db.seal_record_audio

    def seal(*args, **kwargs):
        result = original(*args, **kwargs)
        if result is None:
            loop.call_soon_threadsafe(sealed.set)
        return result

    monkeypatch.setattr(record_audio_db, 'seal_record_audio', seal)
    monkeypatch.delenv('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED', raising=False)
    if close_path == 'staged_v3':
        monkeypatch.setenv('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED', 'true')
        monkeypatch.setenv('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_PERCENT', '100')
    monkeypatch.setattr(pusher, 'process_conversation_task', AsyncMock())
    # An applied refresh schedules speaker follow-ups that build real datastore
    # clients; on CI their credential discovery outlasts this test's teardown wait.
    monkeypatch.setattr(speaker_learning_jobs, 'run_speaker_learning_jobs', AsyncMock())
    monkeypatch.setattr(pusher, 'schedule_completed_identity_retries', MagicMock(return_value=False))
    controls = [
        struct.pack('<I', 104)
        + json.dumps(
            dict(conversation_id='conversation', record_close_only=True, request_id='test', phase=phase, watermark=320)
        ).encode()
        for phase in ('prepare', 'commit')
    ]

    if close_path == 'finalization':
        controls = [struct.pack('<I', 104) + json.dumps({'conversation_id': 'conversation'}).encode()]
    elif close_path == 'rollover':
        controls = [struct.pack('<I', 103) + b'successor']

    class OpenStream(Socket):
        async def receive_bytes(self):
            if len(self.frames) == 1:
                await asyncio.wait_for(entered.wait(), 5)
            if not self.frames:
                await asyncio.wait_for(sealed.wait(), 5)
                await disconnect.wait()
            return await super().receive_bytes()

    sock = OpenStream(_audio_frames('conversation', [b'\x01\x00' * 160]) + controls)
    handler = asyncio.create_task(
        pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1, record_close_protocol=3)
    )
    try:
        await asyncio.wait_for(entered.wait(), 5)
        await asyncio.wait_for(sealed.wait(), 2)
        assert not release.is_set()
        assert not handler.done() and not disconnect.is_set()
        assert projected and client.rows[path]['record_audio_closed']
        assert client.rows[path]['record_upload_sessions'] == {}
    finally:
        release.set()
        disconnect.set()
        try:
            await asyncio.wait_for(asyncio.shield(handler), 5)
        except asyncio.TimeoutError:
            # Name the await the handler is parked on instead of a bare timeout.
            parked = _parked_at(handler)
            children = _supervised_children(handler)
            handler.cancel()
            await asyncio.gather(handler, return_exceptions=True)
            pytest.fail(f'pusher handler still running 5 s after release; parked at: {parked}\n{children}')
