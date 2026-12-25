"""K0 workerd admission: immutable staged custody, OIDC, and one attempt per call."""

from datetime import datetime, timezone
import json
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

import httpx
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import fetch_id_token

from config.batch_pipeline import (
    FRESH_CAPTURE_LAG_SECONDS,
    provider_fresh_capture_lag_seconds,
    provider_merge_membership_enabled,
)
from config.batch_pipeline_retention import TERMINAL_SECONDS
from config.go_batch import workerd_endpoint
from config.policy import BatchUnitPolicy
from database.batch_engine_pin import EnginePin, GoAdmissionRequired, read_pin, require_python_admission
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_staging import artifact_id, retire_upload_reservation
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable, read_workerd_receipt
from utils.batch_pipeline.provider_stt_admission import PARAKEET_MODEL, SttRoute
from utils.observability import batch_rollout

RESPONSES = {
    'accepted': 200,
    'cache_hit': 200,
    'busy': 409,
    'refused_422': 422,
    'retry_503': 503,
}
GO_STATUS_PREFIX = 'bp_go_'
_HANDLE = re.compile(r'[A-Za-z0-9_-]{1,128}')


class _AdmissionTransaction:
    def __init__(self, tx):
        self._tx = tx

    def get(self, table, key):
        row = self._tx.get(table, key)
        # Provider and source-alias enqueue bypass Scheduler but read the same fence.
        if table == 'owners':
            require_python_admission(row, handles_external_handback=True)
        return row

    def __getattr__(self, attr):
        return getattr(self._tx, attr)


class PythonAdmissionStore:
    """Fence every enqueue in ordinary intake, preserving its read and write set."""

    def __init__(self, store):
        self._store = store

    def run(self, body):
        return self._store.run(lambda tx: body(_AdmissionTransaction(tx)))

    def __getattr__(self, attr):
        return getattr(self._store, attr)


def attempt_python_admission(admit, store, *args, reason='other', refusal_cause=None, **kwargs):
    try:
        receipt = admit(PythonAdmissionStore(store), *args, **kwargs)
    except GoAdmissionRequired as redirect:
        # The aborted transaction is not a failed logical upload yet. The
        # caller counts an unresolved redirect or retries after handback.
        return redirect.pin
    except Exception:
        batch_rollout.python_intake('error', reason).inc()
        raise
    ok = receipt.get('outcome') in ('batch', 'completed')
    batch_rollout.python_intake('ok' if ok else 'error', reason, refusal_cause).inc()
    return receipt


def _object_reference(uri: str) -> dict:
    parsed = urlsplit(uri)
    address = uri.rpartition('#')[0]
    if (
        parsed.scheme != 'gs'
        or not parsed.netloc
        or not parsed.path.strip('/')
        or parsed.query
        or len(address.encode()) > 2048
        or not parsed.fragment.isascii()
        or not parsed.fragment.isdecimal()
        or not 0 < int(parsed.fragment) < 2**63
    ):
        raise GoAdmissionUnavailable('immutable staged object reference required')
    return {'uri': address, 'generation': int(parsed.fragment)}


def archive_references(uid: str, paths: list[str]) -> list[dict]:
    from utils.other.storage import get_private_cloud_sync_bucket

    bucket = get_private_cloud_sync_bucket()
    references = []
    for path in paths:
        if not path.startswith((f'raw-mobile-batch/{uid}/', f'raw-sync/{uid}/')) or any(
            part in {'', '.', '..'} for part in path.split('/')
        ):
            raise GoAdmissionUnavailable('original is outside the archive scope')
        blob = bucket.blob(path)
        blob.reload(timeout=10, retry=None)
        references.append(_object_reference(f'gs://{bucket.name}/{path}#{blob.generation}'))
    return references


def _optional(**fields):
    return {key: value for key, value in fields.items() if value is not None}


