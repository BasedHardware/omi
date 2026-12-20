"""Go compute transport and a GPU pump that drains both engines in separate flights."""

import hashlib
import json
import logging
import math
import re
import threading
import time
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any, TypedDict
from urllib.parse import urlsplit

import httpx
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import fetch_id_token

from utils.batch_pipeline import leaf_timings
from utils.batch_pipeline.artifacts import ArtifactStore
from utils.batch_pipeline.compute_client import InvalidReceipt
from utils.batch_pipeline.contracts import LeasedWork, PoolCapacity, WorkItem, WorkResult
from utils.batch_pipeline.pump import Pump
from utils.batch_pipeline.session_objects import is_session_item, persist_session_result

logger = logging.getLogger(__name__)

_PATH = '/internal/batch/compute/'
_MAX_BODY = 256 * 1024
_MAX_I64 = (1 << 63) - 1
_IDENTITY = ('owner_id', 'engine_epoch', 'segment_id', 'job_key', 'token')
_ITEM_FIELDS = frozenset(
    {
        'segment_id',
        'ordinal',
        'capture_at',
        'duration_seconds',
        'unit_kind',
        'priority',
        'fresh_capture',
        'audio',
        'custody_deadline',
        'conversation_id',
        'capture_source_conversation_id',
        'privacy_generation',
        'timing_store',
        'capture_time_trust',
        'language_receipt_enabled',
        'requires_compute_admission',
        'route',
        'funding',
        'recognizer',
        'language',
        'route_reason',
    }
)
_DISPOSITIONS = {
    'complete': {'result_ready', 'replay_same'},
    'fail': {'retry', 'quarantine', 'dead_letter'},
    'defer': {'deferred'},
    'release': {'retry', 'quarantine', 'dead_letter'},
}


class _ComputeUnavailable(OSError):
    """Transient transport or server failure. Only read-only rechecks may retry."""


@dataclass(frozen=True, kw_only=True)
class RemoteWorkItem(WorkItem):
    """Route result storage for a Go-pinned item, including inside worker IO threads."""

    engine_epoch: int
    session_language: str | None = None


class _ResultURI(str):
    speech_seconds: float | None
    vad: dict[str, Any] | None

    def __new__(cls, uri: str, speech_seconds: float | None, vad: dict[str, Any] | None):
        value = super().__new__(cls, uri)
        value.speech_seconds = speech_seconds
        value.vad = vad
        return value


class _ObjectRef(TypedDict):
    uri: str
    generation: int


def _object_ref(uri: str, generation: int | None = None) -> _ObjectRef:
    parsed = urlsplit(uri)
    if parsed.scheme != 'gs' or not parsed.netloc or not parsed.path or parsed.query or parsed.username:
        raise ValueError('invalid compute object reference')
    if generation is None:
        if not re.fullmatch(r'[1-9][0-9]{0,18}', parsed.fragment):
            raise ValueError('compute result is missing its object generation')
        generation = int(parsed.fragment)
    if type(generation) is not int or not 0 < generation <= _MAX_I64:
        raise ValueError('invalid compute object generation')
    if '#' in uri and parsed.fragment != str(generation):
        raise ValueError('conflicting compute object generation')
    # The URI may already be pinned. Preserve it so the input URI hash is stable.
    return {'uri': uri, 'generation': generation}


def _instant(value):
    if not isinstance(value, str) or 'T' not in value or not value.endswith('Z'):
        raise ValueError('UTC wire timestamp required')
    return datetime.fromisoformat(value[:-1] + '+00:00').timestamp()


def _fetch_oidc_token(audience):
    transport = GoogleRequest()
    with transport.session:

        def request(*args, **kwargs):
            # Bound each ADC metadata/token exchange independently of the RPC.
            timeout = kwargs.pop('timeout', None)
            return transport(*args, timeout=2 if timeout is None else min(timeout, 2), **kwargs)

        return fetch_id_token(request, audience)


