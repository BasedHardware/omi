"""Negotiated Python Listen -> Pusher packet cuts, atomic with the PCM they describe."""

from dataclasses import replace
import hashlib
import math
import re
import struct

from utils.other.listen_packet_projection import ListenPacket, PacketCut

CAPABILITY = 'x-omi-listen-cuts'
OPCODE = 106
# Opcode, projected start, stream UUID, recording-id bytes, packet count.
_HEADER = struct.Struct('<Id16sHH')
_ROW = struct.Struct('<QIHHH32s32s')
MAX_CUTS = 512
# The framed manifest repeats the final checkpoint. Leave room for 4,096
# ordinary frame rows plus the longest permitted recording and owner IDs.
MAX_WINDOW_CUTS = 3072
PREFIX = struct.pack('<I', OPCODE)


def supported(socket) -> bool:
    try:
        return socket.response_headers.get(CAPABILITY) == '1'
    except (AttributeError, LookupError):  # Includes duplicate websocket headers.
        return False


def trim_prefix(cuts: list[PacketCut] | None, skip_bytes: int) -> list[PacketCut] | None:
    """The existing PCM reconciler decides the cut. Never round a byte offset."""
    if not cuts or skip_bytes < 0 or skip_bytes % 2:
        return None
    skip = skip_bytes // 2
    for index, cut in enumerate(cuts):
        if skip < cut.samples:
            return [replace(cut, offset=cut.offset + skip, samples=cut.samples - skip), *cuts[index + 1 :]]
        skip -= cut.samples
    return None


def encode_audio(uid, conversation, start, pcm, cuts):
    """An incomplete group keeps legacy PCM framing and has no provenance."""
    if not cuts or len(cuts) > MAX_CUTS or not conversation:
        return None
    name = conversation.encode()
    stream = cuts[0].packet.stream
    if (
        not re.fullmatch('[a-zA-Z0-9_-]{1,128}', uid)
        or not re.fullmatch('[a-zA-Z0-9_-]{1,128}', conversation)
        or not math.isfinite(start)
    ):
        return None
    data = bytearray(_HEADER.pack(OPCODE, start, bytes.fromhex(stream), len(name), len(cuts)))
    data.extend(name)
    samples = 0
    for cut in cuts:
        tag = cut.packet
        if (
            tag.owner != uid
            or tag.conversation != conversation
            or tag.stream != stream
            or not 0 <= cut.offset < cut.offset + cut.samples <= tag.samples <= 1920
        ):
            return None
        data.extend(
            _ROW.pack(
                tag.sequence,
                tag.byte_offset,
                tag.samples,
                cut.offset,
                cut.samples,
                bytes.fromhex(tag.sha256),
                bytes.fromhex(tag.pcm_sha256),
            )
        )
        samples += cut.samples
    if samples * 2 != len(pcm):
        return None
    data.extend(pcm)
    return data


def decode_audio(data, uid, conversation):
    opcode, start, stream, size, count = _HEADER.unpack_from(data)
    pos = _HEADER.size + size
    if (
        opcode != OPCODE
        or not math.isfinite(start)
        or not 0 < size <= 128
        or not 0 < count <= MAX_CUTS
        or not conversation
        or not re.fullmatch('[a-zA-Z0-9_-]{1,128}', uid)
        or not re.fullmatch('[a-zA-Z0-9_-]{1,128}', conversation)
        or data[_HEADER.size : pos] != conversation.encode()
    ):
        raise ValueError('unbound packet envelope')
    pcm = data[pos + count * _ROW.size :]
    cuts = []
    cursor = 0
    for _ in range(count):
        sequence, byte_offset, samples, offset, length, raw_hash, pcm_hash = _ROW.unpack_from(data, pos)
        pos += _ROW.size
        if not offset < offset + length <= samples <= 1920:
            raise ValueError('invalid packet cut')
        end = cursor + 2 * length
        if length == samples and hashlib.sha256(pcm[cursor:end]).digest() != pcm_hash:
            raise ValueError('packet PCM differs')
        packet = ListenPacket(
            uid, conversation, stream.hex(), sequence, byte_offset, samples, raw_hash.hex(), pcm_hash.hex()
        )
        cuts.append(PacketCut(packet, offset, length))
        cursor = end
    if cursor != len(pcm):
        raise ValueError('incomplete packet envelope')
    return start, pcm, cuts
