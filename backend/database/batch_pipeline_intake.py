"""Atomic batch protocol ownership, durable projection binding and queue admission."""

from config import firestore_read_pair as read_pair
from database import batch_privacy_cert, record_pause_custody as custody
from database import record_repair_hold as repair_hold
from database import batch_pipeline_upload_metrics as upload_metrics
from config.request_clock import context_fields
from database.archive_links import cut_fields
from config import batch_pipeline_ambient as ambient

from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Callable
import time

from config.policy import BatchUnitPolicy, resolve_batch_policy
from config.batch_pipeline import require_record_protocol_ready
from config.capture_retention import RETAINED_AT
from config.record_audio import record_identity, require_record_audio_barrier, restore_pending
from config.record_seal_rules import token_lease_mode
from config.record_drain import record_intake_extended_fresh_enabled
from config.record_latency import recent_record_end, record_fresh_merge_enabled, record_notes_eager_enabled
from database.batch_pipeline_record_lease_recovery import recovery_segment
from database.batch_pipeline_store import Store
from database.batch_engine_pin import require_python_admission
from database import batch_pipeline_allowance_hold as allowance_hold
from database.batch_pipeline_staging import (
    artifact_id,
    check_result_generation,
    check_result_reservation,
    result_attach_retirement_enabled,
    retire_upload_reservation,
)
from database import batch_pipeline_coalescing_completion as coalescing_completion
from database.sync_ledger import LEDGER_RETENTION_DAYS, is_valid_completed_sync_content_result
from utils.batch_pipeline.correctness_metrics import record as record_correctness
from utils.batch_pipeline.contracts import (
    Priority,
    ProjectionBinding,
    TAIL_PRIORITY_ARM,
    TAIL_PRIORITY_SERVED,
    WorkItem,
    WorkResult,
)
from utils.batch_pipeline.end_priority import tail_arm, tail_to_promote
from utils.batch_pipeline.fresh_class import ended_inside_bar
from utils.batch_pipeline.input_retention import sync_input_age_deleted
from config.batch_pipeline_vendor_overflow import thresholds as overflow_thresholds
from utils.batch_pipeline.provider_stt_admission import OVERFLOW_DUE_FIELD, OVERFLOW_LANGUAGE_FIELD
from utils.batch_pipeline.result_protocol import stamp
from utils.batch_pipeline.retention import ARTIFACT_RETENTION
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from utils.conversations.v3.policy import NATIVE_MANUAL_INPUT_REVISION, NATIVE_MANUAL_STOP
from database import native_finish_transcript
from utils.observability.stt_cap_dispatch import DispatchPath, DispatchReason, record_decision

PROTOCOL = 'batch_v1'
logger = logging.getLogger(__name__)


class AdmissionDisabled(RuntimeError):
    """Cohort was rolled back while staging; no durable work was admitted."""