class RemoteScheduler:
    """Pump-compatible scheduler using Go's clock, policy and fenced receipts.

    The local token is opaque to Pump. It carries the entire remote identity so
    completion replays need no process-local lease index or expiry memo.
    """

    def __init__(self, base_url, audience, *, token_source=None, send=None):
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != 'https'
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.path not in {'', '/'}
            or parsed.query
            or parsed.fragment
            or not audience
        ):
            raise ValueError('explicit HTTPS Go compute origin and OIDC audience required')
        self._url = base_url.rstrip('/') + _PATH
        if send is None:
            self._client = httpx.Client()
            self._send = self._client.stream
        else:
            self._client = None
            self._send = send
        self._token_source = token_source or partial(_fetch_oidc_token, audience)
        self._token_lock = threading.Lock()
        self._oidc, self._refresh_at = '', 0.0
        self._server_supports_recheck: bool | None = None
        # Missing/evicted evidence is always treated as possible dispatch.
        self._unchecked: OrderedDict[str, str] = OrderedDict()
        self._check_lock = threading.Lock()

    def _token(self):
        with self._token_lock:
            if time.monotonic() >= self._refresh_at:
                self._oidc = self._token_source()
                self._refresh_at = time.monotonic() + 300
            return self._oidc

    def _call(self, action: str, fields: dict[str, Any], *, first_checks: str = "") -> dict[str, Any] | None:
        try:
            token = self._token()
            headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
            if '1' in first_checks:
                headers['X-Omi-First-GPU-Check'] = first_checks
            with self._send(
                'POST',
                self._url + action,
                json={'version': 1, **fields},
                headers=headers,
                timeout=httpx.Timeout(2 if action == 'recheck' else 5, connect=2),
                follow_redirects=False,
            ) as response:
                if response.status_code == 409 and action in {'heartbeat', *_DISPOSITIONS}:
                    return None
                if response.status_code in {401, 403}:
                    with self._token_lock:
                        if self._oidc == token:
                            self._refresh_at = 0.0
                if 500 <= response.status_code < 600:
                    raise _ComputeUnavailable(f'Go compute HTTP {response.status_code}')
                if action == 'recheck' and response.status_code == 404:
                    self._server_supports_recheck = False
                    logger.warning('event=batch_go_recheck outcome=missing_route')
                if response.status_code != 200:
                    raise OSError(f'Go compute HTTP {response.status_code}')
                if action == 'pull':
                    self._server_supports_recheck = response.headers.get('X-Omi-Batch-Recheck') == '1'
                data = bytearray()
                for chunk in response.iter_bytes(chunk_size=16384):
                    data.extend(chunk)
                    if len(data) > _MAX_BODY:
                        raise InvalidReceipt('oversized Go compute reply')
        except (httpx.HTTPError, GoogleAuthError):
            raise _ComputeUnavailable('Go compute transport unavailable') from None
        try:
            reply = json.loads(data)
        except (ValueError, RecursionError):
            raise InvalidReceipt('invalid Go compute JSON') from None
        if not isinstance(reply, dict) or type(reply.get('version')) is not int or reply['version'] != 1:
            raise InvalidReceipt('unsupported Go compute reply')
        return reply

    @staticmethod
    def _lease(value):
        identity = {key: value[key] for key in _IDENTITY}
        token, epoch = identity['token'], identity['engine_epoch']
        attempt, operation = value['attempt'], value['operation']
        item = dict(value['item'])
        if (
            value.keys() != {*_IDENTITY, 'attempt', 'operation', 'lease_until', 'item'}
            or item.keys() - _ITEM_FIELDS
            or item['segment_id'] != identity['segment_id']
            or not isinstance(token, str)
            or not re.fullmatch(r'[1-9][0-9]{0,18}', token)
            or int(token) > _MAX_I64
            or type(epoch) is not int
            or not 0 < epoch <= _MAX_I64
            or type(attempt) is not int
            or attempt < 1
            or not isinstance(operation, str)
            or not 1 <= len(operation) <= 256
            or not isinstance(identity['job_key'], str)
            or not 1 <= len(identity['job_key']) <= 512
            or item['route'] != 'parakeet'
            # Go decides the grant at authorize; BYOK is its admission-time funding label.
            or item['funding'] not in {'platform', 'already_paid', 'byok'}
            or type(item['privacy_generation']) is not int
            or item['privacy_generation'] < 0
        ):
            raise ValueError('invalid Go compute claim')
        audio = _object_ref(**item.pop('audio'))
        uri = audio['uri']
        if '#' not in uri:
            uri += f"#{audio['generation']}"
        path = urlsplit(uri).path
        segment = item['segment_id']
        owner = hashlib.sha256(identity['owner_id'].encode()).hexdigest()
        staged = re.fullmatch(r'[0-9a-f]{64}', segment) and re.fullmatch(
            rf'/batch-pipeline/[^/]+/session-staging/owners/{owner}/{segment}/audio', path
        )
        session_language = item.get('language') if staged or path.endswith(f'/sessions/{segment}/audio') else None
        work = RemoteWorkItem.from_dict(
            {
                **item,
                'owner_id': identity['owner_id'],
                'audio_uri': uri,
                'engine_epoch': epoch,
                'session_language': session_language,
            }
        )
        local_token = json.dumps(
            {
                **identity,
                'operation': operation,
                'worker_input_hash': hashlib.sha256(uri.encode()).hexdigest(),
                'wire_input_hash': hashlib.sha256(audio['uri'].encode()).hexdigest(),
            },
            separators=(',', ':'),
        )
        return LeasedWork(work, local_token, attempt, _instant(value['lease_until']))

    def pull(self, now, limit=1, *, capacity: PoolCapacity | None = None, borrow_when_fresh_busy=False):
        if not 1 <= limit <= 32:
            raise ValueError('pull limit must be in [1, 32]')
        if capacity is None:
            return []
        slots, _, ceiling = capacity.limits(now)
        if not slots:
            return []
        limit = min(limit, slots)
        reply = self._call(
            'pull',
            {
                'limit': limit,
                'backfill_slots': min(limit, slots - capacity.reserved_fresh_slots),
                'max_item_seconds': ceiling,
                # Mixed flights try both engines. One immediate claim per turn,
                # then the pump's existing idle backoff if both were empty.
                'wait_ms': 0,
            },
        )
        try:
            if reply is None:
                raise ValueError('missing claims')
            values = reply['leases']
            if reply.keys() != {'version', 'leases'} or not isinstance(values, list) or len(values) > limit:
                raise ValueError('unexpected claims')
            leases = [self._lease(value) for value in values]
            if len({lease.item.segment_id for lease in leases}) != len(leases):
                raise ValueError('ambiguous segment claims')
            return leases
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            raise InvalidReceipt('invalid Go claim receipt') from None

    @staticmethod
    def _identity(segment_id, token):
        identity = json.loads(token)
        if identity['segment_id'] != segment_id:
            raise ValueError('compute lease segment mismatch')
        return identity

    @staticmethod
    def _wire_identity(identity):
        return {key: identity[key] for key in _IDENTITY}

    @staticmethod
    def _wire_vad(vad, identity):
        if vad is None:
            return None
        # PipelineWorker hashes its generation-suffixed audio URI. K6 checks
        # the immutable wire locator and fences its generation separately.
        if vad.get('input_uri_sha256') != identity['worker_input_hash']:
            raise InvalidReceipt('worker VAD receipt references a different input')
        return {**vad, 'input_uri_sha256': identity['wire_input_hash']}

    def heartbeat(self, segment_id, token, now):
        identity = self._identity(segment_id, token)
        reply = self._call('heartbeat', self._wire_identity(identity))
        if reply is None:
            return False
        try:
            if reply.keys() != {'version', 'lease_until'}:
                raise ValueError('unexpected renewal reply')
            _instant(reply['lease_until'])
        except (KeyError, ValueError, OverflowError):
            raise InvalidReceipt('invalid Go heartbeat receipt') from None
        return True

    def authorize(self, leases):
        if self._server_supports_recheck is False:
            logger.warning('event=batch_go_authorize outcome=recheck_unsupported')
            raise _ComputeUnavailable('Go workerd does not advertise /recheck support')
        reply = self._admission('authorize', leases)
        with self._check_lock:
            for lease in leases:
                if lease.item.segment_id in reply['allowed']:
                    self._unchecked[lease.token] = '1'
            while len(self._unchecked) > 4096:
                self._unchecked.popitem(last=False)
        return reply

    def recheck(self, leases):
        # Never replay the one-shot authorize. Leave time to park a held lease.
        for delay in (0.1, 0.2):
            try:
                return self._admission('recheck', leases)
            except _ComputeUnavailable:
                if any(lease.lease_until <= time.time() + delay + 2 for lease in leases):
                    raise
                time.sleep(delay)
        return self._admission('recheck', leases)

    def _admission(self, action, leases):
        if not 1 <= len(leases) <= 4:
            raise ValueError('admission requires 1–4 leases')
        identities = [self._wire_identity(self._identity(lease.item.segment_id, lease.token)) for lease in leases]
        first_checks = ''
        if action == 'recheck':
            # Spend before sending. Even a lost reply may have allowed work.
            with self._check_lock:
                first_checks = ''.join(self._unchecked.pop(lease.token, '0') for lease in leases)
        reply = self._call(action, {'leases': identities}, first_checks=first_checks)
        if reply is None:
            raise InvalidReceipt('missing Go spend admission receipt')
        segments = {v['segment_id'] for v in identities}
        allowed, retries, reasons = reply.get('allowed'), reply.get('retry_after'), reply.get('held_reason')
        if (
            reply.keys() != {'version', 'allowed', 'retry_after', 'held_reason'}
            or not isinstance(allowed, list)
            or any(not isinstance(value, str) or value not in segments for value in allowed)
            or not isinstance(retries, dict)
            or not isinstance(reasons, dict)
            or (retries.keys() | reasons.keys()) - segments
            or any(
                type(value) not in {float, int} or not math.isfinite(value) or not 1 <= value <= 86400
                for value in retries.values()
            )
            or any(not isinstance(value, str) or not 1 <= len(value) <= 64 for value in reasons.values())
        ):
            raise InvalidReceipt('invalid Go spend admission receipt')
        return reply

    def _settle(self, action, identity, fields=None, *, require_retry=False):
        reply = self._call(action, {**self._wire_identity(identity), **(fields or {})})
        if reply is None:
            return False
        if (
            reply.keys() != {'version', 'disposition', 'changed'}
            or type(reply['changed']) is not bool
            or not isinstance(reply['disposition'], str)
            or reply['disposition'] not in _DISPOSITIONS[action]
            or reply['changed'] == (reply['disposition'] == 'replay_same')
        ):
            raise InvalidReceipt('invalid Go settlement receipt')
        if require_retry and reply['disposition'] != 'retry':
            logger.error('event=batch_go_held_dispatch outcome=%s', reply['disposition'])
            return False
        return True

    def complete(self, result: WorkResult, token, now):
        identity = self._identity(result.segment_id, token)
        uri = result.result_uri
        result_object = _object_ref(uri)
        result_object['uri'] = uri.partition('#')[0]
        fields = {
            'operation': identity['operation'],
            'object': result_object,
            'outcome': result.outcome,
            'speech_seconds': getattr(uri, 'speech_seconds', None),
            'worker_vad_receipt': self._wire_vad(getattr(uri, 'vad', None), identity),
            'language_receipt': result.language_receipt,
            'worker_image_digest': result.worker_image_digest,
        }
        return self._settle(
            'complete', identity, {'result': {key: value for key, value in fields.items() if value is not None}}
        )

    def fail(
        self,
        segment_id,
        token,
        now,
        *,
        quarantine=False,
        padded_retry_empty=False,
        padded_retry=None,
        worker_failure=None,
        measured_held_vad_speech_seconds=None,
        worker_vad_receipt=None,
    ):
        identity = self._identity(segment_id, token)
        fields = {
            'quarantine': quarantine or None,
            'padded_retry': padded_retry or ('empty' if padded_retry_empty else None),
            'worker_failure': worker_failure,
            'measured_held_vad_speech_seconds': measured_held_vad_speech_seconds,
            'worker_vad_receipt': self._wire_vad(worker_vad_receipt, identity),
        }
        return self._settle(
            'fail',
            identity,
            {key: value for key, value in fields.items() if value is not None},
        )

    def defer(self, segment_id, token, now, retry_after=None, *, held_reason=None, admission_refused=False):
        fields = {
            'retry_after_s': retry_after,
            'held_reason': held_reason,
            'admission_refused': admission_refused or None,
        }
        return self._settle(
            'defer',
            self._identity(segment_id, token),
            {key: value for key, value in fields.items() if value is not None},
        )

    def defer_authorized(self, segment_id, token, now, retry_after=None, **kwargs):
        if self.defer(segment_id, token, now, retry_after, **kwargs):
            return True
        # Older workerd rejects defer after a grant. An evidence-free GPU
        # failure requests retry with backoff under the very same token.
        logger.warning('event=batch_go_held_dispatch outcome=defer_conflict')
        if not self._settle('fail', self._identity(segment_id, token), require_retry=True):
            raise InvalidReceipt('Go held dispatch could not be requeued')
        return True

    def release(self, segment_id, token, now):
        return self._settle('release', self._identity(segment_id, token))


