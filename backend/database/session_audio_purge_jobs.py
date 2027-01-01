"""Erasures of stored conversation audio that a write may outlive.

An upload or a copy that was allowed before a delete can land after the delete has erased its prefix. So the
delete itself owes two more erasures of every prefix it erased, about an hour and about a day later, whoever
the writer was. It writes them in the commit that authorizes the first one. A v3 delete commits twice, for the
card and later for a recording that lost its last card, and the second row replaces the first. A manual merge
owes the same for each source it removes, and for its target when it is rolled back.

A Go playable-audio save owes the same for its target before its first upload, and retires it once the target
is still live after its last one. That covers an account wipe, where the target goes without a delete of its own.

Only explicit originals rows revisit archive links. A chunk pass leaves memories and tasks alone.
These rows are separate from ``conversation_erasure_jobs``, whose
older runners would ignore the flag and cascade. Outcomes per target and mixed-version behaviour:
docs/listen_pusher_pipeline/changes/2026-12-23-go-session-audio-purge.md.
"""

import hashlib
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable
from uuid import uuid4

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

from config.record_wal_duplicate import MERGE_TARGET_FIELD
from database._client import get_firestore_client, run_in_transaction, run_transactional
from database.conversation_batch_purge_jobs import (
    BUSY_RETRY_SECONDS,
    HOLD_RECHECK_SECONDS,
    SESSION_AUDIO_COLLECTION,
    TOMBSTONES,
    dispatch_generation,
    lost_gate_to_peer,
)
from database.go_conversation_purge import (
    ERASED_WITH,
    UNRESOLVED_SOURCES,
    follow_merge,
    merge_end,
    moved_by_its_mark,
)
from database.legal_holds import LegalHoldActive
from database.privacy_check_metrics import ORIGINAL_DECISIONS, ORIGINAL_OPEN_LIMIT

# When a row runs, counted from when it was written. Only a run that starts after the last one ends it.
PASSES = (timedelta(hours=1), timedelta(hours=24))
# A run answers each pass with a new schedule. One this late means nothing is running or every run fails.
OVERDUE_AFTER = timedelta(hours=1)
# Rows of one account that a delete looks at again. An account with more has only this many looked at.
SHARED_LIMIT = 1000
SHARED_PAGE = 16
# Deleted cards whose rows one recording's row replaces. Each costs its delete a read. The rest keep their own.
MAX_CARDS = 20


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _due(at: datetime) -> dict[str, datetime]:
    return {'due_at': at, 'overdue_at': at + OVERDUE_AFTER}


def _row(uid: str, conversation_ids: list[str], due_in: timedelta) -> dict[str, Any]:
    now = _now()
    return {'uid': uid, 'conversation_ids': conversation_ids, 'armed_at': now, **_due(now + due_in)}


def _ref(client: Any, job: str) -> Any:
    return client.collection(SESSION_AUDIO_COLLECTION).document(job)


def _delete_ref(client: Any, uid: str, conversation_id: str) -> Any:
    return _ref(client, hashlib.sha256(f'delete\x00{uid}\x00{conversation_id}'.encode()).hexdigest()[:40])


def delayed_delete_exists(tx, client, uid, cid):
    """Controlled claims cannot inherit an older dispatcher's prefix authority."""
    # Random upload jobs and merged passes can name this root under another key.
    query = client.collection(SESSION_AUDIO_COLLECTION).where(filter=firestore.FieldFilter('uid', '==', uid))
    for index, snapshot in enumerate(query.limit(51).stream(transaction=tx)):
        row = snapshot.to_dict()
        if index == 50 or (row.get('cut') or {}).get('cid') == cid or cid in row.get('conversation_ids', ()):
            return True
    return _delete_ref(client, uid, cid).get(transaction=tx).exists


def guard_source_passes(tx, client, uid, owner, sources):
    """Move an existing parent pass onto the source clock in the same commit as its obligation."""
    ref = _delete_ref(client, uid, owner)
    row = ref.get(transaction=tx).to_dict() or {}
    if 'due_at' in row and 'source_due' not in row and not set(sources).isdisjoint(row.get('conversation_ids', ())):
        tx.update(
            ref, {'source_due': row['due_at'], 'due_at': firestore.DELETE_FIELD, 'generation': firestore.DELETE_FIELD}
        )


def covered_by_delete(transaction: Any, client: Any, uid: str, conversation_id: str) -> list[str]:
    """The ids the row of this conversation's delete still covers."""
    row = _delete_ref(client, uid, conversation_id).get(transaction=transaction).to_dict() or {}
    return row.get('conversation_ids') or []


