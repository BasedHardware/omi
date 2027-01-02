"""Which conversations go along when a conversation that lists them is erased.

A merged conversation lists its sources in ``sync_merged_from``, and erasing it erases them. A source can move on
while that list stays: a merge that stops half way has already pointed it at the next conversation. Its files, its
row and the pointer then belong to that living conversation.

The pointers of a source can also break off: it has no row and no mark, or they lead to nothing. Either way, it stays
while another living conversation lists it. The transaction checks the listings before it marks the source.
"""

import logging
from typing import Any, Iterable, Mapping, Optional

from google.api_core.exceptions import GoogleAPICallError, RetryError
from google.cloud import firestore
from prometheus_client import Counter

from database import _client
from database import conversation_tombstones as tombstones
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.go_conversation_purge import (
    ERASED_WITH,
    GO_SESSION_BINDING,
    UNLISTED,
    UNRESOLVED_SOURCES,
    arm,
    follow_merge,
    merge_end,
    moved_by_its_mark,
)

logger = logging.getLogger(__name__)
BROKEN = ('no_row', 'no_pointer', 'dead_end', 'loop')
SOURCES = Counter(
    'omi_sync_merged_sources_total',
    'Checked sources of an erased conversation that had moved on, or whose pointers broke off, by what became of them',
    ['outcome', 'reason'],
)
SOURCES.labels('kept', 'moved')
SOURCES.labels('kept', 'unreadable_links')
SOURCES.labels('waiting', 'held_merge')
SOURCES.labels('waiting', 'hop_limit')
SOURCES.labels('passed_on', 'hop_limit')
for _outcome in ('erased', 'listed', 'passed_on', 'waiting'):
    for _reason in BROKEN:
        SOURCES.labels(_outcome, _reason)
FIELDS = (
    'claims',
    'deleted',
    'sync_merged_into',
    'sync_merged_from',
    'created_at',
    'started_at',
    'external_data',
    GO_SESSION_BINDING,
)
# Every list on which a conversation can name another whose words it holds.
LISTS = (
    'sync_merged_from',
    UNRESOLVED_SOURCES,
    'v3_recording_ids',
    'external_data.merge_metadata.source_conversation_ids',
    'external_data.merge_metadata.joined_source_ids',
    'external_data.merge_metadata.earlier_source_ids',
)
_LISTING_PAGE = 20
_LISTING_PAGES = 3


NAMES = ('sync_merged_from', UNRESOLVED_SOURCES)


def named_by(row: Mapping[str, Any]) -> list[Any]:
    """The sources a conversation's row names: its own and what earlier merges passed on to it."""
    return [cid for field in NAMES for cid in tombstones.source_list(row.get(field))]


def erased_with(uid: str, conversation_id: str) -> list[str]:
    """The sources that a delete of this conversation has marked. Their list outlives the conversation's row."""
    marks = _client.db.collection('users').document(uid).collection(TOMBSTONES)
    query = marks.where(filter=firestore.FieldFilter(ERASED_WITH, '==', conversation_id)).select(['kept_by_merge'])
    return [mark.id for mark in query.stream() if not (mark.to_dict() or {}).get('kept_by_merge')]


def merged_from(uid: str, conversation_id: str) -> list[str]:
    """What a deleted conversation was merged from, by its deletion record. Empty once the merge's job has expired."""
    from database.conversation_merge_jobs import COLLECTION
    from database.conversation_merge_policy import TARGET_JOB

    client = _client.get_firestore_client()
    job_id = (tombstones.deletion_of(client, uid, conversation_id) or {}).get(TARGET_JOB)
    if not job_id:
        return []
    job = client.collection(COLLECTION).document(job_id).get().to_dict() or {}
    ours = job.get('uid') == uid and job.get('merge_target_id') == conversation_id
    return list(job.get('conversation_ids') or []) if ours else []


