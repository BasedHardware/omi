"""Forward an authenticated sync owner's normalized chunks and SQL poll."""

import base64
import hashlib
import hmac
import json
import logging
import re
import struct
import time
from functools import partial
from tempfile import TemporaryFile
from typing import Any
from urllib.parse import urlsplit

import httpx
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import fetch_id_token

from config.go_audio_saver import audio_saver_key
from config.go_batch import session_edge_key, workerd_endpoint
from config.record_seal_rules import overlap_trim_enabled
from utils.batch_pipeline.go_transport import (
    AdmissionFailure,
    GoAdmissionRefused,
    GoAdmissionUnavailable,
    read_workerd_receipt,
)
from utils.metrics import OMI_SYNC_DISPATCH_ATTEMPTS_TOTAL

logger = logging.getLogger(__name__)
# Never expose arbitrary remote headers or exception text to Cloud Logging.
_REJECTION_TAGS = frozenset(
    'owner_proof byok_disabled wire envelope manifest expired deleted privacy privacy_pending receipt_conflict '
    'record_busy record_timeout record_inventory privacy_unavailable invalid_input epoch_sealed store wav epoch generation funding route capture vendor_spans metadata'.split()
)


def _warn(status, reason):
    logger.warning('event=go_session_admission status=%d reason=%s', status, reason)


ADMISSION_PATH = '/internal/batch/session-admissions'
MAX_ADMISSION_BYTES = 156 << 20  # Leave headroom below workerd's 160 MiB body cap.
MAX_ADMISSION_UNIT_SECONDS = 3600  # Mono PCM16 at 16 kHz plus base64 fits in one request.
MAX_UPLOAD_CHUNKS = 128
ENVELOPE_BYTES = 64 << 10  # More than an upload's keys and fields can take beside its chunks.
# Per-operation workerd timeout (connect is 3 s). A record admission also has a
# wall-clock send deadline, so its whole request is bounded; see go_native_record.
HTTP_TIMEOUT_SECONDS = 30
# An external owner's upload must be accepted within this long of its send-time
# cohort check (SCA-9064): the owner proof expires then, and workerd enforces it.
ADMISSION_DEADLINE_SECONDS = 25
SEND_SLICE_BYTES = 1 << 20


def is_handle(handle):
    return re.fullmatch(r'bp_go_[a-f0-9]{64}', handle) is not None


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def _json_bytes(value):
    return json.dumps(value, separators=(',', ':'), allow_nan=False).encode()


def chunk_key(owner, audio, capture_at):
    return chunk_key_of(owner, hashlib.sha256(audio).digest(), capture_at)


def chunk_key_of(owner, digest, capture_at):
    # Matches session.Key, including the canonical representation of -0.0.
    return hashlib.sha256(
        struct.pack('>Q', len(owner)) + owner + struct.pack('>d', capture_at + 0.0) + digest
    ).hexdigest()


def successor_id(session):
    """The session that takes the later speech of a closed one (session.SuccessorID)."""
    return 'bss_' + hashlib.sha256(b'session-successor\0' + session.encode()).hexdigest()


def upload_handle(keys):
    digest = keys[0] if len(keys) == 1 else hashlib.sha256(''.join(keys).encode()).hexdigest()
    return 'bp_go_' + digest


def inventory_digest(chunks, primary):
    """Match recordaudio.Summary.InventoryDigest in capture order, including repeated pack fragments."""
    digest = hashlib.sha256()
    for chunk in chunks:
        for field in (chunk.get('bucket') or primary, chunk['path'], str(int(chunk['generation']))):
            digest.update(field.encode())
            digest.update(b'\0')
    return digest.hexdigest()


def retained_tail(chunks, primary, finishes):
    """The listing and Finish clocks workerd checks its own read against."""
    snapshot, current = (finish.timestamp() if finish is not None else 0 for finish in finishes)
    return {
        'inventory': inventory_digest(chunks, primary),
        'strict_overlap': not overlap_trim_enabled(),
        'snapshot': snapshot,
        'current': current,
    }


