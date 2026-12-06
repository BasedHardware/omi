"""Owner-fenced V4 signed URL signing and Redis caching for chat file thumbnails.

Owns read-time signing of `BUCKET_CHAT_FILES` thumbnail references (both
`FileChat.thumbnail` and desktop `message.metadata` attachments) so the bucket
can remain private with public access prevention enforced. Upholds the strict
owner-scoping constraint: a caller for `uid` may only receive signed URLs for
objects under `{uid}/`, never cross-tenant paths or traversal targets.
"""

import datetime
import json
import logging
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote, unquote, urlsplit

from database.redis_db import (
    cache_signed_url,
    get_cached_signed_url,
    get_cached_signed_url_ttl,
)
from utils.observability.fallback import record_fallback
from utils.other import storage
from utils.other.local_storage import iam_signing_kwargs, local_public_url

logger = logging.getLogger(__name__)

CHAT_FILES_SIGNED_URL_MINUTES = 6 * 24 * 60
# Reuse a cached signed URL only while it still has at least 48 h left so
# Flutter's URL-keyed image cache and macOS local history stay valid across
# sessions without minting fresh signatures on every list read.
CHAT_FILES_SIGNED_URL_MIN_REUSE_SECONDS = 2 * 24 * 60 * 60


def _chat_files_signed_urls_enabled() -> bool:
    return os.getenv('CHAT_FILES_SIGNED_URLS_ENABLED', 'true').strip().lower() not in {'0', 'false', 'no', 'off'}


def _chat_files_cache_key(bucket_name: str, blob_path: str) -> str:
    return f'{storage.CHAT_FILES_CACHE_PREFIX}/{bucket_name}/{blob_path}'


def _is_valid_chat_file_owner(uid: str) -> bool:
    return bool(uid) and '/' not in uid and '\\' not in uid and '\x00' not in uid and uid not in {'.', '..'}


def _validate_owned_chat_file_blob_path(uid: str, raw_path: str) -> Optional[str]:
    if not _is_valid_chat_file_owner(uid):
        return None
    if not raw_path or '\\' in raw_path or '\x00' in raw_path or raw_path.startswith('/'):
        return None
    parts = raw_path.split('/')
    if len(parts) < 2 or parts[0] != uid:
        return None
    if any(part in {'', '.', '..'} for part in parts):
        return None
    return '/'.join(parts)


def _classify_chat_file_thumbnail(uid: str, raw_thumbnail: str) -> Tuple[str, Optional[str]]:
    """Classify a stored thumbnail string into ('sign', blob_path), ('strip', None), or ('passthrough', raw).

    Canonical stored paths (`{uid}/{blob_name}`), legacy public GCS URLs for
    `chat_files_bucket`, and previously-signed GCS URLs for `chat_files_bucket`
    are parsed and owner-fenced to `uid`. Cross-tenant or traversal attempts
    targeting `chat_files_bucket` or bare relative paths are stripped to ''.
    Unrelated external or local-harness URLs pass through unchanged.
    """
    value = raw_thumbnail.strip()
    if not value:
        return 'strip', None

    if '://' not in value:
        blob_path = _validate_owned_chat_file_blob_path(uid, value)
        if blob_path is not None:
            return 'sign', blob_path
        return 'strip', None

    try:
        parsed = urlsplit(value)
    except ValueError:
        return 'strip', None
    if parsed.scheme.lower() not in {'http', 'https'}:
        return 'passthrough', value

    bucket_name = (storage.chat_files_bucket or '').strip()
    if not bucket_name:
        return 'passthrough', value

    host = (parsed.hostname or '').lower()
    raw_url_path: Optional[str] = None
    if host == 'storage.googleapis.com':
        prefix = f'/{bucket_name}/'
        if parsed.path.startswith(prefix):
            raw_url_path = unquote(parsed.path[len(prefix) :])
    elif host == f'{bucket_name.lower()}.storage.googleapis.com':
        raw_url_path = unquote(parsed.path.lstrip('/'))

    if raw_url_path is None:
        return 'passthrough', value

    blob_path = _validate_owned_chat_file_blob_path(uid, raw_url_path)
    if blob_path is not None:
        return 'sign', blob_path
    return 'strip', None