def _open_merge(client: Any, uid: str, source: str | list[str], tx: Any, *, cleanup=None, **limits: Any) -> bool:
    """Whether a merge of this source can still move it. A finished merge and one that gave up cannot."""
    from database.conversation_merge_jobs import COLLECTION, KIND

    jobs = (
        client.collection(COLLECTION)
        .where(
            filter=firestore.FieldFilter(
                'conversation_ids', 'array_contains_any' if isinstance(source, list) else 'array_contains', source
            )
        )
        .where(filter=firestore.FieldFilter('uid', '==', uid))
        .where(filter=firestore.FieldFilter('kind', '==', KIND))
    )
    held = jobs.where(filter=firestore.FieldFilter('phase', '==', 'held'))
    if list(held.limit(1).stream(transaction=tx, **limits)):
        raise tombstones.HeldMerge('a merge awaits a decision')
    for status in ('queued', 'leased'):
        at_work = jobs.where(filter=firestore.FieldFilter('status', '==', status))
        limit = 2 if cleanup and status == 'leased' else 1
        if any(
            status != 'leased' or job.id != cleanup for job in at_work.limit(limit).stream(transaction=tx, **limits)
        ):
            return True
    return False


def recording_in_merge(client: Any, uid: str, recording: str, tx: Any, **limits: Any) -> bool:
    """Recording release requires a settled merge even when stale card listings can be ignored."""
    return _open_merge(client, uid, recording, tx, **limits)


def listed_by_a_living(
    client: Any,
    uid: str,
    source: str | list[str],
    besides: str,
    tx: Any = None,
    lists: Any = LISTS,
    *,
    into: str | None = None,
    charge: Any = None,
    cleanup=None,
    former=(),
    released_by=None,
    first_pages=None,
    **limits: Any
) -> bool:
    """Whether a conversation that lives on names this source. Raises while a merge can still change the answer.
    ``limits`` go to each read."""
    if charge:
        charge(3)
    exempt = None
    if cleanup is not None:
        ref = client.collection('users').document(uid).collection('conversations').document(besides)
        parent = ref.get(transaction=tx).to_dict() or {}
        cleanup.check(client, tx, uid, besides, parent)
        if source != besides and source not in named_by(parent):
            raise tombstones.SourcesUndecided('merge source changed')
        exempt, into = cleanup.job_id, cleanup.target
    conversations = client.collection('users').document(uid).collection('conversations')

    def listing(field):
        query = conversations.where(
            filter=firestore.FieldFilter(
                field, 'array_contains_any' if isinstance(source, list) else 'array_contains', source
            )
        )
        return query.select(['deleted', 'sync_merged_into', 'merge_job_id']).limit(_LISTING_PAGE)

    # Only the controlled proof overlaps independent first pages. They
    # share the caller's transaction and the same pagination limits.
    pending = {}
    if first_pages is not None:
        if charge or released_by is None or tx is None:
            raise ValueError('invalid parallel listing scope')
        for field in lists:
            pending[field] = first_pages.submit(list, listing(field).stream(transaction=tx, **limits))
    if _open_merge(client, uid, source, tx, cleanup=exempt, **limits):
        raise tombstones.SourcesUndecided('a merge of the source is open')

    def read(cid: str) -> dict[str, Any]:
        if charge:
            charge(1)
        fields = ['deleted', 'sync_merged_into', UNRESOLVED_SOURCES]
        found = conversations.document(cid).get(field_paths=fields, transaction=tx, **limits)
        return {'deleted': False, **(found.to_dict() or {})} if found.exists else {}

    for field in lists:
        query = listing(field)
        for _ in range(_LISTING_PAGES):
            if charge:
                charge(_LISTING_PAGE)
            page = pending.pop(field).result() if field in pending else list(query.stream(transaction=tx, **limits))
            if charge:
                # Release unused capacity. An empty query still costs one read.
                charge(max(1, len(page)) - _LISTING_PAGE)
            for snapshot in page:
                row = {'deleted': False, **(snapshot.to_dict() or {})}
                if snapshot.id in (source, besides, into):
                    continue
                # Controlled releases must account even for a deleted listing.
                # A broken redirect cannot establish who owns its words.
                if released_by is not None and (
                    snapshot.id not in released_by or row.get('sync_merged_into') or row.get('merge_job_id')
                ):
                    return True
                # A Go redirect repointed directly at the recording supersedes the intermediate
                # recording's old source list. Other lists and active merges still protect it.
                if field == 'sync_merged_from' and snapshot.id in former and not row.get('merge_job_id'):
                    continue
                if merge_end(snapshot.id, row, read, stop=besides) not in (None, besides, into):
                    return True
                if charge and row.get('merge_job_id'):
                    charge(3)
                if row.get('merge_job_id') and _open_merge(client, uid, snapshot.id, tx, **limits):
                    raise tombstones.SourcesUndecided('a merge of a conversation that lists the source is open')
            if len(page) < _LISTING_PAGE:
                break
            query = query.start_after(page[-1])
        else:
            logger.info('event=conversation_merge_source outcome=undecided reason=too_many_listings')
            raise tombstones.SourcesUndecided('too many conversations list the source')
    return False


