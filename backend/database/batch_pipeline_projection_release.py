"""Restore redrive: a held record unit re-enters projection when its target returns.

The quarantined receipt is replay-fenced by design, so nothing automatic will
ever re-assign a held unit. This module is the deliberate reset: it verifies the
record-target conflict is really gone (the target conversation is restored, not
merely undiscarded-but-unfinalized) and returns the row to the ordinary pending
state for the next assignment pass. Audio is never touched, and the reset marks
the row ``projection_redriven_at`` so the re-assignment cannot drag the owner
watermark backward onto already-terminal rows.

The reset writes falsy tombstones (empty receipt map, ``None`` stamps) rather
than field deletes: every consumer reads these fields through truthiness, and
tombstones keep the strict Firestore test fixture's sentinel contract intact.
"""

from collections.abc import Callable
import logging
import math
from typing import Any, TypeGuard
from uuid import uuid4

from utils.observability.queue_flow_transaction import track_queue_transaction
from database import batch_pipeline_queue_flow as flow
from google.cloud import firestore

from database.batch_pipeline_projection_protocol import normalized_binding
from database.batch_pipeline_projection_outbox import arm as arm_projection
from database.batch_pipeline_projection_finish import projection_finish_state_fields
from utils.batch_pipeline.held_terminal import assignment_held_without_recovery, OPERATOR_INTENTS
from database.batch_pipeline_shadow_hook import mirror_refresh
from utils.batch_pipeline.scheduler import owner_key
from config.batch_pipeline import (
    projection_hold_recovery_enabled,
    batch_held_dead_letter_enabled,
    HELD_DEAD_LETTER_SECONDS,
    projection_restorable_cap_expiry_enabled,
)
from utils.conversations.fragment_visibility import is_automatic_discard

logger = logging.getLogger(__name__)

MAX_RELEASE_ATTEMPTS = 3