class RetainedRecord:
    """Prepare keys without admission, then submit only after the revision CAS."""

    def __init__(self, uid, source, byok):
        self.uid = uid
        self.wire: dict[str, Any] = {'version': 1, 'lane': 'fresh', 'kind': 'native_record', 'record_source': source}
        prepare = {**self.wire, 'record_source': {**source, 'prepare': True}}
        reply = _call('POST', ADMISSION_PATH, uid, _json_bytes(prepare), byok=byok)
        if not isinstance(reply, dict):
            raise GoAdmissionRefused('invalid retained record manifest')
        digest = reply.get('source_digest')
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise GoAdmissionRefused('invalid retained source digest')
        self.wire['record_source'] = {**source, 'source_digest': digest}
        keys = reply.get('chunk_keys') or []
        ranges = reply.get('record_ranges') or []
        if (
            not isinstance(keys, list)
            or not isinstance(ranges, list)
            or not 1 <= len(keys) <= MAX_UPLOAD_CHUNKS
            or len(set(keys)) != len(keys)
            or len(ranges) != len(keys)
            or any(not isinstance(key, str) or not re.fullmatch('[0-9a-f]{64}', key) for key in keys)
            or any(not isinstance(span, dict) or span.get('revision') != source['revision'] for span in ranges)
        ):
            raise GoAdmissionRefused('invalid retained record manifest')
        self._chunk_keys: list[str] = sorted(keys)
        self.wire.update(chunk_keys=keys, record_ranges=ranges, total_files=len(keys))

    def handle(self):
        return upload_handle(self._chunk_keys)

    def submit(self, *, record, send_by, grant):
        if record['finish'] is not None:
            self.wire['finish'] = record['finish']
        return _submit(
            self.uid, _json_bytes(self.wire), self.handle(), byok=record['byok'], send_by=send_by, grant=grant
        )


class Upload:
    """Spool decoded chunks until the complete set of keys is known."""

    def __init__(self, uid):
        self.uid = uid
        self._capture = None
        self._owner = uid.encode()
        self._file = TemporaryFile()
        self._chunks: list[tuple[str, int]] = []
        # Held chunks this upload repeats (SCA-10803) and their epoch; no audio is sent for them.
        self.covered: set[str] = set()
        self._epoch = None

    def add(self, audio, capture_at, route, metadata):
        if len(self._chunks) >= MAX_UPLOAD_CHUNKS:
            _warn(0, 'chunk_limit')
            raise ValueError('capture bundle exceeds the session chunk limit')
        key = chunk_key(self._owner, audio, capture_at)
        prefix = b'{"wav":"'
        suffix = b'",' + _json_bytes({'capture_at': capture_at, 'route': route, 'meta': metadata})[1:]
        wav = base64.b64encode(audio)
        self._file.write(prefix)
        self._file.write(wav)
        self._file.write(suffix)
        self._chunks.append((key, len(prefix) + len(wav) + len(suffix)))

    def __len__(self):
        return len(self._chunks)

    def fits_one_request(self):
        return sum(length + 1 for _, length in self._chunks) + ENVELOPE_BYTES <= MAX_ADMISSION_BYTES

    def close(self):
        self._file.close()

    def keys(self):
        return sorted({key for key, _ in self._chunks} | self.covered)

    def cover(self, keys, epoch):
        """Name held chunks whose samples the edge proved this upload repeats."""
        self.covered.update(keys)
        self._epoch = epoch

    _keys = keys

    def handle(self):
        return upload_handle(self.keys())

    def bind_capture(self, facts):
        """Upload-wide facts for the new conversation. Facts workerd would refuse never cost the audio."""
        encoded = _json_bytes(facts)
        if len(encoded) > MAX_CAPTURE_BYTES:  # An oversized place must not cost the v3 verdict or a held file's time.
            kept = {name: facts[name] for name in ('v3', 'hold_accepted_at') if facts.get(name)}
            encoded = _json_bytes(kept) if kept else None
        self._capture = encoded

    def submit(self, total_files, lane, *, content_id=None, record=None, send_by=None, byok=False, grant=None):
        """``record`` carries native_record evidence: ``ranges`` and an optional ``finish``.

        A record admission is one request or none. Splitting it would stage early
        parts that workerd could publish, or promote on a Finish, before the
        rest arrived; the caller keeps Python custody instead.

        ``send_by`` (epoch seconds) aborts the upload before its last byte once
        passed, so a slow link can never deliver a body after the caller's
        custody lease ends. Passed before any body byte is sent, the request is
        refused (``AdmissionNotSent``): workerd cannot have admitted it. It bounds
        every request of the upload, and no owner proof outlives it.

        ``byok`` signs BYOK funding into every request's owner proof; workerd
        stamps it on each chunk (#27933). No key is sent.

        ``grant`` is ``('funded' | 'recording' | seconds, 'YYYY-MM')``: the edge's one allowance
        decision. Workerd admits what it allows instead of reading the plan again; it
        is signed in its own header and ignored by an older workerd.
        """
        keys = self.keys()
        handle = self.handle()
        wire = {'version': 1, 'total_files': total_files, 'lane': lane, 'chunk_keys': keys}
        if content_id is not None:
            wire['content_id'] = content_id
        if self.covered:
            wire['covered_keys'] = sorted(self.covered)
            wire['engine_epoch'] = self._epoch
        if record is not None:
            # Native Record funding comes from the validated claim, not sync request keys.
            byok = record.get('byok') is True
            wire['kind'] = 'native_record'
            wire['record_ranges'] = record['ranges']
            if record.get('finish') is not None:
                wire['finish'] = record['finish']
        envelope = _json_bytes(wire)
        head, tail = envelope[:-1] + b',"chunks":[', b']}'
        budget = MAX_ADMISSION_BYTES - len(head) - len(tail)
        if any(length > budget for _, length in self._chunks):
            _warn(0, 'chunk_bytes')
            raise GoAdmissionRefused('session chunk exceeds the admission body limit')
        if record is not None and sum(length for _, length in self._chunks) + len(self._chunks) - 1 > budget:
            _warn(0, 'record_bytes')
            raise GoAdmissionRefused('native record exceeds one admission request')
        if send_by is not None and time.time() >= send_by:
            raise AdmissionNotSent('admission send deadline passed before sending')
        self._file.seek(0)
        part = []
        remaining = budget
        accepted = False
        for _, length in self._chunks:
            if length + bool(part) > remaining:
                accepted = (
                    _submit(
                        self.uid,
                        b''.join([head, b','.join(part), tail]),
                        handle,
                        allow_staged=True,
                        send_by=send_by,
                        byok=byok,
                        grant=grant,
                        capture=self._capture,
                    )
                    or accepted
                )
                part.clear()
                remaining = budget
            part.append(self._file.read(length))
            remaining -= length + (len(part) > 1)
        accepted = (
            _submit(
                self.uid,
                b''.join([head, b','.join(part), tail]),
                handle,
                send_by=send_by,
                byok=byok,
                grant=grant,
                capture=self._capture,
            )
            or accepted
        )
        return {'upload_id': handle, 'disposition': 'accepted' if accepted else 'cache_hit'}