def claim(uid: str, conversation_id: str, source_ids: Iterable[Any], *, merging: str | None = None) -> list[str]:
    """The sources to erase with this conversation. Each is marked deleted in the transaction that proves it.

    No merge moves a source that has the mark, so what is returned stays true. Every reader of the list must use
    this answer before it marks, fences or erases a source. A failed read raises: nothing is erased, and the delete
    is repeated. An intact link or this delete's mark can defer an undecided listing. ``merging`` names the target
    when a merge removes the conversation. The merge moves Go sources without marking them.
    ``review_overlay_merge.transfer`` passes sources with broken pointers to the merged conversation.
    Pass what ``named_by`` returns.
    """
    if isinstance(source_ids, (str, bytes, Mapping)):
        raise tombstones.ConversationDeleteTargetChanged(conversation_id)
    listed = [cid for cid in dict.fromkeys(tombstones.source_list(list(source_ids))) if cid != conversation_id]
    if not listed:
        return []
    client = _client.db
    scope = tombstones.NOT_BY_PERSON if merging else tombstones.recorded_scope(client, uid, conversation_id)
    claimed = []
    for source in listed:
        outcome, _ = _claim_one(client, uid, conversation_id, source, scope, merging=merging)
        if outcome == 'erased':
            claimed.append(source)
    return claimed


def recheck(debt: Any) -> str:
    """Retry the original decision only while this dispatch still owns its obligation."""
    row = debt.to_dict()
    outcome, reason = _claim_one(
        _client.get_firestore_client(), row['source_owner'], row['source_parent'], row['owed_source'], debt=debt
    )
    return reason if outcome == 'kept' else outcome


