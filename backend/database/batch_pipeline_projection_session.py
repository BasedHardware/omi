"""One replay-fenced assignment part; cursor advance belongs to the last part."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import TYPE_CHECKING, Any

from utils.observability.queue_flow_transaction import track_queue_transaction
from database import batch_pipeline_queue_flow as flow
from google.cloud import firestore
from prometheus_client import Counter

from config.capture_retention import RETAINED_AT
from config import historical_tier
from config.batch_pipeline import (
    projection_source_deleted_enabled,
    batch_held_dead_letter_enabled,
    HELD_DEAD_LETTER_SECONDS,
)

from database import batch_privacy_projection_shadow as projection_shadow
from database.batch_pipeline_privacy import (
    assert_batch_write_allowed,
    BatchPrivacyBlocked,
    BatchPrivacyReason,
)
from database.batch_pipeline_projection_privacy import HOLD_REASONS, checkpoint, completed_checkpoint_fields
from database.batch_pipeline_projection_protocol import (
    DeletedTargetRefused,
    ProjectionBlocked,
    ProjectionPredecessorPending,
    ProjectionReplay,
    normalized_binding,
    source_reader_marked,
)
from database.batch_pipeline_projection_finish import projection_finish_state_fields
from database.privacy_ttl_cache import ttl_seconds

from database.sync_ledger import sync_content_ledger_ref, LEDGER_RETENTION_DAYS
from database.sync_ledger_ownership import batch_projection_ledger_owner_matches
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.input_retention import INPUT_AGE_DELETED_FIELD, age_deleted
from utils.batch_pipeline.projection_delivery import assert_delivery_claim
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.capture import chunk_identity

if TYPE_CHECKING:
    from database.batch_pipeline_projection import ProjectionStore


SOURCE_DELETED_JOBS = Counter(
    'omi_batch_pipeline_projection_source_deleted_jobs_total',
    'Projection jobs settled without content after source deletion without a tombstone or redirect',
)


@dataclass(frozen=True)
class FollowupPrivacyProof:
    version: tuple
    ids: frozenset[str]
    client: Any
    expires_at: float


def _input_privacy_ids(binding, job, *, detach_source_alias=False):
    ids = [
        chunk_identity(
            binding.owner_id,
            binding.source,
            binding.client_device_id,
            binding.is_locked,
            job['capture_at'],
        )
    ]
    if binding.target_conversation_id:
        ids.append(binding.target_conversation_id)
    if job.get('conversation_id'):
        ids.append(job['conversation_id'])
    if job.get('capture_source_conversation_id'):
        ids.append(job['capture_source_conversation_id'])
    if not detach_source_alias:
        ids.extend(job.get('source_conversation_ids') or [])
    return ids


def ready_followup_privacy_ids(segment, binding, job, entry):
    """Limit read-only coalescing to ordinary ready receipts with bound hints."""
    try:
        return _ready_followup_privacy_ids(segment, binding, job, entry)
    except (TypeError, ValueError, KeyError, AttributeError):
        # Malformed or partially migrated rows still take the authoritative path.
        return None


def _ready_followup_privacy_ids(segment, binding, job, entry):
    receipt = entry.get('projection') or {}
    if (
        entry.get('protocol_version') != 1
        or len(binding.segment_ids) < 2
        or segment not in binding.segment_ids
        or entry.get('projection_state') not in {'ready', 'completed'}
        or entry.get('segment_id') != segment
        or entry.get('owner_key') != owner_key(binding.owner_id)
        or job.get('owner_id') != binding.owner_id
        or job.get('privacy_generation') != binding.privacy_generation
        or not job.get('projection_binding')
        or normalized_binding(job['projection_binding']) != binding
        or entry.get('capture_at') != job.get('capture_at')
        or entry.get('result') != job.get('result')
        or 'previous_segment_id' not in entry
        or job.get('shadow')
        or job.get('source_reuse_key')
        or entry.get('projection_redriven_at')
        or entry.get('projection_privacy_refusal')
        or receipt.get('state') != 'ready'
        or any(
            part.get('state') != 'ready'
            or part.get('privacy_reason')
            or part.get('disposition') == 'source_deleted'
            or part.get('privacy_control_only')
            for part in (receipt, *(entry.get('projection_parts') or {}).values())
        )
        or (job.get('policy_parts') or {}).get('projection', {}).get('async_projection') is not True
    ):
        return None
    return frozenset((*_input_privacy_ids(binding, job), *(job.get('conversation_ids') or ())))


# Why a receipt is held (``hold_reason``) and, for an assignment conflict, its subtype.
HOLD_FIELDS = ('hold_reason', 'hold_conflict_subtype')


def check_retained_target(client, transaction, binding):
    """A queued result may predate the marker. Do not publish it or enqueue follow-ups."""
    if (binding.native_record or binding.record_origin) and binding.target_conversation_id:
        ref = (
            client.collection('users')
            .document(binding.owner_id)
            .collection('conversations')
            .document(binding.target_conversation_id)
        )
        row = ref.get(transaction=transaction, field_paths=[RETAINED_AT]).to_dict() or {}
        if RETAINED_AT in row:
            raise ProjectionBlocked('retained without transcription')


def followup_receipt(entry: dict, receipt: dict) -> dict:
    """A released piece owes no notes, even when a live target owes its own retry.

    Also cover receipts persisted by an older worker before a crash. Keep the
    decision on the piece so an unchanged target retains its ordinary policy.
    """
    if receipt and (receipt.get('backlog_release') is True or historical_tier.release_transcript_only(entry)):
        return {**receipt, 'backlog_release': True, 'silent_redrive': True, 'enrichment_required': False}
    return receipt


def followup_parts(entry: dict):
    parts = entry.get('projection_parts')
    if not parts:
        yield None, followup_receipt(entry, entry['projection'])
        return
    for key in sorted(parts, key=int):
        yield int(key), followup_receipt(entry, parts[key])


def visible_outputs(
    client,
    transaction,
    binding: ProjectionBinding,
    receipts,
    *,
    source_deleted=False,
    rows_out=None,
    notes_outputs=None,
) -> tuple[list[str], list[str]]:
    """Earlier receipt IDs can have become bridge donors. Follow the same
    server redirects, retaining only visible canonical IDs."""
    # Both full and partial completion pass their aggregated receipts here.
    if source_deleted or any(receipt.get('disposition') == 'source_deleted' for receipt in receipts):
        if not projection_source_deleted_enabled():
            raise ProjectionBlocked('privacy disposition requires a source deletion tombstone')
        return [], []
    mapped = []
    outputs = (
        (output, part.get('backlog_release'))
        for part in receipts
        for output in (part.get('size_rollover_outputs') or [part])
    )
    for receipt, released in outputs:
        cid = receipt.get('conversation_id')
        original_id = cid
        seen = set()
        while cid:
            if cid in seen or len(seen) >= 128:
                raise ProjectionBlocked('projection redirect cycle or bound exceeded')
            seen.add(cid)
            row = (
                client.collection('users')
                .document(binding.owner_id)
                .collection('conversations')
                .document(cid)
                .get(transaction=transaction)
                .to_dict()
                or {}
            )
            if not row or (row.get('deleted') and not row.get('sync_merged_into')):
                raise ProjectionBlocked('projected conversation deleted')
            target = row.get('sync_merged_into')
            if rows_out is not None and (not target or cid == binding.target_conversation_id):
                rows_out[cid] = row
            if not target:
                break
            cid = target
        if cid:
            if notes_outputs is not None and not released:
                notes_outputs.add(cid)
            mapped.append((cid, receipt['created'] and cid == original_id))
    new = sorted({cid for cid, created in mapped if created})
    updated = sorted({cid for cid, created in mapped if not created})
    return new, updated


class ProjectionSession:
    capture_followup_privacy = False
    capture_followup_privacy_from_snapshot = False

    def __init__(
        self,
        store: ProjectionStore,
        segment_id: str,
        binding: ProjectionBinding,
        now: float,
        *,
        part_index: int | None = None,
        part_count: int = 1,
        policy=None,
    ):
        self.store, self.segment_id, self.binding, self.now = store, segment_id, binding, now
        self.policy = policy or store.policy(segment_id)
        self.client = store.client
        self.result_ref = store.ref('results', segment_id)
        self.job_ref = store.ref('jobs', segment_id)
        self.owner_ref = store.ref('owners', owner_key(binding.owner_id))
        self.ledger_ref = sync_content_ledger_ref(self.client, binding.owner_id, binding.content_id)
        self.entry: dict[str, Any] = {}
        self.ledger: dict[str, Any] = {}
        self.job: dict[str, Any] = {}
        self.incoming_segment_count = 0
        self.speech_seconds = 0.0
        self.erased_predecessors: list[Any] = []
        self.part_index, self.part_count = part_index, part_count
        self.capture_at: float | None = None
        self.audio_end: float | None = None
        self.speaker_scope: str | None = None
        self.total_speech_seconds = 0.0
        # Closed tokens set by persist_disposition and stored on a held receipt.
        self.hold_reason: str | None = None
        self.hold_conflict_subtype: str | None = None
        self._source_deletion_transaction = None
        self._source_deleted = False
        self._privacy_refusal_transaction = None
        self._privacy_replay_transaction = None
        self._privacy_fence_ids: set[str] | None = None
        self.followup_privacy_proof: FollowupPrivacyProof | None = None
        self._followup_privacy_failed = False
        # Set by the projector for a content assignment: prepare then reads the owner's cloud sync.
        self.content_assignment = False
        # (transaction, the owner's cloud sync read in it): the playback gate (SCA-9622, owner_cloud_sync).
        self._live_user_sync: tuple[Any, bool] | None = None

    def live_user_sync_enabled(self, transaction) -> bool:
        """The cloud sync this transaction read; False (no audio) when it read none."""
        return self._live_user_sync is not None and self._live_user_sync[0] is transaction and self._live_user_sync[1]

    def receipt(self) -> dict:
        parts = self.entry.get('projection_parts') or {}
        if self.part_index is not None and parts:
            return followup_receipt(self.entry, parts.get(str(self.part_index)) or {})
        receipt = self.entry.get('projection') or {}
        return {} if receipt.get('privacy_control_only') else followup_receipt(self.entry, receipt)

    def write_receipt(self, transaction, receipt) -> bool:
        """Write the receipt and return a sibling hold transition for post-commit logging."""
        if self.entry.get('projection_privacy_refusal') or self._privacy_refusal_transaction is transaction:
            raise ProjectionBlocked('privacy hold cannot acknowledge content')
        parts = dict(self.entry.get('projection_parts') or {})
        if self.part_index is None or not parts:
            from database.batch_pipeline_source_reuse import claim

            claim(self, transaction, receipt)
            transaction.update(
                self.result_ref,
                {
                    'projection': receipt,
                    'projection_state': receipt['state'],
                    **projection_finish_state_fields(
                        receipt['state'], self.now, async_projection=self.policy.async_projection
                    ),
                },
            )
            return False
        parts[str(self.part_index)] = receipt
        changes: dict[str, Any] = {'projection_parts': parts}
        summary = dict(self.entry.get('projection') or {})
        if summary and all(part.get('state') in {'ready', 'quarantined'} for part in parts.values()):
            if any(part.get('state') == 'quarantined' for part in parts.values()):
                # A successful sibling's follow-up cannot acknowledge held text.
                sibling_hold_changed = (
                    summary.get('state') != 'quarantined' or self.entry.get('projection_state') != 'quarantine_held'
                )
                summary['state'] = 'quarantined'
                changes.update(
                    projection=summary,
                    projection_state='quarantine_held',
                    **projection_finish_state_fields(
                        'quarantine_held', self.now, async_projection=self.policy.async_projection
                    ),
                )
                flow.stage_projection(transaction, self.entry, 'quarantine_held')
                transaction.update(self.result_ref, changes)
                return sibling_hold_changed
            summary['state'] = 'ready'
            from database.batch_pipeline_source_reuse import claim

            claim(self, transaction, summary)
            changes.update(
                projection=summary,
                projection_state='ready',
                **projection_finish_state_fields('ready', self.now, async_projection=self.policy.async_projection),
            )
        transaction.update(self.result_ref, changes)
        return False

    def guard(self, transaction, conversation_ids=(), *, precheck=False):
        # Decision-only: the fence budget counts the distinct documents this
        # prepare actually verified, including every redirect hop the walk read
        # (plus any refusing id below). No full-row export, so a certified memo
        # decision can serve the check with one live token read.
        checked: set[str] = set()
        if self.job.get('capture_source_conversation_id'):
            conversation_ids = (*conversation_ids, self.job['capture_source_conversation_id'])
        versions = [] if self.capture_followup_privacy and not self._followup_privacy_failed else None
        expires_at = monotonic() + ttl_seconds() if versions is not None else 0.0
        observation = projection_shadow.start(
            self.client,
            transaction,
            self.binding.owner_id,
            self.binding.privacy_generation,
            'precheck' if precheck else 'certified',
        )
        generation = None
        refused = False
        try:
            with projection_shadow.capture(observation) if observation is not None else nullcontext():
                generation = assert_batch_write_allowed(
                    self.client,
                    transaction,
                    self.binding.owner_id,
                    conversation_ids=conversation_ids,
                    expected_generation=self.binding.privacy_generation,
                    verified_out=checked,
                    live_version_out=versions,
                    cert_site='projection_session',
                )
        except BatchPrivacyBlocked as error:
            refused = True
            if error.conversation_id:
                # A tombstone refuses before any row is read; the refusing id
                # (possibly a redirect survivor) still counts against the budget.
                checked.add(error.conversation_id)
            if versions is not None:
                self._followup_privacy_failed = True
                self.followup_privacy_proof = None
            raise
        else:
            if versions is not None:
                previous = self.followup_privacy_proof
                if not versions or (previous and previous.version != versions[0]):
                    self._followup_privacy_failed = True
                    self.followup_privacy_proof = None
                else:
                    ids = frozenset(conversation_ids)
                    self.followup_privacy_proof = FollowupPrivacyProof(
                        versions[0],
                        ids | previous.ids if previous else ids,
                        self.client,
                        previous.expires_at if previous else expires_at,
                    )
            return generation
        finally:
            # Input/output checks have separate refusal semantics, but share
            # the same distinct-document ceiling during prepare. Later plan
            # validations retain their existing independent walk budgets.
            over_budget = False
            if self._privacy_fence_ids is not None:
                # Requested ids count even when a certified decision serves
                # them without a walk; verified ids add each redirect survivor.
                self._privacy_fence_ids.update(conversation_ids)
                self._privacy_fence_ids.update(checked)
                over_budget = len(self._privacy_fence_ids) > 256
            if (
                observation is not None
                and (refused or generation is not None or over_budget)
                and isinstance(conversation_ids, (tuple, list, set, frozenset))
            ):
                try:
                    observation.pair(
                        generation=None if over_budget else generation,
                        requested=frozenset(conversation_ids),
                        verified=frozenset(checked),
                        live_versions=tuple(versions or ()),
                    )
                except Exception:
                    pass  # Observation cannot replace a generation or a refusal.
            if over_budget:
                raise BatchPrivacyBlocked('conversation_fence_budget')

    def _prepare_privacy(self, transaction, *, privacy_deleted=False, precheck=False):
        ids = _input_privacy_ids(
            self.binding, self.job, detach_source_alias=getattr(self, 'detach_source_alias', False)
        )
        # Assigned destinations are outputs, not proof that another part's
        # original input was deleted. They get independent fences below.
        outputs = set(self.job.get('conversation_ids') or []) - set(ids)
        settling_deletion = (
            privacy_deleted
            or self.receipt().get('privacy_reason') == 'conversation_deleted'
            or bool(self.receipt())
            and any(
                part.get('disposition') == 'source_deleted'
                for part in (self.entry.get('projection_parts') or {}).values()
            )
        )

        def source_tombstoned(error):
            # The guard supplies the exact refused ID, including a survivor
            # reached through this source's redirect chain. Donors from a
            # proposed assignment are deliberately absent from `ids`.
            return bool(
                error.conversation_id
                and self.client.collection('users')
                .document(self.binding.owner_id)
                .collection('deleted_conversations')
                .document(error.conversation_id)
                .get(transaction=transaction)
                .exists
            )

        def source_deletion_proven(error):
            if source_tombstoned(error):
                return True
            # Only an original input may use this disposition. A deleted
            # survivor reached through a redirect retains the old refusal.
            if not projection_source_deleted_enabled() or error.conversation_id != ids[0]:
                return False
            row = (
                self.client.collection('users')
                .document(self.binding.owner_id)
                .collection('conversations')
                .document(error.conversation_id)
                .get(transaction=transaction)
                .to_dict()
                or {}
            )
            target = row.get('sync_merged_into')
            if not row.get('deleted') or (isinstance(target, str) and target):
                return False
            self._source_deleted = True
            return True

        try:
            if precheck:
                self.guard(transaction, ids, precheck=True)
            else:
                self.guard(transaction, ids)
        except BatchPrivacyBlocked as error:
            if error.reason != BatchPrivacyReason.CONVERSATION_DELETED or not settling_deletion:
                raise
            if not source_deletion_proven(error):
                raise ProjectionBlocked('privacy disposition requires a source deletion tombstone') from error
            # A no-text deletion receipt may advance the owner chain, but must
            # still pass the account/protection/generation fence. Ordinary
            # assignment never enters this branch or skips a source fence.
            self.guard(transaction)
            for conversation_id in sorted(set(ids)):
                try:
                    self.guard(transaction, [conversation_id])
                except BatchPrivacyBlocked as source_error:
                    if source_error.reason != BatchPrivacyReason.CONVERSATION_DELETED:
                        raise
                    if not source_deletion_proven(source_error):
                        raise ProjectionBlocked(
                            'privacy disposition requires a source deletion tombstone'
                        ) from source_error
            self._source_deletion_transaction = transaction
        else:
            if settling_deletion:
                # Every input passed: the refusing deletion was an output, never proof for this row.
                raise DeletedTargetRefused('privacy disposition requires a source deletion tombstone')
        # After the account guard, so an account-level reason still wins: a revoked journal
        # generation settles as RECORDING_PRIVACY_CHANGED, a hold reason.
        if self.job.get('journal_generation') is not None:
            from database.pendant_journal_intake import check_journal_generation

            check_journal_generation(self.client, transaction, self.binding.owner_id, self.job['journal_generation'])
        for output in sorted(outputs):
            try:
                self.guard(transaction, [output])
            except BatchPrivacyBlocked as output_error:
                if output_error.reason != BatchPrivacyReason.CONVERSATION_DELETED or not source_tombstoned(
                    output_error
                ):
                    raise
                # A prior output was already assigned before the user deleted
                # it. Reconcile its receipt, while later input parts still owe
                # their own assignments. Never authorize input deletion here.

    def prepare(
        self,
        transaction,
        *,
        replay=True,
        privacy_deleted=False,
        privacy_refusal=None,
        privacy_replay=False,
        lazy_owner=False,
        precheck=False,
    ):
        if privacy_deleted and privacy_refusal is not None:
            raise ProjectionBlocked('privacy dispositions must be distinct')
        self._privacy_refusal_transaction = None
        self._privacy_replay_transaction = None
        self._source_deletion_transaction = None
        self._source_deleted = False
        self._privacy_fence_ids = set()
        self.followup_privacy_proof = None
        self._followup_privacy_failed = False
        self._live_user_sync = None
        self.job = self.store.ref('jobs', self.segment_id).get(transaction=transaction).to_dict() or {}
        self.entry = self.result_ref.get(transaction=transaction).to_dict() or {}
        assert_delivery_claim(self.segment_id, self.entry)
        owner = None if lazy_owner else (self.owner_ref.get(transaction=transaction).to_dict() or {})
        self.ledger = self.ledger_ref.get(transaction=transaction).to_dict() or {}
        if (
            not self.job.get('projection_binding')
            or normalized_binding(self.job['projection_binding']) != self.binding
            or self.segment_id not in self.binding.segment_ids
            or self.job.get('owner_id') != self.binding.owner_id
            or self.entry.get('owner_key') != owner_key(self.binding.owner_id)
            or not (
                self.entry.get('protocol_version') == 1
                or self.entry.get('protocol_version') == 2
                and source_reader_marked(self.entry, self.job)
                or self.entry.get('protocol_version') == 2
                and self.entry.get('projection_release_version') == 1
                or self.entry.get('protocol_version') == 2
                and checkpoint(self.entry)
                or self.entry.get('protocol_version') == 2
                and self.entry.get('lineage_quarantine_version') == 1
                and any(
                    part.get('quarantine_version') == 1 and part.get('state') == 'quarantined'
                    for part in (
                        self.entry.get('projection_parts') or {'single': self.entry.get('projection') or {}}
                    ).values()
                )
            )
            or self.entry.get('segment_id') != self.segment_id
            or self.entry.get('capture_at') != self.job.get('capture_at')
            or self.job.get('privacy_generation') != self.binding.privacy_generation
            or self.job.get('result') != self.entry.get('result')
            or 'previous_segment_id' not in self.entry
        ):
            raise ProjectionBlocked('immutable result binding mismatch')
        if self.capture_followup_privacy_from_snapshot:
            self.capture_followup_privacy = (
                ready_followup_privacy_ids(self.segment_id, self.binding, self.job, self.entry) is not None
            )
        precheck = precheck and not (
            privacy_deleted
            or privacy_refusal is not None
            or privacy_replay
            or self.capture_followup_privacy
            or self.entry.get('projection_state') != 'pending'
            or self.entry.get('projection')
            or self.entry.get('projection_parts')
            or self.entry.get('projection_privacy_refusal')
            or checkpoint(self.entry)
            or self.job.get('conversation_ids')
            or self.job.get('requires_compute_admission')
            or self.binding.record_origin
            or self.binding.native_record
        )
        try:
            self._prepare_privacy(transaction, privacy_deleted=privacy_deleted, precheck=precheck)
        except BatchPrivacyBlocked as error:
            if privacy_refusal != error.reason or error.reason not in HOLD_REASONS:
                raise
            self._privacy_refusal_transaction = transaction
        else:
            if privacy_refusal is not None:
                raise ProjectionBlocked('privacy refusal no longer applies')
        finally:
            self._privacy_fence_ids = None
        check_retained_target(self.client, transaction, self.binding)
        if self.content_assignment:
            from utils.batch_pipeline.owner_cloud_sync import owner_cloud_sync

            self._live_user_sync = (transaction, owner_cloud_sync(self.client, self.binding, transaction))
        durable = self.ledger.get('batch_pipeline') or {}
        if (
            self.ledger.get('dispatch_protocol') != 'batch_v1'
            or durable
            != {
                'protocol_version': 1,
                'namespace': self.store.store.namespace,
                'segment_ids': list(self.binding.segment_ids),
            }
            or self.ledger.get('job_id') != self.binding.job_id
        ):
            raise ProjectionBlocked('durable intake ledger binding required')
        from database.batch_pipeline_source_reuse import prepare as prepare_source

        prepare_source(self, transaction)
        receipt = self.receipt()
        if not (receipt and self.ledger.get('status') == 'completed') and not batch_projection_ledger_owner_matches(
            self.ledger,
            self.binding.job_id,
            self.binding.run_token,
            self.binding.run_epoch,
        ):
            raise ProjectionBlocked('content ledger owner lost')
        if self.entry.get('projection_privacy_refusal') and privacy_refusal is None and not privacy_replay:
            raise ProjectionBlocked('privacy hold requires fenced replay')
        if checkpoint(self.entry):
            self._privacy_replay_transaction = transaction
        if receipt:
            if replay:
                raise ProjectionReplay(receipt)
            return
        if self.part_index is not None:
            if self.entry.get('projection_part_count', self.part_count) != self.part_count:
                raise ProjectionBlocked('immutable projection part count mismatch')
            if self.part_index and str(self.part_index - 1) not in (self.entry.get('projection_parts') or {}):
                raise ProjectionBlocked('earlier projection part must persist first')
        if self._privacy_replay_transaction is transaction:
            return
        if self.entry.get('projection_redriven_at'):
            # A released held unit re-enters projection behind the watermark:
            # its hold already advanced the chain past it, so the erased-
            # predecessor fence must not block the one sanctioned out-of-order
            # re-assignment.
            self.erased_predecessors = []
            return
        from database.batch_pipeline_privacy import erased_predecessors

        if owner is None:
            owner = self.owner_ref.get(transaction=transaction).to_dict() or {}
        erased = erased_predecessors(
            self.client,
            transaction,
            self.store.store.namespace,
            owner_key(self.binding.owner_id),
            self.entry['previous_segment_id'],
            owner.get('projection_watermark'),
        )
        if erased is None:
            raise ProjectionPredecessorPending('earlier committed projection must persist first')
        self.erased_predecessors = erased

    def validate_plan(self, transaction, planned):
        # encode is still in assignment's read-only planning phase.
        self.guard(transaction, [planned['id'], *(planned.get('sync_merged_from') or [])])

    def persist(
        self, transaction, planned=None, *, superseded=False, quarantined=False, privacy_deleted=False, silence=False
    ):
        if silence and (
            planned is not None
            or superseded
            or quarantined
            or privacy_deleted
            or self.binding.record_origin
            or self.binding.native_record
            or self.part_index is not None
            or self.speech_seconds != 0
            or self.entry.get('result', {}).get('outcome') != 'silence'
        ):
            raise ProjectionBlocked('silence receipt requires an unassigned silent result')
        if self._privacy_refusal_transaction is transaction or self.entry.get('projection_privacy_refusal'):
            raise ProjectionBlocked('privacy hold cannot assign or acknowledge content')
        privacy_replay = self._privacy_replay_transaction is transaction
        if self._source_deleted and (planned is not None or not privacy_deleted):
            raise ProjectionBlocked('privacy disposition cannot assign content')
        if privacy_deleted and (
            planned is not None or not superseded or quarantined or self._source_deletion_transaction is not transaction
        ):
            raise ProjectionBlocked('privacy disposition cannot assign content')
        if quarantined and (planned is not None or superseded):
            raise ProjectionBlocked('quarantine cannot assign content')
        held = quarantined
        assigned, created, survivors = planned if planned is not None else ({}, False, [])
        outputs = [(assigned, created), *assigned.get('_sync_size_rollover_rows', [])]
        output_ids = [row['id'] for row, _ in outputs if row.get('id')]
        repeat_only = assigned.get('_sync_lineage_repeat_only', False)
        historical = all(historical_tier.is_historical(row) and not row.get('idle_backlog') for row, _ in outputs)
        silent = (self.job.get('speech_redrive') or {}).get('silent') is True
        if silent and assigned.get('id') and not superseded and not repeat_only:
            # Same assignment transaction: even a previously queued enrichment
            # must observe the silent revision. A later normal append gets a new
            # revision and resumes its ordinary derived effects.
            revision = assigned.get('sync_content_revision')
            if type(revision) is not int or revision <= 0:
                raise ProjectionBlocked('silent redrive requires a content revision')
            conversation = self.client.collection('users').document(self.binding.owner_id).collection('conversations')
            for row, _ in outputs:
                transaction.update(
                    conversation.document(row['id']), {'sync_silent_redrive_revision': row['sync_content_revision']}
                )
        receipt: dict[str, Any] = {
            'state': 'ready' if superseded or silence else 'persisted',
            'conversation_id': assigned.get('id'),
            'created': created,
            **(
                {'end_tail': True}
                if assigned.get('end_tail_revision')
                and assigned['end_tail_revision'] == assigned.get('sync_content_revision')
                else {}
            ),
            'language': assigned.get('language') or self.binding.language or 'en',
            'persisted_at': self.now,
            # Both follow-up workers use this receipt to suppress bridge retractions on replay.
            **({'silent_redrive': True} if silent or historical else {}),
            # Fail closed: playback audio needs the binding's and the owner's live cloud sync.
            'audio_required': bool(
                survivors and self.binding.private_cloud_sync_enabled and self.live_user_sync_enabled(transaction)
            ),
            'incoming_segment_count': self.incoming_segment_count,
            'speech_seconds': 0.0 if superseded else self.speech_seconds,
            'enrichment_required': bool(
                assigned.get('id')
                and (not repeat_only or assigned.get('_sync_lineage_completion_pending'))
                and not historical
            ),
        }
        receipt = followup_receipt(self.entry, receipt)
        from database.batch_pipeline_source_reuse import claim

        claim(
            self,
            transaction,
            {
                **receipt,
                'size_rollover_outputs': [{'conversation_id': row['id']} for row, _ in outputs if row.get('id')],
            },
        )
        if len(outputs) > 1:
            receipt['size_rollover_outputs'] = [
                {'conversation_id': row['id'], 'created': row_created} for row, row_created in outputs
            ]
        if superseded:
            receipt.update(disposition='superseded', superseded_speech_seconds=self.speech_seconds)
        if privacy_deleted:
            receipt['privacy_reason'] = 'conversation_deleted'
            if self._source_deleted:
                receipt['disposition'] = 'source_deleted'
        if quarantined and batch_held_dead_letter_enabled():
            receipt['held_deadline_at'] = self.now + HELD_DEAD_LETTER_SECONDS
        if quarantined:
            receipt.update(
                state='quarantined',
                disposition='ambiguous_generation',
                quarantine_version=1,
                held_speech_seconds=self.speech_seconds,
                speech_seconds=0.0,
                obligation_due_at=self.entry['committed_at'] + 900,
            )
            receipt.update(self.hold_fields())
        if self.part_index is not None:
            receipt.update(
                part_index=self.part_index,
                capture_at=self.capture_at,
                audio_end=self.audio_end,
                speaker_scope=self.speaker_scope,
            )
            parts = {**(self.entry.get('projection_parts') or {}), str(self.part_index): receipt}
            changes: dict[str, Any] = {'projection_parts': parts, 'projection_part_count': self.part_count}
            if privacy_replay:
                changes.update(
                    projection_state='pending',
                    **projection_finish_state_fields(
                        'pending', self.now, async_projection=self.policy.async_projection
                    ),
                )
            if quarantined:
                # Old projector binaries require result protocol 1. Fence them
                # before they can turn an unknown held receipt into ready.
                changes.update(protocol_version=2, lineage_quarantine_version=1)
                if batch_held_dead_letter_enabled():
                    if self.entry.get('projection_state') == 'pending' and self.entry.get('held_expired_reason'):
                        changes.update(held_expired_at=None, held_expired_reason=None)
                    changes['held_deadline_at'] = (
                        receipt['held_deadline_at']
                        if self.entry.get('projection_state') == 'pending'
                        else self.entry.get('held_deadline_at') or receipt['held_deadline_at']
                    )
            if assigned.get('id'):
                changes['conversation_ids'] = firestore.ArrayUnion(output_ids)
                transaction.update(
                    self.store.ref('jobs', self.segment_id),
                    {'conversation_ids': firestore.ArrayUnion(output_ids)},
                )
            if len(parts) != self.part_count:
                transaction.update(self.result_ref, changes)
                return receipt
            summary = {
                **parts[str(self.part_count - 1)],
                'state': 'ready' if all(part['state'] == 'ready' for part in parts.values()) else 'persisted',
                'speech_seconds': max(
                    0.0,
                    self.total_speech_seconds
                    - sum(part.get('superseded_speech_seconds', 0.0) for part in parts.values()),
                ),
                'part_count': self.part_count,
            }
            # The summary describes the whole result, not merely its last part.
            summary.pop('disposition', None)
            for key in HOLD_FIELDS:
                summary.pop(key, None)
            summary.pop('superseded_speech_seconds', None)
            if any(part.get('privacy_reason') == 'conversation_deleted' for part in parts.values()):
                summary['privacy_reason'] = 'conversation_deleted'
            if any(part.get('state') == 'quarantined' for part in parts.values()):
                held = True
                summary.update(state='quarantined', disposition='ambiguous_generation', quarantine_version=1)
                summary['speech_seconds'] = sum(part.get('speech_seconds', 0.0) for part in parts.values())
                summary['held_speech_seconds'] = sum(part.get('held_speech_seconds', 0.0) for part in parts.values())
                summary['obligation_due_at'] = self.entry['committed_at'] + 900
                # The summary names the first held part's reason, not whichever part was last.
                first = min((k for k in parts if parts[k].get('state') == 'quarantined'), key=lambda k: (len(k), k))
                summary.update({key: parts[first][key] for key in HOLD_FIELDS if key in parts[first]})
            if all(part.get('disposition') in {'superseded', 'source_deleted'} for part in parts.values()):
                summary.update(
                    disposition=(
                        'source_deleted'
                        if any(part.get('disposition') == 'source_deleted' for part in parts.values())
                        else 'superseded'
                    ),
                    speech_seconds=0.0,
                )
            # Proven parts still owe follow-ups after async assignment or a
            # crash. Keep the outbox discoverable until they are ready.
            summary_state = (
                'quarantine_held'
                if held and all(part['state'] in {'ready', 'quarantined'} for part in parts.values())
                else 'persisted' if held else str(summary['state'])
            )
            changes.update(
                projection=summary,
                projection_state=summary_state,
                **projection_finish_state_fields(
                    summary_state, self.now, async_projection=self.policy.async_projection
                ),
            )
            changes.update(completed_checkpoint_fields(self.entry, quarantined=held))
            if not held and self.entry.get('projection_redriven_at'):
                changes['projection_release_attempts'] = 0
            flow.stage_projection(transaction, self.entry, summary_state)
            transaction.update(self.result_ref, changes)
        else:
            state = 'quarantine_held' if quarantined else receipt['state']
            flow.stage_projection(transaction, self.entry, state)
            transaction.update(
                self.result_ref,
                {
                    'projection': receipt,
                    'projection_state': state,
                    **projection_finish_state_fields(
                        'quarantine_held' if quarantined else receipt['state'],
                        self.now,
                        async_projection=self.policy.async_projection,
                    ),
                    **({'protocol_version': 2, 'lineage_quarantine_version': 1} if quarantined else {}),
                    **(
                        {
                            'held_deadline_at': receipt['held_deadline_at'],
                            **(
                                {'held_expired_at': None, 'held_expired_reason': None}
                                if self.entry.get('held_expired_reason')
                                else {}
                            ),
                        }
                        if quarantined and batch_held_dead_letter_enabled()
                        else {}
                    ),
                    **completed_checkpoint_fields(self.entry, quarantined=quarantined),
                    **(
                        {'projection_release_attempts': 0}
                        if not held and self.entry.get('projection_redriven_at')
                        else {}
                    ),
                },
            )
        # A released held unit re-enters projection behind the watermark;
        # re-advancing the chain onto it would stall on replaying terminal rows.
        if not privacy_replay and not self.entry.get('projection_redriven_at'):
            transaction.update(self.owner_ref, {'projection_watermark': self.segment_id})
        if held and not privacy_replay:
            # A quarantined receipt is replay-fenced: nothing automatic will
            # change this unit again. Hold the job in the same transaction so
            # the held-partial scan and a reviewed redrive (for example after a
            # discarded record is restored) own it; audio and result stay.
            held_fields: dict[str, Any] = {'recovery_state': 'held'}
            if age_deleted(self.job):
                held_fields[INPUT_AGE_DELETED_FIELD] = True
            flow.stage_job(transaction, self.job, {**self.job, **held_fields})
            transaction.update(self.store.ref('jobs', self.segment_id), held_fields)
        for reference in self.erased_predecessors:
            transaction.update(
                reference,
                {
                    'expires_at': datetime.fromtimestamp(self.now, timezone.utc)
                    + timedelta(days=LEDGER_RETENTION_DAYS),
                },
            )
        # A read-before-write ledger checkpoint shares the assignment commit.
        transaction.update(
            self.ledger_ref,
            {
                ('quarantined_segment_ids' if held else 'processed_segment_ids'): firestore.ArrayUnion(
                    [self.segment_id]
                ),
                'updated_at': datetime.fromtimestamp(self.now, timezone.utc),
            },
        )
        return receipt

    def hold_fields(self) -> dict[str, str]:
        return {
            key: value
            for key, value in (('hold_reason', self.hold_reason), ('hold_conflict_subtype', self.hold_conflict_subtype))
            if isinstance(value, str)
        }

    def persist_empty(self, *, superseded=False, quarantined=False, privacy_deleted=False, silence=False):
        @track_queue_transaction(firestore.transactional)
        def commit(transaction):
            self.prepare(transaction, privacy_deleted=privacy_deleted)
            receipt = self.persist(
                transaction,
                superseded=superseded,
                quarantined=quarantined,
                privacy_deleted=privacy_deleted,
                silence=silence,
            )
            return receipt

        try:
            return self.store.run(commit, policy=self.policy)
        finally:
            # A2 shadow: persist() wrote the owner watermark and erased predecessors outside Store.run.
            # A strict no-op unless shadow mode; re-copies current state; never raises.
            mirror = getattr(self.store, 'mirror_assignment', None)
            if mirror is not None:
                mirror(self)
