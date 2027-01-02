"""Rewrite, or preserve on automatic refresh, a conversation's tasks in one commit.

Bounded IDs-only query plus full document reads includes soft deletions, unlike
list APIs. The conversation receipt serializes refreshes and retains identities
of subsequently hard-deleted rows. Source revision and account generation fence
stale work. Any error aborts; callers must not fall through to destructive replace.

A rewrite replaces only tasks known to be untouched. An uncertain history keeps the task.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, TypeVar

from google.api_core.exceptions import InvalidArgument
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter
from prometheus_client import Counter

from database import action_item_refresh_policy as policy
from database.dream_dirty import notify
from database.ports.action_items import ActionItemDraft
from database.space_store import FirestoreSpaceStore
from database.action_item_fence import fenced_action_item_commit
from database._client import get_firestore_client, is_document_size_limit_error, run_transactional
from database.conversation_effect_fence import conversation_tombstoned
from database.conversation_revisions import ensure_timezone_aware, firestore_revision_datetime
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.action_items import typed_doc
from database.action_items import _prepare_action_item_for_write  # pyright: ignore[reportPrivateUsage]
from database.action_items_cache import bump_action_items_list_version
from database.action_item_refresh_policy import (
    LIMIT,
    RECEIPT,
    carry,
    current_receipt,
    key,
    new_id,
    plan,
    rewordings,
)
from database.owner_edit_fields import ACTION_ITEMS_EDIT_REVISION
from utils.observability.fallback import record_fallback

UNDONE = Counter(
    'omi_merge_rollback_tasks_total',
    'Tasks of a merge that rolled back. kept_unknown: its owner touched it, and it does not say whose words it repeats.',
    ['outcome'],
)
CARRIED = Counter(
    'omi_merge_carried_tasks_total',
    'Tasks a manual merge kept because their owner touched them, and the new copies of them that it hid. '
    'kept_unknown: it does not say who wrote it, or when.',
    ['outcome'],
)

WRITE_DELAY = timedelta(minutes=10)  # From the writer's own clock to the stored row.
SUCCESSORS = 16


class RefreshRevisionChanged(ValueError):
    """The conversation's sync content revision moved after the caller's snapshot; no task writes ran."""

    def __init__(self) -> None:
        super().__init__('refresh conversation revision changed')


class RefreshConversationUnavailable(ValueError):
    """The transaction rejected a stale target before any task writes."""

    def __init__(self, successor_id: str | None = None) -> None:
        self.successor_id = successor_id
        super().__init__('refresh conversation unavailable')


class RefreshBudgetExceeded(ValueError):
    """The conversation has more tasks than a refresh reads."""


def task_refs(user: Any, conversation_id: str, transaction: Any) -> list[Any]:
    """Bounded complete conversation membership, including deleted rows; overflow fails closed."""
    query = user.collection('action_items').where(filter=FieldFilter('conversation_id', '==', conversation_id))
    snapshots = list(query.select([]).limit(LIMIT + 1).stream(transaction=transaction))
    if len(snapshots) > LIMIT:
        raise RefreshBudgetExceeded('refresh task budget exceeded')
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
    """For each task of a merge's notes, whether no task the conversation has or had says the same."""
    conversation, rows = _membership(uid, conversation_id, rows=True)
    receipt = conversation.get(RECEIPT) or {}
    generation = receipt.get('generation', 0)
    keys = receipt.get('keys') or {}
    receipt = {**receipt, 'keys': {**keys, **rewordings(rows, items, keys)}}
    # Together: one known task stands for one item only.
    named = [{**item, 'n': n} for n, item in enumerate(items) if key(item.get('description'))]
    creates = plan(conversation_id, rows, named, receipt, generation, merged=True)[1]
    new = {row['n'] for row in creates.values()}
    return [not key(item.get('description')) or n in new for n, item in enumerate(items)]


T = TypeVar('T')


def run_with_receipt(run: Callable[[Callable[..., T]], T], write: Callable[..., T]) -> T:
    """Retry a rejected commit once without growing the receipt. Read the current history on both attempts."""
    try:
        return run(write)
    except InvalidArgument as error:
        if not is_document_size_limit_error(error):
            raise
        record_fallback(
            component='conversation_notes',
            from_mode='task_write_with_receipt',
            to_mode='task_write_only',
            reason='other',
            outcome='degraded',
        )
        return run(lambda tx: write(tx, extend_receipt=False))


