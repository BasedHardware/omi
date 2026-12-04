"""Forward an authenticated sync owner's normalized chunks and SQL poll."""

import base64
import hashlib
import hmac
import json
import re
import struct
import time
from tempfile import TemporaryFile
from urllib.parse import urlsplit

import requests
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import fetch_id_token

from config.go_batch import session_edge_key, session_log_configured, workerd_endpoint
from utils.batch_pipeline.go_engine import GoAdmissionUnavailable

ADMISSION_PATH = '/internal/batch/session-admissions'
MAX_ADMISSION_BYTES = 156 << 20  # Leave headroom below workerd's 160 MiB body cap.
MAX_ADMISSION_UNIT_SECONDS = 3600  # Mono PCM16 at 16 kHz plus base64 fits in one request.
MAX_UPLOAD_CHUNKS = 128


def owner_pin(uid):
    from database.batch_engine_pin import read_pin
    from database.batch_pipeline_store import FirestoreStore
    from utils.sync.stage import current_stage

    store = FirestoreStore(f'batch_pipeline_{current_stage()}')
    owner = hashlib.sha256(uid.encode()).hexdigest()
    return store.run(lambda tx: read_pin(tx.get('owners', owner)))


async def admission_pin(uid, byok_enabled):
    """Read the owner fence only when the session transport can accept the upload."""
    if not session_log_configured() or byok_enabled:
        return None
    from utils.executors import db_executor, run_blocking

    pin = await run_blocking(db_executor, owner_pin, uid)
    return pin if pin.admits_go else None


def is_handle(handle):
    return re.fullmatch(r'bp_go_[a-f0-9]{64}', handle) is not None


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def _json_bytes(value):
    return json.dumps(value, separators=(',', ':'), allow_nan=False).encode()


class Upload:
    """Spool decoded chunks until the complete set of keys is known."""

    def __init__(self, uid):
        self.uid = uid
        self._owner = uid.encode()
        self._file = TemporaryFile()
        self._chunks: list[tuple[str, int]] = []

    def add(self, audio, capture_at, route, metadata):
        if len(self._chunks) >= MAX_UPLOAD_CHUNKS:
            raise ValueError('capture bundle exceeds the session chunk limit')
        # Matches session.Key, including the canonical representation of -0.0.
        key = hashlib.sha256(
            struct.pack('>Q', len(self._owner))
            + self._owner
            + struct.pack('>d', capture_at + 0.0)
            + hashlib.sha256(audio).digest()
        ).hexdigest()
        prefix = b'{"wav":"'
        suffix = b'",' + _json_bytes({'capture_at': capture_at, 'route': route, 'meta': metadata})[1:]
        wav = base64.b64encode(audio)
        self._file.write(prefix)
        self._file.write(wav)
        self._file.write(suffix)
        self._chunks.append((key, len(prefix) + len(wav) + len(suffix)))

    def __len__(self):
        return len(self._chunks)

    def close(self):
        self._file.close()

    def submit(self, total_files, lane):
        keys = sorted({key for key, _ in self._chunks})
        digest = keys[0] if len(keys) == 1 else hashlib.sha256(''.join(keys).encode()).hexdigest()
        handle = 'bp_go_' + digest
        envelope = _json_bytes({'version': 1, 'total_files': total_files, 'lane': lane, 'chunk_keys': keys})
        head, tail = envelope[:-1] + b',"chunks":[', b']}'
        budget = MAX_ADMISSION_BYTES - len(head) - len(tail)
        if any(length > budget for _, length in self._chunks):
            raise GoAdmissionUnavailable('session chunk exceeds the admission body limit')
        self._file.seek(0)
        part = []
        remaining = budget
        accepted = False
        for _, length in self._chunks:
            if length + bool(part) > remaining:
                accepted = _submit(self.uid, b''.join([head, b','.join(part), tail]), handle) or accepted
                part.clear()
                remaining = budget
            part.append(self._file.read(length))
            remaining -= length + (len(part) > 1)
        accepted = _submit(self.uid, b''.join([head, b','.join(part), tail]), handle) or accepted
        return {'upload_id': handle, 'disposition': 'accepted' if accepted else 'cache_hit'}


def _call(method, path, uid, payload=None, *, byok=None):
    origin, audience = workerd_endpoint()
    secret = session_edge_key().encode()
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
            data=payload,
            headers={
                'Authorization': 'Bearer ' + token,
                'X-Omi-Session-Owner': f'{subject}.{proof}',
                'Content-Type': 'application/json',
            },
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


def _submit(uid, body, handle):
    reply = _call('POST', ADMISSION_PATH, uid, body, byok=False)
    if (
        reply is None
        or reply.get('version') != 1
        or reply.get('disposition') not in {'accepted', 'cache_hit'}
        or reply.get('upload_id') != handle
    ):
        raise GoAdmissionUnavailable('session admission has no accepted receipt')
    return reply['disposition'] == 'accepted'


def status(uid, handle):
    if not is_handle(handle):
        return None
    reply = _call('GET', '/internal/batch/session-status/' + handle, uid)
    if reply is not None and reply.get('job_id') != handle:
        raise GoAdmissionUnavailable('session status receipt mismatch')
    return reply