class AdmissionPrivacyBlocked(GoAdmissionUnavailable):
    """Only an explicit workerd privacy fence. Native record custody remains ambiguous."""


class AdmissionPrivacyPending(GoAdmissionUnavailable):
    """Workerd refused the audio only until a running privacy cleanup settles. The same upload may retry."""


class AdmissionEpochSealed(GoAdmissionUnavailable):
    """Workerd rejected this request before inserting chunks. Earlier requests may exist."""


class AdmissionNotSent(GoAdmissionRefused):
    """The send deadline passed before any byte of the request left: nothing was admitted."""


class _NotSent(Exception):
    """The send deadline passed before any request body byte left this process."""


def _bounded(payload, send_by):
    for offset in range(0, len(payload), SEND_SLICE_BYTES):
        if time.time() >= send_by:
            if offset == 0:
                raise _NotSent
            # Part of the body left: ambiguous to the caller, never a refusal.
            raise TimeoutError('admission send deadline passed')
        yield payload[offset : offset + SEND_SLICE_BYTES]


def _submit_failure(status, phase, error, detail=None):
    """Classify the edge failure independently of the workerd rejection tag."""
    if status == 422:
        if phase == 'receipt_conflict':
            return AdmissionFailure.RECEIPT_CONFLICT
        if phase != 'http' and detail:
            # Only the closed 422 subset may reach logs and metrics, even with a newer workerd.
            try:
                return AdmissionFailure(f'invalid_{detail}')
            except ValueError:
                pass
        return AdmissionFailure.INVALID
    if status not in (0, 200):
        return {
            401: AdmissionFailure.UNAUTHORIZED,
            403: AdmissionFailure.FORBIDDEN,
            404: AdmissionFailure.MISSING,
            410: AdmissionFailure.GONE,
        }.get(status, AdmissionFailure.HTTP)
    if phase == 'identity':
        return AdmissionFailure.IDENTITY
    if isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout)):
        return AdmissionFailure.CONNECT
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return AdmissionFailure.TIMEOUT
    if status == 200 and not isinstance(error, httpx.TransportError):
        return AdmissionFailure.RECEIPT_BODY
    return AdmissionFailure.TRANSPORT


# A workerd built before these facts ignores the header. Its body decoder would refuse them.
CAPTURE_HEADER = 'X-Omi-Session-Capture'
MAX_CAPTURE_BYTES = 4096
AUDIO_CLAIM_LIMIT = 64
AUDIO_CLAIM_PATH = '/internal/batch/session-audio-claim'
AUDIO_PATH = '/internal/batch/session-audio'
AUDIO_SAVED_PATH = '/internal/batch/session-audio-saved'
AUDIO_OWNED_PATH = '/internal/batch/session-audio-owned'
AUDIO_PIECES_PER_CALL = 5000
PIECES_PATH = '/internal/batch/session-pieces'
EVIDENCE_PATH = '/internal/batch/session-evidence'
MAX_EVIDENCE_BYTES = 64 << 20  # workerd stops adding results at 4 MiB, but always sends the first one.
PAID_RELEASE_PATH = '/internal/batch/session-paid-release'
COVER_DUE_PATH = '/internal/batch/session-cover-due'
USAGE_PATH = '/internal/batch/session-usage'
PAID_RELEASE_STATES = frozenset({'processing', 'none', 'capped', 'unpaid'})


