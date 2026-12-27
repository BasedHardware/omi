"""Bounded, retryable erasure of top-level batch state and referenced objects."""

from collections.abc import Callable, Iterable, Set as AbstractSet
from datetime import datetime, timedelta, timezone
import json
import math
from config.batch_pipeline import scheduler_control_key
from typing import Any

from utils.observability.queue_flow_transaction import track_queue_transaction
from database import batch_pipeline_queue_flow as flow
from google.cloud import firestore

from database.batch_engine_pin import pin_fields
from database._client import get_data_plane_firestore_client
from database import batch_pipeline_privacy_queries as queries
from database import record_wal_capacity
from database.privacy_check_metrics import PURGE_COMPLETED, PURGE_ROWS
from utils.batch_pipeline.record_wal_erasure import purge_record_wal_owner
from database.batch_pipeline_privacy import (
    PRIVACY_COLLECTION,
    begin_privacy_purge,
    finish_privacy_purge,
    privacy_owner_key,
)
from database.batch_pipeline_shadow_hook import mirror_refresh, purge_owner as purge_jobstore_owner
from database.batch_pipeline_staging import artifact_id
from database.batch_pipeline_allowance_hold import STATE as ALLOWANCE_HELD
from database.batch_pipeline_detach import detach_job as _detach_job

NAMESPACES = ('batch_pipeline_prod', 'batch_pipeline_dev')
PAGE_SIZE = 100


def _belongs(data: dict, conversation_id: str | None, *, destinations: bool = True) -> bool:
    if conversation_id is None:
        return True
    binding = data.get('projection_binding') or {}
    identities = {
        data.get('conversation_id'),
        (data.get('item') or {}).get('conversation_id'),
        data.get('source_conversation_id'),
        *(data.get('conversation_ids') or []),
        *(data.get('source_conversation_ids') or []),
        *((data.get('source_alias_fallback') or {}).get('prior_dependencies') or []),
    }
    entries = data.get('entries')
    if isinstance(entries, list):
        identities.update(entry.get('conversation_id') for entry in entries if isinstance(entry, dict))
    identities.add((data.get('projection') or {}).get('conversation_id'))
    if conversation_id in identities or not destinations:
        return conversation_id in identities
    if binding.get('target_conversation_id') == conversation_id:
        return True
    if binding and 'capture_at' in data:
        from utils.sync.capture import chunk_identity

        return conversation_id == chunk_identity(
            binding['owner_id'],
            binding.get('source', 'omi'),
            binding.get('client_device_id'),
            binding.get('is_locked', False),
            data['capture_at'],
        )
    return False


_ORIGINAL_FLAGS = ['deleted', 'discarded', 'sync_merged_into']


def _pending_destination(uid, data, has_result, conversation_id):
    # A new or unfamiliar job state is not evidence of processing.
    own = data.get('conversation_id')
    return (
        own
        and data.get('owner_id') == uid
        and conversation_id not in (own, data.get('capture_source_conversation_id'))
        and not has_result
        and not data.get('projection')
        and not data.get('result')
        and not _belongs(data, conversation_id, destinations=False)
    )


def _live(row):
    fields = row.to_dict() or {}
    return row.exists and not any(fields.get(key) for key in _ORIGINAL_FLAGS)


def purge_match(client, uid, table, data, result, conversation_id):
    """A pending upload can name a destination other than the conversation that owns it."""
    projection = result.get('projection') or data.get('projection')
    if not _belongs({**data, 'projection': projection}, conversation_id):
        return False
    if conversation_id is None or table != 'jobs' or not _pending_destination(uid, data, bool(result), conversation_id):
        return True
    own = data['conversation_id']
    user = client.collection('users').document(uid)
    if user.collection('deleted_conversations').document(own).get().exists:
        return True
    return not _live(user.collection('conversations').document(own).get(field_paths=_ORIGINAL_FLAGS))


def _same_object(left: str, right: str) -> bool:
    path, _, generation = left.partition('#')
    other, _, pinned = right.partition('#')
    return path == other and (not generation or not pinned or generation == pinned)