def admit(
    store: Store,
    items: list[WorkItem],
    binding: ProjectionBinding,
    now: float,
    *,
    namespace: str,
    intake: dict | None = None,
    require_artifacts: bool = False,
    live_receipt_proof=None,
    policy: BatchUnitPolicy | None = None,
    enqueue: Callable[..., bool] | None = None,
    unit_enqueues: dict[str, Callable[..., bool]] | None = None,
    silent_results: dict[str, WorkResult] | None = None,
    adopt: Callable[[dict], bool] | None = None,
    record_barrier: dict | None = None,
    record_handback: dict | None = None,
    coalescing_group: dict | None = None,
    source_aliases: dict | None = None,
    packing_observations: dict | None = None,
    intake_refusal: allowance_hold.IntakeRefusal | None = None,
    overflow_language: str | None = None,
    service_priority: int | None = None,
    fresh_unit_priority: int | None = None,
    tail_capture_received_at: float | None = None,
    wal_overlap_commit: Callable | None = None,
    mobile_wal_ids: tuple[str, ...] = (),
) -> dict:
    """Admit one content upload atomically.

    ``enqueue(tx, item, now, *, policy)`` replaces the GPU-ring enqueue for every
    item (the C8 provider-STT stage writes its units outside the ring).
    ``unit_enqueues`` overrides it for individual segments. Both hooks must
    record the admission ``policy`` on the job as the ring does. ``adopt`` lets a caller take over a
    non-batch ledger row it has re-validated inside this transaction (a legacy
    row legacy can no longer finish); the batch ledger write below replaces it.
    ``silent_results`` attaches staged strict-silence results directly to ordered merge.
    A verified intake refusal can park new GPU units before they reach the ring.
    ``overflow_language`` stamps every new GPU-ring unit a vendor may take after it waits past the
    overflow threshold (``utils.batch_pipeline.overflow_pump``); it survives an allowance park.
    ``service_priority`` (experiment fresh_class_for_new_audio) is the class the GPU ring serves every
    new unit with when it is ahead of the item's own; the row keeps the item's class as ``admitted_priority``.
    ``fresh_unit_priority`` is that class for an upload whose oldest audio is past the fresh bar: only the
    new units whose own audio ended inside the bar are served with it.
    ``tail_capture_received_at`` carries the sync router's verified clock provenance.
    ``live_receipt_proof`` fences cross-path PCM ownership and publishes job-dependent hints.
    """
    enqueue_item = enqueue or Scheduler.enqueue_in_transaction
    unit_enqueues = unit_enqueues or {}
    silent_results = silent_results or {}
    # Only the GPU ring has classes to be served in; a provider-stage enqueue takes no such argument.
    ring: dict[str, Any] = (
        {'service_priority': service_priority} if enqueue is None and service_priority is not None else {}
    )
    fresh_units: dict[str, Any] = (
        {'service_priority': fresh_unit_priority} if enqueue is None and fresh_unit_priority is not None else {}
    )
    if not items or tuple(item.segment_id for item in items) != binding.segment_ids:
        raise ValueError('complete ordered sibling set must match immutable projection binding')
    if any(
        item.owner_id != binding.owner_id or item.privacy_generation != binding.privacy_generation for item in items
    ):
        raise ValueError('work identity must match projection binding')
    policy = policy or resolve_batch_policy(binding.owner_id)
    content_key = f'{binding.owner_id}/{binding.content_id}'
    serialized_binding = asdict(binding)
    sync_lane = (intake or {}).get('lane')
    sync_gpu = enqueue is None and not binding.native_record and sync_lane in ('fresh', 'backfill')
    tail_candidate, arm = None, None
    if sync_gpu and sync_lane == 'fresh' and tail_capture_received_at is not None:
        tail_candidate = tail_to_promote(
            items, received_at=tail_capture_received_at, now=now, source_aliases=source_aliases
        )
        if tail_candidate is not None:
            arm = tail_arm(binding.owner_id)
    # Ordinary work must remain readable by pre-partial projection hosts
    # throughout the roll. Only partial work requires the new field/readers.
    if not binding.partial_record:
        serialized_binding.pop('partial_record')
    result_retirement = bool(source_aliases) and result_attach_retirement_enabled()

    def commit(tx) -> dict[str, Any]:
        paused_outcome = None
        paused_parent = None
        created_units = 0
        silence_drops = 0
        overlap_units = overlap_samples = 0
        if coalescing_group is not None:
            from database.batch_pipeline_coalescing import guard

            guard(tx, coalescing_group, now)
        sources = {getattr(item, 'capture_source_conversation_id', None) for item in items} - {None}
        if sources:
            tx.check_privacy(binding.owner_id, sources, binding.privacy_generation)
        row = {}
        partial_parent = (intake or {}).get('record_partial_parent')
        if binding.record_origin:
            target = binding.target_conversation_id
            if not target:
                raise ValueError('registered record target unavailable')
            key = f'{binding.owner_id}/{target}'
            row = tx.get('conversations', key)
            # The audio of a partial page was staged since its last check: the recording may be going away by now.
            going = partial_parent and any(
                row.get(key) for key in ('discarded', 'v3_audio_purge_pending', 'v3_audio_erased')
            )
            if not row or row.get('deleted') or row.get('uses_custom_stt') or going:
                raise ValueError('registered record target unavailable')
            if row.get('discarded'):
                # Full archives, partial children and ledger replays can name
                # another unit. Read the row's canonical obligation as well.
                obligation_ids = {
                    binding.segment_ids[0],
                    record_identity(binding.owner_id, target)[1],
                }
                if partial_parent:
                    obligation_ids.add(partial_parent)
                if restore_pending(row, *(tx.get('jobs', key) for key in obligation_ids)):
                    raise ValueError('registered record target unavailable')
        existing = tx.get('content', content_key)
        if (
            coalescing_group is not None
            and coalescing_group['mode'] == 'individual'
            and existing.get('job_id') == binding.job_id
        ):
            held = tx.get('intakes', binding.job_id)
            if held.get('coalesce_group') == coalescing_group['id'] and not held.get('coalesce_target'):
                existing = {}  # Fenced conversion of this exact original receipt.
        if record_handback is not None:
            # A rollback drain observed failure or confirmed absence. Transfer
            # custody only from that exact accepted, unbilled receipt. Never
            # overwrite a concurrent reseal, usage debit or replacement.
            if (
                not binding.native_record
                or binding.partial_record
                or existing != record_handback
                or existing.get('engine') != 'go'
                or existing.get('kind') != 'native_record'
                or existing.get('server_batch_only') is not True
                or existing.get('submit_state') != 'submitted'
                or existing.get('usage_committed_at') is not None
            ):
                return {'outcome': 'busy', 'job_id': existing.get('job_id')}
            existing = {}
        if existing.get('dispatch_protocol') == PROTOCOL:
            return {
                'outcome': 'batch',
                'job_id': existing['job_id'],
                '_paused_replay': custody.existing(binding, row, existing),
            }
        if existing.get('status') == 'completed' and is_valid_completed_sync_content_result(existing.get('result')):
            return {
                'outcome': 'completed',
                'result': existing['result'],
                '_paused_replay': custody.existing(binding, row, existing),
            }
        if existing and not (adopt is not None and adopt(existing)):
            # Never take a legacy content owner, including ambiguous/expired
            # Redis ownership. Its existing recovery path remains authoritative.
            return {'outcome': 'busy', 'job_id': existing.get('job_id')}
        if RETAINED_AT in row:
            raise ValueError('registered record target unavailable')
        if (
            (binding.native_record or binding.partial_record)
            and binding.target_conversation_id
            and repair_hold.is_held(binding.owner_id, binding.target_conversation_id)
        ):
            raise AdmissionDisabled('continuation held' if binding.partial_record else 'record admission held')
        if wal_overlap_commit is not None:
            wal_overlap_commit(tx)
        pending = tx.get('jobs', binding.segment_ids[0])
        partial_metadata = intake or {}
        partial_parent = partial_metadata.get('record_partial_parent')
        if partial_parent:
            pending = tx.get('jobs', partial_parent)
            run = pending.get('partial_run') or {}
            if (
                not pending.get('partial_coordinator')
                or run.get('complete')
                or run.get('generation') != partial_metadata.get('record_partial_generation')
                or run.get('page') != partial_metadata.get('record_partial_page')
                or binding.content_id != partial_metadata.get('record_partial_content')
            ):
                raise ValueError('partial continuation ownership changed')
        reserved_recording = (
            pending.get('state') == 'record_pending'
            and pending.get('owner_id') == binding.owner_id
            and pending.get('conversation_id') == binding.target_conversation_id
            and (partial_parent or pending.get('record_content_id') == binding.content_id)
        )
        admission = policy
        if reserved_recording:
            raw = pending.get('policy')
            # Main already accepts a reserved native capture after rollback.
            # A pre-E1 reservation is the durable receipt of that admission.
            admission = (
                BatchUnitPolicy.from_dict(raw)
                if raw is not None
                else replace(policy, batch_enabled=True, live_admission_enabled=True, live_record_enabled=True)
            )
        if partial_parent and admission.provider_reason == 'byok':
            raise ValueError('partial BYOK excluded')
        if binding.native_record and policy.stt_route == 'provider':
            # Capture reserved custody before units existed. Complete only the
            # unit route now; retain every recorded cohort/funding decision.
            admission = replace(
                admission,
                stt_route=policy.stt_route,
                provider_reason='byok' if admission.provider_reason == 'byok' else policy.provider_reason,
                provider_service=policy.provider_service,
            )
        if not admission.batch_enabled:
            raise AdmissionDisabled('recorded admission policy does not enable batch')
        record_lane_owner = None
        if binding.record_origin:
            key = f'{binding.owner_id}/{binding.target_conversation_id}'
            if binding.native_record:
                require_record_protocol_ready()
                require_record_audio_barrier(row, expected=record_barrier)
            expected = (
                row.get('record_lane_owner')
                if partial_parent and reserved_recording
                else 'batch_live_v1' if reserved_recording else 'batch_sync_v1'
            )
            if row.get('record_lane_owner') not in {None, expected}:
                raise ValueError('record owner is immutable')
            if row.get('record_lane_owner') != expected:
                tx.patch('conversations', key, {'record_lane_owner': expected})
            record_lane_owner = expected
        # The reservation, barrier and ledger must agree in this transaction.
        # record_origin alone also describes ordinary desktop sync uploads.
        native_reservation = False
        if binding.native_record and binding.record_origin and reserved_recording and binding.target_conversation_id:
            parent_content, parent_segment = record_identity(binding.owner_id, binding.target_conversation_id)
            # Late frames after publication use a separate coordinator so the
            # original unit and its projection binding stay immutable.
            if partial_parent and pending.get('lease_recovery') is True:
                parent_segment = recovery_segment(binding.owner_id, binding.target_conversation_id)
            native_reservation = (
                (partial_parent or binding.segment_ids[0]) == parent_segment
                and pending.get('record_content_id') == parent_content
                and pending.get('privacy_generation') == binding.privacy_generation
                and all(item.conversation_id == binding.target_conversation_id for item in items)
            )
        if record_handback is not None:
            marker = pending.get('go_native_record') or {}
            if (
                not native_reservation
                or not marker.get('handle')
                or not marker.get('claim_token')
                or marker['claim_token'] != record_handback.get('claim_token')
                or marker.get('handle') != record_handback.get('job_id')
                or record_handback.get('upload_revision') != row.get('record_upload_revision')
            ):
                return {'outcome': 'busy', 'job_id': record_handback.get('job_id')}
        if native_reservation and partial_parent:
            # A page has its own content ID. Its parent may have been claimed
            # by Go since the drain checked the coordinator.
            parent = tx.get('content', f"{binding.owner_id}/{pending['record_content_id']}")
            if parent.get('engine') == 'go' or 'batch_go' in parent:
                return {'outcome': 'busy', 'job_id': parent.get('job_id')}
        if binding.native_record and enqueue is not None:
            # The provider outbox bypasses the GPU ring.
            require_python_admission(
                tx.get('owners', owner_key(binding.owner_id)), reserved_recording=native_reservation
            )
        park_allowance = (
            intake_refusal is not None
            and enqueue is None
            and not reserved_recording
            and not binding.native_record
            and partial_metadata.get('lane') in {'fresh', 'backfill'}
            and admission.stt_route == 'parakeet'
            and admission.provider_reason != 'byok'
            and allowance_hold.intake_enabled()
            and intake_refusal.current(tx.get(allowance_hold.OWNERS, owner_key(binding.owner_id)), time.time())
        )
        if mobile_wal_ids:
            from database.mobile_late_identity import reserve_standard

            reserve_standard(tx, binding, mobile_wal_ids)
        if live_receipt_proof is not None:
            live_receipt_proof.commit(tx, record_row=row)
        parked = 0
        priority_assignments: Counter[tuple[str, str]] = Counter()
        created_tail_candidate = False
        silence_deadline = datetime.fromtimestamp(now, timezone.utc) + ARTIFACT_RETENTION
        for item in items:
            silence = silent_results.get(item.segment_id)
            candidate = item.segment_id == tail_candidate and not park_allowance
            promoted = candidate and arm == TAIL_PRIORITY_SERVED
            by_end = bool(fresh_units) and ended_inside_bar(item, now)
            item_ring = fresh_units if by_end else ring
            if require_artifacts:
                key = artifact_id(item.segment_id, item.audio_uri)
                artifact = tx.get('artifacts', key)
                if (
                    not artifact
                    or artifact.get('owner_id') != item.owner_id
                    or artifact.get('privacy_generation') != item.privacy_generation
                    or artifact.get('cleanup_after')
                    or artifact.get('erasure_requested')
                ):
                    raise ValueError('audio staging reservation missing or reclaimed')
                retire_upload_reservation(artifact)
                if silence is not None:
                    result_key = artifact_id(item.segment_id, silence.result_uri)
                    result_artifact = tx.get('artifacts', result_key)
                    check_result_reservation(
                        result_artifact, item.segment_id, silence.result_uri, item.owner_id, item.privacy_generation
                    )
                    if result_artifact.get('intake_silence_result') is not True:
                        raise ValueError('intake silence result reservation missing or reclaimed')
                    if result_artifact.get('result_reservation_id'):
                        check_result_generation(result_artifact, silence.result_uri)
                    retire_upload_reservation(result_artifact)
                    tx.put('artifacts', result_key, result_artifact)
                    artifact.update(intake_silence_audio=True, cleanup_after=silence_deadline)
                tx.put('artifacts', key, artifact)
            proposal = (source_aliases or {}).get(item.segment_id)
            unit_enqueue = unit_enqueues.get(item.segment_id)
            ring_unit = enqueue is None and proposal is None and unit_enqueue is None and silence is None
            unit_ring: dict[str, Any] = {'service_priority': Priority.FRESH} if promoted else item_ring
            if proposal is not None:
                from database.batch_pipeline_source_reuse import enqueue_alias, attach_alias_artifacts

                created = enqueue_alias(tx, item, now, policy=admission, proposal=proposal)
                attach_alias_artifacts(tx, item, proposal, retirement=result_retirement)
            else:
                if silence is not None:
                    created = Scheduler.enqueue_in_transaction(
                        tx, item, now, policy=admission, reserved_recording=native_reservation, silence_result=silence
                    )
                    silence_drops += int(created)
                elif unit_enqueue is not None:
                    created = unit_enqueue(tx, item, now, policy=admission)
                elif park_allowance:
                    created = Scheduler.enqueue_in_transaction(
                        tx, item, now, policy=admission, park_allowance=True, **item_ring
                    )
                else:
                    if native_reservation and enqueue is None:
                        unit_ring = {**unit_ring, 'reserved_recording': True}
                    if binding.native_record and enqueue is None:
                        unit_ring = {
                            **unit_ring,
                            'recording_end': ambient.seconds(row.get('finished_at')),
                            'deliberate_finish': ambient.deliberate(row),
                        }
                    created = enqueue_item(tx, item, now, policy=admission, **unit_ring)
                if getattr(item, 'source_reuse_key', None):
                    marked = tx.get('jobs', item.segment_id)
                    stamp(marked, 'source_reuse_version')
                    tx.put('jobs', item.segment_id, marked)
            created_units += int(bool(created) and not item.shadow)
            ranges = getattr(item, 'live_receipt_overlap_samples', ())
            if created and ranges:
                overlap_units += 1
                overlap_samples += sum(end - start for start, end in zip(ranges[::2], ranges[1::2]))
            job = tx.get('jobs', item.segment_id)
            if created and sync_gpu and ring_unit:
                rule = 'unit_end' if promoted or (by_end and not park_allowance) else 'lane_start'
                served_ring = ring if park_allowance else unit_ring
                override = served_ring.get('service_priority')
                assigned = Priority(min(int(item.priority), int(override)) if override is not None else item.priority)
                if not park_allowance:
                    assigned = Priority(job['priority'])
                priority_assignments[rule, assigned.name.lower()] += 1
                created_tail_candidate |= candidate
            if created and not item.shadow and intake and 'silence_arm' in intake:
                # One immutable observation per admitted segment, never per HTTP attempt.
                job['silence_arm'] = context_fields(intake)['silence_arm']
                job['silence_admitted_at'] = now
            if created and candidate:
                job[TAIL_PRIORITY_ARM] = arm
            if park_allowance and created and job.get('state') == allowance_hold.STATE:
                parked += 1
            previous_binding = dict(job.get('projection_binding') or {})
            if previous_binding.get('partial_record') is False:
                previous_binding.pop('partial_record')
            if not created and previous_binding != serialized_binding:
                raise ValueError('existing segment cannot change its immutable intake binding')
            if native_reservation and not partial_parent and item.segment_id == binding.segment_ids[0]:
                # The scheduler replaces record_pending with unit zero. Preserve the exposure.
                if custody.OUTCOME in pending and custody.exposed(pending):
                    job.update({custody.EXPOSED: True, custody.OUTCOME: pending[custody.OUTCOME]})
                else:
                    paused_outcome = custody.stamp(
                        job, pending if custody.exposed(pending) else row, 'python_fallback_fresh'
                    )
            job['projection_binding'] = serialized_binding
            job['record_origin'] = binding.record_origin or binding.native_record
            if record_lane_owner is not None:
                job['record_lane_owner'] = record_lane_owner
            if created and packing_observations and item.segment_id in packing_observations:
                job['packing_observation'] = packing_observations[item.segment_id]
            if created and record_handback is not None:
                job['record_go_handback'] = True
            if created and binding.native_record:
                # Admission commits after staging. Reuse the pending-job and
                # conversation snapshots already read in this transaction.
                job['record_intake_claimed_at'] = pending.get('record_intake_claimed_at')
                job['record_sealed_at'] = row.get('record_sealed_at')
                if not binding.partial_record and row.get(NATIVE_MANUAL_STOP) and record_barrier is not None:
                    # The already-checked staging barrier binds manual notes to this upload even
                    # when the independent token-lease rollout is off. Never repin a replay.
                    revision = record_barrier.get('record_upload_revision')
                    if type(revision) is int and revision > 0:
                        job[NATIVE_MANUAL_INPUT_REVISION] = revision
                        finish = native_finish_transcript.identity(row)
                        if finish:
                            job[native_finish_transcript.UNIT_IDENTITY] = finish
                job['record_ready_at'] = time.time()
                finished = row.get('finished_at')
                if isinstance(finished, datetime):
                    finished = finished.timestamp()
                if ambient.deliberate(row):
                    job['deliberate_finish'] = True
                if ambient.seconds(finished):
                    job['record_finished_at'] = finished
                if recent_record_end(finished, now):
                    # All siblings retain this dispatch owner even if the
                    # recording ages out or the urgency switch changes later.
                    if not binding.partial_record and record_notes_eager_enabled():
                        job['record_notes_after_complete'] = True
                    # Every on-time GPU sibling, including unit 0 of a multi-unit
                    # recording whose own end is older than the fresh-capture lag;
                    # otherwise ordered merge holds it as catch-up at the depth cap.
                    gpu_sibling = (
                        not binding.partial_record
                        and enqueue is None
                        and proposal is None
                        and item.priority == Priority.FRESH
                        and record_intake_extended_fresh_enabled()
                    )
                    if gpu_sibling or record_fresh_merge_enabled():
                        job['fresh_capture'] = True
            if binding.native_record and record_barrier is not None and token_lease_mode() != 'off':
                job['record_input_upload_revision'] = record_barrier.get('record_upload_revision')
            if partial_metadata.get('release'):
                # Readers (hard-3, the 2h alarm) split released backfill from fresh audio per row.
                job['release'] = partial_metadata['release']
            if partial_metadata.get('held_accepted_at'):
                job['held_accepted_at'] = partial_metadata['held_accepted_at']
            if overflow_language and created and ring_unit and not ambient.late(job):
                job[OVERFLOW_LANGUAGE_FIELD] = overflow_language
                job[OVERFLOW_DUE_FIELD] = float(job.get('enqueued_at') or now) + overflow_thresholds()[0]
            sync_input_age_deleted(job)
            tx.put('jobs', item.segment_id, job)
        if native_reservation and partial_parent and not pending.get('lease_recovery'):
            # Only the canonical coordinator counts, regardless of page count or retries.
            if custody.OUTCOME not in pending and (custody.exposed(pending) or custody.exposed(row)):
                paused_parent = partial_parent
        cut = cut_fields(intake or {})
        if any(getattr(item, 'live_receipt_overlap_samples', ()) for item in items):
            cut['archive_cut'] = True
        if intake is not None:
            tx.put('intakes', binding.job_id, {**intake, **(cut if cut['archive_cut'] else {}), 'accepted_at': now})
        timestamp = datetime.fromtimestamp(now, timezone.utc)
        tx.put(
            'content',
            content_key,
            {
                **coalescing_completion.manifest(coalescing_group),
                **cut,
                **context_fields(intake),
                **({'end_checkpoint': intake['end_checkpoint']} if intake and intake.get('end_checkpoint') else {}),
                'status': 'processing',
                'job_id': binding.job_id,
                'lane': 'batch',
                'dispatch_protocol': PROTOCOL,
                'updated_at': timestamp,
                'created_at': timestamp,
                # A legacy row taken over through ``adopt`` (stranded claim, contract (h));
                # the zero-lost census reads it (scripts/legacy_dark/lost_recordings.py).
                **({'adopted_legacy_job_id': existing.get('job_id')} if existing else {}),
                'batch_pipeline': {
                    'protocol_version': 1,
                    'namespace': namespace,
                    'segment_ids': list(binding.segment_ids),
                },
            },
        )
        return {
            'outcome': 'batch',
            'job_id': binding.job_id,
            '_paused_outcome': paused_outcome,
            '_paused_parent': paused_parent,
            '_policy_id': admission.policy_id,
            '_admitted_seconds': sum(i.duration_seconds for i in items),
            '_reused_seconds': sum(i.duration_seconds for i in items if i.segment_id in (source_aliases or {})),
            '_created_units': created_units,
            '_silence_drops': silence_drops,
            '_overlap': (overlap_units, overlap_samples),
            '_priority_assignments': priority_assignments,
            '_created_tail_candidate': created_tail_candidate,
            '_allowance_parked': parked,
        }

    # SCA-3508 (c'): admission checks at the intake certificate lifetime (300 s),
    # even when an admission runs inside a post-intake scope.
    with batch_privacy_cert.intake_scope():
        outcome = store.run(commit)
    if read_pair.CONTROL_PERCENT and outcome.get('outcome') == 'batch':
        # Only the winning transaction returns admission accounting. A re-ACK
        # can have the same job id, and drains convert an existing receipt.
        if '_admitted_seconds' not in outcome:
            read_pair.receipt('python', 'retry')
        elif binding.native_record or coalescing_group is not None or record_handback is not None or adopt is not None:
            read_pair.receipt('python', 'follow_on')
        else:
            read_pair.receipt('python', 'batch')
    if replay := outcome.pop('_paused_replay', None):
        custody.reconcile(store, binding, *replay)
    if parent := outcome.pop('_paused_parent', None):
        custody.reconcile(store, binding, parent, 'python_fallback_fresh')
    custody.finalized(outcome.pop('_paused_outcome', None))
    silence_drops = outcome.pop('_silence_drops', 0)
    if silence_drops:
        upload_metrics.INTAKE_SILENCE_DROPS.inc(silence_drops)
    overlap_units, overlap_samples = outcome.pop('_overlap', (0, 0))
    if overlap_units:
        logger.info(
            'event=batch_ios_live_receipt_overlap outcome=admitted path=%s units=%d samples=%d',
            'live' if binding.native_record else 'receipt',
            overlap_units,
            overlap_samples,
        )
    created_units = int(outcome.pop('_created_units', 0) or 0)
    if created_units:
        upload_metrics.CREATED.labels(upload_metrics.bounded_class((intake or {}).get('upload_entitlement'))).inc(
            created_units
        )
    for (rule, priority), count in outcome.pop('_priority_assignments', {}).items():
        upload_metrics.PRIORITY_ASSIGNED.labels(rule, priority).inc(count)
    if outcome.pop('_created_tail_candidate', False):
        upload_metrics.TAIL_PRIORITY_CANDIDATES.labels(arm).inc()
    parked = outcome.pop('_allowance_parked', 0)
    if parked:
        record_decision(DispatchPath.BATCH_INTAKE, False, DispatchReason.ALLOWANCE_EXHAUSTED)
        logger.info('event=batch_allowance_intake outcome=parked units=%s', parked)
    policy_id = str(outcome.pop('_policy_id', policy.policy_id))
    reused_seconds = outcome.pop('_reused_seconds', 0.0)
    if reused_seconds:
        from utils.batch_pipeline.source_reuse import observe

        observe('avoided_asr_input', float(reused_seconds))
    seconds = outcome.pop('_admitted_seconds', None)
    if seconds is not None:
        from config.policy.telemetry import record_policy_source

        record_policy_source('admission', policy_id)
        record_correctness('admitted', seconds=float(seconds))
    return outcome


def cache_completed(store: Store, uid: str, content_id: str, job_id: str, intake: dict, now: float) -> bool:
    """Expose a completed legacy receipt without recompute or Redis dependence."""

    def commit(tx):
        ledger = tx.get('content', f'{uid}/{content_id}')
        result = ledger.get('result')
        if ledger.get('status') != 'completed' or not is_valid_completed_sync_content_result(result):
            return False
        conversation_ids = [*(result.get('new_memories') or []), *(result.get('updated_memories') or [])]
        tx.check_privacy(uid, conversation_ids)
        tx.put(
            'intakes',
            job_id,
            {
                **intake,
                'owner_id': uid,
                'content_id': content_id,
                'segment_ids': [],
                'conversation_ids': conversation_ids,
                'accepted_at': now,
                'expires_at': datetime.fromtimestamp(now, timezone.utc) + timedelta(days=LEDGER_RETENTION_DAYS),
            },
        )
        return True

    with batch_privacy_cert.intake_scope():
        return store.run(commit)