class ProjectionReleaseStore:
    """Targeted reset of one held unit; every assignment fence still applies."""

    def __init__(self, store):
        self.store = store
        self.expired = False

    def _target_restorable(self, transaction, binding) -> bool:
        """Mirror ``replace_record``'s own raises: anything still raising there
        has not actually been restored, and releasing into it would only
        re-hold the unit on the next assignment."""
        target = binding.target_conversation_id
        if not target or (not binding.record_origin and not projection_hold_recovery_enabled()):
            return False
        conversation = (
            self.store.client.collection('users')
            .document(binding.owner_id)
            .collection('conversations')
            .document(target)
            .get(transaction=transaction)
            .to_dict()
            or {}
        )
        return bool(
            conversation
            and (
                not binding.record_origin or conversation.get('record_lane_owner') in {'batch_live_v1', 'batch_sync_v1'}
            )
            and not conversation.get('deleted')
            # A record's batch text supersedes the pipeline's own discard (replace_record).
            and (not conversation.get('discarded') or (binding.record_origin and is_automatic_discard(conversation)))
            and conversation.get('status') == 'completed'
            and not conversation.get('uses_custom_stt')
            and conversation.get('data_protection_level', 'enhanced') in {'standard', 'enhanced'}
        )

    def _expire_assignment(self, transaction, segment_id, entry, now, expired, attempts):
        # Persisted multipart suffixes and privacy holds never expire. Missing
        # anchors get a full window; malformed anchors never authorize expiry.
        if (
            expired
            or entry.get('projection_state') != 'quarantine_held'
            or not batch_held_dead_letter_enabled()
            or not finite_timestamp(now)
        ):
            return None
        deadline = entry.get('held_deadline_at')
        if deadline is None:
            transaction.update(
                self.store.ref('results', segment_id),
                {
                    'held_deadline_at': now + HELD_DEAD_LETTER_SECONDS,
                },
            )
            return 'stamped'
        if not finite_timestamp(deadline) or deadline > now:
            return None
        expiry = {'held_expired_reason': 'held_expired', 'held_expired_at': now}
        if attempts >= MAX_RELEASE_ATTEMPTS:
            expiry.update(held_expired_release_attempts=attempts, projection_release_attempts=0)
        transaction.update(self.store.ref('results', segment_id), expiry)
        return 'expired'

    def release(
        self,
        segment_id: str,
        now: float,
        *,
        dead_before: float | None = None,
        operator: bool = False,
        expected_job=None,
        expected_entry=None,
        placeable: Callable[..., bool] | None = None,
    ) -> bool:
        """Reset one held unit to pending iff its record target was restored.

        ``placeable(transaction, job, entry, binding)`` replaces that question for the missing-target release command
        (``scripts/missing_target_release.py``): its unit's target never existed. Such a call resets the unit or
        changes nothing: no expiry."""
        released_owner: list[str] = []

        @track_queue_transaction(firestore.transactional)
        def commit(transaction):
            job = self.store.ref('jobs', segment_id).get(transaction=transaction).to_dict() or {}
            entry = self.store.ref('results', segment_id).get(transaction=transaction).to_dict() or {}
            from utils.batch_pipeline.input_retention import input_expiring

            terminal_input = input_expiring(job)
            if (
                (terminal_input and (not operator or job.get('input_expiring_leg') != 'assignment'))
                or (expected_job is not None and job != expected_job)
                or (expected_entry is not None and entry != expected_entry)
            ):
                return False
            # Re-read the stamp inside each transaction: the other scan leg
            # may already have expired this row and reset its attempt count.
            if (
                dead_before is None
                and placeable is None
                and not (terminal_input and operator)
                and entry.get('held_expired_at') is not None
                and projection_restorable_cap_expiry_enabled()
            ):
                return False
            binding = normalized_binding(job['projection_binding']) if job.get('projection_binding') else None
            receipt = entry.get('projection') or {}
            # Multipart summaries can remain ambiguous holds after a privacy
            # refusal. Fence every receipt before either expiry path or release.
            if projection_restorable_cap_expiry_enabled() and (
                entry.get('projection_privacy_refusal')
                or receipt.get('privacy_reason')
                or any(part.get('privacy_reason') for part in (entry.get('projection_parts') or {}).values())
            ):
                return False
            held_receipt = next(
                (
                    part
                    for part in (
                        [receipt, *(entry.get('projection_parts') or {}).values()]
                        if projection_hold_recovery_enabled()
                        else [receipt]
                    )
                    if part.get('state') == 'quarantined' and part.get('disposition') == 'ambiguous_generation'
                ),
                None,
            )
            expired = entry.get('held_expired_reason') == 'held_expired' and finite_timestamp(
                entry.get('held_expired_at')
            )
            attempts = entry.get('projection_release_attempts', int(entry.get('projection_redriven_at') is not None))
            if (
                binding is None
                or segment_id not in binding.segment_ids
                or job.get('owner_id') != binding.owner_id
                or entry.get('owner_key') != owner_key(binding.owner_id)
                or job.get('recovery_state') != 'held'
                or entry.get('projection_state') not in {'quarantine_held', 'persisted'}
                or (entry.get('projection_state') == 'persisted' and not projection_hold_recovery_enabled())
                or held_receipt is None
                or (not projection_hold_recovery_enabled() and entry.get('projection_redriven_at') is not None)
                or type(attempts) is not int
                or attempts < 0
                or (attempts >= MAX_RELEASE_ATTEMPTS and not batch_held_dead_letter_enabled())
                or entry.get('projection_privacy_refusal')
                or not assignment_held_without_recovery(job, {**entry, 'projection': held_receipt})
                or (
                    entry.get('projection_parts')
                    and not any(part.get('state') == 'quarantined' for part in entry['projection_parts'].values())
                )
            ):
                if (
                    placeable is None
                    and not receipt.get('privacy_reason')
                    and not any(part.get('privacy_reason') for part in (entry.get('projection_parts') or {}).values())
                    and (entry.get('projection_state') != 'quarantine_held' or receipt.get('state') != 'ready')
                    and binding is not None
                    and segment_id in binding.segment_ids
                    and job.get('owner_id') == binding.owner_id
                    and entry.get('owner_key') == owner_key(binding.owner_id)
                    and entry.get('segment_id') == segment_id
                    and job.get('state') == 'committed'
                    and job.get('recovery_state') == 'held'
                    and not entry.get('projection_privacy_refusal')
                    and not any(
                        isinstance(job.get(key), dict) and job[key].get('state') not in {'completed', 'failed_held'}
                        for key in OPERATOR_INTENTS
                    )
                    and type(attempts) is int
                    and attempts >= 0
                    and dead_before is None
                ):
                    outcome = self._expire_assignment(transaction, segment_id, entry, now, expired, attempts)
                    if outcome == 'expired':
                        return outcome
                    if outcome == 'stamped':
                        return False
                return False
            if dead_before is not None:
                expired_at = entry.get('held_expired_at')
                if not expired or not finite_timestamp(expired_at) or expired_at >= dead_before:
                    return False
            if placeable is not None:
                if not placeable(transaction, job, entry, binding):
                    return False
            elif not self._target_restorable(transaction, binding):
                if self._expire_assignment(transaction, segment_id, entry, now, expired, attempts) == 'expired':
                    return 'expired'
                return False
            if attempts >= MAX_RELEASE_ATTEMPTS:
                if projection_restorable_cap_expiry_enabled():
                    # Use the same deadline/one-time CAS as unrestorable holds;
                    # any release must wait for a later pass after the reset.
                    return self._expire_assignment(transaction, segment_id, entry, now, expired, attempts)
                return False
            reset: dict[str, Any] = {
                'projection_state': 'pending',
                **projection_finish_state_fields('pending', now),
                'projection_redriven_at': now,
                'projection_release_attempts': attempts + 1,
                'projection': {},
                'projection_blocked_since': None,
                'projection_block_type': None,
                **arm_projection(entry, now),
            }
            if 'held_deadline_at' in entry and (expired or batch_held_dead_letter_enabled()):
                reset['held_deadline_at'] = None
            if expired:
                reset.update(held_expired_at=None, held_expired_reason=None)
            if entry.get('lineage_quarantine_version') == 1:
                # Old-binaries fence for the held receipt; the receipt is gone.
                reset['protocol_version'] = 1
                reset['lineage_quarantine_version'] = 0
            if projection_hold_recovery_enabled():
                # Old binaries cannot rebuild a summary around preserved
                # multipart suffixes or enforce the new lifecycle fence.
                reset.update(protocol_version=2, projection_release_version=1)
            if entry.get('projection_parts'):
                # Keep proven assignments and their outstanding follow-ups;
                # only held parts may re-enter assignment, in ordinary order.
                reset['projection_parts'] = {
                    index: part
                    for index, part in entry['projection_parts'].items()
                    if part.get('state') != 'quarantined'
                }
            flow.stage_projection(transaction, entry, 'pending')
            flow.stage_job(transaction, job, {**job, 'recovery_state': None})
            transaction.update(self.store.ref('results', segment_id), reset)
            transaction.update(
                self.store.ref('jobs', segment_id),
                {
                    'recovery_state': None,
                    **({'state': 'committed', 'dead_letter_reason': None} if terminal_input else {}),
                },
            )
            released_owner.append(binding.owner_id)
            return True

        outcome = self.store.run(commit)
        self.expired = outcome == 'expired'
        released = outcome is True
        if released or self.expired:
            try:
                mirror_refresh(
                    self.store.store.namespace,
                    [
                        ('jobs', segment_id),
                        ('results', segment_id),
                        *([('owners', owner_key(released_owner[0]))] if released else []),
                    ],
                )
            except Exception:
                logger.warning('event=jobstore_shadow op=refresh outcome=hook_error site=projection_release')
        return released


