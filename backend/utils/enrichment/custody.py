"""Atomic, content-free custody transfer for absorbed sync conversations."""

from datetime import datetime
from typing import Any, Callable, TypeVar
import uuid

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore
from google.cloud.firestore_v1.document import DocumentReference

from config.record_latency import record_notes_eager_enabled
from database.firestore_transaction_retry import run_with_transaction_contention_retry
from database.record_notes_hold import merge_producers
from database.batch_pipeline_privacy import (
    BatchPrivacyBlocked,
    BatchPrivacyReason,
    STRUCTURAL_REASONS,
    assert_batch_write_allowed,
)
from models.finalization_owner import python_owns_finalization
from utils.conversations.summary_delivery import EMPTY_BLOCKED_REASONS
from utils.enrichment import age_gate
from utils.enrichment.row_cas import ResultT, Row
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from utils.sync import processing_hold

GateResultT = TypeVar('GateResultT')


def discard_blocked(document_id: str, *, wake_token: str | None = None) -> bool | None:
    """Retire privacy-fenced work. Return None for a superseded push."""
    return mutate_with_privacy_fence(
        document_id,
        lambda row, _load_created_at, _source, _transaction: (row, False),
        wake_token=wake_token,
        stale=None if wake_token is not None else False,
        blocked=True,
    )


def mutate_with_privacy_fence(
    document_id: str,
    operation: Callable[
        [Row, Callable[[], object], firestore.DocumentSnapshot | None, Any], tuple[Row | None, ResultT]
    ],
    *,
    wake_token: str | None,
    stale: GateResultT,
    blocked: GateResultT,
    client: Any = None,
    committed_version: list[tuple[DocumentReference, datetime]] | None = None,
    lease_owner: str | None = None,
    live_user_out: list[firestore.DocumentSnapshot] | None = None,
    live_generation_out: list[int] | None = None,
    observed_version: list[datetime] | None = None,
    scanned: firestore.DocumentSnapshot | None = None,
) -> ResultT | GateResultT:
    """Apply the row update in the same transaction that authorizes it."""
    from utils.enrichment import outbox

    if client is None:
        client = outbox.get_firestore_client()
    ref = client.collection(outbox.COLLECTION).document(document_id)

    @track_queue_transaction(firestore.transactional)
    def discard(transaction, snapshot):
        if live_user_out is not None:
            live_user_out.clear()
        if live_generation_out is not None:
            live_generation_out.clear()
        observed = snapshot if snapshot is not None else ref.get(transaction=transaction)
        if observed_version is not None:
            observed_version.clear()
            if observed.update_time is not None:
                observed_version.append(observed.update_time)
        row = observed.to_dict()
        write_fence = {'option': firestore.LastUpdateOption(snapshot.update_time)} if snapshot is not None else {}
        # A superseded push has no authority over the current obligation.
        # The active wake and sweeper still check privacy before acting.
        if (
            not row
            or (wake_token is not None and row.get('task_token') != wake_token)
            or (lease_owner is not None and (row.get('dormant') or row.get('owner') != lease_owner))
        ):
            return stale
        live_sources: dict[str, firestore.DocumentSnapshot] = {}
        source = None
        if not row.get('dormant') or outbox.ownership_parked(row):
            try:
                generation = assert_batch_write_allowed(
                    client,
                    transaction,
                    row['uid'],
                    conversation_ids=[row['conversation_id']],
                    live_conversations_out=live_sources,
                    live_user_out=live_user_out,
                )
                if live_generation_out is not None:
                    live_generation_out.append(generation)
                source = live_sources.get(row['conversation_id'])
            except BatchPrivacyBlocked as error:
                # Invalid topology is not evidence of user deletion. The real
                # callback defers unresolved redirects without forgetting debt.
                if error.reason not in STRUCTURAL_REASONS:
                    if not row.get('dormant'):
                        stage_queue_rows(transaction, 'enrichment_outbox', 'done')
                    transaction.delete(ref, **write_fence)
                    return blocked

        def load_created_at():
            conversation_id = row['conversation_id']
            # A memo hit can authorize the claim without reading the source.
            if conversation_id in live_sources:
                return (live_sources[conversation_id].to_dict() or {}).get('created_at')
            return age_gate.conversation_created_at(row, client, transaction=transaction)

        before = outbox.flow_state(row)
        updated, result = operation(row, load_created_at, source, transaction)
        event = outbox.flow_event(before, updated)
        if event is not None:
            stage_queue_rows(transaction, 'enrichment_outbox', event)
        if updated is None:
            transaction.delete(ref, **write_fence)
        elif updated != row:
            transaction.update(ref, updated, **write_fence)
        return result

    def run(snapshot):
        def apply(transaction):
            result = discard(transaction, snapshot)
            # The outbox update is staged last, after any pending source pin.
            if committed_version is not None and transaction.write_results:
                committed_version.append((ref, transaction.write_results[-1].update_time))
            return result, snapshot is not None and bool(transaction.write_results)

        return run_with_transaction_contention_retry(
            lambda: client.transaction(max_attempts=1),
            apply,
            operation_name='enrichment_custody_discard',
            max_attempts=3,
        )

    if scanned is not None:
        # The sweep already read the row. The conditional write enforces
        # that version while the transaction checks current privacy authority.
        try:
            result, wrote = run(scanned)
        except (FailedPrecondition, NotFound):
            pass
        else:
            # A no-op commit didn't validate the row version. Confirm it before
            # passing the privacy decision back to the sweep's fallback.
            if wrote or ref.get().update_time == scanned.update_time:
                return result
    return run(None)[0]


