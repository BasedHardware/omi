"""LEP1 admission and wire decoding for the private listen upstream."""

from dataclasses import dataclass
from ipaddress import ip_address, ip_network
import math
import os
from struct import Struct

from prometheus_client import Counter

_HEADER = Struct('<4sBBIHI')
_FRAME = Struct('<qHIH')
_VAD = Struct('<QH')
_PROBABILITY = Struct('<f')
TINY = 1
DECODE_FAILED = 2
VAD_PRESENT = 4
GAP = 8
# A flush can exceed its target by one maximum-size raw frame, claim and PCM
# frame. Bound the receiver independently of the ASGI server's message limit.
MAX_BATCH_BYTES = 512 * 1024
EDGE_SESSIONS = Counter('omi_listen_edge_sessions_total', 'LEP1 session outcomes at teardown', ['outcome'])
# A genuine zero must be distinguishable from missing instrumentation, including
# on the first scrape of a pod before a rare failure has occurred.
for _outcome in ('transcribed', 'no_transcript', 'batch_closed', 'batch_failed'):
    EDGE_SESSIONS.labels(_outcome)

BATCHES = Counter('omi_listen_edge_batches_total', 'LEP1 batches received', ['kind'])
VAD_ROTATIONS = Counter('omi_listen_edge_vad_rotations_total', 'Sealed VAD cohort rotations', ['cohort'])
VAD_SESSION_SECONDS = Counter('omi_listen_edge_vad_session_seconds_total', 'VAD cohort session seconds', ['cohort'])
VAD_SHADOW = Counter('omi_listen_edge_vad_shadow_windows_total', 'Compared LEP1 VAD windows', ['outcome'])


class EdgeProtocolError(ValueError):
    pass


def enabled(name: str, default: str = '0') -> bool:
    return os.environ.get(name, default).lower() in {'1', 'true'}


def trusted_peer(websocket) -> bool:
    headers = websocket.headers
    # Forwarded addresses can be installed in the ASGI scope by proxy middleware.
    if (
        headers.getlist('x-omi-edge') != ['lep1']
        or any(name in headers for name in ('x-omi-via-lb', 'x-forwarded-for', 'forwarded'))
        or not enabled('LISTEN_EDGE_ENABLED', '1')
        or websocket.client is None
    ):
        return False
    try:
        peer = ip_address(websocket.client.host)
        cidrs = os.environ.get('LISTEN_EDGE_TRUSTED_CIDRS', '').replace(',', ' ').split()
        networks = [ip_network(cidr) for cidr in cidrs]
        return any(peer in network for network in networks)
    except ValueError:
        return False


def admits_audio(codec: str, rate: int, channels: int, custom_stt: str) -> bool:
    return (
        channels == 1
        and custom_stt != 'enabled'
        and (rate == 16000 and codec in {'opus', 'opus_fs320', 'pcm16', 'pcm8'} or rate == 8000 and codec == 'pcm8')
    )


@dataclass(frozen=True)
class Frame:
    receipt: float
    raw: bytes
    claim: bytes
    pcm: bytes


@dataclass(frozen=True)
class Batch:
    seq: int
    rate: int
    flags: int
    frames: list[Frame]
    first_window: int = 0
    probabilities: tuple[float, ...] = ()


def decode_batch(data: bytes) -> Batch:
    if len(data) < _HEADER.size:
        raise EdgeProtocolError('truncated')
    if len(data) > MAX_BATCH_BYTES:
        raise EdgeProtocolError('too_large')
    magic, kind, flags, seq, count, rate = _HEADER.unpack_from(data)
    if magic != b'LEP1':
        raise EdgeProtocolError('bad_magic')
    if kind != 1:
        raise EdgeProtocolError('unknown_type')
    if flags & ~15:
        raise EdgeProtocolError('unknown_flags')
    special = flags & (TINY | DECODE_FAILED)
    if special == 3 or special and flags & (VAD_PRESENT | GAP):
        raise EdgeProtocolError('flag_conflict')
    if not count:
        raise EdgeProtocolError('empty_batch')
    if special and count != 1:
        raise EdgeProtocolError('flag_conflict')
    if rate not in (8000, 16000):
        raise EdgeProtocolError('bad_rate')
    if flags & VAD_PRESENT and rate != 16000:
        raise EdgeProtocolError('bad_vad')

    raw_start = _HEADER.size + count * _FRAME.size
    if raw_start > len(data):
        raise EdgeProtocolError('truncated')
    fields = list(_FRAME.iter_unpack(memoryview(data)[_HEADER.size : raw_start]))
    for _, raw_len, pcm_len, _ in fields:
        if (flags & TINY and (raw_len > 2 or pcm_len)) or (
            not flags & TINY and (raw_len <= 2 or flags & DECODE_FAILED and pcm_len)
        ):
            raise EdgeProtocolError('length_mismatch')
    claim_start = raw_start + sum(row[1] for row in fields)
    pcm_start = claim_start + sum(row[3] for row in fields)
    end = pcm_start + sum(row[2] for row in fields)
    if end > len(data):
        raise EdgeProtocolError('truncated')

    first_window = 0
    probabilities = ()
    if flags & VAD_PRESENT:
        if end + _VAD.size > len(data):
            raise EdgeProtocolError('truncated')
        first_window, windows = _VAD.unpack_from(data, end)
        if not windows:
            raise EdgeProtocolError('bad_vad')
        start = end + _VAD.size
        end = start + windows * _PROBABILITY.size
        if end > len(data):
            raise EdgeProtocolError('truncated')
        probabilities = tuple(probability for (probability,) in _PROBABILITY.iter_unpack(memoryview(data)[start:end]))
        if any(not math.isfinite(probability) or not 0 <= probability <= 1 for probability in probabilities):
            raise EdgeProtocolError('bad_vad')
    if end != len(data):
        raise EdgeProtocolError('trailing_bytes')

    frames = []
    for receipt_ns, raw_len, pcm_len, claim_len in fields:
        frames.append(
            Frame(
                receipt_ns / 1e9,
                data[raw_start : raw_start + raw_len],
                data[claim_start : claim_start + claim_len],
                data[pcm_start : pcm_start + pcm_len],
            )
        )
        raw_start += raw_len
        claim_start += claim_len
        pcm_start += pcm_len
    return Batch(seq, rate, flags, frames, first_window, probabilities)