class MixedSchedulerPump(Pump):
    """One GPU gate and flight budget, with scheduler selection private to each flight."""

    def __init__(self, scheduler, worker, *, remote, **kwargs):
        self._remote = remote
        self._in_go_flight = ContextVar('batch_go_flight', default=False)
        self._next_go = True
        super().__init__(scheduler, worker, **kwargs)

    @property
    def scheduler(self):
        return self._remote if self._in_go_flight.get() else super().scheduler

    @property
    def authorize_compute(self):
        return self._remote.authorize if self._in_go_flight.get() else self._authorize_local

    @authorize_compute.setter
    def authorize_compute(self, value):
        self._authorize_local = value

    @property
    def recheck_compute(self):
        return self._remote.recheck if self._in_go_flight.get() else self._authorize_local

    def _receipts_ineligible(self, leases):
        # The Go session path publishes without the Python output fence: never grant-eligible (SCA-5987).
        if self._in_go_flight.get() or any(isinstance(v.item, RemoteWorkItem) for v in leases):
            return 'go_flight'
        return None

    @property
    def shadow(self):

        return None if self._in_go_flight.get() else self._shadow_local

    @shadow.setter
    def shadow(self, value):
        self._shadow_local = value

    async def _flight(self, stop_event, *, borrow_when_fresh_busy=False):
        # Prefer each engine in turn and let the other fill an empty flight.
        # Each sibling still shares the same flight budget and GPU gate.
        prefer_go = self._next_go
        self._next_go = not prefer_go
        engines = (prefer_go, not prefer_go) if self._local is not None else (True,)
        for selected in engines:
            if stop_event is not None and stop_event.is_set():
                return 0
            marker = self._in_go_flight.set(selected)
            try:
                if count := await super()._flight(stop_event, borrow_when_fresh_busy=borrow_when_fresh_busy):
                    return count
            except (OSError, InvalidReceipt) as error:
                if not selected:
                    raise
                logger.warning('event=batch_go_compute outcome=retry exception_type=%s', type(error).__name__)
            finally:
                self._in_go_flight.reset(marker)
        return 0

    async def _drain_after_publication(self, owner_id):
        if not self._in_go_flight.get():
            await super()._drain_after_publication(owner_id)


