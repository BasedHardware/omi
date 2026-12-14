"""Read-only, privacy-fenced references for enrichment's batch final pass."""

import hashlib
import time
from datetime import datetime, timezone
from typing import NoReturn

from google.api_core.exceptions import InternalServerError, ResourceExhausted, ServiceUnavailable

from config.batch_conversation_speakers import v3_sources_enabled
from config.policy import ProjectionPolicy
from database._client import get_firestore_client
from utils.batch_pipeline.contracts import WorkItem, ProjectionBinding
from utils.conversations.final_pass_errors import REFERENCE_REASONS

SOURCE_FENCE_FIELDS = ('claims', 'deleted_spans', 'deleted', 'is_locked')
SOURCE_FENCE_RETRY_SECONDS = 0.1


def source_recording_fence(uid, recording_id, *, firestore_client=None, transaction=None):
    """The fields that bound a v3 row's hold on one of its source recordings (claims, deleted spans, deleted,
    locked), read without decoding the transcript. None when the recording is gone."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(recording_id)
    snapshot = ref.get(field_paths=list(SOURCE_FENCE_FIELDS), transaction=transaction)
    return (snapshot.to_dict() or {}) if snapshot.exists else None


def source_recording_fences(uid, recording_ids, *, timeout, firestore_client=None) -> dict:
    """``source_recording_fence`` of several recordings in one bounded read. A recording that is gone has no entry.

    One passing server error is read again inside the same ``timeout``. The SDK's own retry is off: it also retries
    a spent timeout, for up to minutes, which would outlast the caller's limit.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    recordings = client.collection('users').document(uid).collection('conversations')
    refs = [recordings.document(recording_id) for recording_id in recording_ids]
    started = time.monotonic()

    def read(seconds):
        snapshots = client.get_all(refs, field_paths=list(SOURCE_FENCE_FIELDS), timeout=seconds, retry=None)
        return {snapshot.id: snapshot.to_dict() or {} for snapshot in snapshots if snapshot.exists}

    try:
        return read(timeout)
    except (InternalServerError, ResourceExhausted, ServiceUnavailable):
        left = timeout - (time.monotonic() - started) - SOURCE_FENCE_RETRY_SECONDS
        if left <= 0:
            raise
    time.sleep(SOURCE_FENCE_RETRY_SECONDS)
    return read(left)


class ReferenceUnavailable(ValueError):
    """A valid owner reference whose lifecycle prevents this pass."""

    def __init__(self, outcome, reason=None):
        if reason is not None and reason not in REFERENCE_REASONS:
            raise ValueError('invalid reference reason')
        self.outcome = outcome
        self.reason = reason or outcome
        super().__init__(self.reason)


def receipt_sources(conversation) -> tuple[str, ...]:
    """Recordings a conversations-v3 row was built from: their projection receipts are this row's (empty when
    ``BATCH_FINAL_PASS_V3_SOURCES_ENABLED`` is false)."""
    if not v3_sources_enabled():
        return ()
    return tuple(sorted({str(rid) for rid in (getattr(conversation, 'v3_recording_ids', None) or []) if rid}))


def source_epoch(value) -> float:
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()
    if isinstance(value, (int, float)):
        return float(value)
    parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()


def receipt_owners(conversation_id, source_ids=()) -> frozenset:
    """Conversation ids whose projection receipts belong to ``conversation_id``: itself and its v3 sources."""
    return frozenset((conversation_id, *source_ids))


