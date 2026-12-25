"""Day summaries owed a rebuild because their owner deleted a conversation they name.

``arm`` writes one row in the commit that first records the owner's deletion, so a repeated delete, a merge or a
repair never writes one, and a deletion accepted before this shipped has none. The purge reconciler dispatches
the row like a batch purge, ``DEBOUNCE`` later. One run takes every row its owner has, so several deletions in a
row cost one rebuild per summary. ``utils.other.daily_summary_rebuild`` does the work and holds the rules.

The rows hold a plain uid and conversation ids, never text. A row's id is random, because the task and its logs
carry it.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping
from uuid import uuid4

from google.cloud import firestore

from config.refactor_modes import default_on
from database import rpc_deadline
from database._client import get_firestore_client, run_transactional
from database.conversation_batch_purge_jobs import TOMBSTONES, begin_run, lease_held
from database.conversation_sources import summary_conversation_ids
from database.daily_summaries import DAILY_SUMMARIES_COLLECTION, is_hidden_daily_summary
from models.pre_pairing_quarantine import QUARANTINE_FIELD

COLLECTION = 'daily_summary_rebuild_jobs'
SWITCH_ENV = 'DAILY_SUMMARY_REBUILD_AFTER_DELETION_ENABLED'
# Set on a tombstone by the owner's own delete requests only.
OWNER_DELETED_FIELD = 'deleted_by_owner'
# Also outlasts a summary that was being generated from the conversation when it was deleted.
DEBOUNCE = timedelta(minutes=10)
# One try of one summary: a 60 s model call, its fallback call and the reads around them.
LEASE = timedelta(minutes=10)
MAX_MEMBERS = 400  # rows of one owner in one run; they end in one transaction
_SCANNED_FIELDS = (
    'date',
    'created_at',
    'status',
    'hidden',
    QUARANTINE_FIELD,
    'home_hidden_reason',
    'carry_conversation_ids',
    'conversation_refs',
    'highlights',
    'action_items',
    'unresolved_questions',
    'decisions_made',
    'knowledge_nuggets',
    'locations',
)


class RunSuperseded(Exception):
    """Another run owns the row now."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def enabled() -> bool:
    return default_on(SWITCH_ENV)


def owner_rows(client: Any, uid: str) -> list[Any]:
    """The owner's rows, in id order (single-field ``uid`` index)."""
    query = client.collection(COLLECTION).where(filter=firestore.FieldFilter('uid', '==', uid))
    return list(query.limit(MAX_MEMBERS - 1).stream())


def summary_rows(client: Any, uid: str) -> list[Any]:
    """All of the owner's day summaries without their prose. Reads each once; no index."""
    summaries = client.collection('users').document(uid).collection(DAILY_SUMMARIES_COLLECTION)
    return list(summaries.select(_SCANNED_FIELDS).stream())


def arm(
    writer: Any, client: Any, uid: str, conversation_id: str, row: Mapping[str, Any], tombstone: Mapping[str, Any]
) -> None:
    """Owe the rebuild, in the transaction that creates ``tombstone`` for the conversation ``row``. Reads nothing."""
    if tombstone.get(OWNER_DELETED_FIELD) is not True or not enabled():
        return
    now = _now()
    sources = [cid for cid in row.get('sync_merged_from') or [] if isinstance(cid, str) and cid and '/' not in cid]
    writer.set(
        client.collection(COLLECTION).document(uuid4().hex),
        {
            'uid': uid,
            'conversation_id': conversation_id,
            'source_ids': [cid for cid in dict.fromkeys(sources) if cid != conversation_id],
            'armed_at': now,
            'due_at': now + DEBOUNCE,
        },
    )