def reconcile(
    uid: str,
    conversation_id: str,
    items: list[dict],
    *,
    expected_revision: int | None,
    merged: bool = False,
    donor_id: str | None = None,
    firestore_client: Any = None,
) -> dict | None:
    """Add the new ``items`` to the conversation's tasks, or take over a donor's.

    ``merged``: the items are a manual merge's. Its owner brought every task it has so far, and words may have joined it
    since. Its first tasks are written here too: a source can bring one of its own at the same moment.
    """
    if merged:  # One without words must not cost the others.
        items = [item for item in items if key(item.get('description'))]
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    conversation_ref = user.collection('conversations').document(conversation_id)

    def write(space_tx, *, extend_receipt=True):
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
        checks_revision = donor_id is None and not merged
        if checks_revision and conversation.get('sync_content_revision') != expected_revision:
            raise RefreshRevisionChanged()
        control = typed_doc(user.collection('task_intelligence_control').document('state').get(transaction=transaction))
        generation = int(control.get('account_generation', 0))
        # A merge has just brought its tasks along, so they are of this generation, as its new ones are.
        if not merged and conversation.get(RECEIPT) and conversation[RECEIPT].get('generation') != generation:
            raise ValueError('refresh receipt generation changed')
        if donor_id is None and (conversation.get(RECEIPT) or {}).get('full'):
            return {
                'counts': {},
                'pending': [],
                'notes': None,
            }  # Which tasks the person removed is no longer known: add none.
        refs = task_refs(user, conversation_id, transaction)
        snapshots = [ref.get(transaction=transaction) for ref in refs]
        rows = {snap.id: typed_doc(snap) for snap in snapshots}
        deleted_keys = set()
        if donor_id is None and items:
            deletions = (
                user.collection('action_item_deletions')
                .where(filter=FieldFilter('conversation_id', '==', conversation_id))
                .where(filter=FieldFilter('generation', '==', generation))
            )
            side_docs = list(deletions.limit(LIMIT + 1).stream(transaction=transaction))
            if len(side_docs) > LIMIT:
                raise RefreshBudgetExceeded('refresh deletion budget exceeded')
            deleted_keys = {typed_doc(doc)['description_key'] for doc in side_docs}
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
        elif not rows and not deleted_keys and not conversation.get(RECEIPT) and not (merged and items):
            return None  # First processing: original writer and delivery order, unchanged.
        all_rows = {**rows, **(donor_rows or {})}
        if donor_id is not None and not all_rows and not conversation.get(RECEIPT) and not donor_receipt:
            return None  # Empty donor cleanup must not change first-processing behavior.
        stale = {i: {} for i, row in all_rows.items() if row.get('account_generation', 0) != generation}
        if stale and not merged:
            raise ValueError('refresh account generation changed')
        receipt = conversation.get(RECEIPT) or {}
        if merged:
            keys = receipt.get('keys') or {}
            receipt = {**receipt, 'generation': generation, 'keys': {**keys, **rewordings(rows, items, keys)}}
        receipt, creates, updates, counts = plan(
            conversation_id,
            rows,
            items,
            receipt,
            generation,
            deleted_keys=deleted_keys,
            donor_rows=donor_rows,
            donor_receipt=donor_receipt,
            merged=merged,
        )
        updates.update({task_id: {'account_generation': generation} for task_id in stale})
        # Deterministic IDs must never overwrite an occupied document (including a tombstone).
        for task_id in creates:
            if user.collection('action_items').document(task_id).get(transaction=transaction).exists:
                raise ValueError('refresh task identity collision')
        for task_id, item in creates.items():
            if item.get('completed') and not item.get('completed_at'):
                item = {**item, 'completed_at': datetime.now(timezone.utc)}
            tasks.stage_write('create', task_id, _prepare_action_item_for_write(item))
        for task_id, patch in updates.items():
            tasks.stage_write('update', task_id, patch)
        after = {**all_rows, **creates}
        after.update({task_id: {**after[task_id], **patch} for task_id, patch in updates.items() if task_id in after})
        if extend_receipt:
            if donor_id is not None and donor_receipt and donor_receipt.get('removed'):
                transaction.update(
                    user.collection('conversations').document(donor_id), {RECEIPT: firestore.DELETE_FIELD}
                )
            transaction.update(conversation_ref, {RECEIPT: receipt})
        untouched = {
            snap.id
            for snap in snapshots
            if after[snap.id].get('spoken_date_at') and _nobody_touched(snap, after[snap.id]) is True
        }
        if (notes := _followed_notes(conversation, receipt['keys'], after, untouched)) is not None:
            transaction.update(
                conversation_ref, {'structured.action_items': notes, ACTION_ITEMS_EDIT_REVISION: uuid.uuid4().hex}
            )
        pending = [task_id for task_id, row in rows.items() if row.get('refresh_delivery') == 'pending']
        return {
            'counts': counts,
            'pending': [*pending, *creates],
            'notes': notes,
        }

    result = run_with_receipt(FirestoreSpaceStore(uid, firestore_client=client).run, write)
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


