"""Writer-only packet provenance for one uninterrupted mono Listen decoder.

No lookup by time or PCM. The caller must retain the packet tags alongside PCM
and supply the original write receipts in stream order, starting at packet zero.
Run the verifier on a storage worker, never in the socket receive loop.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
import hashlib
import json
import re

from utils.other.audio_frame_table import FRAME_SCHEMA, MAX_FRAMES, MAX_MANIFEST_BYTES, validate_frames
from utils.other.audio_opus import _get_opuslib  # type: ignore[reportPrivateUsage]  # shared lazy binding
from utils.other.audio_outbox import AudioReceipt
from utils.other.raw_audio import MAX_PACK_BYTES, WAL_FORMAT, decode_capture, wal_packets


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True, slots=True)
class ListenPacket:
    owner: str
    conversation: str
    stream: str
    sequence: int
    byte_offset: int  # Includes the WAL length prefix.
    samples: int
    sha256: str
    pcm_sha256: str


@dataclass(frozen=True, slots=True)
class PacketCut:
    packet: ListenPacket
    offset: int  # PCM samples within this packet.
    samples: int


@dataclass(frozen=True, slots=True)
class _Part:
    receipt: AudioReceipt
    cut: PacketCut
    pack_offset: int
    byte_end: int


@dataclass(frozen=True, slots=True)
class ProjectedChunk:
    bucket: str
    path: str
    generation: int
    pcm_sha256: str
    window: AudioReceipt
    parts: tuple[_Part, ...]

    def bind(self, ref: dict) -> dict:
        """Clip a verified chunk to an already-selected OMIRECORD1 reference."""
        start, offset, count = (ref.get(key) for key in ('start_frame', 'offset_frame', 'frames'))
        if (
            type(start) is not int
            or start < 0
            or type(offset) is not int
            or offset < 0
            or type(count) is not int
            or count <= 0
            or type(ref.get('generation')) is not int
            or ref['generation'] < 0
            or type(ref.get('sample_rate')) is not int
            or ref['sample_rate'] != 16000
            or (ref.get('bucket'), ref.get('path'), ref['generation'], ref.get('pcm_sha256'))
            != (self.bucket, self.path, self.generation, self.pcm_sha256)
            or 'listen_packets_v1' in ref
            or 'pusher_window_v1' in ref
        ):
            raise ValueError('different processed reference')
        ranges: list[dict] = []
        cursor = covered = 0
        for part in self.parts:
            cut, receipt = part.cut, part.receipt
            left = max(offset, cursor)
            right = min(offset + count, cursor + cut.samples)
            within = cut.offset + left - cursor
            cursor += cut.samples
            if right <= left:
                continue
            packet = cut.packet
            if not ranges or ranges[-1]['path'] != receipt.path:
                ranges.append(
                    {
                        'bucket': receipt.bucket,
                        'path': receipt.path,
                        'generation': int(receipt.generation),
                        'sha256': receipt.sha256,
                        'manifest_path': receipt.manifest_path,
                        'manifest_generation': int(receipt.manifest_generation),
                        'manifest_sha256': receipt.manifest_sha256,
                        'stream': packet.stream,
                        'channel': 0,
                        'first_sequence': packet.sequence,
                        'byte_offset': packet.byte_offset,
                        'packet_offset': within,
                        'pack_offset': part.pack_offset + within,
                        'chunk_offset': left,
                        'start_frame': start + covered,
                        'frames': 0,
                    }
                )
            # The pinned manifest carries the individual packet hashes and lengths.
            ranges[-1].update(last_sequence=packet.sequence, byte_end=part.byte_end)
            ranges[-1]['frames'] += right - left
            covered += right - left
        if covered != count:
            raise ValueError('uncovered processed reference')
        return {**ref, 'listen_packets_v1': ranges, 'pusher_window_v1': self.window.to_dict()}


class PacketProjectionWriter:
    """Join explicit Pusher cuts to verified Listen packets, in order, once.

    read returns plaintext for the *specified generation* or raises. No client
    or network default. read_chunk must supply the matching create-only write's
    custody receipt. A failed join invalidates the decoder for this stream.
    """

    def __init__(
        self,
        owner: str,
        stream: str,
        archive_bucket: str,
        chunk_bucket: str,
        receipts: Iterable[AudioReceipt],
        read: Callable[[str, str, int], bytes],
        read_chunk: Callable[[str, str, int], tuple[bytes, AudioReceipt]],
    ):
        if not re.fullmatch('[0-9a-f]{32}', stream) or not archive_bucket or not chunk_bucket:
            raise ValueError('invalid projection scope')
        self.owner, self.stream = owner, stream
        self.archive_bucket, self.chunk_bucket = archive_bucket, chunk_bucket
        self.read = read
        self.read_chunk = read_chunk
        self._receipts = iter(receipts)
        self._decoder = _get_opuslib().Decoder(16000, 1)
        self._sequence = 0
        self._pusher_stream = None
        self._pusher_sequence = 0
        self._packets = iter(())
        self._current = None
        self._within = 0
        self._failed = False

    def _manifest(self, receipt: AudioReceipt):
        cid = receipt.conversation_id
        if (
            not cid
            or not re.fullmatch(r'[\w-]+', cid)
            or not re.fullmatch(r'[\w-]+', self.owner)
            or not re.fullmatch('[0-9a-f]{64}', receipt.sha256)
            or not re.fullmatch('[0-9a-f]{64}', receipt.manifest_sha256)
            or receipt.bucket != self.archive_bucket
            or type(receipt.samples) is not int
            or type(receipt.sample_rate) is not int
            or receipt.sample_rate != 16000
            or any(not re.fullmatch('[1-9][0-9]*', g) for g in (receipt.generation, receipt.manifest_generation))
        ):
            raise ValueError('invalid source receipt')
        prefix = f'audio-outbox/{self.owner}/{cid}/'
        if not receipt.manifest_path.startswith(prefix) or any(
            part in ('', '.', '..') for part in receipt.manifest_path.split('/')
        ):
            raise ValueError('invalid manifest path')
        body = self.read(receipt.bucket, receipt.manifest_path, int(receipt.manifest_generation))
        if len(body) > MAX_MANIFEST_BYTES or _digest(body) != receipt.manifest_sha256:
            raise ValueError('different source manifest')
        manifest = json.loads(body)
        capture, frames = manifest['capture'], manifest['frames']
        if (
            manifest.get('schema') != 'audio_custody_v1'
            or manifest['media'] != {k: getattr(receipt, k) for k in ('bucket', 'path', 'generation', 'sha256')}
            or capture['conversation_id'] != cid
            or capture.get('consent_state') != 'private_cloud_sync_enabled'
            or capture.get('clock_source') != 'server_projected'
            or capture['capture_start'] != receipt.start
            or type(capture['channel_index']) is not int
            or capture['channel_index'] != 0
            or type(capture['channels']) is not int
            or capture['channels'] != 1
            or capture['sample_rate'] != 16000
            or capture['pcm_sha256'] != receipt.pcm_sha256
            or type(capture['sequence_count']) is not int
            or capture['sequence_count'] != len(frames)
            or not frames
            or manifest.get('capture_end_checkpoint') != frames[-1]
            or validate_frames(frames, 16000) != receipt.samples
        ):
            raise ValueError('unbound source manifest')
        stream = capture['capture_session_id']
        if not re.fullmatch('[0-9a-f]{32}', stream):
            raise ValueError('invalid custody stream')
        name = f'{self.owner}/{cid}/{int(receipt.start // 3600)}/0/{stream}/{frames[0]["sequence"]}/'
        suffix = '.bin.enc' if receipt.path.endswith('.enc') else '.bin'
        if receipt.path != f'raw-live/{name}{receipt.sha256}{suffix}' or receipt.manifest_path not in {
            f'audio-outbox/{name}{digest}{suffix}' for digest in (receipt.sha256, receipt.manifest_sha256)
        }:
            raise ValueError('different packet stream')
        return capture, frames

    def _load(self, receipt):
        capture, frames = self._manifest(receipt)
        if (
            capture['capture_session_id'] != self.stream
            or capture['source_layout'] != 'mono'
            or capture['format'] != WAL_FORMAT
            or capture['codec'] != 'opus'
            or capture['capture_sha256'] != receipt.sha256
        ):
            raise ValueError('invalid Listen pack')
        raw = self.read(receipt.bucket, receipt.path, int(receipt.generation))
        if len(raw) > MAX_PACK_BYTES or _digest(raw) != receipt.sha256:
            raise ValueError('different source payload')
        return raw, frames

    def _decode_pack(self, conversation: str):
        receipt = next(self._receipts, None)
        if receipt is None or receipt.conversation_id != conversation:
            raise ValueError('missing Listen pack for this recording')
        sequence = self._sequence
        raw, frames = self._load(receipt)
        byte_offset = sample_offset = 0
        digest = hashlib.sha256()
        verified = []
        for frame, payload in zip(frames, wal_packets(raw), strict=True):
            size = 4 + len(payload)
            if (
                frame['sequence'] != sequence
                or type(frame['byte_offset']) is not int
                or frame['byte_offset'] != byte_offset
                or type(frame['bytes']) is not int
                or frame['bytes'] != size
                or frame['sha256'] != _digest(payload)
            ):
                raise ValueError('different source packet')
            pcm = self._decoder.decode(payload, 16000 * 120 // 1000)
            if frame['samples'] * 2 != len(pcm):
                raise ValueError('different decoded length')
            digest.update(pcm)
            packet = ListenPacket(
                self.owner,
                conversation,
                self.stream,
                sequence,
                byte_offset,
                frame['samples'],
                frame['sha256'],
                _digest(pcm),
            )
            byte_offset += size
            verified.append((receipt, packet, sample_offset, byte_offset, pcm))
            sample_offset += frame['samples']
            sequence += 1
        if digest.hexdigest() != receipt.pcm_sha256:
            raise ValueError('different continuous PCM')
        self._sequence = sequence
        return iter(verified)

    def _cuts(self, window, chunk, path):
        capture, frames = self._manifest(window)
        suffix = 'enc' if path.endswith('.enc') else 'bin'
        original = (
            f'chunks/{self.owner}/{window.conversation_id}/'
            f'{frames[0]["start"]:.3f}-{frames[-1]["start"]:.3f}.batch.{suffix}'
        )
        if (
            path != original
            or capture.get('frame_schema') != FRAME_SCHEMA
            or capture['codec'] not in ('pcm16', 'flac')
            or window.pcm_sha256 != _digest(chunk)
            or window.samples * 2 != len(chunk)
        ):
            raise ValueError('different Pusher window')
        raw = self.read(window.bucket, window.path, int(window.generation))
        if len(raw) > MAX_PACK_BYTES or _digest(raw) != window.sha256 or decode_capture(raw, capture) != chunk:
            raise ValueError('different Pusher media')
        if self._pusher_stream is None:
            self._pusher_stream = capture['capture_session_id']
        if capture['capture_session_id'] != self._pusher_stream:
            raise ValueError('changed Pusher stream')
        cursor = 0
        cuts = []
        for frame in frames:
            end = cursor + frame['samples'] * 2
            rows = frame.get('listen_cuts_v1')
            if (
                not rows
                or len(cuts) + len(rows) > MAX_FRAMES
                or frame['sequence'] != self._pusher_sequence
                or type(frame['byte_offset']) is not int
                or type(frame['bytes']) is not int
                or frame['byte_offset'] != cursor
                or frame['bytes'] != end - cursor
                or frame['sha256'] != _digest(chunk[cursor:end])
            ):
                raise ValueError('unbound Pusher run')
            run = [PacketCut(ListenPacket(**row['packet']), row['offset'], row['samples']) for row in rows]
            if sum(cut.samples for cut in run) != frame['samples']:
                raise ValueError('incomplete Pusher run')
            cuts.extend(run)
            cursor = end
            self._pusher_sequence += 1
        return cuts

    def project(self, conversation: str, path: str, generation: int) -> ProjectedChunk:
        """Use the create-only chunk write's pin and the cuts that produced it."""
        if self._failed:
            raise ValueError('invalidated packet stream')
        self._failed = True
        if (
            type(generation) is not int
            or generation <= 0
            or not re.fullmatch(r'[\w-]+', conversation)
            or not re.fullmatch(r'[\w-]+', self.owner)
            or not re.fullmatch(rf'chunks/{self.owner}/{conversation}/[0-9.-]+\.batch\.(bin|enc)', path)
        ):
            raise ValueError('invalid processed chunk')
        chunk, window = self.read_chunk(self.chunk_bucket, path, generation)
        if window.conversation_id != conversation or len(chunk) > MAX_PACK_BYTES:
            raise ValueError('invalid Pusher window')
        cuts = self._cuts(window, chunk, path)
        cursor = 0
        parts = []
        for cut in cuts:
            if self._current is None:
                self._current = next(self._packets, None)
                if self._current is None:
                    self._packets = self._decode_pack(conversation)
                    self._current = next(self._packets)
            receipt, packet, pack_offset, byte_end, pcm = self._current
            if (
                packet.conversation != conversation
                or cut.packet != packet
                or any(
                    type(n) is not int
                    for n in (cut.packet.sequence, cut.packet.byte_offset, cut.packet.samples, cut.offset, cut.samples)
                )
                or cut.offset != self._within
                or not 0 < cut.samples <= packet.samples - cut.offset
                or chunk[cursor : cursor + 2 * cut.samples] != pcm[2 * cut.offset : 2 * (cut.offset + cut.samples)]
            ):
                raise ValueError('different packet projection')
            parts.append(_Part(receipt, cut, pack_offset, byte_end))
            cursor += 2 * cut.samples
            self._within += cut.samples
            if self._within == packet.samples:
                self._within = 0
                self._current = None
        if cursor != len(chunk):
            raise ValueError('unmapped processed samples')
        self._failed = False
        return ProjectedChunk(self.chunk_bucket, path, generation, _digest(chunk), window, tuple(parts))