def load_reference(store, uid, unit, conversation_id, *, read_budget=None, source_ids=()):
    """The staged unit behind ``final:batch:{unit}`` segments of ``conversation_id``.

    ``source_ids`` are the conversation's own v3 source recordings: a conversations-v3 row copies its
    recordings' projected segments (same segment ids), while the unit's projection receipts keep naming the
    recording they were projected onto. Receipts naming the conversation or one of its source recordings are
    this conversation's; any other owner is still a merge or a shared unit and refuses.
    """
    owners = receipt_owners(conversation_id, source_ids)

    def read(tx):
        def unavailable(reason: str) -> NoReturn:
            raise ReferenceUnavailable('failed_incomplete_coverage', reason)

        job = tx.get('jobs', unit)
        if not job:
            unavailable('no_job')
        result = tx.get('results', unit)
        if not result:
            unavailable('no_result')
        binding = job.get('projection_binding') or {}
        receipts = list((result.get('projection_parts') or {}).values()) or [result.get('projection') or {}]
        for matches, reason in (
            (job.get('owner_id') == uid, 'job_owner_mismatch'),
            (job.get('segment_id') == unit, 'job_unit_mismatch'),
            (binding.get('owner_id') == uid, 'binding_owner_mismatch'),
        ):
            if not matches:
                unavailable(reason)
        item = WorkItem(**{k: job[k] for k in WorkItem.__dataclass_fields__ if k in job})
        if not any(
            r.get('conversation_id') in owners and r.get('speaker_scope') == f'final:batch:{unit}' for r in receipts
        ):
            if any(r.get('conversation_id') and r.get('speaker_scope') == f'final:batch:{unit}' for r in receipts):
                raise ReferenceUnavailable('skipped_merged')
            unavailable('receipt_missing')
        # PCM belongs to the entire staged unit, including other projection parts
        # and size-rollover outputs. Until reconstruction can trim that geometry,
        # never send a shared unit to the conversation diarizer.
        outputs = [
            output for receipt in receipts for output in [receipt, *(receipt.get('size_rollover_outputs') or [])]
        ]
        if len(receipts) != result.get('projection_part_count', len(receipts)) or any(
            output.get('conversation_id') not in owners for output in outputs
        ):
            raise ReferenceUnavailable('skipped_shared_unit')
        tx.check_privacy(
            uid, (conversation_id, *sorted(owners - {conversation_id})), expected_generation=item.privacy_generation
        )
        uri = (result.get('result') or {}).get('result_uri')
        for kind, reference in (('audio', item.audio_uri), ('results', uri)):
            if not reference or '#' not in reference:
                unavailable('uri_mismatch')
            key = hashlib.sha256(f"{unit}\0{reference.split('#')[0]}".encode()).hexdigest()
            metadata = tx.get('artifacts', key)
            if not metadata and result.get('expires_at'):
                # Completion armed retention (``expires_at`` on the result), and cleanup deletes the
                # object and then its receipt 24 h later (SCA-8001): the same expiry a cleaned receipt
                # reported before, not missing coverage.
                raise ReferenceUnavailable('skipped_expired', 'artifact_cleaned')
            if not metadata:
                unavailable('artifact_row_missing')
            for matches, reason in (
                (metadata.get('kind') == kind, 'artifact_kind_mismatch'),
                (metadata.get('owner_id') == uid, 'artifact_owner_mismatch'),
                (metadata.get('segment_id') == unit, 'artifact_unit_mismatch'),
                (metadata.get('privacy_generation') == item.privacy_generation, 'generation_mismatch'),
                (not metadata.get('erasure_requested'), 'erasure'),
            ):
                if not matches:
                    unavailable(reason)
            # Retention deletes the object before removing uri/cleanup_after
            # and setting expires_at for the metadata receipt's 45-day TTL.
            # That TTL is not authority to read the deleted object, even when
            # the artifact key still binds its former base URI.
            if not metadata.get('uri') and metadata.get('expires_at'):
                raise ReferenceUnavailable('skipped_expired', 'artifact_cleaned')
            if metadata.get('uri') not in (reference, reference.split('#')[0]):
                unavailable('uri_mismatch')
            if metadata.get('cleanup_after') and metadata['cleanup_after'] <= datetime.now(timezone.utc):
                raise ReferenceUnavailable('skipped_expired')
        return (
            item,
            uri,
            ProjectionBinding(**binding),
            ProjectionPolicy.from_dict((job.get('policy_parts') or {}).get('projection', {})),
        )

    if read_budget is None:
        return store.run(read)
    # Budgeted SDK snapshots are a Firestore adapter detail, not an addition to
    # the Store protocol shared with Postgres and the pipeline simulators.
    from database.batch_pipeline_reads import read_snapshot

    return read_snapshot(store, read, read_budget)
