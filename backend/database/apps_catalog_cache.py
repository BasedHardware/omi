"""Redis copy of the public approved app catalog, stored zlib-compressed under its own key.

The catalog is ~10.8 MB of JSON (3,244 apps, prod 2026-12-10) and zlib shrinks it ~4.3x. It does not
reuse the JSON entry at `PUBLIC_APPROVED_APPS_CACHE_KEY`: a revision that predates this module reads
that entry through `redis_db.get_generic_cache` and would fail to parse compressed bytes, so during a
rolling deploy old revisions keep the JSON key and new revisions use this one. Deleting the catalog
clears both. Readers fall back to Firestore. Writers must confirm invalidation or report failure.
"""

import base64
import json
import logging
import zlib
from uuid import uuid4
from typing import Any, Dict, List, Optional, Union, cast

from database import redis_db
from database.redis_db import PUBLIC_APPROVED_APPS_CACHE_KEY, try_catch_decorator

logger = logging.getLogger(__name__)

PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY = 'cache:public_approved_apps:v3:zlib'
_CATALOG_GENERATION = 'cache:public_approved_apps:generation'
_ZLIB_JSON_MAGIC = b'omi-zlib-json:1:'


def encode_zlib_json(data: object) -> bytes:
    """Compact JSON, zlib-compressed, behind a magic prefix so readers can tell it from plain JSON."""
    payload = json.dumps(data, default=str, separators=(',', ':')).encode('utf-8')
    return _ZLIB_JSON_MAGIC + zlib.compress(payload, 6)


def decode_zlib_json(raw: Union[bytes, str]) -> Any:
    """Decode `encode_zlib_json` output; plain JSON (a pre-compression writer) is accepted as-is."""
    data = raw.encode('utf-8') if isinstance(raw, str) else raw
    if data.startswith(_ZLIB_JSON_MAGIC):
        data = zlib.decompress(data[len(_ZLIB_JSON_MAGIC) :])
    return json.loads(data)


def _catalog_key(generation: bytes | None) -> str:
    # A fill started before invalidation can only publish to its old generation.
    # Existing copies expire by TTL. Never serve an old revision's refill after a write.
    if generation:
        return f'{PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY}:{generation.hex()}'
    return PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY


@try_catch_decorator
def get_public_approved_apps_cache(generation: bytes | None = None) -> Optional[List[Dict[str, Any]]]:
    raw = redis_db.request_deadline_redis_client().get(_catalog_key(generation))
    if not raw:
        return None
    loaded = decode_zlib_json(raw)
    return cast(List[Dict[str, Any]], loaded) if isinstance(loaded, list) and loaded else None


@try_catch_decorator
def set_public_approved_apps_cache(apps: List[Dict[str, Any]], ttl: int, generation: bytes | None = None) -> None:
    redis_db.request_deadline_redis_client().set(_catalog_key(generation), encode_zlib_json(apps), ex=ttl)


@try_catch_decorator
def public_catalog_generation() -> bytes:
    """An empty generation predates the first invalidation. None means Redis is unavailable."""
    return redis_db.request_deadline_redis_client().get(_CATALOG_GENERATION) or b''


def _invalidate(client: Any) -> None:
    legacy_key = base64.b64encode(PUBLIC_APPROVED_APPS_CACHE_KEY.encode('utf-8')).decode('utf-8')
    # A process can miss pub/sub or be halfway through a fill when the write commits.
    with client.pipeline() as pipe:
        pipe.delete(PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY, f'cache:{legacy_key}')
        pipe.set(_CATALOG_GENERATION, uuid4().hex)
        pipe.execute()


def delete_public_approved_apps_cache() -> None:
    """Retry outside the primary pool. A failed retry must reach the writer."""
    try:
        _invalidate(redis_db.r)
    except Exception as error:
        logger.warning('Catalog invalidation retry on independent pool type=%s', type(error).__name__)
        _invalidate(redis_db.create_bounded_redis_client(1.0))