def _nobody_touched(snapshot: Any, row: dict) -> bool | None:
    """Whether the notes wrote this task and its owner did nothing to it since. None if it does not tell.

    What an owner does stamps ``updated_at`` with that moment. Machines leave it alone when they claim a delivery,
    move a task between conversations or hide a copy. A notes rewrite stamps both updated_at and notes_written_at.
    A completion taken over from a copy leaves it too, and is the
    owner's. Its ``created_at`` cannot tell: the notes stamp it before the writer stamps ``updated_at``.
    """
    if row.get('source') not in (None, 'legacy', 'conversation') or row.get('candidate_id') or row.get('exported'):
        return False
    updated_at = row.get('updated_at')
    created = firestore_revision_datetime(snapshot.create_time)
    modified = firestore_revision_datetime(snapshot.update_time)
    if created is None or modified is None or not isinstance(updated_at, datetime):
        return None
    updated_at = ensure_timezone_aware(updated_at)
    written_once = created == modified
    if not written_once and updated_at > created and updated_at != row.get('notes_written_at'):
        return False
    if row.get('source') != 'conversation':
        return None
    if created - updated_at > WRITE_DELAY:
        return None  # Copied from another database, which kept the last state and lost the times.
    return written_once or not row.get('completed')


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
            patch = {'deleted': True} if goes else {'conversation_id': None, 'provenance': []}
            space_tx.action_items.stage_write('update', ref.id, patch)
            return ('deleted', row) if goes else ('kept_unknown' if goes is None else 'kept', None)

        outcome, row = FirestoreSpaceStore(uid, firestore_client=client).run(settle)
        if outcome:
            UNDONE.labels(outcome).inc()
        if row:
            going.append(dict(row, id=ref.id))
    bump_action_items_list_version(uid)
    return going


@dataclass(frozen=True)
class Rewrite:
    """What one commit left behind. ``live`` rows are generated and undelivered as far as the store knows."""

    live: list[dict] = field(default_factory=list[dict])
    created: list[str] = field(default_factory=list[str])
    removed: list[dict] = field(default_factory=list[dict])
    kept: int = 0
    notes: list | None = None  # The notes' own task list, when it had to follow the person.


def _followed_notes(
    conversation: dict, ledger: dict[str, list[str]], rows: dict[str, dict], untouched: set[str]
) -> list | None:
    """The notes' task list as the person left the tasks; None when it already says so."""
    lines = (conversation.get('structured') or {}).get('action_items')
    if not isinstance(lines, list) or (followed := policy.follow_person(lines, ledger, rows, untouched)) == lines:
        return None
    return followed


