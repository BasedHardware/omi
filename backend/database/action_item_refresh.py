"""Preserve automatic-refresh tasks and atomically carry exact donor completion.

Bounded IDs-only query plus full document reads includes soft deletions, unlike
list APIs. The conversation receipt serializes refreshes and retains identities
of subsequently hard-deleted rows. Source revision and account generation fence
stale work. Any error aborts; callers must not fall through to destructive replace.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter
from prometheus_client import Counter

from database.space_store import FirestoreSpaceStore
from database.action_item_fence import fenced_action_item_commit
from database._client import get_firestore_client, run_transactional
from database.conversation_effect_fence import conversation_tombstoned
from database.action_items import typed_doc
from database.action_items import _prepare_action_item_for_write  # pyright: ignore[reportPrivateUsage]
from database.action_items_cache import bump_action_items_list_version
from database.action_item_refresh_policy import LIMIT, RECEIPT, kept_wordings, plan, repeats
from database.owner_edit_fields import ACTION_ITEMS_EDIT_REVISION

UNDONE = Counter(
    'omi_merge_rollback_tasks_total',
    'Tasks of a merge that rolled back. kept_unknown: its owner touched it, and it does not say whose words it repeats.',
    ['outcome'],
)
CARRIED = Counter(
    'omi_merge_carried_tasks_total',
    'Tasks a manual merge kept because their owner touched them, and the new copies of them that it hid. '
    'kept_unknown: nothing was written to it since, but it does not say who wrote it.',
    ['outcome'],
)


class RefreshRevisionChanged(ValueError):
    """The conversation's sync content revision moved after the caller's snapshot; no task writes ran."""

    def __init__(self) -> None:
        super().__init__('refresh conversation revision changed')


class RefreshConversationUnavailable(ValueError):
    """The transaction rejected a stale target before any task writes."""

    def __init__(self, successor_id: str | None = None) -> None:
        self.successor_id = successor_id
        super().__init__('refresh conversation unavailable')


def task_refs(user: Any, conversation_id: str, transaction: Any) -> list[Any]:
    """Bounded complete conversation membership, including deleted rows; overflow fails closed."""
    query = user.collection('action_items').where(filter=FieldFilter('conversation_id', '==', conversation_id))
    snapshots = list(query.select([]).limit(LIMIT + 1).stream(transaction=transaction))
    if len(snapshots) > LIMIT:
        raise ValueError('refresh task budget exceeded')
    return [snapshot.reference for snapshot in snapshots]


def _membership(uid: str, conversation_id: str, *, rows: bool) -> tuple[dict, dict[str, dict]]:
    """The conversation and its task rows (ids only without ``rows``) in one snapshot."""
    client = get_firestore_client()
    user = client.collection('users').document(uid)

    @firestore.transactional
    def read(transaction):
        conversation = user.collection('conversations').document(conversation_id).get(transaction=transaction)
        refs = task_refs(user, conversation_id, transaction)
        return typed_doc(conversation), {
            ref.id: typed_doc(ref.get(transaction=transaction)) if rows else {} for ref in refs
        }

    return run_transactional(client, read)


def keeps_tasks(uid: str, conversation_id: str, *, earlier_notes_made_any: bool, effects_only: bool) -> bool:
    """Whether a late-words rebuild leaves the conversation's tasks exactly as they are.

    Any task row counts, a hand-added or soft-deleted one too. Rows also settle a retry that stopped after it
    made the tasks. ``earlier_notes_made_any`` was read before the rebuild wrote, so it covers deleted rows.
    Lazy effects alone may still owe the first tasks: there it counts only once effects have run.
    """
    if earlier_notes_made_any and not effects_only:
        return True
    try:
        conversation, rows = _membership(uid, conversation_id, rows=False)
    except ValueError:
        return True  # Over the budget: it has tasks.
    effects_ran = earlier_notes_made_any and conversation.get('demand_enrichment_applied_hash')
    return bool(rows or conversation.get(RECEIPT) or conversation.get(ACTION_ITEMS_EDIT_REVISION) or effects_ran)


def has_unmatched(uid: str, conversation_id: str, items: list[dict]) -> bool:
    """Whether the refresh matcher would add any item: no task, stored or deleted, matches it."""
    conversation, rows = _membership(uid, conversation_id, rows=True)
    # The notes still list tasks whose rows the owner deleted.
    listed = (conversation.get('structured') or {}).get('action_items') or []
    rows.update({f'listed-{index}': task for index, task in enumerate(listed)})
    receipt = conversation.get(RECEIPT) or {}
    return plan(conversation_id, rows, items, receipt, receipt.get('generation', 0))[3]['added_new'] > 0


def are_new(uid: str, conversation_id: str, items: list[dict]) -> list[bool]:
    """For each item, whether no task the conversation has or had says the same."""
    conversation, rows = _membership(uid, conversation_id, rows=True)
    receipt = conversation.get(RECEIPT) or {}
    generation = receipt.get('generation', 0)
    return [plan(conversation_id, rows, [item], receipt, generation)[3]['added_new'] > 0 for item in items]


def reconcile(
    uid: str,
    conversation_id: str,
    items: list[dict],
    *,
    expected_revision: int | None,
    any_revision: bool = False,
    donor_id: str | None = None,
    firestore_client: Any = None,
) -> dict | None:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    conversation_ref = user.collection('conversations').document(conversation_id)

    def write(space_tx):
        transaction = space_tx.transaction
        tasks = space_tx.action_items
        conversation = typed_doc(conversation_ref.get(transaction=transaction))
        if (
            not conversation
            or conversation.get('deleted')
            or conversation_tombstoned(transaction, client, uid, conversation_id)
        ):
            successor = conversation.get('sync_merged_into') if conversation else None
            raise RefreshConversationUnavailable(successor if isinstance(successor, str) and successor else None)
        checks_revision = donor_id is None and not any_revision
        if checks_revision and conversation.get('sync_content_revision') != expected_revision:
            raise RefreshRevisionChanged()
        control = typed_doc(user.collection('task_intelligence_control').document('state').get(transaction=transaction))
        generation = int(control.get('account_generation', 0))
        if conversation.get(RECEIPT) and conversation[RECEIPT].get('generation') != generation:
            raise ValueError('refresh receipt generation changed')
        refs = task_refs(user, conversation_id, transaction)
        rows = {ref.id: typed_doc(ref.get(transaction=transaction)) for ref in refs}
        donor_rows, donor_receipt = None, None
        if donor_id is not None:
            donor = typed_doc(user.collection('conversations').document(donor_id).get(transaction=transaction))
            smart_target = (donor.get('smart_merge') or {}).get('survivor_id')
            sync_target = donor.get('sync_merged_into')
            # Sync ancestry is persisted atomically with the redirect. It also
            # owns transitive sources whose immediate redirect is an older donor.
            owns_source = smart_target == conversation_id or (
                sync_target and donor_id in conversation.get('sync_merged_from', [])
            )
            if not donor.get('deleted') or not owns_source:
                raise ValueError('refresh donor is not an absorbed source')
            donor_refs = task_refs(user, donor_id, transaction)
            donor_rows = {ref.id: typed_doc(ref.get(transaction=transaction)) for ref in donor_refs}
            donor_receipt = donor.get(RECEIPT) or {}
            if donor_receipt and donor_receipt.get('generation') != generation:
                raise ValueError('refresh donor generation changed')
        elif not rows and not conversation.get(RECEIPT):
            return None  # First processing: original writer and delivery order, unchanged.
        all_rows = {**rows, **(donor_rows or {})}
        if not all_rows and not conversation.get(RECEIPT) and not donor_receipt:
            return None  # Empty donor cleanup must not change first-processing behavior.
        if any(row.get('account_generation', 0) != generation for row in all_rows.values()):
            raise ValueError('refresh account generation changed')
        receipt, creates, updates, counts = plan(
            conversation_id,
            rows,
            items,
            conversation.get(RECEIPT) or {},
            generation,
            donor_rows=donor_rows,
            donor_receipt=donor_receipt,
        )
        # Deterministic IDs must never overwrite an occupied document (including a tombstone).
        for task_id in creates:
            if user.collection('action_items').document(task_id).get(transaction=transaction).exists:
                raise ValueError('refresh task identity collision')
        for task_id, item in creates.items():
            tasks.stage_write('create', task_id, _prepare_action_item_for_write(item))
        for task_id, patch in updates.items():
            tasks.stage_write('update', task_id, patch)
        transaction.update(conversation_ref, {RECEIPT: receipt})
        pending = [task_id for task_id, row in rows.items() if row.get('refresh_delivery') == 'pending']
        return {'counts': counts, 'pending': [*pending, *creates]}

    result = FirestoreSpaceStore(uid, firestore_client=client).run(write)
    if result is not None:
        bump_action_items_list_version(uid)
    return result


def claim_delivery(uid: str, conversation_id: str, task_ids: list[str], *, firestore_client: Any = None) -> list[dict]:
    """At most one submission per new ID; ambiguous external delivery is never blindly retried.

    A crash after claim can leave an undelivered task. Exactly-once provider creation
    requires provider idempotency/reconciliation, outside this preservation change.
    """
    if not task_ids:
        return []
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)

    @firestore.transactional
    def claim(transaction):
        conversation = typed_doc(
            user.collection('conversations').document(conversation_id).get(transaction=transaction)
        )
        control = typed_doc(user.collection('task_intelligence_control').document('state').get(transaction=transaction))
        refs = [user.collection('action_items').document(task_id) for task_id in dict.fromkeys(task_ids)]
        rows = [(ref, typed_doc(ref.get(transaction=transaction))) for ref in refs]
        result = []
        if not conversation or conversation.get('deleted'):
            return result
        for ref, row in rows:
            if (
                row.get('conversation_id') != conversation_id
                or row.get('refresh_delivery') != 'pending'
                or row.get('account_generation', 0) != control.get('account_generation', 0)
            ):
                continue
            transaction.update(ref, {'refresh_delivery': 'claimed'})
            if (
                row.get('deleted')
                or row.get('completed')
                or row.get('exported')
                or row.get('apple_reminder_id')
                or row.get('sync_requested')
            ):
                continue
            result.append(dict(row, id=ref.id))
        return result

    with fenced_action_item_commit(uid):
        return run_transactional(client, claim)


def pending_rows(uid: str, conversation_id: str, task_ids: list[str], *, firestore_client: Any = None) -> list[dict]:
    """Current payloads for derived vectors; delivery subsequently rechecks authoritative rows."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    collection = client.collection('users').document(uid).collection('action_items')
    rows = []
    for task_id in task_ids:
        row = typed_doc(collection.document(task_id).get())
        if row.get('conversation_id') == conversation_id and not row.get('deleted'):
            rows.append(dict(row, id=task_id))
    return rows