def transfer_redirect(document_id: str, token: str, owner: str, canonical: str, *, now: float) -> dict | None:
    """Coalesce into one canonical outbox before retiring the donor.

    Revalidate the same-owner redirect/privacy chain in the transaction. The
    canonical callback still takes its normal snapshot and publication fences;
    transferring metadata is never a summary/provider completion receipt.
    """
    from utils.enrichment import outbox as reprocess

    client = reprocess.get_firestore_client()
    source = client.collection(reprocess.COLLECTION).document(document_id)

    @track_queue_transaction(firestore.transactional)
    def transfer(transaction: Any):
        donor = source.get(transaction=transaction).to_dict() or {}
        if donor.get('owner') != owner or donor.get('task_token') != token or donor.get('dormant'):
            return None
        snapshots: dict = {}
        try:
            assert_batch_write_allowed(
                client, transaction, donor['uid'], conversation_ids=[donor['conversation_id']], snapshots=snapshots
            )
        except BatchPrivacyBlocked as error:
            if error.reason in {
                BatchPrivacyReason.CONVERSATION_REDIRECT_CYCLE,
                BatchPrivacyReason.CONVERSATION_REDIRECT_MISSING,
                BatchPrivacyReason.CONVERSATION_FENCE_BUDGET,
            }:
                raise reprocess.FirstSummaryCallbackPending('redirect topology changed') from None
            stage_queue_rows(transaction, 'enrichment_outbox', 'done')
            transaction.delete(source)
            return None
        # The callback's resolution may have raced another merge. Never retire
        # its debt onto a target no longer named by the transactional chain.
        current = donor['conversation_id']
        seen: set[str] = set()
        data: dict = {}
        while isinstance(current, str) and current not in seen:
            seen.add(current)
            data = snapshots.get('conversations', {}).get(current, {})
            if not data:
                # A certified memo decision serves no rows; read the redirect
                # hop this caller needs in the same transaction.
                data = (
                    client.collection('users')
                    .document(donor['uid'])
                    .collection('conversations')
                    .document(current)
                    .get(transaction=transaction)
                    .to_dict()
                    or {}
                )
            if data.get('owner_uid', donor['uid']) != donor['uid'] or data.get('id', current) != current:
                raise reprocess.FirstSummaryCallbackPending('redirect ownership changed')
            if not data.get('deleted'):
                break
            current = data.get('sync_merged_into')
        if current != canonical or current == donor['conversation_id'] or not data:
            raise reprocess.FirstSummaryCallbackPending('redirect target changed')
        if not python_owns_finalization(data):
            raise processing_hold.finalization_owner_deferral()
        target_id = reprocess.key(donor['uid'], canonical)
        target = client.collection(reprocess.COLLECTION).document(target_id)
        previous = target.get(transaction=transaction).to_dict() or {}
        ownership_parked = reprocess.ownership_parked(previous)
        age_parked = age_gate.parked(previous)
        if age_parked and (previous.get('lease_until') or 0) > now:
            # An older worker may still settle an incorrectly runnable parked row.
            raise reprocess.FirstSummaryCallbackPending('canonical age parking is waiting for a lease')
        dormant_receipt = previous.get('dormant') and not (ownership_parked or age_parked)
        if (
            previous
            and not dormant_receipt
            and (previous.get('uid') != donor['uid'] or previous.get('conversation_id') != canonical)
        ):
            raise reprocess.FirstSummaryCallbackPending('canonical custody binding changed')
        pending = dict(previous)
        if ownership_parked and not age_parked:
            pending.update(finalization_owner_parked=False, deferred_reason=None)
        if dormant_receipt:
            pending.pop('merge_hold', None)
            pending.pop('sync_hold_requested', None)
        elif previous.get('sync_hold') and not previous.get('merge_hold'):
            pending['sync_hold_requested'] = True
        prior_due = None if ownership_parked else previous.get('due_at')
        pending.update(
            document_id=target_id,
            uid=donor['uid'],
            conversation_id=canonical,
            language=previous.get('language') or donor['language'],
            version=previous.get('version', 0) + 1,
            first_pending_at=min(previous.get('first_pending_at', float('inf')), donor['first_pending_at']),
            due_at=min(float('inf') if prior_due is None else prior_due, donor['due_at']),
            summary_lane=previous.get('summary_lane') or donor.get('summary_lane'),
            effects_only=False,
            summary_repair=False,
            summary_expected_revision=None,
        )
        if record_notes_eager_enabled() and donor.get('record_notes_producers'):
            pending['record_notes_producers'] = merge_producers(
                None if dormant_receipt else previous.get('record_notes_producers'),
                donor['record_notes_producers'],
            )
        if donor.get('sync_hold'):
            pending['sync_hold'] = True
            if donor.get('sync_hold_requested') or not donor.get('merge_hold'):
                pending['sync_hold_requested'] = True
            if donor.get('merge_hold'):
                pending['merge_hold'] = True
        if donor.get('summary_deadline_at') is not None:
            prior_deadline = previous.get('summary_deadline_at')
            pending['summary_deadline_at'] = min(
                float('inf') if prior_deadline is None else prior_deadline, donor['summary_deadline_at']
            )
            pending['due_at'] = min(pending['due_at'], pending['summary_deadline_at'])
        # Redirects retain the canonical age hold and cannot reset an
        # exhausted empty-output budget or grant another paid epoch.
        if age_parked or previous.get('summary_blocked_reason') in EMPTY_BLOCKED_REASONS:
            pending.update(dormant=True, due_at=None)
        else:
            pending.update(dormant=False, summary_seen=bool(previous.get('summary_seen')))
        if not reprocess.valid_dispatch_binding(pending.get('dispatch')):
            pending['dispatch'] = donor.get('dispatch')
        if age_parked:
            if age_gate.needs_park_repair(previous):
                pending = age_gate.park_row(pending, now=now)
        elif (
            not previous
            or previous.get('dormant')
            or (
                not pending['dormant']
                and previous.get('lease_until', 0) <= now
                and previous.get('task_due_at', float('inf')) > pending['due_at']
            )
        ):
            pending.update(task_token=uuid.uuid4().hex, task_due_at=pending['due_at'], lease_until=0, owner=None)
            pending.pop('wake_generation', None)
        pending.pop('wake_check_after', None)
        pending.pop('expires_at', None)
        # A redirect carries the donor's obligation forward. Re-keying it
        # without changing the runnable population is neither admission nor drain.
        live_rows_before = 2 if reprocess.flow_state(previous or None) == 'live' else 1
        if pending['dormant']:
            stage_queue_rows(transaction, 'enrichment_outbox', 'parked', live_rows_before)
        elif live_rows_before == 2:
            # Two live rows coalesce into one surviving obligation.
            stage_queue_rows(transaction, 'enrichment_outbox', 'done')
        transaction.set(target, pending)
        transaction.delete(source)
        return None if pending.get('dormant') else pending

    return run_with_transaction_contention_retry(
        lambda: client.transaction(max_attempts=1),
        transfer,
        operation_name='enrichment_custody_transfer',
        max_attempts=3,
    )
