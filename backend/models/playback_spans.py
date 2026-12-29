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

PREFIX = 'z1:'
PAIR = struct.Struct('!dd')
MAX_PAIRS = 10_000  # Same per-file bound as playback.Timestamps.


def unpack_audio_file(file: Mapping[str, Any]) -> dict[str, Any]:
    """Return a logical file without expanding the stored row or the aliases copied into cards."""
    encoded = file.get('chunk_spans')
    if not isinstance(encoded, str):
        return cast(dict[str, Any], file)  # Firestore gives dicts; an unpacked file is the same object.
    keys = file.get('chunk_timestamps')
    if not encoded.startswith(PREFIX) or not isinstance(keys, list) or not 0 < len(keys) <= MAX_PAIRS:
        raise ValueError('invalid packed audio spans')
    size = PAIR.size * len(keys)
    stream = zlib.decompressobj()
    try:
        compressed = base64.b64decode(encoded[len(PREFIX) :], validate=True)
        raw = stream.decompress(compressed, size + 1)
    except (ValueError, zlib.error) as error:
        raise ValueError('invalid packed audio spans') from error
    if len(raw) != size or not stream.eof or stream.unused_data:
        raise ValueError('invalid packed audio span count')
    spans = []
    for start, end in PAIR.iter_unpack(raw):
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            raise ValueError('invalid packed audio bounds')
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