def stage_rewrite(
    space_tx: Any,
    client: Any,
    uid: str,
    snapshot: Any,
    items: list[dict],
    patch: dict | None = None,
    *,
    extend_receipt: bool = True,
) -> Rewrite:
    """Stage the rewrite, its receipt and ``patch`` for the conversation in ``snapshot``.

    The caller has written nothing yet. One query inside the transaction decides what each task is now,
    so it also sees a task finished, typed or moved elsewhere while the notes were being written.
    A conversation deleted or discarded meanwhile gets nothing, also when only its deletion marker says so.
    An unreadable marker aborts the commit, so the old tasks stay. One the person is restoring is still marked
    discarded here, with ``sync_relevance_user_kept``. Tasks and a receipt of an earlier account generation
    are not compared with anything, and those tasks stay.
    """
    tasks, conversation = space_tx.action_items, typed_doc(snapshot)
    discarded = conversation.get('discarded') and not conversation.get('sync_relevance_user_kept')
    if (
        not snapshot.exists
        or conversation.get('deleted')
        or discarded
        or conversation_tombstoned(space_tx.transaction, client, uid, snapshot.id)
    ):
        return Rewrite()
    patch, result = dict(patch or {}), Rewrite()
    if items:
        generation = int(tasks.read_control().get('account_generation', 0))
        collection = client.collection('users').document(uid).collection('action_items')
        query = collection.where(filter=FieldFilter('conversation_id', '==', snapshot.id))
        found = list(query.limit(policy.REWRITE_LIMIT + 1).stream(transaction=space_tx.transaction))
        rows = {row.id: typed_doc(row) for row in found}
        rows = {task_id: row for task_id, row in rows.items() if row.get('account_generation', 0) == generation}
        prior = conversation.get(RECEIPT) or {}
        prior = prior if prior.get('generation') == generation else {}
        if prior.get('full') or len(found) > policy.REWRITE_LIMIT or (rows and len(items) > policy.REWRITE_LIMIT):
            receipt = {'keys': {}, **prior, 'generation': generation, 'full': True}
            result = Rewrite(kept=len(rows))
        else:
            untouched = {
                row.id
                for row in found
                if row.id in rows
                and _nobody_touched(row, rows[row.id]) is True
                and not rows[row.id].get('completed')
                and not rows[row.id].get('deleted')  # A merge's hidden copy must not stand in for the live task.
            }
            ledger, creates, stay, removed = policy.rewrite(rows, untouched, items, prior)
            created = {uuid.uuid4().hex: item for item in creates}
            policy.enroll(ledger, created)
            receipt = policy.remember(prior, generation, ledger)
            tasks.create_batch([ActionItemDraft(data=item) for item in creates], document_ids=list(created))
            for task_id, changes in stay.items():
                if changes:
                    changes.update(dict.fromkeys(('updated_at', 'notes_written_at'), datetime.now(timezone.utc)))
                    tasks.stage_write('update', task_id, changes)
                    rows[task_id].update(changes)
            if not created and not removed and any(stay.values()):
                space_tx.after_commit(lambda: bump_action_items_list_version(uid))
            tasks.delete_documents(removed)
            after = {**{i: row for i, row in rows.items() if i not in removed}, **created}
            if (notes := _followed_notes(conversation, ledger, after, untouched)) is not None:
                patch.update({'structured.action_items': notes, ACTION_ITEMS_EDIT_REVISION: uuid.uuid4().hex})
            result = Rewrite(
                live=[{**after[task_id], 'id': task_id} for task_id in (*sorted(stay), *created)],
                created=list(created),
                removed=[{**rows[task_id], 'id': task_id} for task_id in removed],
                kept=len(rows) - len(stay) - len(removed),
                notes=notes,
            )
        if extend_receipt and receipt != prior and (receipt['keys'] or receipt.get('full')):
            patch[RECEIPT] = receipt
    if patch:
        space_tx.transaction.update(snapshot.reference, patch)
    return result


