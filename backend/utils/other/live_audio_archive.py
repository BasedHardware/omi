"""Bounded per-owner/conversation/hour capture packs, before lossy processing."""

import asyncio
import hashlib
import logging
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable, Iterator

from config.refactor_modes import serving_for
from config.audio_archive import admitted
from config.audio_outbox import enabled as audio_outbox_enabled
from config.audio_custody import framed_pack, packet_projection, packet_projection_configured
from config.batch_pipeline_projection_rebuild import enabled as projection_debt_enabled
from database import record_projection_rebuild
from utils.other.live_privacy_socket import SocketLease
from utils.other.audio_frame_table import FRAME_SCHEMA, monotonic_frame_start
from database.server_batch_audio import note_server_batch_audio, note_server_batch_audio_received
from models.capture_coverage import CaptureCommittedEvent
from models.message_event import AudioCustodyEvent
from utils import omi_flags
from utils.executors import db_executor, get_rollout_executor, run_blocking, storage_executor
from utils.other.raw_audio import CapturePack
from utils.other.storage import archive_capture_bytes
from utils.other.audio_outbox import commit_capture
from utils.other.listen_packet_projection import ListenPacket
from utils.other.audio_outbox_metrics import BACKGROUND_STT_LAST_RISK, BACKPRESSURE, record_failure, record_would_drop
from utils.observability.fallback import record_fallback
from utils.other.relay_recovery_metrics import SAMPLES


def _receipt_frame(row):
    source = row.get('source')
    if source and ('ring_mark' in source or 'mic_sample' in source):
        return {**row, 'source': {key: source[key] for key in ('capture_root', 'clock_epoch', 'source_frame')}}
    return row


def listen_packet_tags(host) -> bool:
    if not packet_projection_configured() or host.use_custom_stt or host.is_multi_channel:
        return False
    request = getattr(host, 'request', None)
    return not getattr(request, 'listen_edge', False) and packet_projection(getattr(request, 'uid', None))


