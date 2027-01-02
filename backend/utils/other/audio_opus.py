import ctypes
import struct
from importlib import import_module
from typing import Any, List

opuslib: Any = None

# Opus encoding constants
OPUS_SAMPLE_RATE = 16000
OPUS_CHANNELS = 1
OPUS_FRAME_DURATION_MS = 20  # 20ms frames (standard for voice)
OPUS_FRAME_SIZE = OPUS_SAMPLE_RATE * OPUS_FRAME_DURATION_MS // 1000  # 320 samples per frame


def _get_opuslib() -> Any:
    global opuslib
    if opuslib is None:
        # Storage and packet inspection are shared by runtimes without native Opus.
        try:
            opuslib = import_module('opuslib')
        except Exception as exc:
            raise RuntimeError(
                'Opus support requires opuslib and the native libopus library. '
                'Install the OS-level Opus package before encoding or decoding .opus audio.'
            ) from exc
    return opuslib


def opus_decoder(sample_rate: int, channels: int) -> Any:
    return _get_opuslib().Decoder(sample_rate, channels)


def opus_packet_samples(packet: bytes, sample_rate: int) -> int:
    """Count samples from RFC 6716 TOC/framing bytes; no native decoder needed.

    This proves duration geometry only, not successful decoding of the payload.
    """
    if not packet or sample_rate not in {8000, 12000, 16000, 24000, 48000}:
        raise ValueError('invalid Opus packet header')
    config, code = packet[0] >> 3, packet[0] & 3
    if config >= 16:  # CELT: 2.5, 5, 10, 20 ms.
        per_frame = (sample_rate << (config & 3)) // 400
    elif config >= 12:  # Hybrid: 10, 20 ms.
        per_frame = (sample_rate << (config & 1)) // 100
    elif config & 3 == 3:  # SILK: 60 ms.
        per_frame = sample_rate * 60 // 1000
    else:  # SILK: 10, 20, 40 ms.
        per_frame = (sample_rate << (config & 3)) // 100
    if code == 3:
        if len(packet) < 2:
            raise ValueError('truncated Opus frame-count header')
        frames = packet[1] & 0x3F
    else:
        frames = 1 if code == 0 else 2
    samples = frames * per_frame
    if not frames or samples > sample_rate * 120 // 1000:
        raise ValueError('invalid Opus packet duration')
    return samples


def encode_pcm_to_opus(
    pcm_data: bytes,
    sample_rate: int = OPUS_SAMPLE_RATE,
    channels: int = OPUS_CHANNELS,
    complexity: int | None = None,
) -> bytes:
    """
    Encode PCM16 audio to Opus.

    Format: 4-byte little-endian packet count, then for each packet:
    2-byte little-endian length prefix followed by the Opus packet bytes.
    This allows exact reconstruction on decode.

    Args:
        pcm_data: Raw PCM16 audio bytes
        sample_rate: Sample rate in Hz (default 16000)
        channels: Number of audio channels (default 1)
        complexity: Encoder effort from 0 to 10; libopus picks 9 when unset

    Returns:
        Length-prefixed Opus packets as bytes
    """
    opus = _get_opuslib()
    encoder = opus.Encoder(sample_rate, channels, opus.APPLICATION_VOIP)
    if complexity is not None:
        # A variadic C call: arm64 macOS passes the value correctly only when the fixed parameters are declared.
        opus.api.encoder.libopus_ctl.argtypes = (ctypes.c_void_p, ctypes.c_int)
        encoder.complexity = complexity
    frame_size = sample_rate * OPUS_FRAME_DURATION_MS // 1000
    bytes_per_frame = frame_size * channels * 2  # 16-bit = 2 bytes per sample

    packets: List[bytes] = []
    offset = 0
    while offset + bytes_per_frame <= len(pcm_data):
        frame = pcm_data[offset : offset + bytes_per_frame]
        encoded = encoder.encode(frame, frame_size)
        packets.append(encoded)
        offset += bytes_per_frame

    # Encode remaining samples (pad with silence)
    if offset < len(pcm_data):
        remaining = pcm_data[offset:]
        padded = remaining + b'\x00' * (bytes_per_frame - len(remaining))
        encoded = encoder.encode(padded, frame_size)
        packets.append(encoded)

    # Pack: [packet_count (4 bytes)] + [original_pcm_len (4 bytes)] + [len (2 bytes) + data] per packet
    output: bytes = struct.pack('<I', len(packets))
    output += struct.pack('<I', len(pcm_data))
    for pkt in packets:
        output += struct.pack('<H', len(pkt)) + pkt

    return output