def _call(
    method,
    path,
    uid,
    payload=None,
    *,
    byok=None,
    send_by=None,
    timeout: float = HTTP_TIMEOUT_SECONDS,
    token_timeout=None,
    grant=None,
    capture=None,
    replay=False,
    limit=65536,
) -> dict[str, Any] | None:
    origin, audience = workerd_endpoint()
    secret = session_edge_key().encode()
    if not secret and method == 'POST' and path in (AUDIO_CLAIM_PATH, AUDIO_PATH, AUDIO_SAVED_PATH, AUDIO_OWNED_PATH):
        secret = audio_saver_key().encode()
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
        if path == ADMISSION_PATH:
            _warn(0, 'configuration')
        raise GoAdmissionUnavailable('session workerd transport unavailable')
    expires = int(time.time()) + 30
    if send_by is not None:
        expires = min(expires, int(send_by))  # workerd refuses the proof, and so the upload, after it
    subject = f'{_b64(uid.encode())}:{expires}'
    if byok is not None:
        subject += ":byok" if byok else ":platform"
    proof = _b64(hmac.digest(secret, f'{method}\n{path}\n{subject}'.encode(), hashlib.sha256))
    grant_header = {}
    if grant is not None and (byok is False or path == PAID_RELEASE_PATH):
        # Its own header, signed over the proof's subject: an older workerd never reads it.
        claim = f'{grant[0]}:{grant[1]}'
        signature = _b64(
            hmac.digest(secret, f'allowance\n{method}\n{path}\n{subject}\n{claim}'.encode(), hashlib.sha256)
        )
        grant_header = {'X-Omi-Allowance': f'{claim}.{signature}'}
    status = 0
    reason = 'identity'
    detail = None
    try:
        token = fetch_id_token(
            GoogleRequest() if token_timeout is None else partial(GoogleRequest(), timeout=token_timeout), audience
        )
        if send_by is not None and time.time() >= send_by:
            raise _NotSent
        if not isinstance(token, str) or not token:
            raise ValueError('missing workerd identity token')
        reason = 'transport'
        with httpx.stream(
            method,
            origin + path,
            content=payload if send_by is None or payload is None else _bounded(payload, send_by),
            headers={
                'Authorization': 'Bearer ' + token,
                'X-Omi-Session-Owner': f'{subject}.{proof}',
                **grant_header,
                **({'X-Omi-Session-Replay': '1'} if replay else {}),
                'Content-Type': 'application/json',
                **({CAPTURE_HEADER: _b64(capture)} if capture else {}),
            },
            timeout=httpx.Timeout(timeout, connect=min(3, timeout)),
            follow_redirects=False,
        ) as response:
            status = response.status_code
            if status == 409 and path == RETRY_PATH:
                return {'version': 1, 'refused': True}
            if status == 409 and (replay or path == '/internal/batch/session-receipt'):
                raise AdmissionPrivacyBlocked('deleted session receipt')
            # A paid release must not read a workerd without the route as done: only 410 is final there.
            if path != ADMISSION_PATH and (status == 410 or (status == 404 and path != PAID_RELEASE_PATH)):
                return None
            if status != 200:
                tag = response.headers.get('X-Omi-Session-Rejection')
                reason = tag if tag in _REJECTION_TAGS else 'http'
                if path == ADMISSION_PATH and status == 422:
                    detail = response.headers.get('X-Omi-Session-Rejection-Detail')
                raise ValueError
            reason = 'receipt'
            reply = json.loads(read_workerd_receipt(response, limit))
            if not isinstance(reply, dict):
                raise ValueError
            return reply
    except AdmissionPrivacyBlocked:
        raise
    except Exception as error:
        if isinstance(error, _NotSent):
            raise AdmissionNotSent('session admission send deadline passed before sending') from None
        failure = _submit_failure(status, reason, error, detail)
        if path == ADMISSION_PATH:
            if isinstance(error, (TimeoutError, httpx.TimeoutException)):
                reason = 'timeout'
            _warn(status, reason)
            if status == 503 and reason in {'record_busy', 'record_timeout'}:
                # Workerd only sends these before publication. A lost reply remains ambiguous.
                raise GoAdmissionRefused(
                    'retained record refused before admission', reason=failure, rejection=reason
                ) from None
            if status == 503 and reason == 'epoch_sealed':
                # Only a single-request native claim can hand back on this proof.
                raise AdmissionEpochSealed('session epoch sealed', reason=failure) from None
            if status == 503 and reason == 'privacy_pending':
                raise AdmissionPrivacyPending('session admission waits for a privacy cleanup', reason=failure) from None
            if status == 410 and reason in {'deleted', 'privacy'}:
                raise AdmissionPrivacyBlocked('session admission blocked by privacy fence') from None
        # Workerd answers 401 only before admission or after an expired admission rolled back.
        if status in {401, 403, 422}:
            raise GoAdmissionRefused('session workerd refused the request', reason=failure) from None
        rejection = reason if status and reason in _REJECTION_TAGS else ''
        raise GoAdmissionUnavailable(
            'session workerd request unavailable', reason=failure, rejection=rejection
        ) from None


