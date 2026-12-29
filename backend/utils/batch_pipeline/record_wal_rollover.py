"""Check an expired WAL stamped with the first Listen session before replay or separate retention."""

import json
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from config import listen_reconnect, server_batch
from config.account_cloud_sync import account_cloud_sync_setting
from config.capture_retention import RETAINED_AT
from config.record_wal_packet_diff import selected_unsigned_owner, selected_original_owner
from config.record_audio import record_identity, require_record_audio_barrier
from config.record_wal_duplicate import (
    MERGE_PLAN_FIELD,
    ORIGINAL_FIELD,
    ORIGINAL_IDS_FIELD,
    RECEIPT_FIELD,
    SOURCE_FIELD,
    has_duplicate_custody,
)
from database import privacy_check_metrics
from database.batch_account_authority_schema import PRIVACY_COLLECTION
from database import record_wal_duplicate as ledger, record_wal_handoff as receipts
from database.batch_engine_pin import EXTERNAL_PIN, read_pin, requires_python_byok
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key, read_batch_owner_snapshot
from database.batch_pipeline_record_lease_recovery import recovery_segment
from utils.batch_pipeline import record_wal_packet_diff as packets
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.record_wal_sample import read_staged_packets
from utils.batch_pipeline.record_wal_original import Original
from utils.batch_pipeline.record_wal_unsigned import RetainedProof, unambiguous
from utils.batch_pipeline.record_wal_alignment import CLOCK_RATE
from utils.conversations.v3.policy import NATIVE_MANUAL_INPUT_REVISION, NATIVE_MANUAL_READY
from utils.sync import capture_end
from utils.sync.content_id import sync_content_id_from_claims
from utils.sync.files import detect_source_from_filenames


@dataclass
class ProofDiagnostics:
    """First failed check in a single signed S1 attempt. Never used for admission."""

    reason: str | None = None


@dataclass(frozen=True)
class _Snapshot:
    status: dict
    jobs: list[dict]
    generation: int
    authority: dict
    owner: dict
    initial: dict
    current: dict
    canonical: dict
    intake: dict


def _session(view, uid, sid, cid):
    if (
        not isinstance(sid, str)
        or not sid.strip()
        or sid != sid.strip()
        or sid == '-'
        or '/' in sid
        or len(sid.encode()) > 256
    ):
        return None
    ref = view.client.collection('users').document(uid).collection('recording_sessions').document(sid)
    row = ref.get(transaction=view.transaction, timeout=view.read_budget.timeout(2), retry=None).to_dict() or {}
    if (
        row.get('uid') == uid
        and row.get('recording_session_id') == sid
        and row.get('conversation_id') == cid
        and row.get('lifecycle_phase') == 'completed'
        and not row.get('mapping_conflict')
    ):
        return row
    return None


