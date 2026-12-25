"""Canonical mono Opus leaves for pendant journal v1.

Both transport adapters must supply the authenticated principal separately. Nothing
in this module confers custody, authorizes an upload or releases a phone copy.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import struct
from dataclasses import dataclass

from utils.other.audio_opus import opus_packet_samples

PAGE_FRAMES = 3000
LEAF_FRAMES = 50
MAX_PACKET = 1275  # v1 pendant profile, one coded Opus frame per packet
MAX_ORDINAL = (1 << 53) - 1  # lossless in every supported JSON decoder
MAX_LEAVES = 60
MAX_BODY = 1024 * 1024
_MAGIC = b'omi.pendant.opus16k.mono.leaf\x00\x01'
_HEX32 = re.compile(r'[a-f0-9]{32}\Z')
_HEX64 = re.compile(r'[a-f0-9]{64}\Z')


def valid_hex_id(value: object, *, epoch: bool = False) -> bool:
    pattern = _HEX32 if epoch else _HEX64
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _uint(value: object, maximum: int) -> int:
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError('invalid unsigned journal coordinate')
    return value


@dataclass(frozen=True)
class Source:
    device: str
    epoch: str

    def __post_init__(self):
        if not valid_hex_id(self.device):
            raise ValueError('invalid device key')
        if not valid_hex_id(self.epoch, epoch=True):
            raise ValueError('invalid epoch')

    def prefix(self) -> bytes:
        return _MAGIC + bytes.fromhex(self.device) + bytes.fromhex(self.epoch)


@dataclass(frozen=True)
class Extent:
    start: int
    count: int
    sha256: str

    def __post_init__(self):
        _check_geometry(self.start, self.count)
        if not valid_hex_id(self.sha256):
            raise ValueError('invalid leaf digest')

    @property
    def end(self) -> int:
        return self.start + self.count

    @property
    def page(self) -> int:
        return self.start // PAGE_FRAMES


def _check_geometry(start: int, count: int):
    _uint(start, MAX_ORDINAL)
    _uint(count, LEAF_FRAMES)
    if count == 0 or start + count > MAX_ORDINAL or (start + count - 1) // PAGE_FRAMES != start // PAGE_FRAMES:
        raise ValueError('empty, overflowing or cross-page leaf')


def encode(source: Source, start: int, packets: tuple[object, ...]) -> tuple[Extent, bytes]:
    """Seal immutable packets. sample counts are in mono 16 kHz units, all integers big-endian."""
    _check_geometry(start, len(packets))
    buf = bytearray(source.prefix() + struct.pack('>QB', start, len(packets)))
    for packet in packets:
        if not isinstance(packet, bytes) or not 1 <= len(packet) <= MAX_PACKET:
            raise ValueError('invalid packet length')
        if packet[0] & 0x04:  # Opus TOC stereo bit
            raise ValueError('unsupported stereo packet')
        samples = opus_packet_samples(packet, 16000)
        buf.extend(struct.pack('>HH', samples, len(packet)))
        buf.extend(packet)
    return Extent(start, len(packets), hashlib.sha256(buf).hexdigest()), bytes(buf)


def verify(source: Source, extent: Extent, data: bytes) -> tuple[bytes, ...]:
    """Verify exact body consumption, original bytes and independently derived duration."""
    prefix = source.prefix() + struct.pack('>QB', extent.start, extent.count)
    if len(data) > len(prefix) + extent.count * (4 + MAX_PACKET) or not data.startswith(prefix):
        raise ValueError('leaf identity or length mismatch')
    offset = len(prefix)
    packets = []
    for _ in range(extent.count):
        if len(data) - offset < 4:
            raise ValueError('truncated packet geometry')
        samples, length = struct.unpack_from('>HH', data, offset)
        offset += 4
        if not 1 <= length <= MAX_PACKET or offset + length > len(data):
            raise ValueError('truncated packet')
        packet = data[offset : offset + length]
        if packet[0] & 0x04 or samples != opus_packet_samples(packet, 16000):
            raise ValueError('invalid packet geometry')
        packets.append(packet)
        offset += length
    if offset != len(data) or not hmac.compare_digest(hashlib.sha256(data).hexdigest(), extent.sha256):
        raise ValueError('leaf content mismatch')
    return tuple(packets)


def manifest(source: Source, offered: tuple[Extent, ...]) -> str:
    """Commit to the ordered, bounded sparse offer without interpreting a gap as coverage."""
    if not 1 <= len(offered) <= MAX_LEAVES:
        raise ValueError('invalid manifest size')
    digest = hashlib.sha256(b'omi.pendant.manifest\x00\x01' + source.prefix())
    end = -1
    for leaf in offered:
        if leaf.start < end:
            raise ValueError('overlap or reordered offer')
        digest.update(struct.pack('>QB', leaf.start, leaf.count) + bytes.fromhex(leaf.sha256))
        end = leaf.end
    return digest.hexdigest()


def placement(incoming: Extent, stored: tuple[Extent, ...]) -> str:
    """Classify overlap on a page. 'identical' still needs durable backing and current authority."""
    same = False
    for leaf in stored:
        if leaf.start < incoming.end and incoming.start < leaf.end:
            if same or leaf.start != incoming.start or leaf.count != incoming.count:
                return 'conflict'
            if not hmac.compare_digest(leaf.sha256, incoming.sha256):
                return 'conflict'
            same = True
    return 'identical' if same else 'missing'