RETRY_PATH = '/internal/batch/session-retry'


def owner_retry(uid, conversation_id):
    reply = _call('POST', RETRY_PATH, uid, _json_bytes({'conversation_id': conversation_id}), timeout=15)
    if reply is None:
        return 404
    if reply.get('refused') is True:
        return 409
    if reply.get('version') != 1 or reply.get('home_step') != 'transcribing':
        raise GoAdmissionUnavailable('invalid retry receipt')
    return 200


def record_summary_delivery(uid, session_id, conversation_id, committed_at):
    """One bounded telemetry call on the existing authenticated session transport."""
    body = {'session_id': session_id, 'conversation_id': conversation_id, 'committed_at': committed_at.isoformat()}
    reply = _call(
        'POST', '/internal/batch/session-summary-delivery', uid, _json_bytes(body), timeout=1.5, token_timeout=1
    )
    return bool(reply and reply.get('recorded') is True)


def cover_due(after, limit):
    """Look at the next owners by ID: ``([[oldest arrival, uid], ...] of those at risk, where to go on)``.

    At risk is held audio that expires within a day, or expired and is still stored. An empty
    second value is the end. The list spans owners, so workerd checks this service's identity and there is no owner proof.
    """
    origin, audience = workerd_endpoint()
    status = 0
    phase = 'identity'
    started = time.monotonic()
    try:
        token = fetch_id_token(partial(GoogleRequest(), timeout=2), audience)
        phase = 'transport'
        response = httpx.post(
            origin + COVER_DUE_PATH,
            json={'version': 1, 'after': after, 'limit': limit},
            headers={'Authorization': f'Bearer {token}'},
            timeout=30,
            follow_redirects=False,
        )
        status = response.status_code
        response.raise_for_status()
        reply = response.json()
        if reply['version'] != 1:
            raise ValueError
        return [[float(owner['oldest']), str(owner['uid'])] for owner in reply['owners'] or []], str(reply['next'])
    except Exception as error:
        reason = _submit_failure(status, phase, error)
        logger.warning(
            'event=go_cover_list reason=%s status=%d elapsed_ms=%d resumed=%d',
            reason.value,
            status,
            int((time.monotonic() - started) * 1000),
            bool(after),
        )
        raise GoAdmissionUnavailable('cover listing unavailable', reason=reason) from None


def release_paid_held(uid, key, *, timeout, dry_run=False, grant=None):
    """Release a covered owner's held audio under the signed allowance decision; without one workerd reads the plan.

    A dry run answers what the release would do and writes nothing. None when workerd has
    erased the owner. Raises GoAdmissionUnavailable when the call may be retried.
    """
    body = {'key': key, 'dry_run': True} if dry_run else {'key': key}
    reply = _call('POST', PAID_RELEASE_PATH, uid, _json_bytes(body), timeout=timeout, token_timeout=2, grant=grant)
    if reply is None:
        return None
    if (
        reply.get('version') != 1
        or reply.get('state') not in PAID_RELEASE_STATES
        or type(reply.get('chunks')) is not int
        or not isinstance(reply.get('seconds'), (int, float))
    ):
        raise GoAdmissionUnavailable('paid release receipt mismatch')
    return reply


def usage(uid):
    """``{'periods': {period: seconds}, 'fresh': {...}, 'metered': {...}}`` of ordinary speech workerd settled for the owner, or None."""
    reply = _call('GET', USAGE_PATH, uid, timeout=5, token_timeout=2)
    if not (isinstance(reply, dict) and reply.get('version') == 1 and isinstance(reply.get('periods'), dict)):
        return None
    fresh = reply.get('fresh')
    metered = reply.get('metered')
    return {
        'periods': reply['periods'],
        'fresh': fresh if isinstance(fresh, dict) else {},
        'metered': metered if isinstance(metered, dict) else {},
    }


