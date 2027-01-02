"""Private, bounded support bundles in the already bound private cloud bucket."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from google.api_core.exceptions import NotFound

from utils.other import storage


def _is_expired(blob: Any, now: datetime) -> bool:
    custom_time = getattr(blob, 'custom_time', None)
    return isinstance(custom_time, datetime) and custom_time <= now


def save_bundle(uid: str, bundle: bytes) -> str:
    ticket = secrets.token_hex(6).upper()
    bucket = storage.get_private_cloud_sync_bucket()
    path = f'diagnostics/{uid}/{ticket}.json'
    # The ticket lookup is private too. Neither object is served as a public URL.
    with storage.owner_storage_write_gate(uid, bucket):
        expires_at = datetime.now(timezone.utc) + timedelta(days=30)
        blob = bucket.blob(path)
        blob.custom_time = expires_at
        blob.upload_from_string(bundle, content_type='application/json')
        lookup = bucket.blob(f'diagnostics/tickets/{ticket}.json')
        lookup.custom_time = expires_at
        lookup.upload_from_string(json.dumps({'uid': uid, 'path': path}), content_type='application/json')
    return ticket


def read_bundle(ticket: str) -> dict[str, Any] | None:
    now = datetime.now(timezone.utc)
    bucket = storage.get_private_cloud_sync_bucket()
    lookup = bucket.blob(f'diagnostics/tickets/{ticket}.json')
    try:
        lookup.reload()
    except NotFound:
        return None
    if _is_expired(lookup, now):
        return None
    reference = json.loads(lookup.download_as_bytes())
    uid = reference['uid']
    path = reference['path']
    if not path.startswith(f'diagnostics/{uid}/') or not path.endswith(f'/{ticket}.json'):
        return None
    blob = bucket.blob(path)
    try:
        blob.reload()
    except NotFound:
        return None
    if _is_expired(blob, now):
        return None
    return json.loads(blob.download_as_bytes())
