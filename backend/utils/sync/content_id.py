"""Stable, privacy-safe identities for sync batches across job re-uploads."""

import hashlib
import hmac
import os
from pathlib import Path
from typing import Iterable


def _content_secret() -> bytes:
    secret = os.getenv('SYNC_CONTENT_ID_SECRET') or os.getenv('ENCRYPTION_SECRET')
    if not secret:
        raise RuntimeError('SYNC_CONTENT_ID_SECRET or ENCRYPTION_SECRET is required for durable sync idempotency')
    return secret.encode()


def _content_id(secret: bytes, uid: str, claims: Iterable[tuple[str, str]]) -> str:
    canonical = '\n'.join(sorted(f'{name}:{digest}' for name, digest in claims))
    return hmac.new(secret, f'{uid}\n{canonical}'.encode(), hashlib.sha256).hexdigest()


def sync_content_id_from_claims(uid: str, claims: Iterable[tuple[str, str]]) -> str:
    return _content_id(_content_secret(), uid, claims)


def _file_digests(paths: Iterable[str]) -> list[tuple[str, str]]:
    file_digests = []
    for path in paths:
        digest = hashlib.sha256()
        with open(path, 'rb') as audio_file:
            while chunk := audio_file.read(1024 * 1024):
                digest.update(chunk)
        # The basename carries the capture timestamp/codec in the sync
        # protocol. Keep distinct recordings with identical bytes separate.
        file_digests.append((Path(path).name, digest.hexdigest()))
    return file_digests


def compute_sync_content_id(uid: str, paths: Iterable[str]) -> str:
    return _content_id(_content_secret(), uid, _file_digests(paths))


def compute_sync_content_ids(uid: str, paths: Iterable[str]) -> tuple[str, list[str]]:
    """Return the bundle and exact-file IDs from a single read of each file."""
    secret = _content_secret()
    claims = _file_digests(paths)
    bundle = _content_id(secret, uid, claims)
    return bundle, [bundle] if len(claims) == 1 else [_content_id(secret, uid, [claim]) for claim in claims]


def compute_sync_segment_id(uid: str, path: str) -> str:
    """Stable identity for one VAD segment across job-directory changes."""
    return compute_sync_content_id(uid, [path])
