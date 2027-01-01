"""Durable live/desktop admission, drained independently of reconciliation.

Capture reserves its route in the existing conversation create. Finalization
registers a privacy-fenced pending job before closing its own durable job. No
Firestore reads are added to audio frames, provisional segments or pusher flush.
"""

import asyncio
from collections.abc import Generator
from contextvars import ContextVar
from dataclasses import replace
from enum import StrEnum
from typing import Any
import hashlib
import json
import logging
import math
import os
import threading
import time

from utils.conversations.v3.live import FINISH_RECORDING_FIELD
from utils.conversations import phase_shadow

from config.capture_retention import RETAINED_AT
from database import record_repair_hold as repair_hold
from database import record_pause_custody as custody
from config.record_wal_storage import canonical_regional_bucket
from config.go_batch import external_native_record_candidate, protected_native_record_enabled
from config.refactor_modes import default_on
from utils.other.audio_frame_table import admission_frames
from utils.other.raw_audio import WAL_FORMAT
from utils.other.gcs_read_reuse import ReadMemo, admission_reuse_enabled, avoided
from config.policy import BatchUnitPolicy, resolve_batch_policy
from config.audio_archive import derived_audio_bucket
from config.record_wal_duplicate import SOURCE_FIELD
from config.record_audio import (
    BARRIER_BLOCKERS,
    BARRIER_NOT_CLOSED,
    TOKEN_KINDS,
    barrier_cause_metrics_enabled,
    record_identity,
    require_record_audio_barrier,
)
from config.record_partial import (
    INVENTORY_IDLE_SECONDS,
    INVENTORY_POLL_SECONDS,
    UNIT_REFERENCES,
    UNIT_SECONDS,
    enabled as partial_records_enabled,
)
from config.record_latency import record_seal_wake_preserved_enabled
from config.record_drain import (
    record_drain_batch,
    record_drain_concurrency,
    record_drain_lease_seconds,
    record_drain_privacy_defer_seconds,
    record_drain_idle_without_progress_enabled,
    barrier_retry_delay,
    PYTHON_SERVING_OFF,
    RAW_CAPTURE_NO_MANIFEST,
    RAW_GAP_NOT_SETTLED,
    UNCOVERED_RAW_INVALID,
    deterministic_record_admission_refusal,
    failure_backs_off,
    failure_retry_delay,
    inventory_limit_retry_delay,
    record_drain_barrier_backoff_enabled,
    record_drain_failure_backoff_enabled,
    record_tail_refusal_reuse_enabled,
    TAIL_NOT_DURABLE,
    TAIL_REFUSAL_REUSE_MIN_REFUSALS,
)
from database.batch_pipeline_policy import load_job_policy
from database.batch_ramp import ramp_admission_policy
from config.batch_pipeline import (
    Priority,
    RecordOwnerContention,
    record_capture_eligible,
    batch_held_dead_letter_enabled,
    RECORD_DEAD_LETTER_SECONDS,
)
from config.batch_pipeline_finish import finish_socket_path, priority_finish_enabled
from database.conversations import claim_record_lane_owner, is_soft_deleted
from utils.batch_pipeline import go_native_record, live_receipt_overlap
from utils.batch_pipeline.record_provider import admit_record_units, native_finish_route, paid_vendor_language
from utils.batch_pipeline.route_selection import vendor_tier
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import FirestoreStore
from database.batch_pipeline_shadow_hook import shadow_from_env
from utils.batch_pipeline.artifact_policy import create_artifact_store
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem
from utils.batch_pipeline.scheduler import owner_key
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget
from utils.batch_pipeline.source_audio import (
    MAGIC,
    MAX_REFERENCES,
    MAX_SOURCE_BYTES,
    listed_reference,
    read_reference,
    validate_reference,
    batch_timing_store,
)
from utils.batch_pipeline.record_drain_page import select_records
from utils.batch_pipeline.record_barrier import precheck_fragment_tail, tail_refusal_fingerprint, validate_record_tail
from utils.batch_pipeline.record_tail_refusal import listed_end, tail_labels
from utils.batch_pipeline.record_wal_source import attest
from utils.batch_pipeline.record_language import authorize_record_language, prove_manifest
from utils.batch_pipeline.language_receipt import admission as language_admission_receipt
from database.record_partial import admit_with_gaps
from utils.batch_pipeline import record_raw_gaps
from utils.batch_pipeline.record_partial import drain_partial, record_failure as record_partial_failure
from config.record_seal_rules import overlap_trim_enabled
from config.record_seal_repair import fresh_enabled as fresh_seal_repair_enabled
from utils.executors import db_executor, storage_executor, run_blocking, start_background_task
from utils.other.local_storage import create_storage_client
from utils.other.storage import list_audio_chunks, private_cloud_sync_bucket
from utils.observability.reasons import ReasonFamily, reason_label
from utils.rollout.runtime_percent import runtime_revision, warm_ramp
from utils.sync.stage import current_stage
from config.server_batch import owned as server_batch_owned, has_audio as server_batch_has_audio

logger = logging.getLogger(__name__)
OWNER = 'batch_live_v1'
UPLOAD_GRACE_SECONDS = 0
# Literal admission refusals worth counting; any other text could carry a value
# and is reported only as `other`.
_RETRY_REASONS = frozenset(
    {
        'audio staging reservation missing or reclaimed',
        'capture upload barrier changed during staging',
        BARRIER_NOT_CLOSED,
        'complete ordered sibling set must match immutable projection binding',
        'conflicting retained audio overlap',
        'existing segment cannot change its immutable intake binding',
        'invalid encrypted audio frame',
        'invalid retained audio size',
        'native provider outbox factory required',
        'partial continuation changed',
        'partial continuation ownership changed',
        'partial page unavailable',
        'partial record barrier disabled',
        'pending recording owner cannot change',
        PYTHON_SERVING_OFF,
        'record owner is immutable',
        'record protocol cutover barrier closed',
        'registered record target unavailable',
        'retained audio reference is outside admitted source',
        'retained audio source exceeds size budget',
        'retained capture checksum mismatch',
        'retained capture finish missing',
        'retained capture not durable yet',
        'retained capture reference budget exceeded',
        'retained capture tail not durable yet',
        'retained capture unit budget exceeded',
        'retained source has no aligned audio',
        RAW_CAPTURE_NO_MANIFEST,
        UNCOVERED_RAW_INVALID,
        RAW_GAP_NOT_SETTLED,
        'truncated encrypted audio length',
        'unit has no capture end',
        'work identity must match projection binding',
    }
)


# Each async worker owns its current stage. No IDs, exception strings or task-local
# state cross the claim boundary. Only the final, committed defer result counts.
_admission_stage = ContextVar('record_admission_stage', default='start')


class _AttemptOutcome(StrEnum):
    ADVANCED = 'advanced'
    DEFERRED = 'deferred'
    RETRY = 'retry'
    PRIVACY = 'privacy'
    EXPIRED = 'expired'
    CANCELLED = 'cancelled'
    ERROR = 'error'
    UNKNOWN = 'unknown'


class _AttemptReason(StrEnum):
    NONE = 'none'
    BARRIER = 'barrier_open'
    NO_CAPTURE = 'capture_not_durable'
    NO_TAIL = 'tail_not_durable'
    INVENTORY_LIMIT = 'inventory_limit'
    REGISTRATION_TIMEOUT = 'registration_timeout'
    UPLOAD_TIMEOUT = 'upload_timeout'
    TIMEOUT = 'timeout'
    PARTIAL = 'partial_wait'
    PRIVACY = 'privacy_blocked'
    SERVING_OFF = 'python_serving_off'
    OTHER = 'other'
    UNKNOWN = 'unknown'


def _attempt_reason(error):
    # Do not format exception payloads just to label an attempt.
    message: str = error.args[0] if len(error.args) == 1 and type(error.args[0]) is str else ''
    if isinstance(error, TimeoutError):
        return {
            'speaker audio listing budget exhausted': 'inventory_limit',
            'raw capture manifest index budget exhausted': 'inventory_limit',
            'raw capture index budget exhausted': 'inventory_limit',
            'regional raw-live index budget exhausted': 'inventory_limit',
            'artifact registration too old to begin upload': 'registration_timeout',
            'batch artifact upload deadline exceeded': 'upload_timeout',
        }.get(message, 'timeout')
    if isinstance(error, ValueError):
        return {
            BARRIER_NOT_CLOSED: 'barrier_open',
            'retained capture not durable yet': 'capture_not_durable',
            'retained capture tail not durable yet': 'tail_not_durable',
            PYTHON_SERVING_OFF: 'python_serving_off',
        }.get(message, 'other')
    return 'other'