def replace(uid: str, conversation_id: str, items: list[dict], *, firestore_client: Any = None) -> Rewrite:
    """Replace the conversation's untouched tasks with ``items``. All of it happens, or none."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    def write(space_tx, *, extend_receipt=True):
        fields = [RECEIPT, 'structured.action_items', 'deleted', 'discarded', 'sync_relevance_user_kept']
        snapshot = ref.get(field_paths=fields, transaction=space_tx.transaction)
        return stage_rewrite(space_tx, client, uid, snapshot, items, extend_receipt=extend_receipt)

    store = FirestoreSpaceStore(uid, firestore_client=client)
    result = run_with_receipt(
        lambda body: store.run_with_contention_retry(body, operation_name='action_item_batch_create'), write
    )
    notify(uid, [('action_items', task_id) for task_id in result.created])
    return result


def _survivor(user: Any, conversation_id: str, transaction: Any) -> tuple[Any, dict] | None:
    """The conversation, or the one that absorbed it since. None if its owner deleted it.

    An empty one was merged on by hand: that removes it, and nothing on it says where it went.
    """
    for _ in range(SUCCESSORS):
        ref = user.collection('conversations').document(conversation_id)
        row = typed_doc(ref.get(transaction=transaction))
        marker = user.collection(TOMBSTONES).document(conversation_id).get(transaction=transaction)
        if not row.get('deleted'):
            return None if marker.exists else (ref, row)
        successor = row.get('sync_merged_into')
        if not isinstance(successor, str) or not successor:
            return None
        if marker.exists and not typed_doc(marker).get('sync_merged_into'):
            return None
        conversation_id = successor
    return None


def carry_touched(
    uid: str, source_id: str, target_id: str, *, removing: bool = False, firestore_client: Any = None
) -> tuple[list[dict], list[dict], list[dict]]:
    """Move the tasks its owner made their own from a merged source to the merged conversation. Safe to repeat.

    A task its owner removed moves too: the merged notes must not write it again. Returns the moved tasks, the merged
    notes' own copies of them, now hidden, and the rest, which came from the source's notes alone. With ``removing``
    the rest is deleted in the same step, so that none of it is touched in between.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    tasks = user.collection('action_items')

    def of(conversation_id: str, transaction: Any) -> dict[str, tuple[bool | None, dict]]:
        query = tasks.where(filter=FieldFilter('conversation_id', '==', conversation_id))
        found = {snapshot.id: (snapshot, typed_doc(snapshot)) for snapshot in query.stream(transaction=transaction)}
        return {task_id: (_nobody_touched(snapshot, row), row) for task_id, (snapshot, row) in found.items()}

    def with_ids(rows: dict[str, dict]) -> list[dict]:
        return [dict(row, id=task_id) for task_id, row in rows.items()]

    def write(space_tx, *, extend_receipt=True):
        transaction, stage = space_tx.transaction, space_tx.action_items.stage_write
        source_ref = user.collection('conversations').document(source_id)
        source = typed_doc(source_ref.get(transaction=transaction))
        survivor = _survivor(user, target_id, transaction)
        old = of(source_id, transaction)
        rows = {task_id: row for task_id, (_, row) in old.items()}
        kept = {task_id: row for task_id, (untouched, row) in old.items() if not untouched}
        moved: dict[str, dict] = {}
        copies: dict[str, dict] = {}
        if survivor and not survivor[1]:
            detached = {'conversation_id': None, 'provenance': []}
            moved = {task_id: {**row, **detached} for task_id, row in kept.items()}
            for task_id in moved:
                stage('update', task_id, detached)
        elif survivor:  # Else its owner deleted the merged conversation, and these tasks go with it.
            target_ref, target = survivor
            state = user.collection('task_intelligence_control').document('state').get(transaction=transaction)
            generation = int(typed_doc(state).get('account_generation', 0))
            new = of(target_ref.id, transaction)
            noted = (source.get('structured') or {}).get('action_items') or []
            receipt: dict[str, Any] = target.get(RECEIPT) or {'generation': generation}
            # The one that absorbed it took over its tasks and its receipt, which says only what is gone from here.
            recorded = {} if source.get('sync_merged_into') else source.get(RECEIPT) or {}
            current = current_receipt(rows, recorded)
            if not removing and current != recorded:  # The next look sees fewer tasks.
                transaction.update(source_ref, {RECEIPT: current or firestore.DELETE_FIELD})
            written_in = receipt.get('generation', generation)
            ledger, moved, copies = carry(
                rows,
                kept,
                [task.get('description') for task in noted if isinstance(task, dict)],
                current,
                {task_id: row for task_id, (_, row) in new.items()},
                {task_id: row for task_id, (untouched, row) in new.items() if untouched},
                receipt.get('keys') or {},
                lambda identity, number: new_id(target_id, written_in, identity, number),
            )
            for task_id, row in moved.items():
                patch = {'conversation_id': target_ref.id, 'account_generation': generation}
                if row.get('refresh_delivery') == 'pending':
                    patch['refresh_delivery'] = 'transferred'  # As in ``plan``: a moved task is never a new one.
                if old[task_id][0]:  # It stands for the owner's choice now, not for what some notes say.
                    patch['updated_at'] = datetime.now(timezone.utc)
                stage('update', task_id, patch)
                moved[task_id] = {**row, **patch}
            for task_id in copies:
                stage('update', task_id, {'deleted': True})
            updated = {**receipt, 'keys': ledger} if ledger else dict(receipt)
            if current.get('removed'):
                updated['removed'] = policy.newest({**current['removed'], **(receipt.get('removed') or {})})
            if extend_receipt and updated != receipt:
                transaction.update(target_ref, {RECEIPT: updated})
        rest = {task_id: row for task_id, row in rows.items() if task_id not in moved}
        if removing:
            for task_id in rest:
                stage('delete', task_id)
            if source.get(RECEIPT):  # Else a repeat takes the tasks deleted here for removed by their owner.
                transaction.update(source_ref, {RECEIPT: firestore.DELETE_FIELD})
        return moved, copies, rest, sum(old[task_id][0] is None for task_id in moved)

    store = FirestoreSpaceStore(uid, firestore_client=client)
    moved, copies, rest, unknown = run_with_receipt(store.run, write)
    CARRIED.labels('kept_unknown').inc(unknown)
    CARRIED.labels('kept').inc(len(moved) - unknown)
    CARRIED.labels('copy_hidden').inc(len(copies))
    if moved or copies or removing and rest:
        bump_action_items_list_version(uid)
    return with_ids(moved), with_ids(copies), with_ids(rest)