class LiveAudioArchive:
    def __init__(self, host, *, packet_tags: bool = False):
        self._packet_tags = packet_tags is True
        self.host = host
        self.background_stt_exposed = False
        self.shared_receipts: bool | None = None
        self.packs: dict[int, CapturePack] = {}
        self.failed = False
        self.inflight: set[asyncio.Task] = set()
        self.capture_session_id = uuid.uuid4().hex
        self.durable = audio_outbox_enabled()
        self.lock = asyncio.Lock()
        self.uncommitted: dict[int, tuple[CapturePack, int]] = {}
        self.running: set[int] = set()
        self.frames: dict[int, list[dict]] = {}
        self.sequence: dict[int, int] = {}
        # Coalesced transcript coverage, never audio bytes. Each snapshot is
        # cumulative for its conversation and waits for the accepted-frame
        # checkpoint, including earlier failed/out-of-order commits.
        self.pending_acks: dict[str, list[tuple[dict[int, int], Callable[[], Awaitable[None]]]]] = {}
        # Recent immutable pack receipts for optional transcript bindings.
        # The standalone ACK covers each pack as it commits.
        self._custody_windows: deque[AudioCustodyEvent] = deque(maxlen=4)
        # Session-stable admission: this per-packet path must not re-query the
        # TTL cache. An expiry window would schedule a refresh but miss until
        # it completes, silently dropping archive packets once per TTL. Listen
        # warms membership at connection start, so the first append snapshots
        # the resolved decision for the connection lifetime.
        self._admitted_snapshot: dict[str, bool] = {}
        self._server_audio_marked: set[str] = set()
        # Retired recording -> successor. A frame still addressed to a retired recording
        # (bound before the switch, appended after) joins the successor, never the sealed row.
        self.retargets: dict[str, str] = {}

    async def _negotiate_shared_receipts(self) -> bool:
        query = getattr(getattr(self.host.request, 'websocket', None), 'query_params', {})
        if (
            not self.durable
            or query.get('audio_custody') != '1'
            or query.get('capture_receipts') != '1'
            or getattr(self.host, 'is_multi_channel', False) is not False
        ):
            return False
        uid = self.host.request.uid
        if framed_pack(uid):
            return True
        try:
            return await asyncio.wait_for(
                run_blocking(get_rollout_executor(), omi_flags.admits_shared_capture_receipts, uid), timeout=1.25
            )
        except Exception as error:
            logging.getLogger(__name__).warning(
                'event=shared_capture_receipts outcome=admission_unavailable exception_type=%s', type(error).__name__
            )
            return False

    def _privacy_lease(self, uid: str) -> SocketLease:
        # One allow-only lease per socket and owner (SCA-3508 L1); never shared across sockets.
        lease = getattr(self, '_live_privacy_lease', None)
        if lease is None or lease.uid != uid:
            lease = self._live_privacy_lease = SocketLease(uid)
        return lease

    def _admitted(self, uid: str, phase: str) -> bool:
        if phase not in self._admitted_snapshot:
            self._admitted_snapshot[phase] = admitted(uid, phase)
        return self._admitted_snapshot[phase]

    def _producer_kwargs(self, conversation_id):
        controller = getattr(self.host, 'conversations', None)
        lookup = getattr(controller, 'batch_producer_token', None)
        token = lookup(conversation_id) if callable(lookup) else None
        return {'producer_token': token} if isinstance(token, str) else {}

    async def append(
        self,
        raw: bytes,
        conversation_id,
        timestamp: float,
        samples: int,
        channel: int = 0,
        decoded: bytes | None = None,
        source_frame: dict | None = None,
    ) -> ListenPacket | None:
        async with self.lock:
            return await self._append(raw, conversation_id, timestamp, samples, channel, decoded, source_frame)

    async def retarget(self, retired: str, successor: str) -> None:
        """After this returns, no frame can join `retired`; its packs can be finished and sealed."""
        async with self.lock:
            self.retargets[retired] = successor
            for key in [key for key, value in self.retargets.items() if value == retired]:
                self.retargets[key] = successor
            while len(self.retargets) > 64:
                self.retargets.pop(next(iter(self.retargets)))

    async def _append(self, raw, conversation_id, timestamp, samples, channel, decoded, source_frame):
        conversation_id = self.retargets.get(conversation_id, conversation_id)
        request = self.host.request
        # Consent is read before admission: with LIVE default-on, a host that
        # does not carry the consent attribute (older hosts, test doubles)
        # must never crash the receive loop on its way to a no-op archive.
        if (
            (self.failed and not self.durable)
            or not getattr(self.host, 'private_cloud_sync_enabled', False)
            or (not self.durable and not self._admitted(request.uid, 'LIVE'))
        ):
            return
        if self.shared_receipts is None:
            self.shared_receipts = await self._negotiate_shared_receipts()
        if self.durable and (self.failed or any(key not in self.running for key in self.uncommitted)):
            await self._retry_pending()
        pack = self.packs.get(channel)
        if pack is not None and (
            pack.boundary(conversation_id, timestamp, len(raw))
            or (self.durable and len(self.frames.get(id(pack), [])) >= 4096)
        ):
            await self.flush(channel)
            pack = None
        if pack is None:
            pack = CapturePack(request.codec, request.sample_rate, 1)
            self.packs[channel] = pack
        previous_end = pack.end
        if self.durable:
            timestamp = monotonic_frame_start(timestamp, previous_end)
        tag = None
        offset = len(pack.data)
        pack.append(raw, conversation_id, timestamp, samples, decoded)
        if self.durable:
            sequence = self.sequence.get(channel, 0)
            self.sequence[channel] = sequence + 1
            self.frames.setdefault(id(pack), []).append(
                {
                    'sequence': sequence,
                    'byte_offset': offset,
                    'bytes': len(pack.data) - offset,
                    'start': timestamp,
                    'samples': samples,
                    'gap_before': previous_end is not None and abs(timestamp - previous_end) > 0.002,
                    'sha256': hashlib.sha256(raw).hexdigest(),
                    'source': source_frame,
                }
            )
            if (
                self._packet_tags
                and request.codec == 'opus'
                and request.sample_rate == 16000
                and channel == 0
                and getattr(self.host, 'is_multi_channel', None) is False
                and conversation_id
                and decoded
                and len(decoded) == samples * 2
            ):
                row = self.frames[id(pack)][-1]
                tag = ListenPacket(
                    request.uid,
                    conversation_id,
                    self.capture_session_id,
                    sequence,
                    offset,
                    samples,
                    row['sha256'],
                    hashlib.sha256(decoded).hexdigest(),
                )
        if (
            getattr(self.host, 'server_batch_only', False) is True
            and conversation_id
            and conversation_id not in self._server_audio_marked
        ):
            # The bytes are already retained in the active pack if this write fails;
            # teardown can still commit them. Only a proven never-received row may
            # be reclaimed by an expired recording lease.
            if not await run_blocking(
                db_executor,
                note_server_batch_audio_received,
                request.uid,
                conversation_id,
                **self._producer_kwargs(conversation_id),
            ):
                raise RuntimeError('server batch capture owner unavailable before first audio')
            self._server_audio_marked.add(conversation_id)
        # Queue bounded commits ahead of pusher's batched upload without
        # stalling capture/STT clocks.
        tracker = getattr(getattr(self.host, 'state', None), 'realtime_demand', None) if self.shared_receipts else None
        foreground = tracker is not None and tracker.reported and not tracker.in_background
        seconds = 15 if foreground and channel == 0 and source_frame else 60
        if (
            self.durable
            and pack.start is not None
            and pack.end is not None
            and pack.end - pack.start >= seconds - 0.0001
        ):
            await self.flush(channel)
        return tag

    def note_background_stt_risk(self) -> None:
        # A pack can fail after foreground resume or during disconnect. Keep
        # exposure for the receiver lifetime, never across client reconnects.
        if self.background_stt_exposed:
            BACKGROUND_STT_LAST_RISK.set(time.time())

    def _disable(self, reason: str):
        if self.durable:
            self.failed = True
            record_would_drop('raw_pack')
            self.note_background_stt_risk()
            record_failure('raw_commit')
            return
        if not self.failed:
            self.failed = True
            self.packs.clear()
            record_fallback(
                component='pusher',
                from_mode='raw_audio',
                to_mode='private_cloud_sync',
                reason=reason,
                outcome='degraded',
            )

    async def flush(self, channel: int):
        pack = self.packs.get(channel)
        if pack is None or not pack.data:
            return
        if len(self.inflight) >= 4:
            if not self.durable:
                self.packs.pop(channel, None)
                self._disable('capacity_exhausted')
                return
            BACKPRESSURE.labels(stage='raw_capacity').inc()
            record_would_drop('raw_capacity')
            self.note_background_stt_risk()
            done, _ = await asyncio.wait(tuple(self.inflight), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()  # Refusal propagates before removing the active pack.
        self.packs.pop(channel, None)
        if self.durable:
            self.uncommitted[id(pack)] = (pack, channel)
        self._start(pack, channel)

    def _start(self, pack, channel):
        self.running.add(id(pack))
        commit = self._commit(pack, channel)
        try:
            task = self.host.spawn(commit, name='raw_capture_commit')
        except BaseException:
            commit.close()
            self.running.discard(id(pack))
            self._disable('enqueue_failed')
            raise
        self.inflight.add(task)

        def finished(task):
            self.inflight.discard(task)
            self.running.discard(id(pack))
            if task.cancelled():
                self.failed = True
            else:
                task.exception()  # Kept in uncommitted and retried at the next barrier.

        task.add_done_callback(finished)

    async def _retry_pending(self):
        for key, (pack, channel) in list(self.uncommitted.items()):
            # Another pack can commit while an earlier retry awaits storage.
            if key in self.uncommitted and key not in self.running:
                # Retry one at a time, retaining the original bytes/identity.
                await self._commit(pack, channel)
        if self.inflight:
            done, _ = await asyncio.wait(tuple(self.inflight))
            for task in done:
                task.result()
        self.failed = False

    async def _commit(self, pack: CapturePack, channel: int):
        try:
            await self._write(pack, channel)
            self.uncommitted.pop(id(pack), None)
            self.frames.pop(id(pack), None)
        except Exception:
            self._disable('upload_failed')
            if self.durable:
                raise
        finally:
            self.running.discard(id(pack))
        await self._publish_ready_acks()

    def _checkpoint_pending(self, checkpoint: dict[int, int]) -> bool:
        for pack, channel in [*((pack, channel) for channel, pack in self.packs.items()), *self.uncommitted.values()]:
            frames = self.frames.get(id(pack), [])
            if frames and frames[0]['sequence'] < checkpoint.get(channel, 0):
                return True
        return False

    async def defer_ack(self, key: str, publish: Callable[[], Awaitable[None]]) -> None:
        """Release cumulative coverage only after its original audio commits.

        Keep at most two snapshots for each of 32 conversations. Refusal
        withholds the optional ACK (the client's WAL remains authoritative),
        never a captured frame.
        """
        if not getattr(self.host, 'private_cloud_sync_enabled', False) or not self.sequence:
            # No archive obligation is created without storage consent. An
            # empty checkpoint is not a receipt and must not release WAL via
            # the coverage ledger (including later HTTP coverage queries).
            raise RuntimeError('audio custody unavailable; producer remains unacknowledged')
        if key not in self.pending_acks and len(self.pending_acks) >= 32:
            raise RuntimeError('audio custody coverage queue full; producer remains unacknowledged')
        pending = self.pending_acks.setdefault(key, [])
        entry = (dict(self.sequence), publish)
        if len(pending) == 2:
            # Freeze the oldest checkpoint so continuous incoming transcripts
            # cannot move its goalposts forever. Coalesce only the successor.
            pending[-1] = entry
        else:
            pending.append(entry)
        await self._publish_ready_acks()

    async def _publish_ready_acks(self) -> None:
        for key, pending in list(self.pending_acks.items()):
            while self.pending_acks.get(key) is pending and pending and not self._checkpoint_pending(pending[0][0]):
                _, publish = pending.pop(0)
                if not pending:
                    self.pending_acks.pop(key)
                await publish()

    def coverage_custody(self, event: CaptureCommittedEvent) -> Iterator[dict]:
        """Yield only pinned manifest frames that intersect the named transcript range."""
        if event.channel != 'mono':
            return
        for window in self._custody_windows:
            if (
                window.receipt['conversation_id'] != event.conversation_id
                or window.recording_session_id != event.recording_session_id
            ):
                continue
            frames = []
            for row in window.frames:
                source = row['source']
                if (
                    source is not None
                    and row['samples'] > 0
                    and source['capture_root'] == event.capture_root
                    and str(source['clock_epoch']) == event.clock_epoch
                    and event.source_start <= source['source_frame'] < event.source_end
                ):
                    frames.append(row)
            if frames:
                yield window.model_copy(update={'frames': frames}).to_json()

    async def _write(self, pack: CapturePack, channel: int):
        request = self.host.request
        context = request.client_device_context
        raw, metadata = await run_blocking(
            storage_executor, pack.encoded, preserve_pcm=self.durable, compact_custody_pcm=self.durable
        )
        if (
            self.durable
            and (self.shared_receipts or framed_pack(request.uid))
            and all(frame['samples'] > 0 for frame in self.frames.get(id(pack), []))
        ):
            metadata.update(
                frame_schema=FRAME_SCHEMA, gap_count=sum(frame['gap_before'] for frame in self.frames.get(id(pack), []))
            )
        if self.shared_receipts and channel == 0 and metadata.get('frame_schema') == FRAME_SCHEMA:
            from utils.capture.shared_receipts import pack_index

            metadata.update(pack_index(self.frames.get(id(pack), [])))
        headers = getattr(request.websocket, 'headers', {})
        metadata.update(
            firmware=headers.get('x-omi-firmware-version'),
            frame_size='variable' if request.codec == 'opus' else 'sample-aligned',
            capture_sha256=hashlib.sha256(bytes(pack.data)).hexdigest(),
            app_version=getattr(context, 'app_version', None),
            device_model=headers.get('x-omi-device-model') or request.source,
            consent_state='private_cloud_sync_enabled',
            consent_version=headers.get('x-omi-audio-consent-version', 'unknown'),
            consent_scope='cloud_audio_storage',
            training_consent_state='unknown',
            channel_index=channel,
            capture_session_id=self.capture_session_id,
            clock_source='server_projected',
            gap_domain='server_projected_sample_clock',
            source_layout='multi-channel' if getattr(self.host, 'is_multi_channel', False) else 'mono',
        )
        # Unknown linkage is explicit rather than inventing a conversation.
        # These packs remain training captures, but cannot qualify playback.
        owner = pack.conversation_id or 'unlinked'
        if pack.start is None:
            raise ValueError('capture has no start clock')
        hour = int(pack.start // 3600)
        if self.durable:
            frames = self.frames.get(id(pack), [])
            first = frames[0]['sequence'] if frames else 0
            with self._privacy_lease(request.uid).operation('listen_archive_pack'):
                receipt = await run_blocking(
                    storage_executor,
                    commit_capture,
                    request.uid,
                    raw,
                    f'{owner}/{hour}/{channel}/{self.capture_session_id}/{first}',
                    metadata,
                    frames,
                )
            if pack.conversation_id and not getattr(self.host, 'is_multi_channel', False) and projection_debt_enabled():
                # A successful relay send is not proof that pusher consumed it.
                # Persist socket-independent, coalesced recovery work before
                # releasing this pack or publishing any phone custody receipt.
                # Failure keeps the exact pack/identity in uncommitted for retry.
                await run_blocking(db_executor, record_projection_rebuild.mark_due, request.uid, pack.conversation_id)
            SAMPLES.labels(stage='committed').inc(sum(frame['samples'] for frame in frames))
            if getattr(self.host, 'server_batch_only', False) is True and pack.conversation_id:
                # Zero-sample originals are retained above, but their arrival
                # clocks cannot expand or shrink the decoded-audio obligation.
                spans = [
                    (frame['start'], frame['start'] + frame['samples'] / request.sample_rate)
                    for frame in frames
                    if frame['samples'] > 0
                ]
                if spans:
                    outcome = await run_blocking(
                        db_executor,
                        note_server_batch_audio,
                        request.uid,
                        pack.conversation_id,
                        min(start for start, _ in spans),
                        max(end for _, end in spans),
                        **self._producer_kwargs(pack.conversation_id),
                    )
                    if outcome == 'finalized':
                        # commit_capture verified both immutable generations and published
                        # playback discovery. A late pack must still belong to this recording.
                        if receipt.conversation_id != pack.conversation_id or receipt.samples != sum(
                            frame['samples'] for frame in frames
                        ):
                            raise RuntimeError('late audio receipt does not match recording')
                        logging.getLogger(__name__).info('event=listen_batch_audio outcome=late_commit_retained')
                    elif outcome is not True:
                        raise RuntimeError('desktop batch capture owner unavailable')
            # A failed/disconnected delivery leaves the producer unacknowledged;
            # receipt loss is safe because the immutable media remains indexed.
            query = getattr(request.websocket, 'query_params', {})
            if query.get('audio_custody') == '1' and hasattr(self.host, 'send_event'):
                event = AudioCustodyEvent(
                    event_type='audio_custody',
                    client_session_id=getattr(self.host, 'client_conversation_id', None),
                    recording_session_id=getattr(self.host, 'recording_session_ids_by_conversation', {}).get(
                        pack.conversation_id
                    ),
                    receipt=receipt.to_dict(),
                    capture_root=self.capture_session_id,
                    channel=str(channel),
                    # Released clients validate a closed schema for receipt source triples.
                    frames=[_receipt_frame(row) for row in frames],
                )
                if (
                    channel == 0
                    and getattr(self.host, 'is_multi_channel', None) is False
                    and serving_for('CAPTURE_COVERAGE_MODE', request.uid)
                ):
                    mapped = [row for row in event.frames if row['source'] is not None and row['samples'] > 0]
                    if mapped:
                        self._custody_windows.append(event.model_copy(update={'frames': mapped}))
                self.host.send_event(event)
            return
        with self._privacy_lease(request.uid).operation('listen_archive_pack'):
            await run_blocking(
                storage_executor,
                archive_capture_bytes,
                request.uid,
                raw,
                'raw-live',
                f'{owner}/{hour}/{channel}/{pack.start:.6f}',
                metadata,
            )

    async def ensure_durable(self):
        """Await already scheduled window commits without flushing active packs.

        Relay sends can retire their PCM copy because the original remains in
        the archive. Only a complete window receipt releases client custody.
        """
        async with self.lock:
            if self.durable and (self.failed or any(key not in self.running for key in self.uncommitted)):
                await self._retry_pending()
            if self.inflight:
                done, pending = await asyncio.wait(tuple(self.inflight), timeout=15)
                if self.durable:
                    for task in done:
                        task.result()
                    if pending:
                        record_would_drop('raw_timeout')
                        self.note_background_stt_risk()
                        raise TimeoutError('audio custody not committed; producer remains unacknowledged')
                elif pending:
                    self._disable('timeout')
                    for task in pending:
                        task.cancel()
            if self.durable and self.uncommitted:
                raise RuntimeError('audio custody still pending; producer remains unacknowledged')

    async def close(self):
        # A real disconnect boundary commits the silence/partial-window tail.
        async with self.lock:
            for channel in list(self.packs):
                await self.flush(channel)
        await self.ensure_durable()

    async def finish_recording(self, conversation_id: str) -> None:
        """Commit one retired binding without flushing a continuing successor.

        The receiver's frame fence must already forbid further appends for this
        binding. Timeout/cancellation retains every pack and its tracked commit;
        neither is evidence that custody finished.
        """
        async with self.lock:
            for channel, pack in list(self.packs.items()):
                if pack.conversation_id == conversation_id:
                    await self.flush(channel)
            for key, (pack, channel) in list(self.uncommitted.items()):
                if pack.conversation_id == conversation_id and key not in self.running:
                    self._start(pack, channel)
            commits = tuple(self.inflight)
        if commits:
            done, _ = await asyncio.wait(commits, timeout=15)
            for task in done:
                task.result()
        if any(pack.conversation_id == conversation_id for pack, _ in self.uncommitted.values()):
            self.note_background_stt_risk()
            raise TimeoutError('retired recording custody remains pending')
