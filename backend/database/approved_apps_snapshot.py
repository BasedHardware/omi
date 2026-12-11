"""Reuse one process-local approved-apps snapshot while Redis confirms its version."""

import hashlib
import threading
from typing import Any

_DIGEST_BYTES = 16
_VERSION_LENGTH = 1 + 8 * _DIGEST_BYTES
_WHITESPACE_BITS = str.maketrans('01', ' \t')
_snapshot: bytes | None = None
_fetch_lock = threading.Lock()


def versioned(payload: str) -> str:
    """Prefix the digest as JSON whitespace so older readers can parse the same key."""
    digest = hashlib.blake2s(payload.encode(), digest_size=_DIGEST_BYTES).digest()
    bits = ''.join(f'{byte:08b}' for byte in digest)
    return '\n' + bits.translate(_WHITESPACE_BITS) + payload


def read(client: Any, key: str) -> bytes | None:
    global _snapshot
    version = client.getrange(key, 0, _VERSION_LENGTH - 1)
    if not version:
        return None
    if not version.startswith(b'\n'):
        return client.get(key)  # An older writer published plain JSON.
    with _fetch_lock:
        snapshot = _snapshot
        if snapshot is None or version != snapshot[:_VERSION_LENGTH]:
            # SET publishes the version and payload together. A replacement between
            # GETRANGE and GET carries its own version, so it cannot be mislabeled.
            snapshot = client.get(key)
            _snapshot = snapshot
    return snapshot