@dataclass
class OwnerRun:
    """One run's hold on every row its owner has."""

    client: Any
    uid: str
    lead: Any
    generation: int
    token: str
    members: dict[str, dict[str, Any]]
    # Per summary: started tries and when the next may start. Kept on the first member, which outlives the run.
    tries: dict[str, dict[str, Any]] = field(default_factory=dict)

    def _row(self, job: str) -> Any:
        return self.client.collection(COLLECTION).document(job)

    @property
    def _ledger(self) -> Any:
        return self._row(min(self.members))

    def _owned(self, transaction: Any) -> None:
        row = self.lead.get(transaction=transaction).to_dict() or {}
        if row.get('run_token') != self.token or int(row.get('generation') or 0) != self.generation:
            raise RunSuperseded()

    def start_try(self, summary_id: str, retry_after: timedelta) -> int:
        """Count a try before it spends anything, so that a dying worker cannot retry for ever. Renews the lease."""
        now = _now()
        count = int((self.tries.get(summary_id) or {}).get('count') or 0) + 1
        self.tries[summary_id] = {'count': count, 'after': now + retry_after}

        @firestore.transactional
        def commit(transaction: Any) -> None:
            self._owned(transaction)
            transaction.update(self._ledger, {'tries': self.tries})
            transaction.update(self.lead, {'lease_until': now + LEASE, 'due_at': now + LEASE})

        run_transactional(self.client, commit)
        return count

    def give_back_try(self, summary_id: str) -> None:
        """The try ended for a reason that says nothing about the summary. ``finish`` stores it."""
        entry = self.tries.pop(summary_id, None)
        if entry and entry['count'] > 1:
            self.tries[summary_id] = {**entry, 'count': entry['count'] - 1}

    def finish(self, retry_in: timedelta | None = None) -> None:
        """End every row, or make them all due again in ``retry_in``."""

        @firestore.transactional
        def commit(transaction: Any) -> None:
            self._owned(transaction)
            for job in self.members:
                if retry_in is None:
                    transaction.delete(self._row(job))
                    continue
                tries = self.tries if job == self._ledger.id else {}
                change: dict[str, Any] = {'due_at': _now() + retry_in, 'tries': tries}
                if job == self.lead.id:
                    change.update(run_token=None, lease_generation=None, lease_until=None, attempts=0)
                transaction.update(self._row(job), change)

        run_transactional(self.client, commit)

    def armed_at(self) -> datetime:
        return min(row['armed_at'] for row in self.members.values())

    def removed_ids(self) -> tuple[set[str], set[str]]:
        """``(deleted, merged)``: what the owner deleted, and what sync had merged into it.

        A row whose tombstone is gone, or was not the owner's, proves nothing and adds nothing.
        """
        tombstones = self.client.collection('users').document(self.uid).collection(TOMBSTONES)
        refs = {row['conversation_id']: tombstones.document(row['conversation_id']) for row in self.members.values()}
        found = self.client.get_all(list(refs.values()), field_paths=[OWNER_DELETED_FIELD])
        deleted = {item.id for item in found if item.exists and (item.to_dict() or {}).get(OWNER_DELETED_FIELD) is True}
        rows = [row for row in self.members.values() if row['conversation_id'] in deleted]
        return deleted, {cid for row in rows for cid in row.get('source_ids') or []} - deleted

    def _summaries(self) -> Any:
        return self.client.collection('users').document(self.uid).collection(DAILY_SUMMARIES_COLLECTION)

    def summaries(self) -> list[dict[str, Any]]:
        """Every summary an owner can see or that a deletion hides, newest first, without its prose."""
        rows = [{**(item.to_dict() or {}), 'id': item.id} for item in summary_rows(self.client, self.uid)]
        return sorted(
            (row for row in rows if not is_hidden_daily_summary(row)),
            key=lambda row: (str(row.get('date')), row['id']),
            reverse=True,
        )

    def summary(self, summary_id: str) -> dict[str, Any] | None:
        return self._summaries().document(summary_id).get().to_dict()

    def settle(
        self, summary_id: str, removed: set[str], record: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    ) -> str:
        """Erase the summary, or replace it with ``record(stored row)``. The caller holds the erase gate.

        ``gone``: it no longer names a removed conversation, so it is left alone. ``stale``: the new one names a
        conversation deleted since it was generated. Neither writes.
        """
        ref = self._summaries().document(summary_id)

        @firestore.transactional
        def commit(transaction: Any) -> str:
            current = ref.get(transaction=transaction).to_dict() or {}
            if is_hidden_daily_summary(current) or not names(current, removed):
                return 'gone'
            if record is None:
                transaction.delete(ref)
                return 'erased'
            replacement = record(current)
            tombstones = self.client.collection('users').document(self.uid).collection(TOMBSTONES)
            refs = [tombstones.document(cid) for cid in summary_conversation_ids(replacement)]
            if refs and any(
                item.exists
                for item in self.client.get_all(refs, field_paths=['conversation_id'], transaction=transaction)
            ):
                return 'stale'
            transaction.set(ref, replacement)
            return 'rebuilt'

        return run_transactional(self.client, commit)

    def drop_carried(self, summary_id: str, removed: set[str]) -> None:
        """Remove the ids from ``carry_conversation_ids``. The caller holds the erase gate."""
        ref = self._summaries().document(summary_id)

        @firestore.transactional
        def commit(transaction: Any) -> None:
            carried = (ref.get(transaction=transaction).to_dict() or {}).get('carry_conversation_ids') or []
            kept = [cid for cid in carried if cid not in removed]
            if len(kept) != len(carried):
                transaction.update(ref, {'carry_conversation_ids': kept})

        run_transactional(self.client, commit)


def names(row: Mapping[str, Any], conversation_ids: Iterable[str]) -> bool:
    return not summary_conversation_ids(row).isdisjoint(conversation_ids)


def claim(job: str, generation: int) -> tuple[str, OwnerRun | None]:
    """Take every row of the owner of ``job``: ``('run', run)``, or why not."""
    client = rpc_deadline.bind_firestore_client(get_firestore_client())
    outcome, row, token = begin_run(job, generation, firestore_client=client, collection=COLLECTION)
    if outcome != 'run' or row is None or token is None:
        return outcome, None
    uid = str(row['uid'])
    members = {item.id: item.to_dict() or {} for item in owner_rows(client, uid)}
    busy = any(lease_held(other) for key, other in members.items() if key != job)
    members = {job: row} if busy else {**members, job: row}
    tries: dict[str, dict[str, Any]] = {}
    for member in members.values():
        for summary_id, entry in (member.get('tries') or {}).items():
            if entry['count'] > (tries.get(summary_id) or {'count': 0})['count']:
                tries[summary_id] = entry
    run = OwnerRun(client, uid, client.collection(COLLECTION).document(job), generation, token, members, tries)
    return ('busy' if busy else 'run'), run