def sign_chat_file_thumbnail(uid: str, raw_thumbnail: Optional[str]) -> str:
    """Return a client-readable V4 signed URL for an owner-scoped chat file thumbnail."""
    if not raw_thumbnail:
        return ''

    action, target = _classify_chat_file_thumbnail(uid, raw_thumbnail)
    if action == 'passthrough':
        return target or ''
    if action == 'strip' or target is None:
        if raw_thumbnail.strip():
            logger.warning('chat_files thumbnail rejected by owner/path check')
        return ''

    bucket_name = (storage.chat_files_bucket or '').strip()
    if not bucket_name:
        return ''

    blob_path = target
    if not _chat_files_signed_urls_enabled():
        return local_public_url(bucket_name, blob_path) or (
            f'https://storage.googleapis.com/{bucket_name}/{quote(blob_path, safe="/")}'
        )

    cache_key = _chat_files_cache_key(bucket_name, blob_path)
    try:
        cached = get_cached_signed_url(cache_key)
        remaining = get_cached_signed_url_ttl(cache_key) if cached else 0
        if cached and remaining >= CHAT_FILES_SIGNED_URL_MIN_REUSE_SECONDS:
            return cached
    except Exception as e:
        logger.warning('chat_files signed URL cache read failed: %s', type(e).__name__)
        record_fallback(
            component='other',
            from_mode='chat_files_url_cache',
            to_mode='sign',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )

    try:
        bucket = storage.get_chat_files_bucket(bucket_name)
        blob = bucket.blob(blob_path)
        signer = iam_signing_kwargs(getattr(blob, 'client', None))
        lifetime = datetime.timedelta(minutes=CHAT_FILES_SIGNED_URL_MINUTES)
        signed_url: str = blob.generate_signed_url(version='v4', expiration=lifetime, method='GET', **signer)
    except Exception as e:
        logger.warning('chat_files signed URL generation failed: %s', type(e).__name__)
        record_fallback(
            component='other',
            from_mode='chat_files_signed_url',
            to_mode='empty',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return ''

    try:
        cache_signed_url(cache_key, signed_url, CHAT_FILES_SIGNED_URL_MINUTES * 60)
    except Exception as e:
        logger.warning('chat_files signed URL cache write failed: %s', type(e).__name__)
        record_fallback(
            component='other',
            from_mode='chat_files_url_cache_write',
            to_mode='skip',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )

    return signed_url


def sign_chat_file_dict(uid: str, file_data: Dict[str, Any]) -> Dict[str, Any]:
    """Return a shallow copy of a serialized FileChat dict with its thumbnail signed."""
    raw_thumb = file_data.get('thumbnail')
    if not raw_thumb or not isinstance(raw_thumb, str):
        return file_data
    signed_thumb = sign_chat_file_thumbnail(uid, raw_thumb)
    if signed_thumb == raw_thumb:
        return file_data
    updated = dict(file_data)
    updated['thumbnail'] = signed_thumb
    return updated


def _sign_metadata_entries(uid: str, entries: Any, thumb_keys: Tuple[str, ...]) -> bool:
    if not isinstance(entries, list):
        return False
    changed = False
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for key in thumb_keys:
            raw_thumb = entry.get(key)
            if not raw_thumb or not isinstance(raw_thumb, str):
                continue
            signed_thumb = sign_chat_file_thumbnail(uid, raw_thumb)
            if signed_thumb != raw_thumb:
                if signed_thumb:
                    entry[key] = signed_thumb
                else:
                    entry.pop(key, None)
                changed = True
    return changed


def sign_message_metadata_thumbnails(uid: str, metadata: Optional[str]) -> Optional[str]:
    """Re-sign attachment and resource-card thumbnails inside a desktop message's metadata JSON."""
    if not metadata or ('attachments' not in metadata and 'resources' not in metadata):
        return metadata
    try:
        root = json.loads(metadata)
    except (ValueError, TypeError):
        return metadata
    if not isinstance(root, dict):
        return metadata

    changed = _sign_metadata_entries(uid, root.get('attachments'), ('thumbnail',))
    changed = _sign_metadata_entries(uid, root.get('resources'), ('thumbnailURL', 'thumbnailUrl')) or changed
    return json.dumps(root) if changed else metadata


def sign_message_chat_thumbnails(uid: str, messages: Sequence[Any]) -> List[Any]:
    """Sign chat file thumbnails on serialized messages (`files` and desktop `metadata`).

    Non-dict rows pass through unchanged so `Message.deserialize_many_safe` can
    skip poisoned legacy rows without turning the whole page into a 500.
    """
    signed_messages: List[Any] = []
    for message in messages:
        if not isinstance(message, dict):
            signed_messages.append(message)
            continue

        raw_files = message.get('files')
        raw_metadata = message.get('metadata')
        files_list: Optional[List[Any]] = raw_files if isinstance(raw_files, list) and raw_files else None
        meta_str: Optional[str] = (
            raw_metadata
            if isinstance(raw_metadata, str) and ('attachments' in raw_metadata or 'resources' in raw_metadata)
            else None
        )
        if files_list is None and meta_str is None:
            signed_messages.append(message)
            continue

        updated: Optional[Dict[str, Any]] = None
        if files_list is not None:
            new_files: List[Any] = []
            files_changed = False
            for item in files_list:
                if isinstance(item, dict):
                    signed_item = sign_chat_file_dict(uid, item)
                    if signed_item is not item:
                        files_changed = True
                    new_files.append(signed_item)
                else:
                    new_files.append(item)
            if files_changed:
                updated = dict(message)
                updated['files'] = new_files

        if meta_str is not None:
            signed_meta = sign_message_metadata_thumbnails(uid, meta_str)
            if signed_meta != meta_str:
                if updated is None:
                    updated = dict(message)
                updated['metadata'] = signed_meta

        signed_messages.append(updated if updated is not None else message)
    return signed_messages