def split_sources(
    transaction: Any, client: Any, uid: str, conversation_id: str, row: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """The sources this conversation lists whose place is known, and the unresolved ones. Reads only.

    A source is unresolved when its pointers break off and no mark says that it goes with this conversation.
    ``merged_sources.claim`` decides what becomes of it, and the later erasures leave it alone until then. Whoever
    removes the row must write the second list down in the same commit. It includes what earlier merges wrote on
    this row and on the rows of its sources.
    """
    user = client.collection('users').document(uid)

    def read(cid: str) -> dict[str, Any]:
        fields = ['deleted', 'sync_merged_into', UNRESOLVED_SOURCES]
        found = user.collection('conversations').document(cid).get(field_paths=fields, transaction=transaction)
        # A live row can lack them all, and must not read as a missing one.
        return {'deleted': False, **(found.to_dict() or {})} if found.exists else {}

    from database.conversation_tombstones import MergeDepthExceeded, source_list

    known, unresolved = [], source_list(row.get(UNRESOLVED_SOURCES))
    listed = source_list(row.get('sync_merged_from'))
    for cid in dict.fromkeys(listed):
        source, mark = read(cid), None
        unresolved += source_list(source.get(UNRESOLVED_SOURCES))
        if not source:
            mark = user.collection(TOMBSTONES).document(cid).get(transaction=transaction)
            source = moved_by_its_mark(mark)
        try:
            end = follow_merge(cid, source, read, stop=conversation_id)[0]
        except MergeDepthExceeded:
            unresolved.append(cid)
            continue
        if end is None:
            mark = mark or user.collection(TOMBSTONES).document(cid).get(transaction=transaction)
            if (mark.to_dict() or {}).get(ERASED_WITH) != conversation_id:
                unresolved.append(cid)
                continue
        known.append(cid)
    return known, list(dict.fromkeys(unresolved))


def replaceable_cards(transaction: Any, client: Any, uid: str, cards: Iterable[Any], recording_id: str) -> list[str]:
    """The deleted cards of a recording that its own new row can cover in place of theirs. Reads only.

    That is a card whose row covers nothing else. A card with merged sources keeps its row, because the proof for a
    source names the conversation it merged into.
    """
    ids = [card for card in dict.fromkeys(cards) if isinstance(card, str) and card and card != recording_id]
    return [card for card in ids[-MAX_CARDS:] if covered_by_delete(transaction, client, uid, card) == [card]]


def schedule(
    writer: Any,
    client: Any,
    uid: str,
    sources: Iterable[Any],
    conversation_id: str,
    covered: list[str],
    cards: Iterable[str] = (),
    *,
    guarded: bool = False,
) -> None:
    """Owe the later erasures of a deleted conversation and its merged sources, in the delete's own commit.

    The conversation comes last, because merges copy from the sources into it. ``covered`` is what
    ``covered_by_delete`` read in this same transaction. A repeated delete can find the conversation gone, and its
    sources with it, so a row that is already owed only gains ids and keeps its clocks. ``cards`` are the
    ``replaceable_cards`` of a recording without such a row: the new row covers them, so theirs go.
    """
    cards = list(cards)
    named = [cid for cid in [*sources, *cards] if isinstance(cid, str) and cid and '/' not in cid]
    ids = [*(cid for cid in dict.fromkeys([*covered, *named]) if cid != conversation_id), conversation_id]
    ref = _delete_ref(client, uid, conversation_id)
    if not covered:
        row = _row(uid, ids, PASSES[0])
        if guarded:
            row['source_due'] = row.pop('due_at')
        writer.set(ref, row)
    elif ids != covered:
        writer.update(ref, {'conversation_ids': ids})
    for card in cards:
        writer.delete(_delete_ref(client, uid, card))


def owe(uid: str, conversation_id: str, *, due_in_seconds: float = PASSES[0].total_seconds()) -> str:
    """Owe the erasure of what the caller is about to upload; returns the id only the caller can retire."""
    job = uuid4().hex
    _ref(get_firestore_client(), job).create(_row(uid, [conversation_id], timedelta(seconds=due_in_seconds)))
    return job


def owe_cut(uid: str, cid: str, blob: Any) -> str:
    """Only this upload, even on a live conversation. Omit conversation_ids so old runners fail closed."""
    now = _now()
    job = uuid4().hex
    target = dict(cid=cid, bucket=blob.bucket.name, name=blob.name, generation=int(blob.generation))
    _ref(get_firestore_client(), job).create(dict(uid=uid, cut=target, armed_at=now, **_due(now)))
    return job


def retire(job: str) -> None:
    client = get_firestore_client()
    ref = _ref(client, job)
    run_transactional(client, firestore.transactional(lambda transaction: transaction.delete(ref)), transient=True)


def _erasable(client: Any, uid: str, conversation_id: str, deleted_id: str, *, originals=False) -> bool | None:
    """Whether nobody can own audio stored under this conversation any more. ``deleted_id``: what the row is for.

    A merge can remove a row without a tombstone, so an absent row counts. One with a card, a backfill, speech
    still to be placed or another recording's custody does not. Neither does a redirect, even with a tombstone:
    its survivor may still play the source's audio. It counts once the survivor's own purge has marked it,
    unless it leads to a live conversation. Return None while another living conversation lists the source,
    so the job asks again even on its last pass.
    """
    user = client.collection('users').document(uid)

    @firestore.transactional
    def check(tx):
        def snapshot_of(cid):
            fields = [
                'recording',
                'deleted',
                'sync_merged_into',
                'v3_audio_erased',
                'claims',
                'v3_pending',
                'v3_backfill_run',
            ]
            return (
                user.collection('conversations')
                .document(cid)
                .get(field_paths=[*fields, MERGE_TARGET_FIELD], transaction=tx)
            )

        def read(cid: str) -> dict[str, Any]:
            snapshot = current if cid == conversation_id else snapshot_of(cid)
            # A live row can lack them all, and must not read as a missing one.
            if snapshot.exists:
                return {'deleted': False, **(snapshot.to_dict() or {})}
            if cid == conversation_id:
                return {}
            return moved_by_its_mark(user.collection(TOMBSTONES).document(cid).get(transaction=tx))

        current = snapshot_of(conversation_id)
        row, mark = read(conversation_id), user.collection(TOMBSTONES).document(conversation_id).get(transaction=tx)
        if row.get('claims') or row.get('v3_pending') or row.get('v3_backfill_run'):
            return False
        if row.get(MERGE_TARGET_FIELD) not in (None, deleted_id):
            return False
        if row.get('sync_merged_into') and row.get('v3_audio_erased') is not True:
            return False
        target = row.get('sync_merged_into')
        if target and merge_end(conversation_id, row, read) is not None:
            return False
        if row and not target and not mark.exists:
            return False
        # A source's mark can name a different survivor even while its row still exists.
        marked = moved_by_its_mark(mark)
        if marked and marked['sync_merged_into'] != target and merge_end(conversation_id, marked, read) is not None:
            return False
        owner = (mark.to_dict() or {}).get(ERASED_WITH) or deleted_id
        if owner == conversation_id and originals:
            # The per-version proof checks the owner's own files.
            return True
        if owner == conversation_id and not current.exists and not mark.exists:
            # Only a manual merge removes a row without a mark. The result lists this source for as long as it
            # lives, but plays its own copy. What lands here late belongs to nobody.
            return True
        from database import audio_purge

        recording = owner == conversation_id and row.get('recording') and not row.get('sync_merged_into')
        if recording and audio_purge.merged_sources.recording_in_merge(client, uid, conversation_id, tx):
            return None
        if audio_purge.recording_needed(
            client,
            uid,
            conversation_id,
            mark.to_dict() or {},
            tx=tx,
            current=current,
            besides=owner,
            check_listings=not recording,
        ):
            return None
        return True

    return run_transactional(client, check, transient=True)


def _original_schedule(at):
    return {'original_due': at, 'original_overdue_at': at + OVERDUE_AFTER}


def owed_fields(since):
    return dict(
        original_owed_at=since,
        original_open=since,
        last_outcome='shared',
        dispatched_at=firestore.DELETE_FIELD,
        original_generation=firestore.DELETE_FIELD,
        **_original_schedule(_now() + timedelta(minutes=10)),
    )


def originals_ref(client, uid, cid):
    return _ref(client, hashlib.sha256(f'originals\x00{uid}\x00{cid}'.encode()).hexdigest()[:40])


def owe_originals(uid, cid, outcome):
    client = get_firestore_client()
    ref = originals_ref(client, uid, cid)

    def arm(tx):
        previous = ref.get(transaction=tx, timeout=5).to_dict() or {}
        return arm_originals(tx, ref, uid, cid, outcome, previous)

    if run_in_transaction(client, arm):
        ORIGINAL_DECISIONS.labels('opened').inc()
        if outcome == 'shared':
            ORIGINAL_DECISIONS.labels('shared').inc()


def arm_originals(tx, ref, uid, cid, outcome, previous):
    now = _now()
    if previous.get('original_due'):
        # A runner may have released the gate and still be committing its decision.
        changes: dict[str, Any] = {'rechecked_at': now}
        if outcome == 'open' and previous.get('last_outcome') == 'shared':
            changes['last_outcome'] = 'open'
            changes['original_review_due_at'] = firestore.DELETE_FIELD
        tx.update(ref, changes)
        return False
    if previous and outcome == 'shared' and previous.get('last_outcome') != 'lineage':
        return False
    # Distinct payload and clocks: chunk-only consumers cannot retire this row.
    fields = dict(originals=True, original_owner=uid, original_id=cid, armed_at=now, last_outcome=outcome)
    # From ``kept_originals``: only this row still says where the words went, and since when it is owed.
    fields.update(
        {
            k: previous[k]
            for k in (
                'original_merged_into',
                'original_owed_at',
                'original_steps',
                'original_step_claimants',
                'original_conflict',
                'original_claimants',
            )
            if k in previous
        }
    )
    if outcome == 'open':
        fields.update(_original_schedule(now + timedelta(minutes=10)), original_open=now)
    tx.set(ref, fields)
    return True


def shared_page(client, now):
    """Reserve one account before work. The owner field includes the cursor in account wipe."""
    queue = client.collection(SESSION_AUDIO_COLLECTION)
    cursor = queue.document('shared_scan')

    def claim(tx):
        state = cursor.get(transaction=tx, timeout=2, retry=None).to_dict() or {}
        if state.get('next', now) > now:
            return None
        query = queue.where(filter=firestore.FieldFilter('last_outcome', '==', 'shared')).order_by('original_owner')
        after = state.get('original_owner')
        page = query.start_after([after]) if after else query
        first = next(iter(page.limit(1).stream(transaction=tx, timeout=2, retry=None)), None)
        if first is None and after:
            first = next(iter(query.limit(1).stream(transaction=tx, timeout=2, retry=None)), None)
        owner = first.get('original_owner') if first else None
        tx.set(cursor, {'next': now + timedelta(minutes=10), **({'original_owner': owner} if owner else {})})
        return owner

    uid = run_in_transaction(client, claim)
    if not uid:
        return None
    shared = queue.where(filter=firestore.FieldFilter('original_owner', '==', uid))
    shared = shared.where(filter=firestore.FieldFilter('last_outcome', '==', 'shared')).order_by('__name__')
    leader = next(iter(shared.limit(1).stream(timeout=2, retry=None)), None)
    if not leader:
        return None
    state = leader.to_dict()
    if state.get('shared_next', now) > now:
        return None
    page = shared
    if state.get('shared_after'):
        page = shared.start_after({'__name__': queue.document(state['shared_after'])})
    rows = list(page.limit(SHARED_PAGE).stream(timeout=2, retry=None))
    if not rows:
        rows = list(shared.limit(SHARED_PAGE).stream(timeout=2, retry=None))
    if not rows:
        return None
    # Advance a compatible group together. The next distinct storage cursor leads the next page.
    tokens = rows[0].to_dict().get('shared_tokens', {})
    after = rows[0].id
    for row in rows[1:]:
        if row.to_dict().get('shared_tokens', {}) != tokens:
            break
        after = row.id
    leader.reference.update(
        {'shared_next': now + timedelta(days=1), 'shared_after': after},
        option=client.write_option(last_update_time=leader.update_time),
    )
    return uid, [row.reference for row in rows]


def shared_originals(uid):
    """The shared records by conversation for this account."""
    query = (
        get_firestore_client()
        .collection(SESSION_AUDIO_COLLECTION)
        .where(filter=firestore.FieldFilter('original_owner', '==', uid))
        .where(filter=firestore.FieldFilter('last_outcome', '==', 'shared'))
        .limit(SHARED_LIMIT)
    )
    return {row.get('original_id'): row for row in query.stream(timeout=2, retry=None)}


def advance_shared(
    row, following, kept, uncertain=False, paged=True, observed=(), *, unresolved=False, limited=False, failed=False
):
    """Age only complete reviews with no living or indeterminate destination. Never authorize from a clock."""
    data = row.to_dict()
    more = any(following.values())
    retained = kept or (paged and data.get('shared_kept', False))
    failed = failed or (paged and data.get('partial_failed', False))
    limited = limited or (paged and data.get('partial_limited', False))
    incomplete = failed or limited
    unknown = uncertain or incomplete or (paged and data.get('shared_uncertain', False))
    if not more and not retained and not incomplete:
        settle_shared(row)
        return
    changes = {}
    if more or data.get('shared_tokens'):
        changes = {
            'shared_tokens': following if more else firestore.DELETE_FIELD,
            'shared_kept': retained if more else firestore.DELETE_FIELD,
            'shared_uncertain': unknown if more else firestore.DELETE_FIELD,
        }
    # During a scan report at least the previous total, without adding the same versions twice.
    if paged:
        # A limit and a read failure both keep the lower bound. Only a failure is an error.
        if failed:
            changes['review_failed'] = True
            if more:
                changes['partial_failed'] = True
        elif not more and data.get('review_failed'):
            changes['review_failed'] = firestore.DELETE_FIELD
        if more or limited:
            changes['review_incomplete'] = True
            if more and limited:
                changes['partial_limited'] = True
        elif data.get('review_incomplete'):
            changes['review_incomplete'] = firestore.DELETE_FIELD
        count = data.get('partial_count', 0) + len(observed)
        oldest = data.get('partial_oldest')
        for created in observed:
            at = created or data['armed_at']
            oldest = min(oldest, at) if oldest else at
        if more and count:
            changes.update(partial_count=count, partial_oldest=oldest)
        if (more or incomplete) and count:
            count = max(count, data.get('uncertain_count', 0))
            oldest = min(oldest, data.get('uncertain_oldest', oldest))
        if count:
            changes.update(uncertain_count=count, uncertain_oldest=oldest)
        elif not more and not incomplete and data.get('uncertain_count'):
            changes.update(uncertain_count=firestore.DELETE_FIELD, uncertain_oldest=firestore.DELETE_FIELD)
    if not more or not paged:
        for field in ('partial_failed', 'partial_limited'):
            if data.get(field):
                changes[field] = firestore.DELETE_FIELD
    if (not more or not paged) and data.get('partial_count'):
        changes.update(partial_count=firestore.DELETE_FIELD, partial_oldest=firestore.DELETE_FIELD)
    since = data.get('original_owed_at')
    if unknown and data.get('original_review_due_at'):
        changes['original_review_due_at'] = firestore.DELETE_FIELD
    elif since and not more and not unknown and data.get('original_review_due_at') != since:
        changes['original_review_due_at'] = since
    if since and unresolved:
        changes['original_unresolved_at'] = since
    elif paged and not more and data.get('original_unresolved_at') and not data.get('partial_unresolved'):
        changes['original_unresolved_at'] = firestore.DELETE_FIELD
    if more and unresolved:
        changes['partial_unresolved'] = True
    elif not more and data.get('partial_unresolved'):
        changes['partial_unresolved'] = firestore.DELETE_FIELD
    if changes:
        option = get_firestore_client().write_option(last_update_time=row.update_time)
        with suppress(FailedPrecondition, NotFound):
            row.reference.update(changes, option=option)


def settle_shared(row):
    """Retire only the version that was reviewed."""
    option = get_firestore_client().write_option(last_update_time=row.update_time)
    with suppress(FailedPrecondition, NotFound):
        row.reference.delete(option=option)
        ORIGINAL_DECISIONS.labels('erased').inc()


def _run_originals(client, snapshot, row, sweep):
    uid, cid = row['original_owner'], row['original_id']
    if not row.get('dispatched_at') or not row.get('original_due'):
        return 'superseded'
    now = _now()
    delay = min(86400, 600 * 2 ** min(row.get('round', 0) + 1, 8))
    try:

        def allowed():
            return snapshot.reference.get().update_time == snapshot.update_time and _erasable(
                client, uid, cid, cid, originals=True
            )

        outcome = sweep(uid, cid, allowed)
    except LegalHoldActive:
        outcome, delay = 'held', HOLD_RECHECK_SECONDS
    except Exception as error:
        if not lost_gate_to_peer(error, uid):
            raise
        outcome, delay = 'busy', BUSY_RETRY_SECONDS

    if outcome == 'unowned':
        # A replacement may still be in progress. Past the limit, keep the file and stop asking.
        outcome = 'shared' if (now - row['armed_at']).total_seconds() >= ORIGINAL_OPEN_LIMIT else 'open'
    option = client.write_option(last_update_time=snapshot.update_time)
    schedule = _original_schedule(now + timedelta(seconds=delay))
    if outcome == 'shared':
        schedule = {field: firestore.DELETE_FIELD for field in schedule}
    if outcome == 'erased':
        snapshot.reference.delete(option=option)
    else:
        snapshot.reference.update(
            {
                **schedule,
                'original_open': firestore.DELETE_FIELD if outcome in ('held', 'shared') else row['armed_at'],
                'original_held': row['armed_at'] if outcome == 'held' else firestore.DELETE_FIELD,
                'dispatched_at': firestore.DELETE_FIELD,
                'last_outcome': outcome,
                'attempts': 0,
                'round': row.get('round', 0) + int(outcome in ('open', 'paused')),
            },
            option=option,
        )
    if outcome in ('erased', 'shared'):
        ORIGINAL_DECISIONS.labels(outcome).inc()
    return outcome


def run(
    job: str,
    generation: int,
    *,
    erase: Callable[[str, list[str]], None],
    erase_cut: Callable[..., None] | None = None,
    firestore_client: Any = None,
    sweep_originals: Any = None,
) -> str:
    """Run one dispatched obligation. Raises on a retryable failure, which leaves it owed.

    ``erase`` runs under the account gate, which refuses under a legal hold or an account wipe. It is idempotent,
    so a duplicate run is harmless and needs no lease. It cannot use up a later pass either: the age of the
    row, and not the number of runs, decides what is still owed.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = _ref(client, job)
    snapshot = ref.get()
    if not snapshot.exists:
        return 'missing'
    row = snapshot.to_dict() or {}
    if dispatch_generation(row) != generation:
        return 'superseded'
    if row.get('originals') is True:
        return _run_originals(client, snapshot, row, sweep_originals)
    uid, armed_at = str(row['uid']), row['armed_at']
    conversation_ids = [] if 'cut' in row else list(row['conversation_ids'])
    started = _now()

    def finish(outcome: str, fields: dict[str, Any] | None = None) -> str:
        @firestore.transactional
        def commit(transaction):
            current = ref.get(transaction=transaction).to_dict() or {}
            # A repeated delete added ids that this pass did not erase. The redrive of its dispatch does.
            same_ids = current.get('conversation_ids') == row.get('conversation_ids')
            if dispatch_generation(current) != generation or not same_ids:
                return 'superseded'
            if fields is None:
                transaction.delete(ref)
            else:
                patch = {**fields, 'attempts': 0, 'last_outcome': outcome}
                if 'source_due' in current or 'waiting_ids' in fields:
                    patch['source_due'] = patch.pop('due_at')
                    patch.update(due_at=firestore.DELETE_FIELD, generation=firestore.DELETE_FIELD)
                transaction.update(ref, patch)
            return outcome

        return run_transactional(client, commit, transient=True)

    from database.conversation_tombstones import MergeDepthExceeded, SourcesUndecided

    erasable = []
    waiting = []
    # After the last pass, only revisit the pending subset. A delete that extends the list gets a full pass.
    remaining = row.get('waiting_ids') if row.get('checked_count') == len(conversation_ids) else None
    from utils.other.storage import audio_purge_gate

    try:
        if 'cut' in row:
            if erase_cut is None:
                raise RuntimeError('cut purge callback not configured')
            erase_cut(uid, row['cut'], firestore_client=client)
            return finish('erased')
        with audio_purge_gate(uid):
            for cid in remaining or conversation_ids:
                try:
                    decision = _erasable(client, uid, cid, conversation_ids[-1])
                    if decision is None:
                        waiting.append(cid)
                    elif decision:
                        erasable.append(cid)
                except SourcesUndecided as error:
                    if isinstance(error, MergeDepthExceeded):
                        from database.merged_sources import SOURCES

                        SOURCES.labels('kept', 'hop_limit').inc()
                    waiting.append(cid)
            if erasable:
                erase(uid, erasable)
    except LegalHoldActive:
        return finish('held', _due(_now() + timedelta(seconds=HOLD_RECHECK_SECONDS)))
    except Exception as error:
        if not lost_gate_to_peer(error, uid):
            raise
        return finish('busy', {'due_at': _now() + timedelta(seconds=BUSY_RETRY_SECONDS)})
    later = [armed_at + after for after in PASSES if armed_at + after > started]
    if waiting and not later:
        return finish(
            'erased' if erasable else 'kept',
            {**_due(_now() + PASSES[-1]), 'waiting_ids': waiting, 'checked_count': len(conversation_ids)},
        )
    return finish('erased' if erasable else 'kept', _due(later[0]) if later else None)