def native_record_ready(uid: str, *, declared_server_batch=False) -> bool:
    """Only a serving Record handler can justify a new owner handoff."""
    try:
        reply = _call('GET', '/internal/batch/session-native-ready', uid, timeout=3, token_timeout=2)
    except GoAdmissionUnavailable:
        return False
    return bool(
        reply
        and type(reply.get('version')) is int
        and reply['version'] == 1
        and reply.get('native_record') is True
        and (not declared_server_batch or reply.get('declared_server_batch') is True)
    )


def require_ready_transport(uid):
    """An operator handoff must prove both the route and the shared owner key."""
    from database.batch_engine_pin import GoCohortRefused
    from utils.observability.batch_rollout import RefusalCause

    try:
        reply = _call('GET', '/internal/batch/session-ready', uid)
    except GoAdmissionUnavailable:
        raise GoCohortRefused('Go session readiness probe failed', cause=RefusalCause.READINESS) from None
    if reply != {'version': 1, 'ready': True}:
        raise GoCohortRefused('Go session readiness probe failed', cause=RefusalCause.READINESS)


def _count_dispatch(mode):
    try:
        OMI_SYNC_DISPATCH_ATTEMPTS_TOTAL.labels(mode=mode, app_build='unknown').inc()
    except Exception:
        logger.warning('event=sync_dispatch_metric_failed')


def _submit(uid, body, handle, *, allow_staged=False, send_by=None, byok=False, grant=None, capture=None):
    bound = {} if send_by is None else {'send_by': send_by}
    if grant is not None:
        bound['grant'] = grant
    if capture:
        bound['capture'] = capture
    try:
        reply = _call('POST', ADMISSION_PATH, uid, body, byok=byok, **bound)
    except (GoAdmissionRefused, AdmissionEpochSealed, AdmissionPrivacyPending, AdmissionPrivacyBlocked):
        _count_dispatch('refused')
        raise
    except GoAdmissionUnavailable as error:
        # These failures precede delivery. A lost reply may already have committed.
        unsent = error.reason in (AdmissionFailure.PREFLIGHT, AdmissionFailure.IDENTITY, AdmissionFailure.CONNECT)
        _count_dispatch('refused' if unsent else 'enqueue_uncertain')
        raise
    dispositions = {'accepted', 'cache_hit', 'staged'} if allow_staged else {'accepted', 'cache_hit'}
    if (
        reply is None
        or reply.get('version') != 1
        or reply.get('disposition') not in dispositions
        or reply.get('upload_id') != handle
    ):
        _warn(200 if reply is not None else 0, 'receipt_mismatch')
        failure = AdmissionFailure.RECEIPT_MISMATCH
        if reply and reply.get('disposition') == 'staged':
            failure = AdmissionFailure.STAGED
        _count_dispatch('enqueue_uncertain')
        raise GoAdmissionUnavailable('session admission has no accepted receipt', reason=failure)
    _count_dispatch('acknowledged')
    return reply['disposition'] == 'accepted'


def _session_call(path, uid, body):
    """A missing route answers 404. Only a versioned 200 says the session itself is gone."""
    reply = _call('POST', path, uid, _json_bytes(body), timeout=15)
    if reply is None or reply.get('version') != 1:
        raise GoAdmissionUnavailable('session route unavailable')
    return reply


def reserve_audio() -> int:
    seconds = _session_call(AUDIO_CLAIM_PATH, '', {'reserve': True}).get('grant_seconds')
    if type(seconds) is not int or not 0 <= seconds <= 86400:
        raise GoAdmissionUnavailable('invalid audio credit')
    return seconds


def claim_audio(limit: int = AUDIO_CLAIM_LIMIT) -> tuple[list[tuple[str, str]], bool]:
    # Empty subject. Owner proofs require a nonempty uid.
    reply = _session_call(AUDIO_CLAIM_PATH, '', {'limit': limit})
    claims = reply.get('sessions')
    if not isinstance(claims, list) or len(claims) > limit:
        raise GoAdmissionUnavailable('invalid audio claims')
    result = []
    for claim in claims:
        if not isinstance(claim, dict) or not all(
            isinstance(claim.get(k), str) and claim[k] for k in ('uid', 'session')
        ):
            raise GoAdmissionUnavailable('invalid audio target')
        result.append((claim['uid'], claim['session']))
    return result, reply.get('more') is True


def hand_back_audio(uid, session):
    """Have workerd ask Cloud Run to finish this save. The saver may not list everything its conversation holds."""
    _session_call(AUDIO_SAVED_PATH, uid, {'session': session, 'hand_back': True})


def unsaved_audio(uid, session):
    """``(conversation_id, pieces)``: a published session's pieces without saved audio, or None once it is gone."""
    pieces, after = [], ''
    while True:
        reply = _session_call(AUDIO_PATH, uid, {'session': session, 'after': after})
        if reply.get('gone') is True:
            return None
        page = reply['chunks']
        pieces.extend(page)
        if not reply['more']:
            return reply['conversation_id'], pieces
        if not page or page[-1]['key'] <= after:
            raise GoAdmissionUnavailable('session audio page did not advance')
        after = page[-1]['key']


