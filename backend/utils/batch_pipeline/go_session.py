"""Forward an authenticated sync owner's normalized chunks and SQL poll."""

import base64
import hashlib
import hmac
import json
import os
import re
import time
from urllib.parse import urlsplit

import requests
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import fetch_id_token

from utils.batch_pipeline.go_engine import GoAdmissionUnavailable


def configured():
    return bool(os.getenv('GO_BATCH_SESSION_EDGE_KEY'))


def owner_pin(uid):
    from database.batch_engine_pin import read_pin
    from database.batch_pipeline_store import FirestoreStore
    from utils.sync.stage import current_stage

    store = FirestoreStore(f'batch_pipeline_{current_stage()}')
    owner = hashlib.sha256(uid.encode()).hexdigest()
    return store.run(lambda tx: read_pin(tx.get('owners', owner)))


async def admission_pin(uid, byok_enabled):
    """Read the owner fence only when the session transport can accept the upload."""
    if not configured() or byok_enabled:
        return None
    from utils.executors import db_executor, run_blocking

    pin = await run_blocking(db_executor, owner_pin, uid)
    return pin if pin.admits_go else None


def is_handle(handle):
    return re.fullmatch(r'bp_go_[a-f0-9]{64}', handle) is not None


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def chunk(audio, capture_at, route, metadata):
    return {'wav': base64.b64encode(audio).decode(), 'capture_at': capture_at, 'route': route, 'meta': metadata}


def _call(method, path, uid, payload=None, *, byok=None):
    origin = os.getenv('GO_BATCH_WORKERD_URL', '').strip().rstrip('/')
    audience = os.getenv('GO_BATCH_WORKERD_AUDIENCE', '').strip()
    secret = os.getenv('GO_BATCH_SESSION_EDGE_KEY', '').encode()
    parsed = urlsplit(origin)
    if (
        len(secret) < 32
        or not audience
        or parsed.scheme != 'https'
        or not parsed.hostname
        or parsed.username is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise GoAdmissionUnavailable('session workerd transport unavailable')
    subject = f'{_b64(uid.encode())}:{int(time.time()) + 30}'
    if byok is not None:
        subject += ":byok" if byok else ":platform"
    proof = _b64(hmac.digest(secret, f'{method}\n{path}\n{subject}'.encode(), hashlib.sha256))
    try:
        token = fetch_id_token(GoogleRequest(), audience)
        if not isinstance(token, str) or not token:
            raise ValueError('missing workerd identity token')
        with requests.request(
            method,
            origin + path,
            json=payload,
            headers={'Authorization': 'Bearer ' + token, 'X-Omi-Session-Owner': f'{subject}.{proof}'},
            timeout=(3, 30),
            allow_redirects=False,
            stream=True,
        ) as response:
            if response.status_code in {404, 410}:
                return None
            if response.status_code != 200:
                raise ValueError
            raw = response.raw.read(65537, decode_content=True)
            if len(raw) > 65536:
                raise ValueError
            reply = json.loads(raw)
            if not isinstance(reply, dict):
                raise ValueError
            return reply
    except Exception:
        raise GoAdmissionUnavailable('session workerd request unavailable') from None


def submit(uid, chunks, total_files, lane, *, byok):
    reply = _call(
        'POST',
        '/internal/batch/session-admissions',
        uid,
        {'version': 1, 'chunks': chunks, 'total_files': total_files, 'lane': lane},
        byok=byok,
    )
    if (
        reply is None
        or reply.get('version') != 1
        or reply.get('disposition') not in {'accepted', 'cache_hit'}
        or not isinstance(reply.get('upload_id'), str)
        or not is_handle(reply['upload_id'])
    ):
        raise GoAdmissionUnavailable('session admission has no accepted receipt')
    return reply


def status(uid, handle):
    if not is_handle(handle):
        return None
    reply = _call('GET', '/internal/batch/session-status/' + handle, uid)
    if reply is not None and reply.get('job_id') != handle:
        raise GoAdmissionUnavailable('session status receipt mismatch')
    return reply
