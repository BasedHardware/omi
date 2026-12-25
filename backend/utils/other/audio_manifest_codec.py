"""Stored form of the custody manifest: plain JSON, or the same JSON gzipped.

Object metadata names the encoding. ``Content-Encoding`` is never set: storage
could then decompress on read and change the bytes a reader sees. Digests
always cover the plain JSON.
"""

import gzip
import zlib
from collections.abc import Mapping
from typing import Any

MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MANIFEST_ENCODING = 'manifest_encoding'
GZIP = 'gzip'


def encode_manifest(plain: bytes, metadata: Mapping[str, Any]) -> bytes:
    """Return the form the writer named in ``metadata``; plain when it named none."""
    encoding = metadata.get(MANIFEST_ENCODING)
    if encoding is None:
        return plain
    if encoding != GZIP:
        raise ValueError('unknown frame manifest encoding')
    return gzip.compress(plain, compresslevel=6, mtime=0)


def decode_manifest(data: bytes, metadata: Mapping[str, str] | None, limit: int = MAX_MANIFEST_BYTES) -> bytes:
    """Return the plain JSON from decrypted stored bytes, never inflating past ``limit``."""
    encoding = (metadata or {}).get(MANIFEST_ENCODING)
    if encoding is None:
        return data
    if encoding != GZIP:
        raise ValueError('unknown frame manifest encoding')
    stream = zlib.decompressobj(wbits=31)
    try:
        plain = stream.decompress(data, limit + 1)
    except zlib.error:
        raise ValueError('frame manifest encoding is corrupt') from None
    if len(plain) > limit:
        raise ValueError('frame manifest exceeds read bound')
    if not stream.eof or stream.unused_data:
        raise ValueError('frame manifest encoding is corrupt')
    return plain