def _nobody_touched(snapshot: Any, row: dict) -> bool:
    """The notes wrote this task, and nothing was written to it since.

    Its own ``created_at`` and ``updated_at`` cannot tell: the notes stamp the first before the writer stamps the
    second. An export writes to it too, so an exported one counts as touched. A delivery claim is the only later
    write that leaves ``updated_at`` alone.
    """
    if row.get('source') != 'conversation' or row.get('candidate_id'):
        return False
    updated_at = row.get('updated_at')
    if row.get('refresh_delivery') and isinstance(updated_at, datetime):
        return updated_at <= snapshot.create_time
    return snapshot.create_time == snapshot.update_time


def undo_merge(
    uid: str, conversation_id: str, *, from_deleted: Callable[[dict], bool | None], firestore_client: Any = None
) -> list[dict]:
    """Hide the tasks a merge wrote before it rolled back, and return them for deletion. Safe to repeat until then.

    One that its owner added, accepted or touched stays, as a task without a conversation. ``from_deleted`` tells
    whether a task comes from words of a source deleted meanwhile: that goes, touched or not, as when that
    conversation is deleted. None if it cannot tell: that stays, and is counted.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    tasks = client.collection('users').document(uid).collection('action_items')
    query = tasks.where(filter=FieldFilter('conversation_id', '==', conversation_id))
    going: list[dict] = []
    for ref in [snapshot.reference for snapshot in query.select([]).stream()]:

        def settle(space_tx):
            snapshot = ref.get(transaction=space_tx.transaction)
            row = typed_doc(snapshot)
            if row.get('conversation_id') != conversation_id:
                return None, None
            if row.get('deleted'):
                return None, row
            goes = _nobody_touched(snapshot, row) or from_deleted(row)
            patch = {'deleted': True} if goes else {'conversation_id': None}
            space_tx.action_items.stage_write('update', ref.id, patch)
            return ('deleted', row) if goes else ('kept_unknown' if goes is None else 'kept', None)

        outcome, row = FirestoreSpaceStore(uid, firestore_client=client).run(settle)
        if outcome:
            UNDONE.labels(outcome).inc()
        if row:
            going.append(dict(row, id=ref.id))
    bump_action_items_list_version(uid)
    return going


def carry_touched(
    uid: str, source_id: str, target_id: str, *, firestore_client: Any = None
) -> tuple[list[dict], list[dict]]:
    """Move the tasks its owner made their own from a merged source to the merged conversation. Safe to repeat.

    The rest came from the source's notes alone and go with it. A task its owner removed moves too: the merged
    notes must not write it again. Returns the moved tasks, and the merged notes' own copies of them, now hidden.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    tasks = user.collection('action_items')
    source_ref, target_ref = (user.collection('conversations').document(cid) for cid in (source_id, target_id))

    def of(conversation_id: str, transaction: Any) -> dict[str, tuple[Any, dict]]:
        query = tasks.where(filter=FieldFilter('conversation_id', '==', conversation_id))
        return {snapshot.id: (snapshot, typed_doc(snapshot)) for snapshot in query.stream(transaction=transaction)}

    def with_ids(rows: dict[str, dict]) -> list[dict]:
        return [dict(row, id=task_id) for task_id, row in rows.items()]

    def write(space_tx):
        transaction = space_tx.transaction
        source, target = (typed_doc(ref.get(transaction=transaction)) for ref in (source_ref, target_ref))
        if not target or target.get('deleted') or conversation_tombstoned(transaction, client, uid, target_id):
            return {}, {}, 0  # Deleting the merged conversation takes its tasks, these too.
        control = typed_doc(user.collection('task_intelligence_control').document('state').get(transaction=transaction))
        generation = int(control.get('account_generation', 0))
        old, new = of(source_id, transaction), of(target_id, transaction)
        rows = {task_id: row for task_id, (_, row) in old.items()}
        moved = {task_id: row for task_id, (snapshot, row) in old.items() if not _nobody_touched(snapshot, row)}
        own = {task_id: row for task_id, (snapshot, row) in new.items() if _nobody_touched(snapshot, row)}
        listed = [task.get('description') for task in (source.get('structured') or {}).get('action_items') or []]
        receipt: dict[str, Any] = target.get(RECEIPT) or {'generation': generation}
        keys = kept_wordings(rows, moved, listed, source.get(RECEIPT) or {})
        if not moved and not keys:
            return {}, {}, 0
        ledger = {identity: list(ids) for identity, ids in (receipt.get('keys') or {}).items()}
        for identity, ids in keys.items():
            ledger[identity] = list(dict.fromkeys([*ids, *ledger.get(identity, [])]))
        copies = {task_id: row for task_id, row in own.items() if repeats(row, keys, moved)}
        for task_id, row in moved.items():
            patch = {'conversation_id': target_id, 'account_generation': generation}
            if row.get('refresh_delivery') == 'pending':
                patch['refresh_delivery'] = 'transferred'  # As in ``plan``: a moved task is never a new one.
            space_tx.action_items.stage_write('update', task_id, patch)
        for task_id in copies:
            space_tx.action_items.stage_write('update', task_id, {'deleted': True})
        transaction.update(target_ref, {RECEIPT: {**receipt, 'keys': ledger}})
        unwritten = [task_id for task_id in moved if old[task_id][0].create_time == old[task_id][0].update_time]
        return moved, copies, sum(moved[task_id].get('source') in (None, 'legacy') for task_id in unwritten)

    moved, copies, unknown = FirestoreSpaceStore(uid, firestore_client=client).run(write)
    CARRIED.labels('kept_unknown').inc(unknown)
    CARRIED.labels('kept').inc(len(moved) - unknown)
    CARRIED.labels('copy_hidden').inc(len(copies))
    if moved or copies:
        bump_action_items_list_version(uid)
    return with_ids(moved), with_ids(copies)