# 7200 s, the batch unit ceiling, in 20 ms packets: one stored object holds at most one unit.
MAX_OPUS_DECODE_PACKETS = 360_000


def decode_opus_to_pcm(opus_data: bytes, sample_rate: int = OPUS_SAMPLE_RATE, channels: int = OPUS_CHANNELS) -> bytes:
    """
    Decode length-prefixed Opus packets back to PCM16.

    Args:
        opus_data: Length-prefixed Opus packets (from encode_pcm_to_opus)
        sample_rate: Sample rate in Hz (default 16000)
        channels: Number of audio channels (default 1)

    Returns:
        Raw PCM16 audio bytes

    Raises:
        ValueError: If opus_data is too short or the header does not match the packets
    """
    if len(opus_data) < 8:
        raise ValueError(f"Opus data too short: {len(opus_data)} bytes (need at least 8 for header)")

    frame_size = sample_rate * OPUS_FRAME_DURATION_MS // 1000

    offset = 0
    packet_count = struct.unpack_from('<I', opus_data, offset)[0]
    offset += 4
    original_pcm_len = struct.unpack_from('<I', opus_data, offset)[0]
    offset += 4

    bytes_per_frame = frame_size * channels * 2
    if packet_count > MAX_OPUS_DECODE_PACKETS:
        raise ValueError(f"Opus packet count {packet_count} exceeds {MAX_OPUS_DECODE_PACKETS}")
    if packet_count * 2 > len(opus_data) - offset:
        raise ValueError(f"Truncated Opus data: {packet_count} packets cannot fit in {len(opus_data) - offset} bytes")
    if original_pcm_len % 2 != 0:
        raise ValueError(f"Invalid PCM16 length in Opus header: {original_pcm_len}")
    if packet_count > (original_pcm_len + bytes_per_frame - 1) // bytes_per_frame:
        raise ValueError(f"Opus header length {original_pcm_len} is too short for {packet_count} packets")

    packets: List[bytes] = []
    for i in range(packet_count):
        if offset + 2 > len(opus_data):
            raise ValueError(f"Truncated Opus data: expected packet {i}/{packet_count} length at offset {offset}")
        pkt_len = struct.unpack_from('<H', opus_data, offset)[0]
        offset += 2
        if offset + pkt_len > len(opus_data):
            raise ValueError(
                f"Truncated Opus data: packet {i} needs {pkt_len} bytes at offset {offset}, only {len(opus_data) - offset} available"
            )
        packets.append(opus_data[offset : offset + pkt_len])
        offset += pkt_len

    opus = _get_opuslib()
    decoder = opus.Decoder(sample_rate, channels)

    pcm_parts: List[bytes] = []
    for pkt_data in packets:
        decoded = decoder.decode(pkt_data, frame_size)
        pcm_parts.append(decoded)

    result = b''.join(pcm_parts)
    if original_pcm_len > len(result):
        raise ValueError(f"Opus header claims {original_pcm_len} PCM bytes, decoded {len(result)}")
    # Trim to original PCM length to remove padding from partial final frame
    if original_pcm_len > 0 and original_pcm_len < len(result):
        if len(result) - original_pcm_len >= bytes_per_frame:
            raise ValueError(f"Opus header length {original_pcm_len} would drop whole frames of {len(result)} bytes")
        result = result[:original_pcm_len]
    return result


OPUS_MAX_FRAME_MS = 120


def opus_decode_capacity(sample_rate: int) -> int:
    """Samples to hand `Decoder.decode` as its output-buffer size.

    Opus packets are self-describing: `frame_size` is only the capacity of the buffer the
    decoder writes into, and it never emits more samples than the packet actually holds, so
    a 10 ms frame still decodes to 10 ms under a larger buffer. Sizing it to the negotiated
    frame duration instead made libopus answer `buffer too small` for every longer frame a
    client sent, and the receiver dropped the whole session's audio one frame at a time.
    """
    return sample_rate // 1000 * OPUS_MAX_FRAME_MS