class _GoResultStore(ArtifactStore):
    def __init__(self, artifacts, item: RemoteWorkItem):
        # Go inventories completed receipts. The generation prefix covers
        # uploads whose completion is lost or refused after object creation.
        super().__init__(
            artifacts.client,
            bucket=artifacts.bucket_name,
            namespace=artifacts.namespace,
            authorize=artifacts.authorize,
            key_for_owner=artifacts.key_for_owner,
            register_artifact=self._preserve_go_scope,
        )
        unit = hashlib.sha256(item.segment_id.encode()).hexdigest()
        self._scope = f'go/{item.privacy_generation}/{item.engine_epoch}/{unit}/'

    def owner_prefix(self, owner_id):
        return super().owner_prefix(owner_id) + self._scope

    def _preserve_go_scope(self, item, uri, kind, context):
        if not uri.startswith(f'gs://{self.bucket_name}/{self.owner_prefix(item.owner_id)}results/'):
            raise PermissionError('result is outside its Go custody scope')


def _persist_for_both_engines(artifacts, persist_local, timings, item, payload):
    if not isinstance(item, RemoteWorkItem):
        return persist_local(item, payload)
    with leaf_timings.active(timings):
        if is_session_item(artifacts, item):
            uri = persist_session_result(artifacts, item, payload)
        else:
            uri = _GoResultStore(artifacts, item).persist_result(item, payload)
    return _ResultURI(uri, payload.get('speech_seconds'), payload.get('worker_vad_receipt'))


def mixed_pump_factory(artifacts, base_url, audience):
    remote = RemoteScheduler(base_url, audience)

    def build(scheduler, worker, **kwargs):
        worker.worker.persist = partial(_persist_for_both_engines, artifacts, worker.worker.persist, kwargs['timings'])
        return MixedSchedulerPump(scheduler, worker, remote=remote, **kwargs)

    return build
