"""Conversation-owned Review receipts. Ownership is encrypted, so page by document name."""

import logging
import time
from contextlib import ExitStack

from google.api_core.exceptions import Aborted, FailedPrecondition, NotFound

from database.firestore_retry import FIRESTORE_NO_RETRY
from database.go_conversation_purge import ERASED_WITH, MAX_MERGE_HOPS, UNLISTED
from database import legal_holds, review_store, rpc_deadline
from database.conversation_markers import valid_marker_id
from database.conversation_sources import names_a_document

logger = logging.getLogger(__name__)


def _memory_owner(row):
    """Only a completed edit with a single, explicit conversation behind its context."""
    edit, before = row.get('memory_edit') or {}, row.get('before') or {}
    if (
        row.get('phase') != 'applied'
        or not edit.get('memory_id')
        or edit.get('duplicate_memory_id')
        or row.get('edits')
        or row.get('memory_hygiene')
        or not isinstance(before, dict)
        or before.get('memory_id') != edit['memory_id']
        or not before.get('evidence')
    ):
        return None
    owners = set()
    for evidence in before['evidence']:
        if evidence.get('source_type', 'conversation') != 'conversation':
            return None
        cid = evidence.get('conversation_id')
        if not cid and evidence.get('source_type') == 'conversation':
            cid = evidence.get('source_id')
        if not valid_marker_id(cid) or evidence.get('source_id') not in (None, cid):
            return None
        if evidence.get('artifact_refs') or evidence.get('quote_refs'):
            return None
        owners.add(cid)
    for ref in row['change'].get('refs', []):
        if ref['type'] != 'conversation':
            return None
        owners.add(ref['id'])
    if before.get('provenance') or before.get('source_conversation_id') or before.get('source_id'):
        return None
    if cid := row['change']['context'].get('conversation_id'):
        owners.add(cid)
    owners.update(before.get('source_ids') or [])
    return owners.pop() if len(owners) == 1 else None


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
            if (row.get('change') or {}).get('context') is not None:
                return _memory_owner(row)
            return ''
        if any(edit['collection'] != 'conversations' for edit in edits):
            return None
        owners.update(ref['id'] for ref in row['change']['refs'] if ref['type'] == 'conversation')
        owner = owners.pop() if len(owners) == 1 else None
        return owner if valid_marker_id(owner) else None
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


COLLECTIONS = ('review_changes', 'review_answers', 'review_proposals')
PAGE_SIZE = 16
REQUEST_PAGES = 8
REQUEST_SECONDS = 0.5
RUNNER_PAGES = 512
RUNNER_SECONDS = 45.0


class ContinueHistory(Exception):
    """The next pass starts after the last complete page."""


def _page_owners(client, user, owners, keys, remaining):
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


def clear(uid: str, owners: set[str], *, cursor=None, runner=False) -> int:
    """Advance only past committed pages. Re-read and classify a contended page once."""
    client = review_store.client()
    user = review_store.user(uid)
    progress = cursor if cursor is not None else {}
    deadline = time.monotonic() + (RUNNER_SECONDS if runner else REQUEST_SECONDS)
    pages = RUNNER_PAGES if runner else REQUEST_PAGES
    cleared = undecided = 0

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise ContinueHistory
        return seconds

    def report():
        if undecided:
            logger.warning('event=review_history_cleanup undecided=%d', undecided)

    with ExitStack() as stack, rpc_deadline.rpc_deadline(deadline, allow_rollback_grace=False):
        stack.callback(report)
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
                page = list(query.limit(PAGE_SIZE).stream(timeout=remaining(), retry=FIRESTORE_NO_RETRY))
                rows = [(snap, conversation_owner(uid, snap.to_dict() or {})) for snap in page]
                keys = {key for _, key in rows if key and key not in owners and names_a_document(key)}
                claimed, uncertain = _page_owners(client, user, owners, keys, remaining)
                pending = [snap for snap, key in rows if key in owners or key in claimed]
                if pending:
                    remaining()
                    if not legal_holds.destructive_gate_active(uid, kind='explicit_memory_deletion'):
                        stack.enter_context(
                            legal_holds.destructive_operation_gate(uid, firestore_client=client, max_attempts=1)
                        )
                    legal_holds.assert_destructive_gate_still_ours(
                        uid, 'explicit_memory_deletion', firestore_client=client
                    )
                    batch = client.batch()
                    for snap in pending:
                        batch.delete(snap.reference, option=client.write_option(last_update_time=snap.update_time))
                    try:
                        batch.commit(timeout=remaining(), retry=None)
                    except (FailedPrecondition, NotFound, Aborted):
                        if conflict:
                            raise ContinueHistory from None
                        conflict = True
                        continue
                    cleared += len(pending)
                undecided += sum(
                    key is None or key in uncertain or bool(key and not names_a_document(key)) for _, key in rows
                )
                conflict = False
                if len(page) < PAGE_SIZE:
                    progress.update(collection=COLLECTIONS.index(name) + 1, after=None)
                    break
                progress.update(collection=COLLECTIONS.index(name), after=page[-1].id)
                query = query.start_after(page[-1])
    return cleared
