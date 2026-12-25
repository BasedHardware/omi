"""Generation-pinned, owner-bound encrypted batch artifacts. No import-time IO.

Both standard and enhanced users get application encryption for temporary batch
artifacts. E2EE/unknown protection never enters the cloud worker. The required
policy callback checks current consent/deletion/migration and privacy generation;
callers must not substitute cached profile data for that transactional check.
"""

from dataclasses import dataclass
import hashlib
import json
import math
import os
import re
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit
from uuid import uuid4

from cachetools import TTLCache
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from google.cloud.storage.retry import DEFAULT_RETRY
from google.api_core.exceptions import DeadlineExceeded, NotFound, PreconditionFailed

from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.recovery_disposition import silence_payload
from utils.batch_pipeline import leaf_timings
from utils.batch_pipeline import voice_centroids
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
from utils.batch_pipeline.source_audio import (
    MAGIC as RECORD_MAGIC,
    MAX_REFERENCES,
    InvalidRetainedManifest,
    materialize,
    read_reference,
)
from config.record_wal_storage import canonical_regional_bucket, required_private_archive_bucket
from database.storage_transport_errors import TIMEOUT_ERRORS as STORAGE_TIMEOUT_ERRORS
from config.refactor_modes import default_on
from database.batch_pipeline_staging import (
    RESULT_RESERVATION_METADATA,
    ResultReservationUnavailable,
    StagedResultURI,
    note_reservation_candidate,
    result_attach_retirement_enabled,
)
from utils.other.gcs_read_reuse import ReadMemo, REPLACEMENT_CALLS, WAVE1_EVENTS, avoided
from utils.batch_pipeline.upload_policy import (
    UPLOAD_CHUNK_BYTES,
    UPLOAD_TIMEOUT,
    UPLOAD_RETRY_SECONDS,
    UPLOAD_PENDING_SECONDS,
    UploadStream,
)

AUDIO_LIMIT = 7200 * 32000 + 4096
RESULT_LIMIT = 8 * 1024 * 1024
MAGIC = b'OMIBP1'
# A one-hour PCM16 object is ~115 MB. Bound retransmission to 8 MiB chunks;
# allow slow links and transient service failures without changing object name.
UPLOAD_RETRY = DEFAULT_RETRY.with_deadline(UPLOAD_RETRY_SECONDS)


@dataclass(frozen=True)
class ProtectionContext:
    level: str
    generation: int

    def __post_init__(self) -> None:
        if self.level not in {'standard', 'enhanced'}:
            raise ValueError('cloud batch processing requires standard or enhanced protection')
        if type(self.generation) is not int or self.generation < 0:
            raise ValueError('invalid privacy generation')


# ArtifactStore instances can be short lived. Share only the immutable size
# observation within this process, never bytes, clients, authorization or URIs.
# The digest includes the bucket, namespace, owner prefix, kind, segment, unique
# object name and generation. A miss (including another worker) always reloads.
_upload_sizes: TTLCache[tuple[bytes, ProtectionContext], tuple[int, int]] = TTLCache(maxsize=4096, ttl=600)
_upload_sizes_lock = threading.Lock()


def _remember_upload_size(uri: str, context: ProtectionContext, blob, size: int) -> None:
    try:
        if type(blob.generation) is not int or blob.generation <= 0:
            return
        observed_size = getattr(blob, 'size', None)
        meta = getattr(blob, 'metageneration', None)
        if type(observed_size) is int and observed_size == size and type(meta) is int and meta > 0:
            with _upload_sizes_lock:
                _upload_sizes[hashlib.sha256(uri.encode()).digest(), context] = (size, meta)
    except Exception:
        # Optional SDK response metadata must never invalidate a committed upload.
        return


@dataclass
class RecoveryObservation:
    """Fresh metadata owned by a single staged recovery call."""

    blob: Any