def owns_pieces(uid, session, keys):
    """Whether every key names a transcribed piece of this session. None: workerd is too old to say.

    A piece settled while the owner had cloud sync off is a no.
    """
    keys = sorted(keys)
    if not all(re.fullmatch('[0-9a-f]{64}', key) for key in keys):
        return False  # Python batch names its units differently, and workerd refuses a malformed key.
    for i in range(0, len(keys), AUDIO_PIECES_PER_CALL):
        body = {'session': session, 'keys': keys[i : i + AUDIO_PIECES_PER_CALL]}
        reply = _call('POST', AUDIO_OWNED_PATH, uid, _json_bytes(body), timeout=15)
        if reply is None:
            return None
        if reply.get('version') != 1 or type(reply.get('owned')) is not bool:
            raise GoAdmissionUnavailable('session piece ownership unavailable')
        if not reply['owned']:
            return False
    return True


def pieces(uid, conversation_id, source, device, start, end):
    """``[{key, start, end, state}]`` that Go holds of one conversation's time (cmd/workerd/session_pieces.go).

    None when Go cannot tell: the route is missing, the account is being erased, or the stretch holds too many.
    """
    body = {'conversation_id': conversation_id, 'source': source, 'client_device_id': device}
    reply = _call('POST', PIECES_PATH, uid, _json_bytes({**body, 'start': start, 'end': end}), timeout=15)
    found = reply.get('pieces') if reply is not None and reply.get('version') == 1 else None
    return found if isinstance(found, list) else None


def unit_evidence(uid, keys, *, results=False, timeout):
    """The owner's published pieces among ``keys``, with their words when ``results``.

    None when workerd is too old to say; an erased owner has none.
    """
    body = {'keys': keys, 'results': True} if results else {'keys': keys}
    reply = _call(
        'POST', EVIDENCE_PATH, uid, _json_bytes(body), timeout=timeout, token_timeout=2, limit=MAX_EVIDENCE_BYTES
    )
    if reply is None:
        return None
    if reply.get('version') != 1 or not (reply.get('gone') is True or isinstance(reply.get('pieces'), list)):
        raise GoAdmissionUnavailable('session evidence unavailable')
    return reply.get('pieces') or []


def settle_audio(uid, session, states, *, finished):
    """Record ``{piece key: state}``. ``finished`` frees the session for its next save."""
    keys = sorted(states)
    batches = [keys[i : i + AUDIO_PIECES_PER_CALL] for i in range(0, len(keys), AUDIO_PIECES_PER_CALL)] or [[]]
    for number, batch in enumerate(batches, 1):
        pieces = {}
        for key in batch:
            pieces.setdefault(states[key], []).append(key)
        done = finished and number == len(batches)
        _session_call(AUDIO_SAVED_PATH, uid, {'session': session, 'pieces': pieces, 'finished': done})


REPEATS_PATH = '/internal/batch/session-repeats'
MAX_REPEATS = 16


def repeats(uid, request):
    """Held chunks a unit may repeat, and the pieces of the upload's own receipt once it has one.

    A chunk has ``key``, capture, ``audio_uri``, ``session`` and ``conversation_id``. The receipt is None before the
    first attempt; its pieces have ``key``, capture (null once purged) and ``complete``. A workerd without the route
    answers neither. Anything malformed raises, and the caller then trims nothing.
    """
    reply = _call('POST', REPEATS_PATH, uid, _json_bytes(request), timeout=5)
    if reply is None:
        return [], None
    chunks, receipt = reply.get('chunks'), reply.get('receipt')
    if reply.get('version') != 1 or not isinstance(chunks, list) or len(chunks) > MAX_REPEATS:
        raise GoAdmissionUnavailable('session repeats mismatch')
    for chunk in chunks:
        if not _is_piece(chunk) or not all(
            isinstance(chunk.get(name), str) for name in ('audio_uri', 'session', 'conversation_id')
        ):
            raise GoAdmissionUnavailable('session repeats malformed')
    if receipt is not None and (
        not isinstance(receipt, dict)
        or type(receipt.get('committed')) is not bool
        or not isinstance(receipt.get('chunks'), list)
        or not all(_is_piece(piece, purged=True) and type(piece.get('complete')) is bool for piece in receipt['chunks'])
    ):
        raise GoAdmissionUnavailable('session repeats receipt malformed')
    return chunks, receipt


def _is_piece(value, purged=False):
    times = [value.get(name) for name in ('capture_start', 'capture_end')] if isinstance(value, dict) else []
    return bool(
        times
        and isinstance(value.get('key'), str)
        and re.fullmatch(r'[a-f0-9]{64}', value['key'])
        and (all(type(at) in (int, float) for at in times) or (purged and times == [None, None]))
    )