def _valid_seal(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 < value <= datetime.now(timezone.utc).timestamp()


def _producer_closed(row, origin, session):
    now = datetime.now(timezone.utc)
    producer = listen_reconnect.producer(row)
    for document in (session, producer):
        if 'lease_expires_at' in document:
            expiry = document['lease_expires_at']
            if not isinstance(expiry, datetime) or expiry.tzinfo is None or expiry >= now:
                return False
    if listen_reconnect.FIELD not in row:
        return 'listen_producer_token' not in session
    if (
        producer.get('origin_id') != origin
        or producer.get('recording_session_id') != session['recording_session_id']
        or not isinstance(producer.get('token'), str)
        or not producer['token'].strip()
        or producer['token'] != session.get('listen_producer_token')
    ):
        return False
    if producer.get('phase') != 'active':
        return listen_reconnect.grace_expired(row, now)
    # Finalization can fence disconnect before it stamps drained. The completed
    # row forbids claim/renew and server_batch_audio returns 'finalized' on this
    # exact archive. Neither elapsed lease alone proves a drain or any WAL bytes.
    return (
        producer.get('drained') is False
        and 'deadline_at' not in producer
        and 'lease_expires_at' in producer
        and producer['lease_expires_at'] == session.get('lease_expires_at')
        and server_batch.owned(row)
        and server_batch.has_retained_audio(row)
        and isinstance(row.get('finalization_job_id'), str)
        and bool(row['finalization_job_id'].strip())
        and _valid_seal(row.get('record_sealed_at'))
    )


def lifecycle_blocked(row) -> bool:
    """Merge, deletion, retention or lock state under which a record may not release an upload's phone copy."""
    return (
        RETAINED_AT in row
        or receipts.original_blocked(row)
        or has_duplicate_custody(row)
        or any(
            row.get(k)
            for k in (
                'deleted',
                'discarded',
                'smart_merge',
                'is_locked',
                'deferred',
                'uses_custom_stt',
                'record_audio_removal_pending',
                'v3_audio_purge_pending',
                'v3_audio_purge_intakes',
                'sync_merged_into',
                'sync_merged_from',
                'merge_job_id',
                'v3_claims_transferred_to',
                MERGE_PLAN_FIELD,
            )
        )
    )


def _closed(row, cid, source, device, origin, session):
    try:
        require_record_audio_barrier(row)
    except ValueError:
        return False
    external = row.get('external_data') or {}
    sid = session['recording_session_id']
    return (
        row.get('id') == cid
        and row.get('owner_id', session['uid']) == session['uid']
        and row.get('uid', session['uid']) == session['uid']
        and row.get('record_lane_owner') == 'batch_live_v1'
        and row.get('source') == source
        and row.get('client_device_id') == device
        and external.get('recording_origin_id') == origin
        and external.get('recording_session_id') == sid
        and row.get('private_cloud_sync_enabled') is True
        and 'live_producer_version' not in row
        and 'live_producer_token' not in session
        and _producer_closed(row, origin, session)
        and isinstance(row.get('finished_at'), datetime)
        and row.get('record_audio_closed') is True
        and row['finished_at'].tzinfo is not None
        and not lifecycle_blocked(row)
        and not any(row.get(k) for k in ('record_audio_partial', 'record_upload_failed', 'record_wal_handoff_present'))
    )


def _owner_allows(view, uid, owner, unsigned):
    pin = read_pin(owner)
    if unsigned is None or unsigned.moved_pin is None:
        return pin.engine == 'python' and EXTERNAL_PIN not in owner
    if owner.get(EXTERNAL_PIN) is not True or not unsigned.matches_moved_owner(uid, pin):
        return False
    # Account and conversation authority is always read live. Refusal markers
    # are additional vetoes only. The completed Python ledger, intake and every
    # committed unit below must independently agree on the recording.
    ref = view.client.collection(PRIVACY_COLLECTION).document(privacy_owner_key(uid))
    privacy = (
        privacy_check_metrics.read_snapshot(
            'batch', ref, transaction=view.transaction, read_budget=view.read_budget
        ).to_dict()
        or {}
    )
    return not any(privacy.get(k) for k in ('go_deleting', 'go_user_refused', 'go_deletion_refused'))


def read_rollover_snapshot(view, uid, cid, source, device, content_id, origin, first, files, unsigned=None):
    # Use a live privacy walk exporting both complete rows, never the HTTP projection or owner memo.
    authority = {}
    generation = read_batch_owner_snapshot(
        view.client,
        view.transaction,
        uid,
        conversation_ids=(first, cid),
        expected_generation=None,
        snapshots=authority,
        read_budget=view.read_budget,
    )
    user = authority['user']
    owner = view.get('owners', privacy_owner_key(uid))
    if (
        account_cloud_sync_setting(user) is not True
        or user.get('uses_custom_stt')
        or user.get('stt_byok_enabled')
        or requires_python_byok(user)
        or owner.get('owner_id', uid) != uid
        or 'batch_engine' not in owner
        or not _owner_allows(view, uid, owner, unsigned)
        or 'go_batch_handback_cursor' in owner
    ):
        return None
    previous, row = (authority['conversations'][key] for key in (first, cid))
    latest = (row.get('external_data') or {}).get('recording_session_id')
    initial = _session(view, uid, origin, first)
    current = _session(view, uid, latest, cid)
    if (
        not initial
        or not current
        or latest == origin
        or not _closed(previous, first, source, device, origin, initial)
        or not _closed(row, cid, source, device, origin, current)
        or (unsigned and not unsigned.permits(row, read_pin(owner).epoch, files))
    ):
        return None
    record, _ = record_identity(uid, cid)
    if unsigned is not None and unsigned.moved_pin is not None:
        # Both sides of the rollover must be free of a Go recording fence.
        first_record, _ = record_identity(uid, first)
        if not receipts.python_owns_recording(view, uid, first_record, content_id):
            return None
    job = 'bp_' + record
    canonical = view.get('content', f'{uid}/{record}')
    intake = view.get('intakes', job)
    revision = row.get('record_upload_revision')
    expires = canonical.get('expires_at')
    if (
        not isinstance(expires, datetime)
        or expires.tzinfo is None
        or expires <= datetime.now(timezone.utc)
        or canonical.get('coalescing')
        or intake.get('coalesce_target')
        or 'record_content_id' in canonical
        or canonical.get('owner_id', uid) != uid
        or canonical.get('conversation_ids', [cid]) != [cid]
        or canonical.get('batch_pipeline', {}).get('segment_ids') != intake.get('segment_ids')
        or canonical['batch_pipeline'].get('namespace') != view.namespace
        or canonical['batch_pipeline'].get('protocol_version') != 1
        or canonical.get('quarantined_segment_ids')
        or canonical.get('adopted_legacy_job_id')
        or intake.get('engine', 'python') != 'python'
        or intake.get('privacy_generation', generation) != generation
        or type(revision) is not int
        or revision < 1
        or intake.get('coalesce_group')
        or intake.get('owner_cancelled_at') is not None
        or intake.get('lane') != 'fresh'
        or type(intake.get('total_files')) is not int
        or intake['total_files'] < 1
        or canonical.get('engine', 'python') != 'python'
        or canonical.get('artifact_missing_units')
        or RECEIPT_FIELD in canonical
        or canonical.get('privacy_generation', generation) != generation
        or view.get_existing('jobs', recovery_segment(uid, cid)) is not None
        or view.get_existing('content', f'{uid}/{content_id}') is not None
        or view.get_existing('intakes', receipts.bundle_id(uid, cid, files)) is not None
        or view.get_existing('intakes', 'wal_duplicate_terminal_' + job) is not None
    ):
        return None
    status = ledger.completed_alias_status(view, uid, cid, record, intake, generation)
    if not status:
        return None
    jobs = _committed_jobs(view, uid, cid, source, device, record, intake, generation, row, user)
    if not jobs or not _unclaimed(view, uid, cid, generation, files):
        return None
    return _Snapshot(status, jobs, generation, authority, owner, initial, current, canonical, intake)


def _same_input(row, jobs):
    # Intake validates the staging barrier and copies the seal to every native
    # unit. Only token-lease intake also writes record_input_upload_revision.
    revision = row['record_upload_revision']
    seal = row.get('record_sealed_at')
    stamped = 'record_input_upload_revision' in jobs[0]
    if 'record_sealed_at' in row and not _valid_seal(seal):
        return False
    if not stamped or capture_end.UNITS_LANDED_FIELD in row:
        # Projection writes this witness in the transaction completing all siblings.
        landed = row.get(capture_end.UNITS_LANDED_FIELD)
        if type(landed) is not type(seal) or landed != seal or not capture_end.units_landed(row):
            return False
    if NATIVE_MANUAL_READY in row and (
        type(row[NATIVE_MANUAL_READY]) is not int or row[NATIVE_MANUAL_READY] != revision
    ):
        return False
    for unit in jobs:
        if ('record_sealed_at' in row) != ('record_sealed_at' in unit):
            return False
        if type(unit.get('record_sealed_at')) is not type(seal) or unit.get('record_sealed_at') != seal:
            return False
        if ('record_input_upload_revision' in unit) != stamped:
            return False
        for key in ('record_input_upload_revision', NATIVE_MANUAL_INPUT_REVISION):
            if key in unit and (type(unit[key]) is not int or unit[key] != revision):
                return False
    return True


def _committed_jobs(view, uid, cid, source, device, record, intake, generation, row, user):
    job = 'bp_' + record
    segments = intake['segment_ids']
    attestation = intake.get(SOURCE_FIELD)
    if SOURCE_FIELD in intake and (
        not attestation
        or attestation.get('units') != segments
        or type(attestation.get('revision')) is not int
        or attestation['revision'] != row['record_upload_revision']
        or attestation.get('bucket') != packets.private_archive_bucket()
        or not attestation.get('slices')
    ):
        return None
    jobs = [view.get('jobs', key) for key in segments]
    if not _same_input(row, jobs):
        return None
    expected = dict(
        owner_id=uid,
        content_id=record,
        job_id=job,
        segment_ids=segments,
        source=source,
        client_device_id=device,
        target_conversation_id=cid,
        privacy_generation=generation,
        data_protection_level=user.get('data_protection_level', 'enhanced'),
    )
    if len(set(segments)) != len(segments) or segments[0] != record_identity(uid, cid)[1]:
        return None
    for key, unit in zip(segments, jobs):
        binding = unit.get('projection_binding') or {}
        if (
            unit.get('segment_id') != key
            or unit.get('record_lane_owner') != 'batch_live_v1'
            or unit.get('record_origin') is not True
            or type(unit.get('privacy_generation')) is not int
            or type(binding.get('privacy_generation')) is not int
            or any(binding.get(k) != v for k, v in expected.items())
            or binding.get('native_record') is not True
            or binding.get('record_origin') is not True
            or binding.get('private_cloud_sync_enabled') is not True
            or binding.get('is_locked')
            or binding.get('partial_record')
            or unit.get('capture_source_conversation_id')
            or unit.get('engine', 'python') != 'python'
            or unit.get('go_native_record')
            or unit.get('record_go_handback')
            or unit.get('record_validated_byok')
            or unit.get('lease_recovery')
            or unit.get('recovery_state')
            or unit.get('partial_coordinator')
            or unit.get('merge_pending')
            or unit.get('live_receipt_overlap_samples')
        ):
            return None
    return jobs


def _unclaimed(view, uid, cid, generation, files):
    for entry in files:
        file_id = receipts.file_identity(uid, cid, generation, entry)
        if any(
            view.get_existing('intakes', prefix + file_id) is not None for prefix in ('wal_file_', 'wal_duplicate_')
        ):
            return False
        if len(files) > 1:
            single = sync_content_id_from_claims(uid, [(entry['name'], entry['sha256'])])
            if view.get_existing('content', f'{uid}/{single}') is not None:
                return False
    return True


def strict_s1(request, claims, manifest):
    """The legacy parser normalizes away extensions. Only accept its complete, exact wire schema."""
    evidence = request.headers.getlist('X-Omi-Capture-Evidence')
    if (
        not claims
        or len(evidence) != 1
        or len(request.headers.getlist('X-Omi-Sync-Capture-Manifest')) != int(manifest is not None)
    ):
        return False
    try:
        envelope = json.loads(evidence[0], object_pairs_hook=unambiguous)
        if envelope != {'version': 1, 'files': [dict(name=name, **claim) for name, claim in claims.items()]}:
            return False
        receipts = request.headers.getlist('X-Omi-Shared-Receipt')
        if not request.scope['path'].endswith('/capture-receipts/upload'):
            return not receipts
        # Sparse expansion must have borrowed from the same source span.
        if len(receipts) != 1 or len(claims) != 1:
            return False
        receipt = json.loads(receipts[0], object_pairs_hook=unambiguous)
        if manifest is None:
            # The unsigned candidate compares the receipt to the exact archived coordinates.
            return True
        claim = claims[manifest[0]['name']]
        return all(type(receipt[k]) is int for k in ('hour', 'epoch', 'first', 'count')) and receipt == dict(
            **manifest[0],
            conversation=request.query_params['conversation_id'],
            hour=receipt['hour'],
            root=claim['capture_root'],
            epoch=claim['clock_epoch'],
            first=claim['source_frame_start'],
            count=claim['frame_count'],
        )
    except (KeyError, TypeError, ValueError, RecursionError):
        return False


async def completed(
    store,
    uid,
    cid,
    source,
    device,
    content_id,
    origin,
    first,
    paths,
    artifacts,
    *,
    claims=None,
    unsigned=None,
    proof=None,
):
    if not all(
        isinstance(key, str) and key.strip() and key != '-' and '/' not in key for key in (first, cid, origin, device)
    ):
        return None, 'invalid_identity'

    old_original = unsigned if unsigned is not None and unsigned.original_only else None
    if old_original is not None and (
        not claims or len(paths) != 1 or old_original.receipt is not None or not old_original.selected(uid)
    ):
        return None, 'unsupported'

    def check(budget: ArtifactReadBudget):
        descriptors = {}
        staged = read_staged_packets(paths, budget, descriptors=descriptors, normalize_opus_names=True)
        files = [descriptors[name] for name in sorted(descriptors)]
        if (
            not files
            or len(files) != len(paths)
            or len(staged) != len(files)
            or any(not frames for _, _, frames in staged)
            # The router's batch detector stops at the first recognized marker.
            or any(detect_source_from_filenames([name]).value != source for name in descriptors)
            or sync_content_id_from_claims(uid, [(f['name'], f['sha256']) for f in files]) != content_id
        ):
            return packets.PacketDiff('unsupported'), None

        if claims is not None:
            if claims.keys() != descriptors.keys():
                return packets.PacketDiff('unsupported'), None
            for name, entry in descriptors.items():
                claim = claims[name]
                if (
                    entry['sample_rate'] != 16000
                    or claim['rate_hz'] != entry['sample_rate']
                    or claim['channel'] != 'mono'
                    or claim['codec'] != entry['codec']
                    or claim['frame_count'] != entry['frame_count']
                ):
                    return packets.PacketDiff('unsupported'), None

        def snapshot(view):
            return read_rollover_snapshot(view, uid, cid, source, device, content_id, origin, first, files, unsigned)

        before = store.run_read_only(snapshot, deadline=budget.deadline)
        if not before:
            return packets.PacketDiff('authority_refused'), None
        result = packets.verdict(
            paths,
            uid,
            cid,
            source,
            device,
            store,
            budget,
            enforce=True,
            jobs=before.jobs,
            files=staged,
            source_claims=claims,
            retained=(
                RetainedProof(uid, unsigned, descriptors, before.authority['conversations'][cid])
                if unsigned and old_original is None
                else None
            ),
            artifacts=artifacts,
            allow_chunk_windows=False,
            original_only=old_original is not None,
            proof=proof,
            attestation=before.intake.get(SOURCE_FIELD),
        )
        if (
            result.only_processed_chunks
            and result.state == 'not_attested'
            and (unsigned is None or old_original is not None)
            and claims
            and len(files) == 1
            and selected_original_owner(uid)
        ):
            budget.timeout(1)
            row = before.authority['conversations'][cid]
            # The reservation, retry and commit each compare the entire live snapshot to this one.
            if not receipts.original_in_target(before.authority['conversations'][first], row, files[0]):
                return packets.PacketDiff('authority_refused'), None

            def authorized(view, reserved):
                if old_original is not None and not old_original.selected(uid):
                    return False
                current = snapshot(view)
                if current is None:
                    return False
                if reserved:
                    # Concurrent writers can reserve or publish. Do not ignore removal or reordering.
                    observed = current.authority['conversations'][cid]
                    expected_ids = receipts.original_ids(row)
                    current_ids = receipts.original_ids(observed)
                    if current_ids[: len(expected_ids)] != expected_ids:
                        return False
                    observed.pop(ORIGINAL_IDS_FIELD, None)
                    if ORIGINAL_IDS_FIELD in row:
                        observed[ORIGINAL_IDS_FIELD] = expected_ids
                    count = observed.pop(ORIGINAL_FIELD, None)
                    if type(count) is not int or count <= 0:
                        return False
                    if ORIGINAL_FIELD in row:
                        observed[ORIGINAL_FIELD] = row[ORIGINAL_FIELD]
                return current == before

            return result, Original(
                uid,
                cid,
                before.generation,
                before.authority['user'].get('data_protection_level', 'enhanced'),
                files[0],
                dict(
                    first_conversation_id=first,
                    recording_origin_id=origin,
                    recording_session_id=row['external_data']['recording_session_id'],
                    source=source,
                    client_device_id=device,
                    upload_revision=row['record_upload_revision'],
                    content_id=content_id,
                ),
                authorized,
            )
        # A separate copy is the only permitted success. Even a match cannot release this file.
        if old_original is not None:
            return result, None
        duration = sum(packet.ticks for _, _, frames in staged for packet in frames) / CLOCK_RATE
        if (
            result.state != 'matched'
            or duration <= 0
            or result.matched_seconds != duration
            or result.unmatched_seconds != 0
            or result.unmatched_runs
        ):
            return result, None
        if store.run_read_only(snapshot, deadline=budget.deadline) != before or before.canonical[
            'expires_at'
        ] <= datetime.now(timezone.utc):
            return packets.PacketDiff('authority_refused'), None
        if unsigned and not selected_unsigned_owner(uid):
            return packets.PacketDiff('authority_refused'), None
        budget.timeout(1)
        return result, before.status

    # The shared counter folds exceptions outside verdict() into check_failed.
    # Preserve that contract while retaining the cause for this upload alone.
    failure = None

    def observed_check(budget: ArtifactReadBudget):
        nonlocal failure
        try:
            return check(budget)
        except ArtifactReadLimit as error:
            failure = (
                'timed_out'
                if time.monotonic() >= budget.deadline or error.args == ('artifact read deadline',)
                else 'over_limit'
            )
            raise
        except TimeoutError:
            failure = 'timed_out'
            raise
        except (BatchPrivacyBlocked, PermissionError):
            failure = 'authority_refused'
            raise

    result, status = await packets.bounded_check('enforce', observed_check)
    if isinstance(status, Original):
        try:
            return await status.retain(store, paths[0]), 'stored'
        except receipts.OriginalUnavailable:
            return None, 'authority_refused'
        except BatchPrivacyBlocked:
            return None, 'privacy_blocked'
        except Exception:
            # Preserve local custody on all storage, validation and transaction failures.
            return None, 'storage_failed'
    return status, failure or ('inexact_match' if result.state == 'matched' and not status else result.state)
