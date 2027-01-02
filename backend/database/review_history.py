"""Conversation-owned Review receipts. Ownership is encrypted, so page by document name."""

import logging
import time
from contextlib import ExitStack
from datetime import datetime, timezone

from google.api_core.exceptions import Aborted, FailedPrecondition, NotFound
from google.cloud import firestore

from database._client import transactional
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.go_conversation_purge import ERASED_WITH, MAX_MERGE_HOPS, UNLISTED
from database import legal_holds, review_history_budget, review_store, rpc_deadline
from database.conversation_markers import valid_marker_id
from database.conversation_sources import names_a_document

logger = logging.getLogger(__name__)


def conversation_owner(uid: str, raw: dict) -> str | None:
    """Return a single current owner, None for undecided, or '' outside conversation history."""
    try:
        row = review_store.require_doc(uid, raw)
        if 'item' in row:
            return review_store.question_owner(
                row['item'], row.get('source') or {}, pending=row.get('status') == 'pending'
            )
        edits = row.get('edits') or []
        owners = {edit['document_id'] for edit in edits if edit['collection'] == 'conversations'}
        if 'transcript_overlay' in row:
            # transfer rewrites these anchors and refs together. overlay_merged_from is provenance only.
            receipt = row['transcript_overlay']
            owners.add(receipt['conversation_id'])
            owners.update(c['conversation_id'] for c in receipt['corrections'] if 'conversation_id' in c)
        elif not owners:
            if 'memory_edit' in row or (row.get('change') or {}).get('context') is not None:
                return None
            return ''
        if 'memory_edit' in row or any(edit['collection'] != 'conversations' for edit in edits):
            return None
        owners.update(ref['id'] for ref in row['change']['refs'] if ref['type'] == 'conversation')
        if context_owner := (row['change'].get('context') or {}).get('conversation_id'):
            owners.add(context_owner)
        owner = owners.pop() if len(owners) == 1 else None
        return owner if valid_marker_id(owner) else None
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


COLLECTIONS = ('review_changes', 'review_answers', 'review_proposals')
PAGE_SIZE = 16
REQUEST_PAGES = 8
REQUEST_SECONDS = 0.5
RUNNER_PAGES = 512
RUNNER_SECONDS = 4.0


class ContinueHistory(Exception):
    """The next pass starts after the last complete page."""


def _page_owners(client, user, owners, keys, remaining, take):
    """A source claim proves that the delete checked the redirects and all living listings.

    The merge list alone never supplies an owner. Check for a live row even when a marker exists.
    Batch point reads and restrict them to the current page.
    """
    claimed, undecided = set(), set()
    pending = {key: key for key in keys}
    for _ in range(MAX_MERGE_HOPS):
        if not pending:
            break
        refs = [
            user.collection(name).document(key)
            for name in ('conversations', 'deleted_conversations')
            for key in set(pending.values())
        ]
        take(len(refs))
        snapshots = client.get_all(
            refs,
            field_paths=['deleted', 'sync_merged_into', 'kept_by_merge', ERASED_WITH, UNLISTED],
            timeout=remaining(),
            retry=FIRESTORE_NO_RETRY,
        )
        found = {(snap.reference.parent.id, snap.id): snap.to_dict() for snap in snapshots}
        following = {}
        for original, key in pending.items():
            row = found[('conversations', key)]
            if row is not None and row.get('deleted') is not True:
                continue
            mark = found[('deleted_conversations', key)] or {}
            redirects = [ref.get('sync_merged_into') for ref in (row or {}, mark) if ref.get('sync_merged_into')]
            if any(not valid_marker_id(target) for target in redirects):
                undecided.add(original)
                continue
            targets = set(redirects)
            if mark.get(ERASED_WITH) not in owners or mark.get(UNLISTED) is not True:
                if not mark or targets or mark.get('kept_by_merge'):
                    undecided.add(original)
                continue
            if not targets and not mark.get('kept_by_merge'):
                claimed.add(original)
            elif len(targets) == 1 and valid_marker_id(target := targets.pop()) and names_a_document(target):
                if target in owners:
                    claimed.add(original)
                else:
                    following[original] = target
            else:
                undecided.add(original)
        pending = following
    return claimed, undecided.union(pending)