class ArtifactStore:
    def __init__(
        self,
        client: Any,
        *,
        bucket: str,
        namespace: str,
        authorize: Callable[[WorkItem], ProtectionContext],
        key_for_owner: Callable[[str], bytes],
        register_artifact: Callable[..., ProtectionContext | None],
        shadow_result: Callable | None = None,
        authorize_read: Callable | None = None,
        bind_result_generation: Callable[[WorkItem, str, str], None] | None = None,
    ) -> None:
        if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]', bucket):
            raise ValueError('explicit staging bucket required')
        if not re.fullmatch(r'batch_pipeline_(prod|dev|test_[a-z0-9_]{1,40})', namespace):
            raise ValueError('explicit stage-qualified artifact namespace required')
        self.client = client
        self.bucket = client.bucket(bucket)
        self.bucket_name = bucket
        self.namespace = namespace
        self.authorize = authorize
        self.authorize_read = authorize_read
        self.key_for_owner = key_for_owner
        self.register_artifact = register_artifact
        self.bind_result_generation = bind_result_generation
        self.shadow_result = shadow_result

    def owner_prefix(self, owner_id: str) -> str:
        return f'batch-pipeline/{self.namespace}/owners/{hashlib.sha256(owner_id.encode()).hexdigest()}/'

    def _aad(self, item: WorkItem, kind: str, context: ProtectionContext) -> bytes:
        identity = {
            'version': 1,
            'namespace': self.namespace,
            'owner_id': item.owner_id,
            'segment_id': item.segment_id,
            'capture_at': item.capture_at,
            'duration_seconds': item.duration_seconds,
            'unit_kind': item.unit_kind,
            'conversation_id': item.conversation_id,
            'kind': kind,
            'protection': context.level,
            'privacy_generation': context.generation,
            'audio_uri': item.audio_uri if kind in {'results', 'voice_evidence'} else '',
        }
        if kind == 'voice_evidence':
            identity.update(
                schema=voice_centroids.SCHEMA,
                space=voice_centroids.SPACE,
                expires_at=voice_centroids.deadline(item.capture_at),
            )
        if item.shadow:
            identity['shadow'] = True
        return json.dumps(identity, sort_keys=True, separators=(',', ':')).encode()

    def _authorize(self, item: WorkItem, read_budget=None):
        if read_budget is not None and self.authorize_read is not None:
            return self.authorize_read(item, read_budget=read_budget)
        return self.authorize(item)

    def _unchanged(self, item: WorkItem, context: ProtectionContext, *, read_budget=None) -> None:
        if self._authorize(item, read_budget) != context:
            raise PermissionError('batch artifact policy changed during IO')

    def _seal(self, item: WorkItem, kind: str, context: ProtectionContext, body: bytes) -> bytes:
        nonce = os.urandom(12)
        key = self.key_for_owner(item.owner_id)
        if len(key) != 32:
            raise ValueError('batch artifacts require a 256-bit owner key')
        sealed = leaf_timings.call('encrypt', AESGCM(key).encrypt, nonce, body, self._aad(item, kind, context))
        return MAGIC + nonce + sealed

    def _write(
        self,
        item: WorkItem,
        kind: str,
        body: bytes,
        limit: int,
        *,
        result_key: str | None = None,
        intake_silence: bool = False,
        record_origin: bool | None = None,
        record_lane_owner: str | None = None,
        handback: bool = False,
    ) -> str:
        if not body or len(body) > limit:
            raise ValueError('batch artifact exceeds bounded payload size')
        # A rollback manifest takes its encryption context from the fresh
        # registration transaction. Both live checks around the upload remain.
        context = None if handback else self.authorize(item)
        if item.privacy_generation is None or (context is not None and context.generation != item.privacy_generation):
            raise PermissionError('batch artifacts require the admitted privacy generation')
        key = result_key or uuid4().hex
        if not re.fullmatch(r'[0-9a-f]{32}', key):
            raise ValueError('bounded artifact identity required')
        name = f'{self.owner_prefix(item.owner_id)}{kind}/{item.segment_id}/{key}.enc'
        bind = self.bind_result_generation
        reservation_id = uuid4().hex if bind and kind == 'results' and result_attach_retirement_enabled() else None
        # Durable deletion outbox precedes cloud IO, including uncertain uploads.
        # Reserved random names are create-only and are never reused. The outbox
        # may erase this unique name before the provider returns its generation.
        registered_at = time.monotonic()
        registered = leaf_timings.call(
            'artifact_register',
            self.register_artifact,
            item,
            f'gs://{self.bucket_name}/{name}',
            kind,
            context,
            **({'record_origin': record_origin} if record_origin is not None else {}),
            **({'intake_silence': True} if intake_silence else {}),
            **({'record_lane_owner': record_lane_owner} if record_lane_owner is not None else {}),
            **({'result_reservation_id': reservation_id} if reservation_id else {}),
        )
        if handback:
            if not isinstance(registered, ProtectionContext) or registered.generation != item.privacy_generation:
                raise PermissionError('registration did not authorize the manifest')
            context = registered
        if context is None:
            raise PermissionError('missing artifact protection')
        self._unchanged(item, context)
        if kind == 'voice_evidence':
            self.verify_voice_retention()
        if time.monotonic() - registered_at > 30:
            raise TimeoutError('artifact registration too old to begin upload')
        blob = self.bucket.blob(name)
        if reservation_id:
            blob.metadata = {RESULT_RESERVATION_METADATA: reservation_id}
        blob.chunk_size = UPLOAD_CHUNK_BYTES
        # Omitting size forces the SDK's resumable path even for short captures.
        # SDK retries reuse this stream/session and the one registered name.
        sealed = self._seal(item, kind, context, body)
        leaf_timings.call(
            'upload',
            blob.upload_from_file,
            UploadStream(sealed),
            content_type='application/octet-stream',
            if_generation_match=0,
            timeout=UPLOAD_TIMEOUT,
            retry=UPLOAD_RETRY,
        )
        uploaded_at = time.monotonic()
        # An upload may succeed while deletion races it. Never return its URI
        # after revocation. Delete that exact version, never a newer object.
        generation = int(blob.generation)
        try:
            self._unchanged(item, context)
            if kind == 'voice_evidence' and time.time() >= voice_centroids.deadline(item.capture_at):
                raise PermissionError('voice evidence expired during upload')
        except Exception:
            blob.delete(if_generation_match=generation, timeout=30, retry=None)
            raise
        if generation <= 0:
            raise ValueError('storage did not return an immutable generation')
        uri = f'gs://{self.bucket_name}/{name}#{generation}'
        if bind and reservation_id:
            bind(item, uri, reservation_id)
        elif bind and kind == 'results':
            note_reservation_candidate('upload', uri)
        if (
            kind in {'audio', 'results'}
            and result_key is None
            and default_on('BATCH_STAGING_VERIFIED_SIZE_REUSE_ENABLED')
        ):
            _remember_upload_size(uri, context, blob, len(sealed))
        return StagedResultURI(uri, uploaded_at) if bind and kind == 'results' else uri

    def _reference(self, item: WorkItem, uri: str, kind: str) -> tuple[str, int]:
        parsed = urlsplit(uri)
        prefix = f'{self.owner_prefix(item.owner_id)}{kind}/{item.segment_id}/'
        name = parsed.path.removeprefix('/')
        if (
            parsed.scheme != 'gs'
            or parsed.netloc != self.bucket_name
            or parsed.query
            or not name.startswith(prefix)
            or not re.fullmatch(r'[0-9a-f]{32}\.enc', name[len(prefix) :])
            or not re.fullmatch(r'[1-9][0-9]{0,19}', parsed.fragment)
        ):
            raise ValueError('artifact must be an owner/segment-bound generation-pinned staging reference')
        return name, int(parsed.fragment)

    def missing_audio_evidence(self, item: WorkItem, *, now: float) -> dict | None:
        """Metadata GET only, pinned to the admitted immutable generation.

        Permission/timeouts/generation mismatch propagate as unknown. Never
        downloads, decrypts, lists, deletes, or registers an object.
        """
        context = self.authorize(item)
        if item.privacy_generation is None or context.generation != item.privacy_generation:
            raise PermissionError('batch artifacts require the admitted privacy generation')
        name, generation = self._reference(item, item.audio_uri, 'audio')
        blob = self.bucket.blob(name, generation=generation)
        try:
            blob.reload(if_generation_match=generation, timeout=30, retry=None)
        except NotFound:
            self._unchanged(item, context)
            return {
                'status': 404,
                'generation': generation,
                'uri_sha256': hashlib.sha256(item.audio_uri.encode()).hexdigest(),
                'verified_at': now,
            }
        self._unchanged(item, context)
        return None

    def _read(
        self,
        item: WorkItem,
        uri: str,
        kind: str,
        limit: int,
        *,
        read_budget=None,
        observed=None,
        reuse_change='staging_metadata',
    ) -> bytes:
        context = self._authorize(item, read_budget)
        if item.privacy_generation is None or context.generation != item.privacy_generation:
            raise PermissionError('batch artifacts require the admitted privacy generation')
        name, generation = self._reference(item, uri, kind)
        blob = self.bucket.blob(name, generation=generation)
        if read_budget is not None:
            read_budget.begin()

        def budgeted_read(read):
            try:
                return read()
            except (DeadlineExceeded, *STORAGE_TIMEOUT_ERRORS, TimeoutError) as exc:
                if read_budget is not None:
                    try:
                        read_budget.timeout(1)
                    except ArtifactReadLimit as limit:
                        raise limit from exc
                raise

        def reload_size():
            budgeted_read(
                lambda: leaf_timings.call(
                    'download_metadata',
                    blob.reload,
                    if_generation_match=generation,
                    timeout=read_budget.timeout(30) if read_budget is not None else 30,
                    retry=None,
                )
            )
            if observed is not None:
                observed.blob = blob
            return blob.size

        def download(size, metageneration=None):
            if not size or not 0 < size <= limit + len(MAGIC) + 28:
                raise ValueError('stored batch artifact exceeds bounded payload size')
            if read_budget is not None:
                read_budget.reserve(size)
            return budgeted_read(
                lambda: leaf_timings.call(
                    'download',
                    blob.download_as_bytes,
                    if_generation_match=generation,
                    **({'if_metageneration_match': metageneration} if metageneration else {}),
                    timeout=read_budget.timeout(60) if read_budget is not None else 60,
                    retry=None,
                )
            )

        listed = observed.blob if observed is not None else None
        metageneration = getattr(listed, 'metageneration', None)
        proof = None
        upload_key = None
        if (
            default_on('BATCH_ARTIFACT_METADATA_REUSE_ENABLED')
            and listed is not None
            and type(metageneration) is int
            and metageneration > 0
            and listed.name == name
            and listed.generation == generation
            and listed.size is not None
        ):
            proof = (listed.size, metageneration)
        elif (
            observed is None
            and kind in {'audio', 'results'}
            and default_on('BATCH_STAGING_VERIFIED_SIZE_REUSE_ENABLED')
        ):
            # _reference and current privacy authorization must precede this lookup.
            upload_key = (hashlib.sha256(uri.encode()).digest(), context)
            with _upload_sizes_lock:
                proof = _upload_sizes.get(upload_key)
            reuse_change = 'staging_upload_size'
        if proof is not None:
            try:
                sealed = download(*proof)
            except PreconditionFailed:
                if upload_key is not None:
                    with _upload_sizes_lock:
                        _upload_sizes.pop(upload_key, None)
                WAVE1_EVENTS.labels(reuse_change, 'retry').inc()
                WAVE1_EVENTS.labels(reuse_change, 'fallback').inc()
                REPLACEMENT_CALLS.labels(reuse_change, 'metadata').inc()
                size = reload_size()
                REPLACEMENT_CALLS.labels(reuse_change, 'payload').inc()
                sealed = download(size)
            else:
                avoided(reuse_change, 'metadata')
        else:
            sealed = download(reload_size())
        if read_budget is not None:
            read_budget.record_received(len(sealed))
            read_budget.timeout(60)
        if len(sealed) > limit + len(MAGIC) + 28 or not sealed.startswith(MAGIC):
            raise ValueError('invalid batch artifact envelope')
        offset = len(MAGIC)
        body = leaf_timings.call(
            'decrypt',
            AESGCM(self.key_for_owner(item.owner_id)).decrypt,
            sealed[offset : offset + 12],
            sealed[offset + 12 :],
            self._aad(item, kind, context),
        )
        self._unchanged(item, context, read_budget=read_budget)
        return body

    def persist_voice_evidence(self, item: WorkItem, payload: dict) -> str:
        if item.shadow or time.time() + UPLOAD_PENDING_SECONDS >= voice_centroids.deadline(item.capture_at):
            raise PermissionError('voice evidence unavailable')
        body = voice_centroids.encode(payload)
        if payload['capture_at'] != item.capture_at:
            raise ValueError('voice capture binding mismatch')
        self.verify_voice_retention()
        return self._write(item, 'voice_evidence', body, voice_centroids.MAX_BYTES)

    def verify_voice_retention(self) -> None:
        """Metadata-only check, before extraction and again before upload."""
        self.bucket.reload(timeout=30, retry=None)
        if (
            self.bucket.soft_delete_policy.retention_duration_seconds != 0
            or self.bucket.default_event_based_hold
            or self.bucket.retention_period not in (None, 0)
        ):
            raise PermissionError('voice evidence requires verified permanent erasure policy')

    def discard_voice_evidence(self, item: WorkItem, uri: str) -> None:
        # Erasure must work after revocation; the URI still proves owner, unit,
        # artifact kind and immutable generation. The outbox covers IO failure.
        name, generation = self._reference(item, uri, 'voice_evidence')
        try:
            self.bucket.blob(name, generation=generation).delete(if_generation_match=generation, timeout=30, retry=None)
        except NotFound:
            pass

    def load_voice_evidence(self, item: WorkItem, uri: str, *, expires_at: float) -> dict:
        # The caller obtains the shortened deadline from the registered,
        # privacy-fenced unit receipt; it is mandatory even for direct reads.
        due = min(voice_centroids.deadline(item.capture_at), expires_at)
        if not 0 < expires_at <= voice_centroids.deadline(item.capture_at):
            raise ValueError('registered voice evidence deadline required')
        if time.time() >= due:
            raise PermissionError('voice evidence expired')
        payload = voice_centroids.decode(self._read(item, uri, 'voice_evidence', voice_centroids.MAX_BYTES))
        if payload['capture_at'] != item.capture_at or time.time() >= min(due, payload['expires_at']):
            raise PermissionError('voice evidence expired or unbound')
        return payload

    def stage_audio(
        self,
        item: WorkItem,
        wav: bytes,
        *,
        record_origin: bool | None = None,
        record_lane_owner: str | None = None,
        handback: bool = False,
    ) -> str:
        """Admission calls this before enqueue; audio AAD excludes its own URI."""
        return self._write(
            item,
            'audio',
            wav,
            AUDIO_LIMIT,
            record_origin=record_origin,
            record_lane_owner=record_lane_owner,
            handback=handback,
        )

    def stage_record_plan(self, item: WorkItem, plan: dict, *, record_lane_owner: str | None = None) -> str:
        """Small encrypted continuation, attached to the record coordinator.

        Uses the normal owner/privacy-fenced staging outbox. It contains only
        immutable source slices and is never sent to a compute worker.
        """
        body = json.dumps(plan, allow_nan=False, separators=(',', ':')).encode()
        return self._write(item, 'audio', body, RESULT_LIMIT, record_origin=True, record_lane_owner=record_lane_owner)

    def load_record_plan(self, item: WorkItem, uri: str) -> dict:
        return json.loads(self._read(item, uri, 'audio', RESULT_LIMIT))

    def load_record_source_table(self, item: WorkItem, *, read_budget=None) -> tuple[float, list[dict[str, Any]]]:
        """Read and verify only a staged record job's OMIRECORD1 capture_at and source references."""
        body = self._read(item, item.audio_uri, 'audio', RESULT_LIMIT, read_budget=read_budget)
        if not body.startswith(RECORD_MAGIC):
            raise InvalidRetainedManifest('record job audio is not a retained source manifest')
        try:
            manifest = json.loads(body[len(RECORD_MAGIC) :])
        except ValueError:
            raise InvalidRetainedManifest('retained audio manifest is not JSON') from None
        finally:
            del body
        references = manifest.get('references') if isinstance(manifest, dict) else None
        capture_at = manifest.get('capture_at') if isinstance(manifest, dict) else None
        if (
            not isinstance(references, list)
            or not isinstance(manifest.get('context'), dict)
            or not 1 <= len(references) <= MAX_REFERENCES
            or manifest.get('owner_id') != item.owner_id
            or manifest.get('conversation_id') != item.conversation_id
            or isinstance(capture_at, bool)
            or not isinstance(capture_at, (int, float))
            or not math.isfinite(capture_at)
            or capture_at <= 0
            or capture_at != item.capture_at
        ):
            raise InvalidRetainedManifest('retained audio manifest binding mismatch')
        result = [dict(ref) for ref in references if isinstance(ref, dict)]
        manifest.clear()
        if len(result) != len(references):
            raise InvalidRetainedManifest('malformed retained audio manifest')
        return float(capture_at), result

    def load_record_references(self, item: WorkItem, *, read_budget=None) -> list[dict[str, Any]]:
        """Read and verify only a staged record job's OMIRECORD1 source reference table (no audio decode)."""
        return self.load_record_source_table(item, read_budget=read_budget)[1]

    def fetch_audio(self, item: WorkItem, *, read_budget=None, confirm_retained_digest=False) -> bytes:
        body = self._read(item, item.audio_uri, 'audio', AUDIO_LIMIT, read_budget=read_budget)
        if body.startswith(RECORD_MAGIC):
            conversation_id = item.conversation_id
            if not conversation_id:
                raise ValueError('retained audio requires a registered conversation')
            allowed = {
                required_private_archive_bucket(),
                os.getenv('BUCKET_AUDIO_DERIVED', '').strip(),
                canonical_regional_bucket(),
            }

            memo = ReadMemo()

            def fetch(ref, *, fresh=False):
                listing = None
                if not fresh and default_on('BATCH_SOURCE_VERIFIED_METADATA_REUSE_ENABLED') and 'metadata' in ref:
                    listing = {
                        'size': ref.get('source_size'),
                        'metageneration': ref.get('source_metageneration'),
                        'metadata': ref['metadata'],
                        'source_metadata_reuse': True,
                    }
                return read_reference(
                    self.client,
                    ref,
                    item.owner_id,
                    conversation_id,
                    allowed,
                    self.key_for_owner(item.owner_id),
                    source_metadata=True,
                    read_budget=read_budget,
                    listed_source=listing,
                    report_payload_bytes=True,
                    retry_stale_metadata=not fresh,
                    memo=None if fresh else memo,
                )

            def confirm_mismatch(ref):
                # The same privacy/ownership fence as the post-materialize check,
                # applied before the single confirmation read of the same pinned ref.
                self._authorize(item, read_budget)
                return fetch(ref, fresh=True)

            wav = materialize(
                body,
                item,
                fetch,
                confirm_mismatch=confirm_mismatch if confirm_retained_digest else None,
            )
            self._authorize(item, read_budget)
            return wav
        return body

    def stage_intake_silence(self, item: WorkItem, duration: float, *, record_origin: bool) -> str:
        """Reserve the worker's strict-silence result before atomic intake."""
        if item.shadow or item.requires_compute_admission:
            raise ValueError('intake silence cannot enter shadow or compute admission')
        body = json.dumps(silence_payload(duration), allow_nan=False, separators=(',', ':')).encode()
        return self._write(item, 'results', body, RESULT_LIMIT, record_origin=record_origin, intake_silence=True)

    def persist_result(self, item: WorkItem, payload: dict[str, Any], *, record_origin: bool | None = None) -> str:
        if item.shadow:
            # Shadow transcripts/diarization never enter durable storage.
            if self.shadow_result is None:
                raise PermissionError('shadow result sink required')
            self.authorize(item)
            self.shadow_result(item, payload)
            return 'shadow:' + item.segment_id
        body = json.dumps(payload, allow_nan=False, separators=(',', ':')).encode()
        return self._write(item, 'results', body, RESULT_LIMIT, record_origin=record_origin)

    def persist_recovery_result(self, item: WorkItem, payload: dict[str, Any], token: str) -> str:
        if item.shadow:
            raise PermissionError('shadow recovery may only record outcomes')
        body = json.dumps(payload, allow_nan=False, separators=(',', ':')).encode()
        return self._write(item, 'results', body, RESULT_LIMIT, result_key=token)

    def recover_result(self, item: WorkItem, token: str) -> tuple[str, dict[str, Any]] | None:
        if not re.fullmatch(r'[0-9a-f]{32}', token):
            raise ValueError('bounded recovery token required')
        context = self.authorize(item)
        if context.generation != item.privacy_generation:
            raise PermissionError('recovery generation changed')
        name = f'{self.owner_prefix(item.owner_id)}results/{item.segment_id}/{token}.enc'
        blob = self.bucket.blob(name)
        try:
            blob.reload(timeout=30, retry=None)
        except NotFound:
            return None
        uri = f'gs://{self.bucket_name}/{name}#{int(blob.generation)}'
        bind = self.bind_result_generation
        retirement = bind and result_attach_retirement_enabled()
        reservation_id = (blob.metadata or {}).get(RESULT_RESERVATION_METADATA) if retirement else None
        # Authenticate the owner, admitted clocks, generation and encrypted body
        # before acknowledging an upload whose successful reply was lost.
        observed = RecoveryObservation(blob)
        try:
            self.load_result(item, uri, _observed=observed)
            if default_on('BATCH_STAGING_RECOVERY_METADATA_REUSE_ENABLED'):
                # The consumer still reads and authorizes its own payload. Reuse
                # only the size/version observation made by this recovery lookup.
                payload = self.load_result(item, uri, _observed=observed, _reuse_change='staging_recovery_metadata')
            else:
                payload = self.load_result(item, uri)
            if bind and reservation_id:
                bind(item, uri, reservation_id)
            elif bind and not retirement:
                # Legacy objects have no reservation metadata. Count every authenticated recovery.
                note_reservation_candidate('recover', uri)
        except ResultReservationUnavailable:
            return None
        except NotFound:
            if not reservation_id:
                raise
            return None  # Reaping can delete a generation between the metadata read and download.
        return uri, payload

    def load_result(
        self, item: WorkItem, uri: str, *, read_budget=None, _observed=None, _reuse_change='staging_metadata'
    ) -> dict[str, Any]:
        payload = json.loads(
            self._read(
                item,
                uri,
                'results',
                RESULT_LIMIT,
                read_budget=read_budget,
                observed=_observed,
                reuse_change=_reuse_change,
            )
        )
        if not isinstance(payload, dict):
            raise ValueError('batch result must be a JSON object')
        return payload