def _tail_refusal_fingerprint(chunks, *finishes):
    return tail_refusal_fingerprint(runtime_revision(), chunks, *finishes)


def _tail_tagged(error, fingerprint, labels=None):
    """Mark a tail refusal in place: its original frame still names the refusing check."""
    setattr(error, 'tail_fingerprint', fingerprint)
    setattr(error, 'tail_labels', labels)
    return error


def _observe_attempt(metrics, outcome, reason):
    if metrics is None:
        return
    try:
        metrics.record_admission_attempts.labels(
            stage=_admission_stage.get(),
            outcome=reason_label(ReasonFamily.WORK_OUTCOME, outcome, _AttemptOutcome),
            reason=reason_label(ReasonFamily.RETRY, reason, _AttemptReason),
        ).inc()
    except Exception:
        pass  # Observation must never interrupt the drain or mask its exception.


def _observe_barrier_refusal(counter, error) -> None:
    try:
        blocker = getattr(error, 'barrier_blocker', None)
        kind = getattr(error, 'barrier_token_kind', None)
        counter.labels(
            blocker if blocker in BARRIER_BLOCKERS else 'unknown',
            kind if kind in TOKEN_KINDS else 'unknown',
        ).inc()
    except Exception:
        pass  # Observability never changes a drain outcome.


def _observe_tail_refusal(metrics, error) -> None:
    try:
        labels = getattr(error, 'tail_labels', None)
        if labels is not None and str(error) == TAIL_NOT_DURABLE:
            metrics.record_tail_refusals.labels(*labels).inc()
    except Exception:
        pass  # Observability never changes a drain outcome.


def _retry_reason(error: BaseException) -> str:
    if not isinstance(error, ValueError):
        return '-'
    text = str(error)
    return text.replace(' ', '_').replace('/', '_') if text in _RETRY_REASONS else 'other'


BATCH_LEDGER_OWNERS = frozenset({OWNER, 'batch_sync_v1'})


def observe_admitted(uid: str, conversation: dict, *, now=None) -> bool:
    """Fail-open C1 admission: the capture entered the in-flight ledger.

    The row is created at the durable admission that gives this capture a batch
    owner, so the census gets a denominator row even when the capture never
    reaches a later stage. A later repair that admits after the seal already
    wrote ``sealed`` keeps that forward stage: the ledger is forward-only and
    refuses the rewind. A reconnect or finalizer replay can only produce a
    duplicate, a forward refusal, or an illegal-transition refusal; never a
    second admission. A deleted capture gets no row, matching the seal's fence.
    """
    capture_id = conversation.get('id')
    if not isinstance(capture_id, str) or not capture_id or conversation.get('deleted'):
        return False
    try:
        from database import pipeline_ledger
        from database._client import get_firestore_client

        client = get_firestore_client()
        owner_ref = client.collection('users').document(uid)
        source_ref = owner_ref.collection('conversations').document(capture_id)
        return pipeline_ledger.advance(
            uid,
            capture_id,
            pipeline_ledger.CAPTURING,
            now=time.time() if now is None else now,
            source_ref=source_ref,
            owner_ref=owner_ref,
            firestore_client=client,
        )
    except Exception as error:  # The real admission is already authoritative.
        logger.warning('event=batch_live_ledger outcome=error stage=capturing exception_type=%s', type(error).__name__)
        return False


def reserve_recording(uid: str, conversation: dict) -> str | None:
    """Cover captures already in progress at enablement, before legacy admission."""
    owner = conversation.get('record_lane_owner')
    if owner:
        # A lane claimed on a streaming path is still an admission; the writer is
        # idempotent, and a sealed or later row keeps its forward stage.
        if owner in BATCH_LEDGER_OWNERS:
            observe_admitted(uid, conversation)
        return owner
    policy = resolve_batch_policy(uid)
    if conversation.get('status') not in {'in_progress', 'processing'} or not record_capture_eligible(
        uid, conversation, policy=policy
    ):
        return None
    if not ramp_admission_policy(uid, policy).live_record_enabled:
        return None
    revision = claim_record_lane_owner(uid, conversation['id'], OWNER, conversation.get('updated_at'))
    if revision is None:
        raise RecordOwnerContention('record route snapshot changed')
    conversation.update(record_lane_owner=OWNER, updated_at=revision)
    observe_admitted(uid, conversation)
    return OWNER


def register_recording(
    uid: str, conversation: dict, *, store=None, now=None, transaction=None, server_flags=None, restoring: bool = False
) -> bool:
    if conversation.get('record_lane_owner') != OWNER:
        return False
    if server_batch_owned(conversation) and not server_batch_has_audio(conversation):
        return False
    if conversation.get('deleted') or conversation.get('uses_custom_stt'):
        return False
    # Only explicit register-first restore may cross the discard fence. Use
    # restore's tombstone predicate and also refuse a merged-away donor.
    if restoring:
        if is_soft_deleted(conversation) or conversation.get('sync_merged_into'):
            return False
    elif conversation.get('discarded'):
        return False
    if not conversation.get('private_cloud_sync_enabled'):
        return False
    if transaction is None:
        store = store or shadow_from_env(FirestoreStore(f'batch_pipeline_{current_stage()}'))
    now = time.time() if now is None else now
    content, segment = record_identity(uid, conversation['id'])
    # The immutable native owner is main's earlier admission receipt. A later
    # cohort rollback cannot cancel it before finalization registers the unit.
    policy = replace(
        resolve_batch_policy(uid, flags=server_flags) if server_flags is not None else resolve_batch_policy(uid),
        batch_enabled=True,
        live_admission_enabled=True,
        live_record_enabled=True,
    )
    snapshot = {
        key: conversation.get(key)
        for key in (
            'id',
            'source',
            'language',
            'client_device_id',
            'client_platform',
            'started_at',
            'finished_at',
            'data_protection_level',
        )
    }
    if (conversation.get('external_data') or {}).get('server_batch_only') is True:
        snapshot['server_batch_only'] = True

    # Only the authenticated registration context can attest funding. Never
    # copy a BYOK claim from the conversation or persist any key material.
    from utils.byok import get_byok_uid, has_validated_byok_keys

    validated_byok = (
        has_validated_byok_keys() and get_byok_uid() == uid and go_native_record.external_native_record_enabled(uid)
    )

    def commit(tx):
        previous = tx.get('jobs', segment)
        if previous:
            return True
        generation = tx.check_privacy(uid, (conversation['id'],))
        tx.put(
            'jobs',
            segment,
            {
                'segment_id': segment,
                'owner_id': uid,
                'owner_key': owner_key(uid),
                'conversation_id': conversation['id'],
                'privacy_generation': generation,
                'priority': int(Priority.FRESH),
                'state': 'record_pending',
                'available_at': now + UPLOAD_GRACE_SECONDS,
                'enqueued_at': now,
                'record_content_id': content,
                'record_snapshot': snapshot,
                **({custody.EXPOSED: True} if custody.exposed(conversation) else {}),
                **({'record_validated_byok': True} if validated_byok else {}),
                'policy': policy.to_dict(),
                'policy_source': 'admission',
                'merge_pending': False,
                **({'registration_origin': 'restore'} if restoring else {}),
            },
        )
        return True

    # Operator seal backfill joins registration to the row's existing transaction.
    # The caller owns flushing buffered writes after all privacy reads complete.
    if transaction is not None:
        return commit(transaction)
    assert store is not None
    return store.run(commit)


# Only immutable decode facts, never PCM, owner keys or a listing. Eviction
# simply returns the next walk to its generation-fenced download.
_coldline_proofs = ReadMemo(max_bytes=4 * 1024 * 1024)