@transactional
def _clear_page(transaction, client, uid, pending, job, transfers):
    kind = 'explicit_memory_deletion'
    token = legal_holds.current_destructive_operation_token(uid, kind=kind)
    legal_holds.assert_destructive_operation_transaction(transaction, client, uid=uid, kind=kind, token=token)
    if transfers and job is not None:
        # Keep provenance with the job through reply loss and page boundaries. It can only defer a question.
        transaction.update(job, {'review_history_transfers': firestore.ArrayUnion(sorted(transfers))})
    for snap in pending:
        transaction.delete(snap.reference, option=client.write_option(last_update_time=snap.update_time))


def clear(uid: str, owners: set[str], *, cursor=None, runner=False, replay=False, job=None, transfers=()) -> int:
    """Advance only past committed pages. Re-read and classify a contended page once."""
    client = review_store.client()
    user = review_store.user(uid)
    progress = cursor if cursor is not None else {}
    if progress.get('resume_at') and progress['resume_at'] > datetime.now(timezone.utc):
        raise ContinueHistory
    progress.pop('resume_at', None)
    budget = review_history_budget.Allowance(client)
    deadline = time.monotonic() + (RUNNER_SECONDS if runner else REQUEST_SECONDS)
    pages = RUNNER_PAGES if runner else REQUEST_PAGES
    cleared = 0
    if not progress.get('collection') and not progress.get('after'):
        progress.pop('undecided', None)
    undecided = progress.get('undecided', 0)

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise ContinueHistory
        return seconds

    def take(reads):
        remaining()
        try:
            budget.take(reads)
        except review_history_budget.ReservationBusy:
            raise ContinueHistory from None
        except review_history_budget.Exhausted as limit:
            progress['resume_at'] = limit.tomorrow
            logger.warning('event=review_history_cleanup outcome=daily_limit')
            raise ContinueHistory from None

    def report():
        if undecided:
            logger.warning('event=review_history_cleanup undecided=%d', undecided)

    with rpc_deadline.rpc_deadline(deadline, allow_rollback_grace=False), ExitStack() as stack:
        stack.callback(report)
        # Only a source claim can extend this delete to another anchor. Probe once, including merge redirects.
        take(1)
        marks = user.collection('deleted_conversations')
        probe = marks.where(filter=firestore.FieldFilter(ERASED_WITH, '==', next(iter(owners)))).select([]).limit(1)
        has_claims = bool(list(probe.stream(timeout=remaining(), retry=FIRESTORE_NO_RETRY)))
        transferred = set(transfers)
        for name in COLLECTIONS[progress.get('collection', 0) :]:
            collection = user.collection(name)
            query = collection.order_by('__name__')
            if after := progress.get('after'):
                query = query.start_after({'__name__': collection.document(after)})
            conflict = False
            while True:
                if not pages:
                    raise ContinueHistory
                pages -= 1
                take(PAGE_SIZE)
                page = list(query.limit(PAGE_SIZE).stream(timeout=remaining(), retry=FIRESTORE_NO_RETRY))
                rows = [(snap, conversation_owner(uid, snap.to_dict() or {})) for snap in page]
                keys = {key for _, key in rows if key and key not in owners and names_a_document(key)}
                moved = set()
                if has_claims:
                    claimed, uncertain = _page_owners(client, user, owners, keys, remaining, take)
                else:
                    for snap, key in rows:
                        source = (snap.to_dict() or {}).get('overlay_merged_from')
                        if key in owners and valid_marker_id(source) and source not in transferred:
                            moved.add(source)
                    claimed, uncertain = set(), keys & transferred
                pending = [snap for snap, key in rows if key in owners or key in claimed]
                if pending:
                    remaining()
                    if replay:
                        raise ContinueHistory
                    if not legal_holds.destructive_gate_active(uid, kind='explicit_memory_deletion'):
                        stack.enter_context(legal_holds.bounded_destructive_unit(uid, firestore_client=client))
                    take(2)
                    try:
                        _clear_page(client.transaction(max_attempts=1), client, uid, pending, job, moved)
                    except (FailedPrecondition, NotFound, Aborted):
                        if conflict:
                            raise ContinueHistory from None
                        conflict = True
                        continue
                    transferred.update(moved)
                    cleared += len(pending)
                undecided += sum(
                    key is None or key in uncertain or bool(key and not names_a_document(key)) for _, key in rows
                )
                if undecided:
                    progress['undecided'] = undecided
                conflict = False
                if len(page) < PAGE_SIZE:
                    progress.update(collection=COLLECTIONS.index(name) + 1, after=None)
                    break
                progress.update(collection=COLLECTIONS.index(name), after=page[-1].id)
                query = query.start_after(page[-1])
    # Unknown ownership preserves the row. Only an interrupted scan needs another pass.
    return cleared