def keep_pending_audio(client, namespace, uid, data, members):
    """An audio receipt can independently name a destination, even after discovery skipped its job."""
    segment = data.get('segment_id')
    if not segment or not data.get('uri') or data.get('kind') != 'audio':
        return False
    matches = [cid for cid in members if _belongs(data, cid)]
    if not matches:
        return False
    job = client.collection(f'{namespace}_jobs').document(segment).get().to_dict() or {}
    if (
        data.get('owner_id') != uid
        or job.get('owner_id') != uid
        or job.get('segment_id') != segment
        or not job.get('audio_uri')
        or not _same_object(job['audio_uri'], data['uri'])
    ):
        return False
    result = result_document(client, namespace, segment).get().to_dict() or {}
    return all(_belongs(job, cid) and not purge_match(client, uid, 'jobs', job, result, cid) for cid in matches)


def _references(data: dict) -> set[str]:
    result = data.get('result') or {}
    return {uri for uri in (data.get('audio_uri'), result.get('result_uri'), data.get('uri')) if uri}


# A capture_span upload shares one intake row across units that project into
# different conversations (utils/batch_pipeline/intake.py, unit_kind). A
# conversation purge that holds only some of its units trims those units out of
# the row instead of deleting it, so the surviving units keep their intake.
# Every intake field keyed by, aligned with or derived from a unit:
INTAKE_SEGMENT_MAPS = (
    'repair_languages',  # {segment_id: frozen language proof} (accept_upload)
    'language_receipts',  # {segment_id: admission receipt} (record/live intakes)
    'frame_outcome_text_v1',  # {segment_id: {part: {of, uri, spans}}} (frame_outcomes.TEXT_FIELD)
)
INTAKE_SEGMENT_JSON_MAP = 'frame_outcome_runs_v1'  # JSON {segment_id: runs} (frame_outcomes.RUNS_FIELD)
INTAKE_SEGMENT_ALIGNED = 'record_ranges'  # [{start, end}] in segment_ids order (record/live intakes)
INTAKE_RECORD_WAL_KINDS = frozenset({'record_wal_file', 'record_wal_reservation'})


def intake_purge_scope(data: dict, segments: AbstractSet[str]) -> str | None:
    """``'all'`` when every unit of an intake is being purged, ``'some'`` for a strict subset, else None."""
    ids = set(data.get('segment_ids') or [])
    if not ids & segments:
        return None
    return 'all' if ids <= segments else 'some'