# Instances restart far more often than one scan wraps. Persist the cursor so a
# new instance resumes where the last pass stopped instead of at page one. The
# doc carries no scheduler field, so control-shard queries never select it.
HELD_PARTIAL_CURSOR_KEY = 'projection_held_partial_cursor'


def _read_cursor(store, key, event) -> dict | None:
    try:
        return store.ref('control', key).get().to_dict() or {}
    except Exception as error:
        logger.warning('event=%s action=cursor_load outcome=retry exception_type=%s', event, type(error).__name__)
        return None


def cursor_after_id(row: dict) -> str | None:
    after = row.get('after_id')
    return after if isinstance(after, str) and after else None


def load_held_partial_cursor(store) -> dict | None:
    """Return the raw checkpoint for comparison. An unreadable row has no baseline."""
    return _read_cursor(store, HELD_PARTIAL_CURSOR_KEY, 'batch_held_partial')


def advance_held_partial_cursor(
    store, baseline: dict, after_id: str | None, now: float, *, record_read: Callable[[], None] | None = None
) -> dict | None:
    """Publish a page or wrap only while the checkpoint it followed is current."""
    # A token per write fences repeated document IDs, including wraps and legacy
    # rows that have no token. Keep it stable when the transaction retries.
    proposed = {'after_id': after_id, 'updated_at': now, 'write_token': uuid4().hex}
    ref = store.ref('control', HELD_PARTIAL_CURSOR_KEY)

    @firestore.transactional
    def put(transaction):
        # The SDK or the store can re-enter the transaction body after contention.
        if record_read is not None:
            record_read()
        current = ref.get(transaction=transaction).to_dict() or {}
        if current == proposed:
            return True
        if current != baseline:
            return False
        transaction.set(ref, proposed)
        return True

    try:
        return proposed if store.run(put) else None
    except Exception as error:
        logger.warning(
            'event=batch_held_partial action=cursor_save outcome=retry exception_type=%s', type(error).__name__
        )
        return None


def save_release_cursor(
    store,
    after_id: str | None,
    now: float,
    *,
    key=HELD_PARTIAL_CURSOR_KEY,
    event='batch_held_partial',
    **extra,
) -> bool:
    @firestore.transactional
    def put(transaction):
        transaction.set(store.ref('control', key), {'after_id': after_id, 'updated_at': now, **extra})

    try:
        store.run(put)
        return True
    except Exception as error:
        # Advisory: a lost write only repeats rows the next instance re-checks.
        logger.warning('event=%s action=cursor_save outcome=retry exception_type=%s', event, type(error).__name__)
        return False


def finite_timestamp(value: Any) -> TypeGuard[int | float]:
    return type(value) in (int, float) and math.isfinite(value)
