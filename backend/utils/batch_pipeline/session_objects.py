"""Generation-pinned artifacts for session-log GPU leases."""

import base64
import hashlib
import json
import re
from uuid import uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_MAX_AUDIO = 256 << 20


def _prefix(artifacts, item):
    owner = hashlib.sha256(item.owner_id.encode()).hexdigest()
    return f'batch-pipeline/{artifacts.namespace}/session-staging/owners/{owner}/{item.segment_id}/'


def _audio_path(artifacts, item):
    prefix = _prefix(artifacts, item)
    held = prefix.replace('/session-staging/owners/', '/session-held/owners/', 1)
    if item.audio_uri.startswith(f'gs://{artifacts.bucket_name}/{held}audio#'):
        return held + 'audio'
    return prefix + 'audio'


def is_session_item(artifacts, item):
    if not hasattr(item, 'engine_epoch') or not re.fullmatch(r'[0-9a-f]{64}', item.segment_id):
        return False
    return item.audio_uri.startswith(f'gs://{artifacts.bucket_name}/{_audio_path(artifacts, item)}#')


def fetch_session_audio(artifacts, item, *, timeout=30):
    if not is_session_item(artifacts, item):
        return artifacts.fetch_audio(item)
    _, _, generation = item.audio_uri.partition('#')
    if not generation.isascii() or not generation.isdecimal() or int(generation) <= 0:
        raise ValueError('session audio requires an immutable generation')
    blob = artifacts.bucket.blob(_audio_path(artifacts, item), generation=int(generation))
    sealed = blob.download_as_bytes(end=_MAX_AUDIO, if_generation_match=int(generation), timeout=timeout, retry=None)
    if len(sealed) > _MAX_AUDIO:
        raise ValueError('session audio exceeds the size limit')
    raw = base64.b64decode(sealed, validate=True)
    # Model-only consumers import startup without any storage credentials.
    from utils.encryption import derive_key

    opened = AESGCM(derive_key(item.owner_id)).decrypt(raw[:12], raw[12:], None)
    binding = f'audio:{item.segment_id}:'.encode()
    if not opened.startswith(binding):
        raise ValueError('session audio belongs to a different chunk')
    return opened[len(binding) :]


def persist_session_result(artifacts, item, payload):
    from utils.encryption import encrypt

    body = f'result:{item.segment_id}:' + json.dumps(payload, allow_nan=False, separators=(',', ':'))
    name = _prefix(artifacts, item) + 'results/' + uuid4().hex
    blob = artifacts.bucket.blob(name)
    blob.upload_from_string(
        encrypt(body, item.owner_id),
        content_type='application/octet-stream',
        if_generation_match=0,
        timeout=30,
        retry=None,
    )
    return f'gs://{artifacts.bucket_name}/{name}#{int(blob.generation)}'