def admission_envelope(
    pin: EnginePin,
    binding: ProjectionBinding,
    items: list[WorkItem],
    *,
    lane: str,
    total_files: int,
    archive: list[dict],
    now: float,
    languages: Mapping[str, dict],
    default_language: str,
    policy: BatchUnitPolicy,
    upload_route: SttRoute | None = None,
    unit_routes: Mapping[str, SttRoute],
    usage_period: str | None,
) -> dict:
    if not pin.admits_go or not 0 < pin.epoch < 2**63:
        raise GoAdmissionUnavailable('Go admission requires current engine and privacy authority')
    if (
        binding.native_record
        or binding.record_origin
        or policy.provider_reason == 'byok'
        or any(item.source_reuse_key or item.source_alias_of or item.shadow for item in items)
        or tuple(item.segment_id for item in items) != binding.segment_ids
    ):
        raise GoAdmissionUnavailable('unsupported Go admission input')
    if total_files <= 0 or total_files != len(archive) or not 1 <= len(items) <= 128:
        raise GoAdmissionUnavailable('Go admission requires all immutable originals and siblings')

    if (policy.stt_route == 'provider') != (upload_route is not None):
        raise GoAdmissionUnavailable('provider admission requires the frozen upload route')
    units = []
    custody_deadline = datetime.fromtimestamp(now + TERMINAL_SECONDS, timezone.utc).isoformat().replace('+00:00', 'Z')
    for ordinal, item in enumerate(items):
        route = unit_routes.get(item.segment_id, upload_route)
        provider = route is not None
        lag = now - item.capture_at - item.duration_seconds
        fresh = (
            provider_merge_membership_enabled() and lag <= provider_fresh_capture_lag_seconds()
            if provider
            else lag <= FRESH_CAPTURE_LAG_SECONDS
        )
        units.append(
            {
                'segment_id': item.segment_id,
                'ordinal': ordinal,
                'capture_at': item.capture_at,
                'duration_seconds': item.duration_seconds,
                'unit_kind': item.unit_kind,
                'priority': int(item.priority),
                'fresh_capture': fresh,
                'audio': _object_reference(item.audio_uri),
                'custody_deadline': custody_deadline,
                'requires_compute_admission': item.requires_compute_admission,
                'route': 'provider' if provider else 'parakeet',
                'funding': 'platform',
                'recognizer': route.provider_service if route else PARAKEET_MODEL,
                'language': (
                    route.language
                    if route
                    else languages.get(item.segment_id, {}).get('stt_language') or default_language or 'multi'
                ),
                'route_reason': route.provider_reason if route else policy.provider_reason,
                **_optional(
                    conversation_id=item.conversation_id,
                    capture_source_conversation_id=item.capture_source_conversation_id,
                    timing_store=item.timing_store,
                    capture_time_trust=item.capture_time_trust,
                    language_receipt_enabled=item.language_receipt_enabled or None,
                ),
            }
        )
    return {
        'version': 1,
        'owner_id': binding.owner_id,
        'engine_epoch': pin.epoch,
        'privacy_generation': binding.privacy_generation,
        'upload_id': GO_STATUS_PREFIX + binding.job_id.removeprefix('bp_'),
        'content_id': binding.content_id,
        'lane': lane,
        'total_files': total_files,
        'archive': archive,
        **_optional(conversation_id=binding.target_conversation_id, usage_period=usage_period),
        'binding': {
            'source': binding.source,
            'is_locked': binding.is_locked,
            'private_cloud_sync_enabled': binding.private_cloud_sync_enabled,
            'data_protection_level': binding.data_protection_level,
            **_optional(
                client_device_id=binding.client_device_id,
                client_platform=binding.client_platform,
                language=binding.language or None,
            ),
        },
        'units': units,
    }


def switch_open() -> bool:
    # Only a pinned owner reaches this point read. A stale answer cannot open admission.
    from database.rollout_cohorts import read_ramp
    from utils.rollout.runtime_percent import deployment_env

    ramp = read_ramp()
    return ramp is not None and ramp['envs'].get(deployment_env(), {}).get('percents', {}).get('go-batch') == 100


def protect_staging(store, envelope: dict) -> None:
    """Fence orphan reaping before dispatch and preserve the ledger lookup across hand-back."""
    uid = envelope['owner_id']
    owner_key = privacy_owner_key(uid)
    content_id = envelope['content_id']

    def protect(tx):
        pin = read_pin(tx.get('owners', owner_key))
        if not pin.admits_go or pin.epoch != envelope['engine_epoch']:
            raise GoAdmissionUnavailable('batch engine pin changed before dispatch')
        for unit in envelope['units']:
            uri = unit['audio']['uri']
            key = artifact_id(unit['segment_id'], uri)
            row = tx.get('artifacts', key)
            if (
                row.get('owner_id') != uid
                or row.get('uri') != uri
                or row.get('privacy_generation') != envelope['privacy_generation']
                or row.get('cleanup_after')
                or row.get('erasure_requested')
                or row.get('go_content_id') not in (None, content_id)
            ):
                raise GoAdmissionUnavailable('staged audio cannot be dispatched')
            if row.get('go_content_id') is None or 'write_pending_until' in row:
                # From dispatch onward a timeout cannot prove the bytes are
                # orphaned. Preserve the deadline for explicit erasure, even
                # if the Go ledger later expires.
                retire_upload_reservation(row)
                tx.put('artifacts', key, {**row, 'go_content_id': content_id})

    store.run(protect)


def submit(envelope: dict, *, send=None, token=None) -> dict:
    """Use a bounded, non-redirecting HTTPS call with an explicit service audience."""
    origin, audience = workerd_endpoint()
    parsed = urlsplit(origin)
    if (
        parsed.scheme != 'https'
        or not parsed.hostname
        or parsed.username is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or not audience
    ):
        raise GoAdmissionUnavailable('explicit workerd HTTPS origin and OIDC audience required')
    body = json.dumps(envelope, allow_nan=False, separators=(',', ':')).encode()
    try:
        service_token = token(audience) if token else fetch_id_token(GoogleRequest(), audience)
        with (send or httpx.stream)(
            'POST',
            origin + '/internal/batch/admissions',
            content=body,
            headers={'Authorization': f'Bearer {service_token}', 'Content-Type': 'application/json'},
            follow_redirects=False,
            timeout=httpx.Timeout(8, connect=3),
        ) as response:
            raw = read_workerd_receipt(response, 4096)
            status = response.status_code
        receipt = json.loads(raw)
        if not isinstance(receipt, dict) or set(receipt) != {'version', 'disposition', 'upload_id'}:
            raise ValueError
        disposition, handle = receipt['disposition'], receipt['upload_id']
        if type(receipt['version']) is not int or receipt['version'] != 1 or RESPONSES.get(disposition) != status:
            raise ValueError
        if handle not in (None, '') and (not isinstance(handle, str) or not _HANDLE.fullmatch(handle)):
            raise ValueError
        if disposition in ('accepted', 'cache_hit') and not handle:
            raise ValueError
        return receipt
    except Exception:
        # Do not surface vendor bodies, object names, bearer tokens or URLs.
        raise GoAdmissionUnavailable('unusable workerd admission receipt') from None
