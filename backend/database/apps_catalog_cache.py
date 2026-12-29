"""Redis copy of the public approved app catalog, stored zlib-compressed under its own key.

The catalog is ~10.8 MB of JSON (3,244 apps, prod 2026-12-10) and zlib shrinks it ~4.3x. It does not
reuse the JSON entry at `PUBLIC_APPROVED_APPS_CACHE_KEY`: a revision that predates this module reads
that entry through `redis_db.get_generic_cache` and would fail to parse compressed bytes, so during a
rolling deploy old revisions keep the JSON key and new revisions use this one. Deleting the catalog
always clears both. Every helper fails open (errors are logged, readers fall back to Firestore).
"""

import base64
import json
import zlib
from uuid import uuid4
from typing import Any, Dict, List, Optional, Union, cast

from database import redis_db
from database.redis_db import PUBLIC_APPROVED_APPS_CACHE_KEY, try_catch_decorator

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


@try_catch_decorator
def get_public_approved_apps_cache() -> Optional[List[Dict[str, Any]]]:
    raw = redis_db.request_deadline_redis_client().get(PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY)
    if not raw:
        return None
    loaded = decode_zlib_json(raw)
    return cast(List[Dict[str, Any]], loaded) if isinstance(loaded, list) and loaded else None


@try_catch_decorator
def set_public_approved_apps_cache(apps: List[Dict[str, Any]], ttl: int) -> None:
    redis_db.request_deadline_redis_client().set(
        PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY, encode_zlib_json(apps), ex=ttl
    )


@try_catch_decorator
def public_catalog_generation() -> bytes:
    """An empty generation predates the first invalidation. None means Redis is unavailable."""
    return redis_db.request_deadline_redis_client().get(_CATALOG_GENERATION) or b''


@try_catch_decorator
def delete_public_approved_apps_cache() -> None:
    """Drop the compressed catalog and the legacy JSON entry older revisions still read."""
    legacy_key = base64.b64encode(PUBLIC_APPROVED_APPS_CACHE_KEY.encode('utf-8')).decode('utf-8')
    # A process can miss pub/sub or be halfway through a fill when the write commits.
    with redis_db.r.pipeline() as pipe:
        pipe.delete(PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY, f'cache:{legacy_key}')
        pipe.set(_CATALOG_GENERATION, uuid4().hex)
        pipe.execute()
