"""Lossless Firestore representation of AudioFile spans. Timestamps always remain ordinary lookup keys.

``audio_files`` stays an array of file maps. A file's ``chunk_spans`` is the original list, or ``z1:`` followed by
the standard padded base64 of one zlib stream of big-endian binary64 (start, end) pairs in list order. The pairs
match ``chunk_timestamps`` in number. Go reads the same format in ``internal/platform/audiospans``. The API and
playback fingerprints always see the original list. Never infer times from the grouping gap or the duration.
"""

import base64
import math
import struct
from typing import Any, Mapping, cast
import zlib

from prometheus_client import Counter

DAMAGED = Counter(
    'omi_go_batch_session_audio_damaged_total',
    'Reads of invalid packed audio spans, including retries (playback-spans-z1, playback-damage-v2)',
)

PREFIX = 'z1:'
PAIR = struct.Struct('!dd')
MAX_PAIRS = 10_000  # Same per-file bound as playback.Timestamps.


class InvalidPackedSpans(ValueError):
    """The file has an unreadable packed list, distinct from a legacy file without spans."""


def unpack_audio_file(file: Mapping[str, Any], *, count_damage: bool = True) -> dict[str, Any]:
    """Return a logical file without expanding the stored row or the aliases copied into cards."""
    try:
        return _unpack(file)
    except InvalidPackedSpans:
        if count_damage:
            DAMAGED.inc()
        raise


def _unpack(file: Mapping[str, Any]) -> dict[str, Any]:
    encoded = file.get('chunk_spans')
    if not isinstance(encoded, str):
        return cast(dict[str, Any], file)  # Firestore gives dicts; an unpacked file is the same object.
    keys = file.get('chunk_timestamps')
    if not encoded.startswith(PREFIX) or not isinstance(keys, list) or not 0 < len(keys) <= MAX_PAIRS:
        raise InvalidPackedSpans('invalid packed audio spans')
    size = PAIR.size * len(keys)
    stream = zlib.decompressobj()
    try:
        compressed = base64.b64decode(encoded[len(PREFIX) :], validate=True)
        raw = stream.decompress(compressed, size + 1)
    except (ValueError, zlib.error) as error:
        raise InvalidPackedSpans('invalid packed audio spans') from error
    if len(raw) != size or not stream.eof or stream.unused_data:
        raise InvalidPackedSpans('invalid packed audio span count')
    spans = []
    for start, end in PAIR.iter_unpack(raw):
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            raise InvalidPackedSpans('invalid packed audio bounds')
        spans.append({'start': start, 'end': end})
    return {**file, 'chunk_spans': spans}


def pack_audio_file(file: dict) -> dict:
    """Only compress exact pairs from the projection. Leave legacy and custom representations unchanged."""
    spans = file.get('chunk_spans')
    keys = file.get('chunk_timestamps')
    if not isinstance(spans, list) or not isinstance(keys, list) or not 0 < len(spans) == len(keys) <= MAX_PAIRS:
        return file
    raw = bytearray()
    for span in spans:
        if not isinstance(span, dict) or span.keys() != {'start', 'end'}:
            return file
        start, end = span['start'], span['end']
        if not (
            isinstance(start, float)
            and isinstance(end, float)
            and math.isfinite(start)
            and math.isfinite(end)
            and end > start
        ):
            return file
        raw.extend(PAIR.pack(start, end))
    return {**file, 'chunk_spans': PREFIX + base64.b64encode(zlib.compress(raw)).decode('ascii')}


def display_audio(row: dict) -> dict:
    """Expand only for presentation. A damaged file cannot vouch for the combined artifact."""
    files = row.get('audio_files')
    if not isinstance(files, list):
        return row
    expanded = None
    for i, file in enumerate(files):
        if isinstance(file, dict) and isinstance(file.get('chunk_spans'), str):
            if expanded is None:
                expanded = files[:i]
            try:
                expanded.append(unpack_audio_file(file))
            except InvalidPackedSpans:
                continue
        elif expanded is not None:
            expanded.append(file)
    if expanded is None:
        return row
    shown = {**row, 'audio_files': expanded}
    if len(expanded) != len(files):
        shown['audio_status'] = 'sound unavailable'
        shown.pop('conversation_audio', None)
    return shown


def matches_projection(plain: dict, packed: dict) -> bool:
    """Compare the full file and the bits of both floats, including the sign of zero."""
    if packed is plain:
        return True  # Not eligible for packing.
    try:
        logical = _unpack(packed)
    except InvalidPackedSpans:
        return False
    return logical == plain and all(
        PAIR.pack(before['start'], before['end']) == PAIR.pack(after['start'], after['end'])
        for before, after in zip(plain['chunk_spans'], logical['chunk_spans'], strict=True)
    )