def _positive_seconds(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if math.isfinite(value) and value > 0 else 0.0


def trimmed_intake(intake: dict, purged: AbstractSet[str], durations: dict[str, float]) -> dict:
    """``intake`` without anything about the ``purged`` units; ``durations`` are the survivors' own.

    ``total_audio_seconds`` (the backfill admission upper bound) is recomputed
    from the surviving units' job durations; a survivor whose job is gone
    contributes nothing because it can no longer be admitted. Upload-level
    fields (content id, file count, lane, capture paths, lineage, clocks)
    describe the shared upload, not one unit, and stay.
    """
    ids = list(intake.get('segment_ids') or [])
    keep = [segment for segment in ids if segment not in purged]
    trimmed = dict(intake)
    trimmed['segment_ids'] = keep
    trimmed['total_audio_seconds'] = sum(durations.get(segment, 0.0) for segment in keep)
    for field in INTAKE_SEGMENT_MAPS:
        value = trimmed.get(field)
        if field not in trimmed:
            continue
        if not isinstance(value, dict):
            trimmed.pop(field)  # Unreadable per-unit data cannot prove it holds no purged unit.
            continue
        trimmed[field] = {key: entry for key, entry in value.items() if key not in purged}
        if not trimmed[field] and field != 'repair_languages':
            trimmed.pop(field)  # Writers omit these when empty; accept_upload always writes repair_languages.
    if INTAKE_SEGMENT_JSON_MAP in trimmed:
        try:
            runs = json.loads(trimmed[INTAKE_SEGMENT_JSON_MAP])
        except (TypeError, ValueError):
            runs = None
        runs = {key: value for key, value in runs.items() if key not in purged} if isinstance(runs, dict) else {}
        if runs:
            trimmed[INTAKE_SEGMENT_JSON_MAP] = json.dumps(runs, allow_nan=False, sort_keys=True, separators=(',', ':'))
        else:
            trimmed.pop(INTAKE_SEGMENT_JSON_MAP)
    if INTAKE_SEGMENT_ALIGNED in trimmed:
        ranges = trimmed[INTAKE_SEGMENT_ALIGNED]
        if isinstance(ranges, list) and len(ranges) == len(ids):
            trimmed[INTAKE_SEGMENT_ALIGNED] = [entry for segment, entry in zip(ids, ranges) if segment not in purged]
        else:
            trimmed.pop(INTAKE_SEGMENT_ALIGNED)  # Misaligned: no entry can be attributed to a survivor.
    if trimmed.get('record_partial_parent') in purged:
        trimmed.pop('record_partial_parent')
    return trimmed


def _batch_rows(client, transaction, collection, ids, fields):
    if not ids:
        return {}
    refs = [collection.document(key) for key in ids]
    rows = {row.id: row for row in client.get_all(refs, transaction=transaction, field_paths=fields)}
    if rows.keys() != set(ids):
        raise RuntimeError('incomplete intake purge read')
    return rows


def recheck_intake(client, namespace, transaction, linked, uid, members):
    """Resolve a resumed journal in bounded batches inside the intake write transaction."""
    jobs = _batch_rows(
        client,
        transaction,
        client.collection(f'{namespace}_jobs'),
        linked,
        [
            'owner_id',
            'conversation_id',
            'capture_source_conversation_id',
            'item.conversation_id',
            'source_conversation_id',
            'conversation_ids',
            'source_conversation_ids',
            'source_alias_fallback.prior_dependencies',
            'entries',
            'projection',
            'projection_binding',
            'capture_at',
            'result',
        ],
    )
    results = _batch_rows(client, transaction, client.collection(f'{namespace}_results'), linked, ['segment_id'])
    candidates = {}
    for sid, snapshot in jobs.items():
        data = snapshot.to_dict() or {}
        matches = [cid for cid in members if _belongs(data, cid)]
        if matches and all(_pending_destination(uid, data, results[sid].exists, cid) for cid in matches):
            candidates[sid] = data['conversation_id']
    ids = set(candidates.values())
    user = client.collection('users').document(uid)
    markers = _batch_rows(client, transaction, user.collection('deleted_conversations'), ids, ['id'])
    originals = _batch_rows(client, transaction, user.collection('conversations'), ids, _ORIGINAL_FLAGS)
    return linked - {sid for sid, own in candidates.items() if not markers[own].exists and _live(originals[own])}


def erase_intake_segments(
    client: Any,
    namespace: str,
    reference: Any,
    segments: AbstractSet[str],
    *,
    fence: Callable[[Any], None] | None = None,
    in_transaction: Callable[[Callable[[Any], Any]], Any] | None = None,
    recheck: tuple[str, AbstractSet[str]] | None = None,
) -> str | None:
    """Remove the purged units from one shared intake in a single transaction.

    Deletes the row when no unit survives, otherwise rewrites it with
    ``trimmed_intake``. ``fence`` re-proves the caller's deletion authority
    inside the same transaction; ``in_transaction`` is the caller's transaction
    runner (default: a new Firestore transaction on ``client``). The row and the
    surviving jobs are read before the one write. Returns ``'deleted'``,
    ``'trimmed'`` or None when the row is gone or holds none of ``segments``
    (an idempotent replay).
    """

    def trim(transaction):
        if fence is not None:
            fence(transaction)
        intake = reference.get(transaction=transaction).to_dict() or {}
        ids = list(intake.get('segment_ids') or [])
        selected = segments & set(ids)
        if selected and recheck is not None:
            selected = recheck_intake(client, namespace, transaction, selected, *recheck)
        if not selected:
            return None
        keep = set(ids) - selected
        if not keep:
            transaction.delete(reference)
            return 'deleted'
        jobs = _batch_rows(client, transaction, client.collection(f'{namespace}_jobs'), keep, ['duration_seconds'])
        durations = {sid: _positive_seconds((job.to_dict() or {}).get('duration_seconds')) for sid, job in jobs.items()}
        transaction.set(reference, trimmed_intake(intake, selected, durations))
        return 'trimmed'

    if in_transaction is None:
        outcome = firestore.transactional(trim)(client.transaction())
    else:
        outcome = in_transaction(trim)
    mirror_refresh(namespace, [('intakes', reference.id)])
    return outcome


def result_document(client: Any, namespace: str, segment_id: str) -> Any:
    return client.collection(f'{namespace}_results').document(segment_id)


def _delete_job(
    client: Any,
    namespace: str,
    snapshot: Any,
    *,
    retain_ordering: bool,
    fence: Callable[[Any], None] | None = None,
) -> None:
    """Unlink one job while contending on scheduler control/queue fences.

    ``fence`` re-proves the caller's deletion authority inside this same
    transaction, so the erase cannot commit after that authority is lost.
    """
    touched: list[tuple[str, str]] = []  # A2 shadow: documents to re-copy after commit

    @track_queue_transaction(firestore.transactional)
    def remove(transaction):
        touched.clear()
        if fence is not None:
            fence(transaction)
        job = snapshot.reference.get(transaction=transaction).to_dict() or {}
        if not job:
            return
        key = job['owner_key']
        result_ref = result_document(client, namespace, snapshot.id)
        result = result_ref.get(transaction=transaction).to_dict() or {}
        flow.stage_job(transaction, job, {})
        flow.stage_projection(transaction, result, 'erased')
        if retain_ordering and not result:
            result = (job.get('source_alias_fallback') or {}).get('log_slot') or {}
        owner_ref = client.collection(f'{namespace}_owners').document(key)
        owner = owner_ref.get(transaction=transaction).to_dict() or {}
        touched.extend([('jobs', snapshot.id), ('results', snapshot.id), ('owners', key)])
        touched.extend(_detach_job(client, namespace, snapshot.id, job, transaction))
        transaction.delete(snapshot.reference)
        if retain_ordering and result:
            _write_erased_result(transaction, result_ref, result, owner_ref, owner)
        else:
            transaction.delete(result_ref)

    remove(client.transaction())
    mirror_refresh(namespace, touched)


def retire_recording_audio_job(client, namespace, transaction, artifact, segment_id, pinned_uri, now):
    """Revoke the exact erased input before its object can disappear."""
    receipt = artifact.to_dict()
    job_ref = client.collection(f'{namespace}_jobs').document(segment_id)
    job = job_ref.get(transaction=transaction).to_dict() or {}
    audio_uri = job.get('audio_uri')
    if (
        job.get('owner_id') != receipt['owner_id']
        or job.get('owner_key') != privacy_owner_key(receipt['owner_id'])
        or job.get('state')
        not in {'ready', 'leased', 'retry', ALLOWANCE_HELD, 'target_held', 'privacy_blocked', 'quarantined', 'dead'}
        or job.get('audio_erased_at') is not None
        or not isinstance(audio_uri, str)
        or not audio_uri
    ):
        return

    erased_uri = pinned_uri or receipt.get('uri')
    if erased_uri is None:
        # Retention removes the URI from a settled receipt but preserves its
        # attempt-scoped document ID. A replacement upload uses a new name.
        if artifact.id != artifact_id(segment_id, audio_uri):
            return
    elif not _same_object(audio_uri, erased_uri):
        return

    flow.stage_job(transaction, job, {**job, 'state': 'privacy_blocked'})
    if job['state'] in {'ready', ALLOWANCE_HELD}:
        _detach_job(client, namespace, segment_id, job, transaction)
    transaction.update(
        job_ref,
        {
            'state': 'privacy_blocked',
            'audio_erased_at': now,
            'merge_pending': False,
            'next': '',
            'token': '',
            'lease_until': 0.0,
            'compute_admission_token': firestore.DELETE_FIELD,
        },
    )


def _erase_artifact(
    uid: str,
    namespace: str,
    snapshot: Any,
    data: dict[str, Any],
    delete_uri: Callable[[str, str], object],
    fence: Callable[[Any], None] | None = None,
    client: Any = None,
) -> bool:
    """Erase an artifact, returning whether its upload receipt had to stay."""
    # The default deleter enforces the requested owner's configured storage
    # prefix before any metadata repair. A foreign URI raises, so the purge
    # cannot acknowledge erasure or transfer deletion authority to that row.
    for uri in _references(data):
        delete_uri(uid, uri)
    pending_until = data.get('write_pending_until', datetime.min.replace(tzinfo=timezone.utc))
    pending = pending_until > datetime.now(timezone.utc)
    # Privacy intent is authoritative, even if routine cleanup parked this
    # row. Keep late-upload erasure reachable and clear any racing TTL.
    repair = {
        'owner_id': uid,
        'owner_key': privacy_owner_key(uid),
        'erasure_requested': True,
        'cleanup_after': pending_until,
        'expires_at': firestore.DELETE_FIELD,
    }
    if fence is None:
        if pending:
            snapshot.reference.update(repair)
        else:
            snapshot.reference.delete()
    else:

        @firestore.transactional
        def fenced(transaction):
            fence(transaction)  # authority re-proven in the erasing transaction
            if pending:
                transaction.update(snapshot.reference, repair)
            else:
                transaction.delete(snapshot.reference)

        if client is None:
            raise ValueError('a fenced artifact erase needs the client that owns the row')
        fenced(client.transaction())
    mirror_refresh(namespace, [('artifacts', snapshot.id)])
    return pending


def purge_batch_owner(
    uid: str,
    *,
    firestore_client: Any = None,
    conversation_id: str | None = None,
    reason: str = 'deleted',
    protection_generation: int | None = None,
    namespaces: Iterable[str] = NAMESPACES,
    delete_uri: Callable[[str, str], object] | None = None,
) -> int:
    """Fence first; erase objects before metadata so partial failures can retry.

    Conversation callers persist intent first. Account/protection changes
    advance generation before scanning. Never clear physical GPU reservations:
    lease loss does not prove inference idle. Purge both stage namespaces on
    the customer data plane even when admission is off. Synthetic namespaces
    require a loopback emulator client.
    """
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    namespaces = tuple(namespaces)
    for namespace in namespaces:
        if namespace not in NAMESPACES:
            from database.batch_pipeline_store import FirestoreStore

            FirestoreStore(namespace, firestore_client=client)
    key = privacy_owner_key(uid)
    generation = 0
    opened_at_version = None
    if reason not in {'deleted', 'data_protection'}:
        raise ValueError('bounded privacy reason required')
    if protection_generation is not None:
        if conversation_id is not None or reason != 'data_protection' or protection_generation < 1:
            raise ValueError('expected an account protection purge intent')
        row = client.collection(PRIVACY_COLLECTION).document(key).get().to_dict() or {}
        if row.get('generation', 0) < protection_generation:
            raise RuntimeError('missing committed protection purge intent')
        if row.get('generation') != protection_generation or row.get('purging') is not True:
            return 0  # This intent already completed or a newer purge owns cleanup.
        generation = protection_generation
    elif conversation_id is None:
        generation, opened_at_version = begin_privacy_purge(client, uid, blocked=reason == 'deleted')
    else:
        tombstone = (
            client.collection('users').document(uid).collection('deleted_conversations').document(conversation_id)
        )
        if not tombstone.get().exists:
            raise RuntimeError('conversation deletion intent required before batch purge')
    default_storage_cleanup = delete_uri is None
    if delete_uri is None:
        from utils.batch_pipeline.retention import delete_batch_object

        delete_uri = delete_batch_object
    # Sweep before deleting reservations: crash orphans have no receipt URI.
    # Failure leaves metadata and quota reachable and the purge incomplete.
    if default_storage_cleanup:
        purge_record_wal_owner(uid, conversation_id)
    deleted = 0
    for namespace in namespaces:
        segments = set()
        for table in (
            'jobs',
            'results',
            'artifacts',
            'projections',
            'intakes',
            'shadow_jobs',
            'coalesce_groups',
            'coalesce_sources',
            'coalesce_heads',
            'allowance_holds',
            'language_decisions',
        ):
            after = None
            while True:
                rows = queries.owner_documents(client, namespace, table, key, after=after)
                if not rows:
                    break
                after = rows[-1]
                for snapshot in rows:
                    data = snapshot.to_dict() or {}
                    result = {}
                    if table == 'jobs':
                        result_ref = result_document(client, namespace, snapshot.id)
                        result = result_ref.get().to_dict() or {}
                    matched = purge_match(client, uid, table, data, result, conversation_id)
                    scope = intake_purge_scope(data, segments) if table == 'intakes' else None
                    if not matched and not (
                        (table in {'artifacts', 'projections'} and data.get('segment_id') in segments) or scope
                    ):
                        continue
                    if not matched and scope == 'some' and data.get('kind') not in INTAKE_RECORD_WAL_KINDS:
                        # A conversation purge reached a shared intake through some of its units:
                        # erase those units from it; the other conversations' units keep it.
                        # (An owner purge matches every row, so it never takes this branch.)
                        erase_intake_segments(client, namespace, snapshot.reference, segments)
                        deleted += 1
                        continue
                    if table in {'jobs', 'results'}:
                        segments.add(snapshot.id)
                    if table == 'artifacts':
                        if (
                            conversation_id
                            and data.get('segment_id') not in segments
                            and keep_pending_audio(client, namespace, uid, data, (conversation_id,))
                        ):
                            continue
                        _erase_artifact(uid, namespace, snapshot, data, delete_uri)
                        deleted += 1
                        continue
                    for uri in _references(data):
                        delete_uri(uid, uri)
                    if table == 'jobs':
                        for uri in _references(result):
                            delete_uri(uid, uri)
                        _delete_job(client, namespace, snapshot, retain_ordering=conversation_id is not None)
                    elif table == 'results' and conversation_id is not None:
                        _erase_result(client, namespace, snapshot)
                    elif table == 'intakes' and data.get('kind') in INTAKE_RECORD_WAL_KINDS:
                        record_wal_capacity.erase_file(client, snapshot.reference, uid)
                    elif table == 'coalesce_groups':
                        from database.batch_pipeline_coalescing import purge_group

                        purge_group(client, namespace, snapshot.id, uid)
                    else:
                        snapshot.reference.delete()
                    if table != 'jobs':
                        mirror_refresh(namespace, [(table, snapshot.id)])
                    deleted += 1
        # A routine owner-mismatch flag must never hide accepted audio from
        # privacy erasure. This bounded, single-field fallback reaches parked
        # rows without scanning other owners or trusting a foreign URI.
        after = None
        while True:
            rows = queries.artifacts_by_owner_id(client, namespace, uid, after=after)
            if not rows:
                break
            after = rows[-1]
            for snapshot in rows:
                data = snapshot.to_dict() or {}
                if data.get('owner_key') == key:
                    continue  # Already handled above, including pending writes.
                if not _belongs(data, conversation_id) and data.get('segment_id') not in segments:
                    continue
                if (
                    conversation_id
                    and data.get('segment_id') not in segments
                    and keep_pending_audio(client, namespace, uid, data, (conversation_id,))
                ):
                    continue
                _erase_artifact(uid, namespace, snapshot, data, delete_uri)
                deleted += 1
        if conversation_id is None:
            _purge_owner_fairness(client, namespace, key, preserve_pin=reason == 'data_protection')
            if default_storage_cleanup:
                from utils.batch_pipeline.retention import purge_batch_storage_owner

                purge_batch_storage_owner(uid, namespace, go_staging=reason == 'deleted')
        # A5: the Postgres copy (A2 shadow) is erased in the same retryable flow, before the purge is
        # recorded as finished; a failure raises and the caller retries, even outside shadow mode.
        purge_jobstore_owner(namespace, uid)
    if conversation_id is None:
        finish_privacy_purge(client, uid, generation, opened_at_version=opened_at_version)
    scope = 'conversation' if conversation_id is not None else reason
    PURGE_COMPLETED.labels(scope).inc()
    PURGE_ROWS.labels(scope).inc(deleted)
    return deleted


def _purge_owner_fairness(client: Any, namespace: str, key: str, *, preserve_pin: bool = False) -> None:
    @firestore.transactional
    def remove(transaction):
        control_ref = client.collection(f'{namespace}_control').document(scheduler_control_key(key))
        snapshot = control_ref.get(transaction=transaction)
        control = snapshot.to_dict() or {'rings': {}}
        owner_ref = client.collection(f'{namespace}_owners').document(key)
        pin = pin_fields(owner_ref.get(transaction=transaction).to_dict() or {}) if preserve_pin else {}
        queue_keys = {f'{priority}_{key}' for priority in range(4)}
        for priority, ring in control.get('rings', {}).items():
            control['rings'][priority] = [value for value in ring if value not in queue_keys]
        if snapshot.exists:
            transaction.set(control_ref, control)
        for queue_key in queue_keys:
            transaction.delete(client.collection(f'{namespace}_queues').document(queue_key))
        if pin:
            transaction.set(owner_ref, pin)
        else:
            transaction.delete(owner_ref)
        transaction.delete(client.collection(f'{namespace}_merge_holds').document(key))

    remove(client.transaction())
    queues = [('queues', f'{priority}_{key}') for priority in range(4)]
    mirror_refresh(namespace, [('control', scheduler_control_key(key)), ('owners', key), *queues])


def _write_erased_result(transaction: Any, result_ref: Any, result: dict, owner_ref: Any, owner: dict) -> None:
    """Retain only the ordering edge; no body, source identity, or reference.

    ``log_sequence`` (a log position) keeps an erased projection watermark
    usable for the merge's catch-up depth.
    """
    erased = {
        field: result[field]
        for field in ('segment_id', 'owner_key', 'capture_at', 'protocol_version', 'log_sequence')
        if field in result
    }
    erased.update(projection_state='erased', previous_segment_id=result.get('previous_segment_id'))
    if owner.get('projection_watermark') == result.get('previous_segment_id'):
        transaction.update(owner_ref, {'projection_watermark': result['segment_id']})
        erased['expires_at'] = datetime.now(timezone.utc) + timedelta(days=45)
    elif owner.get('projection_watermark') == result['segment_id']:
        erased['expires_at'] = datetime.now(timezone.utc) + timedelta(days=45)
    transaction.set(result_ref, erased)


def _erase_result(client: Any, namespace: str, snapshot: Any, fence: Callable[[Any], None] | None = None) -> None:
    @track_queue_transaction(firestore.transactional)
    def erase(transaction):
        if fence is not None:
            fence(transaction)
        result = snapshot.reference.get(transaction=transaction).to_dict() or {}
        if not result:
            return
        owner_ref = client.collection(f'{namespace}_owners').document(result['owner_key'])
        owner = owner_ref.get(transaction=transaction).to_dict() or {}
        flow.stage_projection(transaction, result, 'erased')
        _write_erased_result(transaction, snapshot.reference, result, owner_ref, owner)

    erase(client.transaction())
    owner_key = (snapshot.to_dict() or {}).get('owner_key')
    mirror_refresh(namespace, [('results', snapshot.id), *([('owners', owner_key)] if owner_key else [])])


# Shared with the resumable conversation purge (database.batch_pipeline_conversation_purge),
# which must match and erase rows exactly as this pass does.
row_belongs = _belongs
row_references = _references
delete_job = _delete_job
detach_job = _detach_job
erase_artifact = _erase_artifact
erase_result = _erase_result