def _claim_one(client, uid, conversation_id, source, scope=None, *, merging=None, debt=None):
    """``scope``: what the conversation's deletion record covers. The record of a claimed source says the same.

    For a ``debt`` it is read once the source goes: most checks only find that it still has to wait.
    """
    user = client.collection('users').document(uid)
    check_reason: Optional[str] = None

    def retain(tx, reason):
        if merging:
            # Cleanup removes this list. The target must still ask even if only history protects the source.
            target = user.collection('conversations').document(merging)
            tx.update(target, {UNRESOLVED_SOURCES: firestore.ArrayUnion([source])})
        elif debt is None:
            from database.conversation_batch_purge_jobs import owe_source

            covers = tombstones.owner_scope(uid, conversation_id, firestore_client=client)
            owe_source(tx, client, uid, conversation_id, source, scope=covers)
        return 'listed', reason

    @firestore.transactional
    def decide(tx: Any, source: str) -> tuple[str, str] | None:
        nonlocal check_reason
        check_reason = None
        if debt is not None and debt.reference.get(transaction=tx).update_time != debt.update_time:
            return 'superseded', 'changed'
        if debt is not None:
            from database.account_deletion_projection_fence import read_account_deletion_projection_fence

            fence = read_account_deletion_projection_fence(uid, db_client=client, transaction=tx)
            if fence.status == 'completed':
                return 'wiped', 'completed'
            if fence.blocks_projection_writes:
                raise tombstones.SourcesUndecided('account deletion pending')

        def read(cid: str) -> dict[str, Any]:
            fields: list[str] = list(FIELDS)
            if debt is not None:
                fields.extend([UNRESOLVED_SOURCES, 'v3_pending', 'v3_backfill_run'])
            found = user.collection('conversations').document(cid).get(field_paths=fields, transaction=tx)
            return {'deleted': False, **(found.to_dict() or {})} if found.exists else {}

        ref = user.collection(TOMBSTONES).document(source)
        row = read(source)
        # A retry with a row follows that row and must prove the listings again regardless of
        # the mark. Only read the mark if the decision needs it, still before the first write.
        own = ref.get(transaction=tx) if debt is None or not row else None
        mark = (own.to_dict() or {}) if own is not None else {}
        with_this = mark.get(ERASED_WITH) == conversation_id
        row = row or moved_by_its_mark(own)
        try:
            end, reason = follow_merge(source, row, read, stop=None if debt is not None else conversation_id)
        except tombstones.MergeDepthExceeded:
            if merging:
                return 'passed_on', 'hop_limit'
            raise
        if end is not None and (debt is not None or end != conversation_id):
            if debt is not None:
                if _open_merge(client, uid, source, tx):
                    raise tombstones.SourcesUndecided('source merge pending')
                if end == source:
                    return 'kept', 'living'
            if end != source and source not in named_by(read(end)):
                if debt is not None:
                    raise tombstones.SourcesUndecided('waiting for the new owner to name the source')
                return retain(tx, 'moved')
            return 'kept', 'moved'
        if debt is not None and (row.get('claims') or row.get('v3_pending') or row.get('v3_backfill_run')):
            raise tombstones.SourcesUndecided('recording in use')
        must_know = debt is not None or (reason is not None and not with_this)
        if must_know:
            if merging and reason is not None:
                return 'passed_on', reason
            if tombstones._held(tx, client, uid):  # pyright: ignore[reportPrivateUsage]  # the delete's own check
                from database.legal_holds import LegalHoldActive

                raise LegalHoldActive('a hold keeps the source')
        check_reason = reason or 'linked'
        besides = source if debt is not None else conversation_id
        try:
            listed = listed_by_a_living(client, uid, source, besides, tx, **({'into': merging} if merging else {}))
        except tombstones.SourcesUndecided as error:
            # Broken pointers already required this decision before the delete could proceed.
            if must_know:
                raise
            retain(tx, check_reason)
            return 'waiting', 'held_merge' if isinstance(error, tombstones.HeldMerge) else check_reason
        if listed:
            return retain(tx, check_reason)
        covers = scope if debt is None else tombstones.recorded_scope(client, uid, conversation_id)
        wider = {} if merging else tombstones.scope_fields(covers, mark)
        if (with_this and debt is None) or (merging and row.get(GO_SESSION_BINDING)):
            if wider:
                tx.update(ref, wider)
            return None
        covered = None
        if reason is not None or debt is not None:
            from database.session_audio_purge_jobs import covered_by_delete

            covered = covered_by_delete(tx, client, uid, source)
        # Earlier audio workers recheck listings only on marks with this field.
        fields = {ERASED_WITH: conversation_id, UNLISTED: True}
        if own is None:
            own = ref.get(transaction=tx)
            wider = {} if merging else tombstones.scope_fields(covers, own.to_dict() or {})
        if own.exists:
            tx.update(ref, {**fields, **wider})
        else:
            payload = tombstones._tombstone_payload(  # pyright: ignore[reportPrivateUsage]  # the delete's own mark
                source, row, voice_samples_too=None, kept_by_merge=bool(merging), scope=covers
            )
            payload.pop('open_at_delete', None)  # The recordings are not read here, so nothing is said about them.
            tx.create(ref, {**payload, **fields})
        arm(tx, client, uid, source, row, owner_deleted=not merging)
        if covered is None:
            return None
        if debt is not None or _later_erasures_run():
            from database.session_audio_purge_jobs import schedule

            # Its own later erasures, counted from this decision. The conversation's own do not cover it.
            schedule(tx, client, uid, [], source, covered, guarded=debt is not None)
        return 'erased', check_reason or ''

    try:
        answer = _client.run_transactional(client, decide, source, transient=True)
    except (tombstones.SourcesUndecided, GoogleAPICallError, RetryError) as error:
        if isinstance(error, tombstones.MergeDepthExceeded):
            check_reason = 'hop_limit'
        if check_reason is None:
            raise
        if isinstance(error, tombstones.HeldMerge):
            check_reason = 'held_merge'
        SOURCES.labels('waiting', check_reason).inc()
        logger.info('event=conversation_merge_source outcome=waiting reason=%s', check_reason)
        if isinstance(error, (tombstones.HeldMerge, tombstones.MergeDepthExceeded)):
            raise
        raise tombstones.SourcesUndecided(conversation_id) from error
    if answer is not None:
        SOURCES.labels(*answer).inc()
        logger.info('event=conversation_merge_source outcome=%s reason=%s', *answer)
    return answer or ('erased', 'linked')


def _later_erasures_run() -> bool:
    from utils.cloud_tasks import is_conversation_batch_purge_dispatch_configured

    return is_conversation_batch_purge_dispatch_configured() is True