def backfill_receipt(uid, content_id):
    return _call('GET', '/internal/batch/session-backfill/' + content_id, uid)


def committed_receipt(uid, epoch, content_id):
    """Only an explicit, owner-bound miss allows a new decode."""
    request = {'epoch': epoch, 'content_id': content_id}
    reply = _call('POST', '/internal/batch/session-receipt', uid, _json_bytes(request))
    if (
        not reply
        or reply.get('version') != 1
        or reply.get('epoch') != epoch
        or reply.get('content_id') != content_id
        or 'receipt' not in reply
    ):
        raise GoAdmissionUnavailable('session receipt lookup unavailable')
    receipt = reply['receipt']
    if receipt is not None and (
        not isinstance(receipt, dict)
        or not isinstance(receipt.get('job_id'), str)
        or not is_handle(receipt['job_id'])
        or not {'status', 'total_files', 'total_segments', 'poll_after_ms', 'lane'} <= receipt.keys()
    ):
        raise GoAdmissionUnavailable('session receipt lookup mismatch')
    return receipt


def status(uid, handle, *, replay=False):
    if not is_handle(handle):
        return None
    reply = _call('GET', '/internal/batch/session-status/' + handle, uid, **({'replay': True} if replay else {}))
    if reply is not None and reply.get('job_id') != handle:
        raise GoAdmissionUnavailable('session status receipt mismatch', reason=AdmissionFailure.RECEIPT_MISMATCH)
    return reply


class GoEpochDraining(GoAdmissionUnavailable):
    """Workerd acknowledged the seal but still has work in this epoch."""


SEAL_PATH = '/internal/batch/session-seal'


def sealed_receipts(uid, epoch, after, *, early=False):
    """One page of the epoch's receipts. ``early`` does not wait for the epoch's work to settle.

    A workerd built before the early form refuses its field with 422 and seals nothing; the page is then
    asked for in the old form, which waits for the drain.
    """
    if type(epoch) is not int or not 0 < epoch < 2**63 - 1:
        raise ValueError('invalid Go Batch engine epoch')
    request = {'epoch': epoch, 'after': after}
    try:
        reply = _call('POST', SEAL_PATH, uid, _json_bytes({**request, 'early': True} if early else request))
    except GoAdmissionRefused as error:
        if not early or error.reason is not AdmissionFailure.INVALID:
            raise
        reply = _call('POST', SEAL_PATH, uid, _json_bytes(request))
    if (
        reply is None
        or type(reply.get('version')) is not int
        or reply.get('version') != 1
        or type(reply.get('epoch')) is not int
        or reply.get('epoch') != epoch
        or type(reply.get('drained')) is not bool
        or not isinstance(reply.get('receipts'), list)
        or len(reply['receipts']) > 100
    ):
        raise GoAdmissionUnavailable(
            'session seal receipt mismatch',
            reason=AdmissionFailure.MISSING if reply is None else AdmissionFailure.RECEIPT_MISMATCH,
        )
    if not reply['drained']:
        if reply['receipts']:
            raise GoAdmissionUnavailable('session seal receipt mismatch', reason=AdmissionFailure.RECEIPT_MISMATCH)
        raise GoEpochDraining('Go Batch custody still draining')
    receipts = []
    for row in reply['receipts']:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get('content_id'), str)
            or not isinstance(row.get('handle'), str)
        ):
            raise GoAdmissionUnavailable('session seal receipt malformed', reason=AdmissionFailure.RECEIPT_MISMATCH)
        content_id, handle = row['content_id'], row['handle']
        if not re.fullmatch(r'[a-f0-9]{64}', content_id) or content_id <= after or not is_handle(handle):
            raise GoAdmissionUnavailable('session seal receipt malformed', reason=AdmissionFailure.RECEIPT_MISMATCH)
        if type(row.get('cancelled')) is not bool:
            raise GoAdmissionUnavailable('session seal receipt malformed', reason=AdmissionFailure.RECEIPT_MISMATCH)
        receipts.append((content_id, handle, row['cancelled']))
        after = content_id
    return receipts


def recording_offer(uid, offer):
    return _session_call('/internal/batch/recording-offer', uid, offer)


def recording_offer_shadow(uid, offer):
    """The same plan with the reason of a refusal, without a receipt. Workerd answers it while custody is off."""
    body = _json_bytes({**offer, 'shadow': True})
    reply = _call('POST', '/internal/batch/recording-offer', uid, body, timeout=5, token_timeout=2)
    if reply is None or reply.get('version') != 1:
        raise GoAdmissionUnavailable('session route unavailable')
    return reply