def _coldline_proof_key(chunk, ref, key, *, verified_fragment=False):
    if (
        chunk.get('storage_class') != 'COLDLINE'
        or (chunk.get('raw_offset_samples') is not None and not verified_fragment)
        or type(chunk.get('metageneration')) is not int
        or chunk['metageneration'] <= 0
        or type(chunk.get('size')) is not int
        or not 0 < chunk['size'] <= MAX_SOURCE_BYTES
        or not isinstance(chunk.get('metadata'), dict)
        or not default_on('BATCH_SOURCE_VERIFIED_METADATA_REUSE_ENABLED')
        or not default_on('BATCH_COLDLINE_DECODE_REUSE_ENABLED')
    ):
        return None
    # Bind decryption and every input to decode_source. The reference
    # includes bucket, owner-scoped path, data generation and span rate.
    identity = json.dumps(
        [ref, chunk['metageneration'], chunk['size'], chunk['metadata'], chunk.get('admission_manifest')],
        sort_keys=True,
    )
    return hashlib.sha256(hashlib.sha256(key).digest() + identity.encode()).digest()


def retained_record_units(
    uid,
    conversation_id,
    chunks,
    client,
    key,
    *,
    diagnostics=None,
    partial=False,
    decoded_tail=None,
    sweep_downloads=None,
    record_source_proof=False,
    unit_seconds=3600,
) -> Generator[tuple[float, float, list[dict[str, Any]]], None, None]:
    """Bounded units (one hour by default); earlier retained objects own overlapping frames."""
    trim_divergent = overlap_trim_enabled()
    unit_frames = (UNIT_SECONDS if partial else unit_seconds) * 16000
    reference_limit = UNIT_REFERENCES if partial else MAX_REFERENCES
    allowed = {private_cloud_sync_bucket, derived_audio_bucket(), canonical_regional_bucket()}
    references, start, end, previous_pcm = [], None, None, b''
    capture_origin = None
    fragment_memo = None
    for index, chunk in enumerate(chunks):
        ref = listed_reference(chunk, private_cloud_sync_bucket)
        capture = float(chunk['timestamp'])
        if capture_origin is None:
            capture_origin = capture
        # Quantize once to the capture's sample grid, including the lookahead.
        capture = capture_origin + round((capture - capture_origin) * 16000) / 16000
        frames_table = None
        if (
            (record_source_proof or partial)
            and decoded_tail is None
            and chunk.get('admission_manifest')
            and chunk.get('source_metadata_reuse')
            and chunk['metadata'].get('format') == WAL_FORMAT
            and admission_reuse_enabled()
            and default_on('BATCH_SOURCE_VERIFIED_METADATA_REUSE_ENABLED')
            and default_on('PRIVATE_SYNC_COMPACT_MANIFEST_REUSE_ENABLED')
        ):
            validate_reference(ref, uid, conversation_id, allowed)
            frames_table = admission_frames(client.bucket(ref['bucket']), uid, ref, chunk)
        # Age alone is never coverage. Skip only a previously verified decode
        # with both the media and independent frame table still pinned.
        settled = (
            frames_table is not None
            and chunk.get('storage_class') == 'COLDLINE'
            and 0 < chunk.get('raw_created_at', 0) < time.time() - 30 * 86400
            and default_on('BATCH_COLDLINE_FRAGMENT_REUSE_ENABLED')
        )
        proof_key = _coldline_proof_key(chunk, ref, key, verified_fragment=settled) if decoded_tail is None else None
        proof = _coldline_proofs.get(proof_key) if proof_key is not None else None
        if proof is not None:
            # Both sides of an overlap must supply real bytes. A new neighbor
            # can require comparison even when this object has not changed.
            next_capture = (
                capture_origin + round((float(chunks[index + 1]['timestamp']) - capture_origin) * 16000) / 16000
                if index + 1 < len(chunks)
                else None
            )
            if (end is not None and capture < end) or (
                next_capture is not None
                and capture + (chunk['span']['samples'] * 2 if settled else proof[0]) / 32000 > next_capture
            ):
                proof = None
        if proof is not None:
            validate_reference(ref, uid, conversation_id, allowed)
            _, source_digest, sample_rate, raw_digest = proof
            ref.update(metadata=chunk['metadata'], sample_rate=sample_rate)
            if raw_digest is not None:
                ref['raw_sha256'] = raw_digest
            if record_source_proof:
                ref.update(source_size=chunk['size'], source_metageneration=chunk['metageneration'])
            avoided('coldline_decode', 'payload', payload_bytes=chunk['size'])
            pcm = b''
        else:
            if decoded_tail is not None and decoded_tail.get('chunk') is chunk:
                ref, pcm = dict(decoded_tail['ref']), decoded_tail['pcm']
            else:
                if (
                    fragment_memo is None
                    and chunk.get('storage_class') == 'COLDLINE'
                    and chunk.get('raw_offset_samples') is not None
                    and default_on('BATCH_COLDLINE_FRAGMENT_REUSE_ENABLED')
                    and default_on('BATCH_COLDLINE_DECODE_REUSE_ENABLED')
                ):
                    fragment_memo = ReadMemo(max_bytes=4 * 1024 * 1024)
                options = {'frames': frames_table} if frames_table is not None else {}
                if sweep_downloads is not None:
                    options['pending_download'] = sweep_downloads.take(index, private_cloud_sync_bucket, allowed)
                pcm = read_reference(
                    client,
                    ref,
                    uid,
                    conversation_id,
                    allowed,
                    key,
                    source_metadata=True,
                    listed_source=chunk,
                    fragment_memo=fragment_memo,
                    record_source_proof=record_source_proof,
                    record_raw_sha256=True,
                    **options,
                )
                if decoded_tail is not None and chunk is chunks[-1]:
                    decoded_tail.update(chunk=chunk, ref=dict(ref), pcm=pcm)
            if not pcm or len(pcm) % 2:
                raise ValueError('retained source has no aligned audio')
            source_digest = hashlib.sha256(pcm).hexdigest()
            if proof_key is not None:
                facts = (len(pcm), source_digest, ref['sample_rate'], ref.get('raw_sha256'))
                _coldline_proofs.put(proof_key, facts, 256)
        comparison_pcm = pcm
        source_skip, count = 0, 0
        raw_offset = chunk.get('raw_offset_samples')
        if raw_offset is not None:
            # A listed raw fragment selects its own samples from the unchanged
            # pack. A gapped pack yields one fragment per contiguous run, so
            # reading the whole pack for every fragment would duplicate audio
            # and close the writer's gaps.
            count = int((chunk.get('span') or {}).get('samples', 0))
            if count <= 0:
                raise ValueError('raw fragment has no sample span')
            source_skip = int(raw_offset)
            if proof is not None:
                if source_skip < 0 or (source_skip + count) * 2 > proof[0]:
                    raise ValueError('raw fragment exceeds its source pack')
            else:
                pcm = pcm[source_skip * 2 : (source_skip + count) * 2]
                if len(pcm) != count * 2:
                    raise ValueError('raw fragment exceeds its source pack')
            # The next overlap compares against this fragment's tail, not the
            # whole pack the fragment was selected from.
            comparison_pcm = pcm
        # Resolve even a one-frame overlap: the manifest reader forbids
        # overlapping slices, so the proof cannot let that frame through twice.
        if end is not None and round((end - capture) * 16000) > 0:
            overlap = round((end - capture) * 16000) * 2
            if overlap > len(previous_pcm):
                raise ValueError('conflicting retained audio overlap')
            # A contained object compares only the frames it actually carries.
            prior_start = len(previous_pcm) - overlap
            divergent = pcm[:overlap] != previous_pcm[prior_start : prior_start + min(overlap, len(pcm))]
            if divergent and not trim_divergent:
                raise ValueError('conflicting retained audio overlap')
            # Preserve the old refusal for short contained objects when off.
            if not trim_divergent and len(pcm) < overlap:
                raise ValueError('conflicting retained audio overlap')
            if divergent and diagnostics is not None:
                diagnostics['trimmed_divergent_overlaps'] = diagnostics.get('trimmed_divergent_overlaps', 0) + 1
            source_skip = source_skip + overlap // 2
            pcm, capture = pcm[overlap:], end
            if not pcm:
                continue
            # The next overlap may reach into this object's discarded prefix.
            # Keep its full extent with earlier accepted bytes in that prefix,
            # so both the size fence and divergence count use the accepted union.
            comparison_pcm = previous_pcm[-overlap:] + pcm if trim_divergent else pcm
        if start is not None and end is not None and capture - end > 30:
            yield start, end - start, references
            references, start = [], None
        offset = 0
        length = (count * 2 if raw_offset is not None else proof[0]) if proof is not None else len(pcm)
        while offset < length:
            if start is None:
                start = capture + offset / 32000
            position = round((capture + offset / 32000 - start) * 16000)
            if position >= unit_frames or partial and len(references) >= reference_limit:
                if end is None:
                    raise ValueError('unit has no capture end')
                yield start, end - start, references
                references, start = [], None
                continue
            frames = min((length - offset) // 2, unit_frames - position)
            references.append(
                {
                    **ref,
                    'pcm_sha256': source_digest,
                    'start_frame': position,
                    'offset_frame': source_skip + offset // 2,
                    'frames': frames,
                }
            )
            if len(references) > MAX_REFERENCES:
                raise ValueError('retained capture reference budget exceeded')
            offset += frames * 2
            end = capture + offset / 32000
            if position + frames == unit_frames:
                yield start, end - start, references
                references, start = [], None
        previous_pcm = comparison_pcm
    if references and start is not None and end is not None:
        yield start, end - start, references


_FAST_FINISH_TASKS: set = set()
# Conversations whose first-transcript pass this process already started. Admission can be
# retried or re-run; one provider transcription per recording is enough.
_FAST_FINISH_STARTED: dict[str, None] = {}
_FAST_FINISH_STARTED_MAX = 4096
# Bound whole passes, not provider requests. Each pass holds a storage thread as its coordinator and
# up to its window of five-minute chunk buffers (9.6 MB each); its chunk requests run on the shared
# fast-finish chunk pool, which caps provider requests for the process. Short and serial passes share
# two slots (4 buffers each); a long pass (over 20 minutes of audio) takes its own single slot (12
# buffers), so long recordings never hold a short Finish's slot: 20 buffers, about 192 MB, per process,
# plus at most one buffer per pool worker for a request a stopped pass left running. With
# CONVERSATIONS_V3_FAST_FINISH_CHUNKED=off every pass is serial and holds a whole recording of up to
# 20 minutes instead, as before.
_FAST_FINISH_SLOTS = threading.BoundedSemaphore(2)
_FAST_FINISH_LONG_SLOTS = threading.BoundedSemaphore(1)
# A short Finish waits this long for a slot (inside its deadline) instead of answering busy at once.
_FAST_FINISH_SHORT_SLOT_WAIT_SECONDS = 10.0


def _admitted_these_units(admitted, job_id) -> bool:
    """The intake answered ``batch`` for this binding's own job (a same-job replay included)."""
    return isinstance(admitted, dict) and admitted.get('outcome') == 'batch' and admitted.get('job_id') == job_id


async def _manual_finish_admitted(
    store, uid, conversation_id, current, units, client, key, privacy_generation=None
) -> None:
    """After a manually finished v3 recording is admitted: apply its cut, or start the first transcript.

    A single batch unit projects as one transcript, so its cut is safe to store now. Several units
    project one at a time; cutting on the first would lock a partial window, so those keep the
    silence and lock timers unless the first-transcript pass writes every unit at once, and only
    then does that pass store the cut. Never raises and never delays admission's result.
    """
    from config.server_batch import manual_end_marker_enabled
    from database import conversations as conversations_db, conversations_v3
    from utils.conversations.v3 import fast_finish, metrics as v3_metrics, triggers as v3_triggers
    from utils.conversations.v3.policy import NATIVE_MANUAL_STOP

    # One end-to-end budget for the pass, from here: slot wait and every provider request count.
    deadline = time.monotonic() + fast_finish.PASS_DEADLINE_SECONDS
    try:
        if not current.get('recording') or not current.get('v3_manual_end_requested'):
            return
        if current.get(NATIVE_MANUAL_STOP):
            v3_metrics.safe_metric(lambda: fast_finish.SKIPPED.labels('native_manual_stop').inc())
            return
        if not manual_end_marker_enabled():
            v3_metrics.safe_metric(lambda: fast_finish.SKIPPED.labels('manual_end_marker_off').inc())
            return
        single = len(units) == 1
        recording_finish = bool(current.get(FINISH_RECORDING_FIELD))
        promoted = False
        if single and not recording_finish:
            # Stored before any detached work, so losing the process cannot lose a single-unit cut.
            promoted = await run_blocking(
                db_executor, conversations_v3.promote_manual_end, uid, conversation_id, firestore_client=store.client
            )
            v3_metrics.BATCH_MANUAL_END.labels('promoted' if promoted else 'not_promoted').inc()
        # ``current`` is a raw row: its stored transcript is opaque here, so this only screens on
        # clear fields. The pass decides on a decoded row.
        if fast_finish.mode() == 'off':
            skipped = 'mode_off'
        else:
            skipped = fast_finish.candidate_rejection(current)
            if skipped is None and conversation_id in _FAST_FINISH_STARTED:
                skipped = 'already_started'
        if skipped is not None:
            v3_metrics.safe_metric(lambda: fast_finish.SKIPPED.labels(skipped).inc())
            if not single:
                v3_metrics.BATCH_MANUAL_END.labels('multi_unit_deferred').inc()
            return
        _FAST_FINISH_STARTED[conversation_id] = None
        while len(_FAST_FINISH_STARTED) > _FAST_FINISH_STARTED_MAX:
            _FAST_FINISH_STARTED.pop(next(iter(_FAST_FINISH_STARTED)))
        allowed = {private_cloud_sync_bucket, derived_audio_bucket(), canonical_regional_bucket()}
        # The manifest and attestation hold the same reference dicts; reading adds metadata to them.
        copied = [(start, duration, [dict(ref) for ref in refs]) for start, duration, refs in units]

        def read(ref):
            # A chunked pass's reads end with its deadline: each reference's metadata and download
            # timeouts are capped to what is left, and one that starts past it refuses at once. The
            # serial kill-switch path keeps today's 30 s and 60 s timeouts.
            budget = ArtifactReadBudget(deadline, MAX_SOURCE_BYTES, 1) if fast_finish.chunked_enabled() else None
            return read_reference(
                client, ref, uid, conversation_id, allowed, key, source_metadata=True, read_budget=budget
            )

        def refresh():
            # Decoded: an empty stored transcript is not empty bytes. A transcript that cannot be
            # decoded reads as empty, so it is reported as no row: the pass must not treat it as blank.
            row = conversations_db.get_conversation(
                uid, conversation_id, firestore_client=store.client, include_transcript_decode_status=True
            )
            return row if row and row.get('_recovery_transcript_decoded') is True else {}

        def privacy():
            # The batch privacy fence at the generation admission was granted under: the account's
            # current sync authorization and an unchanged privacy generation. It raises when either
            # no longer holds, and the pass treats any failure as a refusal.
            store.run(lambda tx: tx.check_privacy(uid, (conversation_id,), privacy_generation))
            return True

        def fence(transaction):
            # The same fence, read inside the transcript write's own transaction: an opt-out or a
            # generation change during the last provider request still refuses publication.
            # Read-only: no privacy-cache token is minted from inside a customer-data write.
            from database._client import get_firestore_client
            from database.batch_pipeline_privacy import assert_batch_write_allowed

            assert_batch_write_allowed(
                get_firestore_client(),
                transaction,
                uid,
                conversation_ids=(conversation_id,),
                expected_generation=privacy_generation,
                allow_token_mint=False,
            )

        def cut():
            # Sets the cut and wakes the builder again; the transcript write's own wake may have
            # run before the cut existed.
            v3_triggers.changed(uid, conversation_id, source='manual_end', manual_end=True)

        def run():
            # The cohort read is synchronous on this thread. Owners outside the rollout stop here
            # and never take one of the pass slots.
            shape = fast_finish.pass_class(copied) if fast_finish.enabled(uid) else None
            # Length, the long canary and its daily cap need only the units: a Finish they refuse is
            # counted as such and never holds a slot, so it can neither wait for one nor read as busy.
            refused = fast_finish.screen(uid, copied) if shape is not None else None
            slots = _FAST_FINISH_LONG_SLOTS if shape == 'long' else _FAST_FINISH_SLOTS
            # A short Finish may wait briefly, inside its deadline; a long one and the serial kill-switch
            # path never wait, as before.
            patience = min(_FAST_FINISH_SHORT_SLOT_WAIT_SECONDS, deadline - time.monotonic()) if shape == 'short' else 0
            if shape is None:
                outcome = 'not_enabled'
            elif refused is not None:
                outcome = refused
                fast_finish.OUTCOMES.labels(refused).inc()
            elif not (slots.acquire(timeout=patience) if patience > 0 else slots.acquire(blocking=False)):
                outcome = 'busy'
                fast_finish.OUTCOMES.labels('busy').inc()
            else:
                try:
                    outcome = fast_finish.run(
                        uid,
                        conversation_id,
                        # No row: the pass reads the decoded row itself, bounded by the deadline.
                        None,
                        copied,
                        read,
                        refresh=refresh,
                        # Several units are cut only by a pass that wrote the whole transcript. A
                        # promoted single unit already holds its cut, but still gets its own
                        # manual-end wake after the write: the writer's plain wake shares the owner's
                        # per-minute task name and is skipped when a reconcile already ran that minute.
                        # Recording-scoped intent is consumed by the native completion transaction.
                        cut=cut if not recording_finish and (not single or promoted) else None,
                        privacy=privacy,
                        fence=fence,
                        deadline=deadline,
                    )
                finally:
                    slots.release()
            if outcome == 'written':
                v3_metrics.BATCH_MANUAL_END.labels('fast_finish').inc()
            elif not single:
                v3_metrics.BATCH_MANUAL_END.labels('multi_unit_deferred').inc()

        async def detached():
            await run_blocking(storage_executor, run)

        # Detached on purpose: admission must not wait for a provider call. Losing it at
        # SIGKILL loses only the early transcript; the admitted batch job still delivers.
        task = start_background_task(detached(), name='v3_fast_finish')
        _FAST_FINISH_TASKS.add(task)
        task.add_done_callback(_FAST_FINISH_TASKS.discard)
    except Exception as error:
        logger.warning('event=v3_manual_finish_admission outcome=error exception_type=%s', type(error).__name__)
        try:
            v3_metrics.BATCH_MANUAL_END.labels('error').inc()
        except Exception:
            pass


async def _native_record_cohort_contains(uid: str, *, go_owns: bool = False) -> bool:
    # A cold or expired synchronous check on the event loop schedules the read
    # and immediately denies. Join that bounded refresh, then check the grant.
    if not protected_native_record_enabled(uid) and external_native_record_candidate(uid):
        await warm_ramp()
    return go_native_record.native_record_cohort_contains(uid, go_owns=go_owns)


async def admit_recording(
    store, pending, *, now=None, provider_outbox_factory=None, finish_dispatch=None, python_admission=True
):
    """``python_admission=False`` (serving off): only Go settles or takes the recording; the row stays pending."""
    from config.batch_pipeline import require_record_protocol_ready

    require_record_protocol_ready()
    now = time.time() if now is None else now
    uid, conversation_id = pending['owner_id'], pending['conversation_id']
    row = pending['record_snapshot']
    content = pending['record_content_id']

    def read_current():
        return (
            store.client.collection('users')
            .document(uid)
            .collection('conversations')
            .document(conversation_id)
            .get()
            .to_dict()
            or {}
        )

    _admission_stage.set('barrier')
    current = await run_blocking(db_executor, read_current)
    if RETAINED_AT in current or await run_blocking(db_executor, repair_hold.is_held, uid, conversation_id):
        return {'outcome': 'go_held'}
    try:
        record_barrier = require_record_audio_barrier(current)
    except ValueError:
        phase_shadow.observe('batch_admission', current, False, now=now)
        raise
    phase_shadow.observe('batch_admission', current, True, now=now)
    # Go Batch Phase 2a: a recording the Go session log owns settles there,
    # before any listing or download. No I/O unless the row or owner is marked.
    _admission_stage.set('resume')
    go_outcome = await go_native_record.resume(store, pending, current, now=now, python_admission=python_admission)
    # Only a fence resume() proved terminal may be replaced by route(); never one read later.
    go_terminal = {}
    handback = None
    handback_state = None
    if go_outcome and go_outcome.get('outcome') == 'go_handback':
        handback = go_outcome['fence']
        handback_state = go_outcome['observed']
    elif go_outcome is not None:
        if go_outcome.get('outcome') != go_native_record.REROUTE:
            return go_outcome
        go_terminal = {
            'verified_terminal_handle': go_outcome['verified_terminal_handle'],
            'verified_terminal_token': go_outcome['verified_terminal_token'],
        }
    # Python admission without serving's supervise() would strand; skip all audio I/O for rows Go cannot take.
    if not python_admission:
        if current.get('record_audio_partial'):
            raise ValueError(PYTHON_SERVING_OFF)
        if not await _native_record_cohort_contains(uid, go_owns=bool(go_terminal)):
            go_native_record.observe_caller_skip()
            raise ValueError(PYTHON_SERVING_OFF)
    client = await run_blocking(storage_executor, create_storage_client)
    bucket = os.getenv('BUCKET_BATCH_PIPELINE', '').strip()
    artifacts = create_artifact_store(store, client, bucket, os.getenv('ENCRYPTION_SECRET', '').encode())
    if current.get('record_audio_partial'):
        _admission_stage.set('partial')
        return await drain_partial(
            store,
            pending,
            current,
            client,
            artifacts,
            retained_record_units,
            now=now,
            provider_outbox_factory=provider_outbox_factory,
        )
    # A failed raw-archive listing raises (drain retries in 60 s) rather than
    # admitting a recording whose later packs are silently missing.
    _admission_stage.set('discovery')

    raw_gaps: list[dict[str, Any]] = []

    # Keep the workload on the worker stack for HTTP read attribution.
    def list_admission_chunks():
        return list_audio_chunks(
            uid,
            conversation_id,
            max_count=4096,
            require_archive=True,
            source_metadata=True,
            strict_raw=True,
            raw_gaps=raw_gaps,
        )

    chunks = await run_blocking(storage_executor, list_admission_chunks)
    if raw_gaps:
        # Only Python continues a partial recording, and only one that Go never took.
        if not python_admission or handback is not None or go_terminal or not partial_records_enabled():
            raise record_raw_gaps.refusal(raw_gaps)
        finishes = (row.get('finished_at'), current.get('finished_at'))
        record_raw_gaps.require_settled(pending, finishes, chunks, raw_gaps, now=now)
    if not chunks:
        raise ValueError('retained capture not durable yet')
    seed = WorkItem(
        pending['segment_id'],
        uid,
        0,
        'record:pending',
        1,
        Priority.FRESH,
        conversation_id=conversation_id,
        privacy_generation=pending['privacy_generation'],
    )
    _admission_stage.set('authorize')
    subscription = {}
    protection, untrusted_pin = await authorize_record_language(
        store, artifacts, seed, row.get('language'), subscription_out=subscription
    )
    tier = vendor_tier(subscription)
    # The hint is snapshot-owned, like the binding; the fresh barrier owns Finish intent and duration.
    finish_route = await run_blocking(
        db_executor, native_finish_route, uid, {**current, 'language': row.get('language')}
    )
    priority_route = finish_route if priority_finish_enabled() else None
    path = finish_socket_path() if priority_route is not None else ''
    direct = (
        priority_route is not None
        and finish_dispatch is not None
        and (bool(path) or priority_route.stt_route == 'provider')
    )
    finishes = row.get('finished_at'), current.get('finished_at')
    # A new priority Finish needs the sealed ledger. Preserve existing Go ownership,
    # Go-only serving and verified handbacks across both native admission paths.
    allow_native = handback is None and (priority_route is None or bool(go_terminal) or not python_admission)
    native_direct = (
        not raw_gaps
        and allow_native
        and go_native_record.declared_server_batch_native_record_enabled()
        and await _native_record_cohort_contains(uid, go_owns=bool(go_terminal))
    )
    if native_direct:
        _admission_stage.set('native')
        go_outcome = await go_native_record.route(
            store,
            pending,
            current,
            None,
            None,
            retained_tail={
                'inventory': go_native_record.inventory_digest(chunks, private_cloud_sync_bucket),
                'strict_overlap': not overlap_trim_enabled(),
                'snapshot': finishes[0].timestamp() if finishes[0] is not None else 0,
                'current': finishes[1].timestamp() if finishes[1] is not None else 0,
            },
            untrusted_pin=untrusted_pin,
            now=now,
            provider_finish=finish_route is not None,
            paid_vendor=paid_vendor_language(row.get('language'), tier),
            **go_terminal,
        )
        if go_outcome is not None:
            return go_outcome
    tail_fingerprint = _tail_refusal_fingerprint(chunks, *finishes, *raw_gaps)
    if default_on('RECORD_READ_CUT_ENABLED') and not raw_gaps:
        _admission_stage.set('tail')
        try:
            precheck_fragment_tail(chunks, *finishes)
        except ValueError as error:
            _tail_tagged(error, tail_fingerprint, tail_labels(current, listed_end(chunks), *finishes))
            raise
    refusals = pending.get('record_tail_refusals')
    if (
        record_tail_refusal_reuse_enabled()
        and tail_fingerprint is not None
        and pending.get('record_tail_refusal_fingerprint') == tail_fingerprint
        and type(refusals) is int
        and refusals >= TAIL_REFUSAL_REUSE_MIN_REFUSALS
    ):
        # Unchanged objects and Finish clocks decode to the same short tail.
        # New audio or a new Finish changes the fingerprint and walks in full.
        _admission_stage.set('tail_reuse')
        avoided('tail_refusal', 'payload', payload_bytes=sum(chunk.get('size') or 0 for chunk in chunks))
        # Exactly ValueError: failure_backs_off matches type(error) is ValueError.
        raise _tail_tagged(
            ValueError(TAIL_NOT_DURABLE), tail_fingerprint, tail_labels(current, listed_end(chunks), *finishes)
        )
    _admission_stage.set('sources')
    iterator = retained_record_units(
        uid,
        conversation_id,
        chunks,
        client,
        artifacts.key_for_owner(uid),
        record_source_proof=True,
        unit_seconds=300 if finish_route is not None else 3600,
    )

    def next_admission_unit():
        return next(iterator, None)

    units = []
    try:
        # Advancing the generator downloads retained objects. Keep that leaf
        # I/O off the smaller sync pool used by serving and sync coordinators.
        while unit := await run_blocking(storage_executor, next_admission_unit):
            units.append(unit)
            if len(units) > 128:
                raise ValueError('retained capture unit budget exceeded')
    finally:
        iterator.close()
    # Never claim a successful record whose final recognized speech is missing
    # from the durable upload. The pending obligation has no TTL.
    _admission_stage.set('tail')
    proven = record_raw_gaps.proven_to(units, raw_gaps)
    try:
        validate_record_tail(proven, row.get('finished_at'))
        validate_record_tail(proven, current.get('finished_at'))
    except ValueError as error:
        end = proven[-1][0] + proven[-1][1] if proven else None
        _tail_tagged(error, tail_fingerprint, tail_labels(current, end, *finishes))
        raise
    if raw_gaps:
        refused = await run_blocking(db_executor, admit_with_gaps, store, pending, record_barrier, now=now)
        if refused:
            raise record_raw_gaps.refusal(raw_gaps, code=refused)
        record_raw_gaps.admitted(raw_gaps)
        return {'outcome': 'partial'}
    if (
        not native_direct
        and allow_native
        and await _native_record_cohort_contains(uid, go_owns=bool(go_terminal))
    ):
        allowed = {private_cloud_sync_bucket, derived_audio_bucket(), canonical_regional_bucket()}
        owner_key_bytes = artifacts.key_for_owner(uid)
        _admission_stage.set('native')
        go_outcome = await go_native_record.route(
            store,
            pending,
            current,
            units,
            lambda ref: read_reference(
                client, ref, uid, conversation_id, allowed, owner_key_bytes, source_metadata=True
            ),
            untrusted_pin=untrusted_pin,
            now=now,
            provider_finish=finish_route is not None,
            paid_vendor=paid_vendor_language(row.get('language'), tier),
            **go_terminal,
        )
        if go_outcome is not None:
            return go_outcome
    else:
        go_native_record.observe_caller_skip()
    if not python_admission:
        raise ValueError(PYTHON_SERVING_OFF)
    from utils.batch_pipeline.language_receipt import auto_language_cohort

    receipt_enabled = untrusted_pin or auto_language_cohort(
        server_batch_only=row.get('server_batch_only') is True,
        client_platform=row.get('client_platform'),
        native_record=True,
        language=row.get('language'),
    )
    items = [
        WorkItem(
            hashlib.sha256(f'{content}:{i}'.encode()).hexdigest(),
            uid,
            start,
            'record:pending',
            duration,
            Priority.FRESH,
            conversation_id=conversation_id,
            privacy_generation=pending['privacy_generation'],
            requires_compute_admission=True,
            language_receipt_enabled=True if receipt_enabled else None,
        )
        for i, (start, duration, _) in enumerate(units)
    ]
    _admission_stage.set('policy')
    if handback and pending.get('policy') is not None:
        # Registration policy is immutable. Admission rechecks it on the reservation.
        policy = BatchUnitPolicy.from_dict(pending['policy'])
    else:
        _, policy = await run_blocking(db_executor, load_job_policy, store, pending['segment_id'])
    binding = ProjectionBinding(
        uid,
        'bp_' + content,
        content,
        tuple(i.segment_id for i in items),
        source=row.get('source') or 'omi',
        client_device_id=row.get('client_device_id'),
        client_platform=row.get('client_platform'),
        private_cloud_sync_enabled=True,
        target_conversation_id=conversation_id,
        privacy_generation=pending['privacy_generation'],
        language=row.get('language'),
        data_protection_level=protection.level,
        record_origin=True,
        native_record=True,
    )
    staged, language_receipts, languages = [], {}, {}
    for item, (_, _, refs) in zip(items, units):
        context = {
            'owner_id': uid,
            'job_id': binding.job_id,
            'content_id': content,
            'segment_id': item.segment_id,
            'capture_at': item.capture_at,
            'source': binding.source,
            'should_lock': False,
            'client_device_id': binding.client_device_id,
            'client_platform': binding.client_platform,
            'conversation_id': conversation_id,
            # Auto capture and untrusted pins get whole-unit proof below.
            'stt_language': 'multi' if untrusted_pin else binding.language or '',
            'stt_language_evidence': 'declared',
            'stt_language_confidence': 1.0,
        }
        manifest: dict[str, Any] = {
            'owner_id': uid,
            'conversation_id': conversation_id,
            'capture_at': item.capture_at,
            'references': refs,
            'context': context,
        }
        if direct or untrusted_pin or row.get('server_batch_only') is True:
            _admission_stage.set('language')
            manifest = await prove_manifest(store, artifacts, item, manifest)
        languages[item.segment_id] = manifest['context']['stt_language']
        if item.language_receipt_enabled:
            language_receipts[item.segment_id] = language_admission_receipt(manifest['context'])
        _admission_stage.set('staging')
        uri = await run_blocking(
            storage_executor,
            artifacts.stage_audio,
            item,
            MAGIC + json.dumps(manifest, separators=(',', ':')).encode(),
            record_origin=True,
            record_lane_owner=OWNER,
            **({'handback': True} if handback else {}),
        )
        staged.append(replace(item, audio_uri=uri, timing_store=batch_timing_store(refs)))
    _admission_stage.set('attestation')
    source_attestation = attest(private_cloud_sync_bucket, uid, conversation_id, current, record_barrier, units, staged)
    live_receipt_proof = None
    if live_receipt_overlap.enabled() and live_receipt_overlap.live_candidate(current, binding):
        staged, live_receipt_proof = await run_blocking(
            storage_executor, live_receipt_overlap.prepare, store, artifacts, staged, binding, now, kind='live'
        )
    _admission_stage.set('intake')
    admitted = await run_blocking(
        db_executor,
        admit_record_units,
        store,
        staged,
        binding,
        now,
        namespace=store.namespace,
        policy=policy,
        provider_outbox_factory=provider_outbox_factory,
        finish_route=finish_route,
        tier=tier,
        **({'direct': True} if direct else {}),
        require_artifacts=True,
        **({'live_receipt_proof': live_receipt_proof} if live_receipt_proof is not None else {}),
        record_barrier=record_barrier,
        **({'record_handback': handback} if handback else {}),
        intake={
            'owner_id': uid,
            'owner_key': owner_key(uid),
            'content_id': content,
            'conversation_id': conversation_id,
            'segment_ids': list(binding.segment_ids),
            'total_files': len(chunks),
            'total_audio_seconds': sum(i.duration_seconds for i in staged),
            'lane': 'fresh',
            **({SOURCE_FIELD: source_attestation} if source_attestation else {}),
            'record_ranges': [{'start': i.capture_at, 'end': i.capture_at + i.duration_seconds} for i in staged],
            **({'language_receipts': language_receipts} if language_receipts else {}),
            **({'server_batch_only': True} if row.get('server_batch_only') is True else {}),
        },
    )
    # Only when this call's intake owns these units: the transaction can also answer busy or
    # completed without admitting them, and a failed admission is retried.
    if _admitted_these_units(admitted, binding.job_id):
        if handback:
            go_native_record.observe_handback(handback_state, content)
        if direct and finish_dispatch is not None:
            # The durable units already exist. A lost claim, disconnect or process death
            # cannot lose custody. Never run the provisional fast writer for these units.
            try:
                await finish_dispatch(store, artifacts, staged, current, languages, priority_route, path)
            except Exception as error:
                logger.warning('event=direct_finish outcome=deferred exception_type=%s', type(error).__name__)
        else:
            await _manual_finish_admitted(
                store,
                uid,
                conversation_id,
                current,
                units,
                client,
                artifacts.key_for_owner(uid),
                privacy_generation=pending['privacy_generation'],
            )
    if handback and _admitted_these_units(admitted, binding.job_id):
        return {**admitted, 'record_handback_committed': True}
    return admitted


def claim_record(tx, segment, lease_seconds, lookup=False):
    # Every replica selects the same oldest page. Without a claim, each one
    # repeated the same listing, download and staging for a row until the
    # first finished, multiplying admission work by the replica count. A
    # bounded lease moves the row out of other replicas' due pages; a
    # crashed worker's row becomes due again when the lease ends.
    latest = tx.get('jobs', segment)
    now = time.time()
    if latest.get('state') != 'record_pending' or latest.get('available_at', 0) > now:
        return None
    go_native_record.prepare_drain_marker(tx, latest, lookup)
    lease = now + lease_seconds
    if latest.get(go_native_record.MARKER) == {'lookup': True}:
        lease = now + go_native_record.POLL_SECONDS
    latest['available_at'] = lease
    latest['record_intake_claimed_at'] = now
    latest.pop('record_intake_retry_at', None)
    tx.put('jobs', segment, latest)
    return lease, latest


async def drain_recordings(
    store, *, provider_outbox_factory=None, metrics=None, finish_dispatch=None, python_admission=True
) -> bool:
    """Drain one bounded pass; return whether a full page warrants another."""
    started = time.monotonic()
    batch_size = record_drain_batch()
    concurrency = record_drain_concurrency()
    lease_seconds = record_drain_lease_seconds()
    segments, partial_count = [], 0
    privacy_blocked = False
    # Rows this pass actually admitted. A full page of deferred/failed rows (for
    # example captures still behind their upload barrier) made no progress, so
    # rescanning at once only re-reads it (2026-11-07: store:due 4x in 30 min).
    admitted = 0
    # Every admission rewrites the owner's scheduler row, so two local workers
    # admitting one owner only exhaust each other's contention retries. Leave
    # the busy owner's other rows due for the next pass instead.
    busy_owners = set()

    async def drain_one(segment):
        nonlocal privacy_blocked
        pending = await run_blocking(db_executor, store.run, lambda tx: tx.get('jobs', segment))
        if pending.get('state') != 'record_pending':
            return
        owner = pending.get('owner_id')
        if owner in busy_owners:
            return
        busy_owners.add(owner)
        try:
            try:
                # Join the bounded refresh before selecting the lease. The lookup
                # marker is only an index, so admission still rechecks authority.
                lookup = go_native_record.lookup_candidate(pending) and await _native_record_cohort_contains(
                    pending['owner_id']
                )
                claimed = await run_blocking(
                    db_executor, store.run, lambda tx: claim_record(tx, segment, lease_seconds, lookup)
                )
            except BatchPrivacyBlocked:
                # The claim write meets the same privacy fence as admission;
                # erasure owns the row and this worker moves on. A fence-exempt
                # available_at-only defer takes it off the oldest page, so the
                # rows behind it are not starved; an undeferred row stays due.
                privacy_blocked = not await defer_privacy_blocked(segment) or privacy_blocked
                return
            if claimed is None:
                return
            lease, pending = claimed
            token = _admission_stage.set('start')
            outcome, reason = 'error', 'other'
            try:
                outcome, reason = await admit_and_defer(segment, pending, lease)
            except asyncio.CancelledError:
                outcome, reason = 'cancelled', 'none'
                raise
            finally:
                _observe_attempt(metrics, outcome, reason)
                _admission_stage.reset(token)
        finally:
            busy_owners.discard(owner)

    async def defer_privacy_blocked(segment):
        delay = record_drain_privacy_defer_seconds()
        if not delay:
            return False
        now = time.time()
        try:
            return await run_blocking(db_executor, store.defer_privacy_blocked_record, segment, now + delay, now)
        except Exception as error:
            logger.warning(
                'event=batch_live_admission outcome=privacy_defer_failed exception_type=%s', type(error).__name__
            )
            return False

    async def admit_and_defer(segment, pending, lease):
        nonlocal partial_count, privacy_blocked, admitted
        partial_count += bool(pending.get('partial_coordinator'))
        failed = barrier_open = not_ready = inventory_limit = receipt_expired = False
        barrier_error = None
        lookup = pending.get(go_native_record.MARKER) == {'lookup': True}
        if lookup:
            # Only the new lease has a bare hint. Prior hints have already been
            # resolved in claim(). route() still checks the ledger before audio.
            pending = pending.copy()
            pending.pop(go_native_record.MARKER)
        try:
            # Serving on keeps the call unchanged; only serving off adds the Python-admission refusal.
            refuse = {} if python_admission else {'python_admission': False}
            if provider_outbox_factory is None:
                result = await admit_recording(store, pending, **refuse)
            else:
                result = await admit_recording(
                    store,
                    pending,
                    provider_outbox_factory=provider_outbox_factory,
                    **({'finish_dispatch': finish_dispatch} if finish_dispatch else {}),
                    **refuse,
                )
            if isinstance(result, dict) and result.get('record_handback_committed'):
                # Atomic transfer consumed this lease. A later seal owns its own wake.
                admitted += 1
                return 'advanced', 'none'
            receipt_expired = isinstance(result, dict) and bool(result.get('page_receipt_expired'))
            if lookup and (result or {}).get('outcome') in ('go', 'go_pending'):
                # The original lease already schedules a retry. Do not overwrite a seal wake.
                return 'deferred', 'none'
        except BatchPrivacyBlocked as error:
            # Privacy cleanup owns erasure; an admission retry cannot bypass it.
            # These rows remain due, so a full page must keep the idle wait.
            privacy_blocked = True
            if pending.get('partial_coordinator'):
                record_partial_failure(error, privacy=True, run=pending.get('partial_run'))
            return 'privacy', 'privacy_blocked'
        except Exception as error:
            failed = True
            barrier_open = isinstance(error, ValueError) and str(error) == BARRIER_NOT_CLOSED
            # Both strict inventories use a count limit and no wall-clock
            # deadline. Repeating an oversized scan every minute re-lists
            # both chunk buckets and can fetch thousands of manifests.
            inventory_limit = (
                _admission_stage.get() in ('discovery', 'partial')
                and type(error) is TimeoutError
                and _attempt_reason(error) == 'inventory_limit'
                and default_on('RECORD_DRAIN_INVENTORY_BACKOFF')
            )
            not_ready = failure_backs_off(error) or inventory_limit
            barrier_error = error
            if pending.get('partial_coordinator'):
                record_partial_failure(error, run=pending.get('partial_run'))
            logger.warning(
                'event=batch_live_admission outcome=retry exception_type=%s reason=%s tables=%s record=%s',
                type(error).__name__,
                _retry_reason(error),
                getattr(error, 'store_tables', 'n/a'),
                # Same one-way key as the sync pending line (record content hash prefix), so the two join.
                str(pending.get('record_content_id') or '-')[:16],
            )

        def defer(tx):
            # Admission can return without moving the obligation (for example
            # a partial capture waiting on inventory). Re-read after admission
            # so a no-op cannot monopolize every immediately repeated pass,
            # and never overwrite a concurrently admitted row.
            latest = tx.get('jobs', segment)
            if latest.get('state') != 'record_pending':
                # The row left record_pending: it was admitted (by us or a peer). A
                # peer's dead-letter is not an admission, so it is not progress.
                return latest.get('state') != 'dead', False
            # A successor may already have deferred its own claim. Its retry
            # clock and refusal evidence belong to that attempt.
            if latest.get('record_intake_claimed_at') != pending['record_intake_claimed_at']:
                return False, False
            now = time.time()
            expired = False
            enqueued = latest.get('enqueued_at')
            age = (
                max(0.0, now - enqueued)
                if not isinstance(enqueued, bool) and isinstance(enqueued, (int, float)) and math.isfinite(enqueued)
                else 0.0
            )
            if (
                batch_held_dead_letter_enabled()
                and not_ready
                and not barrier_open
                and deterministic_record_admission_refusal(str(barrier_error), age)
                # Only our own unchanged lease: a seal wake or a peer's newer
                # lease written during admission means the inputs moved.
                and latest.get('available_at') == lease
            ):
                # The same retained bytes refuse the same way on every attempt:
                # dead-letter instead of re-listing and re-downloading forever.
                latest.update(
                    state='dead',
                    merge_pending=False,
                    dead_letter_reason='record_admission_refused',
                    record_refusal_code=getattr(barrier_error, 'refusal_code', None) or str(barrier_error),
                    record_dead_letter_at=now,
                )
                tx.put('jobs', segment, latest)
                return False, True
            if barrier_open and latest.get('available_at') == lease and batch_held_dead_letter_enabled():
                deadline = latest.get('record_dead_letter_deadline_at')
                if deadline is None:
                    latest['record_dead_letter_deadline_at'] = now + RECORD_DEAD_LETTER_SECONDS
                elif (
                    not isinstance(deadline, bool)
                    and isinstance(deadline, (int, float))
                    and math.isfinite(deadline)
                    and deadline <= now
                ):
                    latest.update(
                        state='dead',
                        merge_pending=False,
                        dead_letter_reason='record_barrier_aged',
                        record_dead_letter_at=now,
                    )
                    expired = True
            # Count consecutive refusals of one unchanged tail; any other outcome resets.
            fingerprint = getattr(barrier_error, 'tail_fingerprint', None) if failed else None
            if fingerprint is not None and str(barrier_error) == TAIL_NOT_DURABLE:
                previous = latest.get('record_tail_refusals')
                same = latest.get('record_tail_refusal_fingerprint') == fingerprint and type(previous) is int
                latest['record_tail_refusal_fingerprint'] = fingerprint
                latest['record_tail_refusals'] = previous + 1 if same else 1
            else:
                latest.pop('record_tail_refusal_fingerprint', None)
                latest.pop('record_tail_refusals', None)
            if (raw_gap := getattr(barrier_error, 'raw_gap', None)) is not None:
                latest['record_raw_gap'] = raw_gap
            delay = 60
            if not failed and (latest.get('partial_run') or {}).get('complete'):
                delay = INVENTORY_POLL_SECONDS
            elif receipt_expired:
                # Nothing on this row changes by itself; a new upload still pulls it forward.
                delay = INVENTORY_IDLE_SECONDS
            elif barrier_open and record_drain_barrier_backoff_enabled():
                # The capture is not finalized yet: back off by how long it has waited.
                delay = barrier_retry_delay(age)
            elif not_ready and not barrier_open and record_drain_failure_backoff_enabled():
                # A not-ready or deterministic refusal re-lists the conversation and
                # re-downloads each pack's custody manifest on every attempt: at a
                # flat 60 s that was ~1.1k manifests/s fleet-wide (2026-12-03,
                # SCA-6215). Young rows keep the fast retry and the delay is capped
                # at 15 min, except an inventory-limit refusal, which retries daily
                # after the first hour (a fixed object count cannot clear). Transient
                # failures stay at 60 s, and a seal wake still pulls a row forward.
                # A row already deferred stays up to 24 h out after a kill switch or
                # rollback unless its available_at is reset. See
                # docs/listen_pusher_pipeline/changes/2026-12-22-inventory-limit-daily-retry.md.
                delay = inventory_limit_retry_delay(age) if inventory_limit else failure_retry_delay(age)
            # Our own lease ends now; a later deferral written during
            # admission (or another replica's newer lease) is kept.
            current = latest.get('available_at', 0)
            if record_seal_wake_preserved_enabled() and current != lease and current <= now:
                # A seal committed a due-now wake after our barrier read.
                # Its wake wins over this stale attempt's 60/900/3600s defer.
                return False, expired
            # The Go claim already scheduled its poll. Preserve that write, including
            # a peer's newer lease, instead of rewriting the identical job.
            if not failed and latest.get(go_native_record.MARKER) and current != lease and current >= now + delay:
                return False, False
            latest['available_at'] = max(0 if current == lease else current, now + delay)
            if current == lease and fresh_seal_repair_enabled() and batch_held_dead_letter_enabled():
                # Certify this exact value as a retry, not an active claim.
                # Claiming changes available_at, so even an older replica that
                # does not know this marker invalidates it automatically.
                latest['record_intake_retry_at'] = latest['available_at']
            tx.put('jobs', segment, latest)
            return False, expired

        # Progress means the row actually left record_pending; a normal return can be a
        # no-op (an unchanged partial inventory poll), which must not count. The
        # dead-letter verdict rides the same transaction but is not progress.
        stage = _admission_stage.set('defer')
        progressed, expired = await run_blocking(db_executor, store.run, defer)
        _admission_stage.reset(stage)
        if progressed:
            admitted += 1
        if expired and metrics is not None:
            metrics.record_dead_letter.inc()
        if barrier_open and metrics is not None and barrier_cause_metrics_enabled():
            _observe_barrier_refusal(metrics.record_barrier_refusals, barrier_error)
            if expired:
                _observe_barrier_refusal(metrics.record_barrier_aged, barrier_error)
        if failed and metrics is not None and barrier_cause_metrics_enabled():
            _observe_tail_refusal(metrics, barrier_error)
        if expired:
            return 'expired', 'barrier_open' if barrier_open else _attempt_reason(barrier_error)
        if failed:
            return 'retry', _attempt_reason(barrier_error)
        if progressed:
            return 'advanced', 'none'
        return 'deferred', 'partial_wait' if pending.get('partial_coordinator') else 'none'

    async def worker():
        # next() has no await: each selected row belongs to one local worker.
        for segment in remaining:
            await drain_one(segment)

    try:
        # Every replica selects the same oldest page; a per-replica order plus
        # the per-row lease keeps replicas from admitting the same rows at once.
        segments = await run_blocking(db_executor, select_records, store, time.time(), batch_size)
        remaining = iter(segments)
        # Join every worker even on failure; a retry must not overlap unfinished
        # work from this pass. Across replicas the existing intake/partial CAS
        # still decides admission; the lease only hides a row, never expires it.
        results = await asyncio.gather(
            *(worker() for _ in range(min(concurrency, len(segments)))), return_exceptions=True
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result
        progressed = admitted > 0 or not record_drain_idle_without_progress_enabled()
        return len(segments) == batch_size and not privacy_blocked and progressed
    finally:
        logger.info(
            'event=batch_drain_pass row_count=%s partial_count=%s seconds=%.3f',
            len(segments),
            partial_count,
            time.monotonic() - started,
        )
