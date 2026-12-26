"""Owed erasures of the source copies in ``chunks/{uid}/cap-held/`` after their owner deletes something.

Held audio keeps its original until it is transcribed, and a slow rotation erases it days later. A delete must not
wait for that rotation, and must not lose the copy when it erases the upload record that names it. So the purge of
deleted conversations owes a row here before it erases anything, and a cancelled upload owes one in the commit that
fences it. ``utils/sync/held_copy_deletion.py`` runs the rows.

Rows live beside the purge obligations, like the Go purge notices do. They have none of the fields that the purge
dispatchers and coalescers query, so no older worker can complete one.
"""

import hashlib
from collections.abc import Set as AbstractSet
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from google.cloud import firestore

from config.conversation_purge_switches import HELD_COPIES_STOPPED, held_copies_deleted_since
from database.conversation_batch_purge_jobs import COLLECTION, TOMBSTONES
from database.conversation_tombstones import TAKEN_IN_FIELDS, taken_in_by
from database.go_conversation_purge import MAX_MERGE_HOPS
from database.sync_ledger import is_valid_completed_sync_content_result, sync_content_reference
from utils.observability.held_content import record_copy_kept
from utils.observability.reasons import HeldCopyKeptReason as Kept

HOLDS = 'stt_cap_holds'
OWNER, DUE, ASKED, PENDING = (
    'held_copy_owner',
    'held_copy_due_at',
    'held_copy_asked_at',
    'held_copy_pending_since',
)
UPLOAD, AFTER = 'held_copy_upload_job', 'held_copy_after'
# Go erases a deleted conversation in its own time, up to 15 minutes later while a worker still holds a lease.
# Each pass asks again, and the last one is a day after the request.
PASSES = (timedelta(hours=1), timedelta(hours=6), timedelta(hours=24))
RETRY = timedelta(minutes=15)
DAILY = timedelta(days=1)  # The retry of an erasure that failed for a day. It stays in the metric.
# What ``cap_hold_erasure.cleanup_due`` accepts: nothing will read this copy again, so any sweep may erase it.
RELEASED = {'state': 'completed', 'finalized': True, 'settled': True, 'cleanup_pending': True}
KEPT = 'held_copy_kept'  # Why a copy stays after a deletion.
CHECKED = 'held_copy_checked_parts'  # On the upload: the parts that a purge asked about before the upload lost them.
UNDATED = (Kept.BEFORE_CUTOFF, Kept.NO_DATE)
# A deleted part can still give its words to a living conversation, or nothing says that it cannot.
OWED_WORDS = (Kept.MERGED, Kept.CLAIMED, Kept.UNKNOWN)
HELD_LANE = 'backfill'  # How held audio is admitted. Its hold names the upload only after that.
GO_HANDLES = ('bp_go_', 'bp_go`')  # Every handle Go issued: the prefix, and the string right after it.
Rows = dict[str, dict[str, Any]]  # By part.
Place = list[str]  # Where a pass stopped: the kind of copies it was reading, and the key of the last one.
RELEASED_COPIES, GO_COPIES = 'released', 'go'


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _holds(client: Any, uid: str) -> Any:
    return client.collection('users').document(uid).collection(HOLDS)


def owns_copies(client: Any, uid: str) -> bool:
    return bool(list(_holds(client, uid).limit(1).stream()))


def reference(client: Any, uid: str, upload_job: str = '') -> Any:
    """One row per owner for their deleted conversations, and one per cancelled upload."""
    key = hashlib.sha256(f'held-copy\x00{uid}\x00{upload_job}'.encode()).hexdigest()
    return client.collection(COLLECTION).document(key)


def upload_fields(uid: str, upload_job: str) -> dict[str, Any]:
    """The cancelling request erases first. This row is due later, in case it could not finish."""
    now = _now()
    return {OWNER: uid, UPLOAD: upload_job, ASKED: now, DUE: now + RETRY}


def owe(client: Any, uid: str) -> bool:
    """Owe the copies of the conversations that a purge is about to erase. Returns whether the owner has any copy."""
    owns = owns_copies(client, uid)
    if owns:
        now = _now()
        reference(client, uid).set({OWNER: uid, ASKED: now, DUE: now, AFTER: firestore.DELETE_FIELD}, merge=True)
    return owns


def due(client: Any, limit: int) -> list[Any]:
    query = client.collection(COLLECTION).where(filter=firestore.FieldFilter(DUE, '<=', _now()))
    return list(query.order_by(DUE).limit(limit).stream(timeout=10))


def oldest_pending(client: Any) -> datetime | None:
    """The oldest erasure that a pass found still undone, or the oldest pass that no sweep has reached."""
    rows = list(client.collection(COLLECTION).order_by(PENDING).limit(1).stream(timeout=10))
    undone_since = [(row.to_dict() or {})[PENDING] for row in rows]
    return min(undone_since + [(row.to_dict() or {})[DUE] for row in due(client, 1)], default=None)


def undone(client: Any, uid: str) -> bool:
    released = _holds(client, uid).where(filter=firestore.FieldFilter('cleanup_pending', '==', True))
    return bool(list(released.limit(1).stream()))


def copies(client: Any, uid: str, *, after: Place | None, limit: int) -> tuple[list[tuple[Place, Any]], bool]:
    """One page of the owner's copies that a delete can have released, each with its place, and whether more follow.

    A copy that storage refuses stays released, so released copies need pages too.
    """
    holds = _holds(client, uid)
    kind, last = after or [RELEASED_COPIES, '']
    page: list[tuple[Place, Any]] = []
    if kind == RELEASED_COPIES:
        released = holds.where(filter=firestore.FieldFilter('cleanup_pending', '==', True)).order_by('__name__')
        if last:
            released = released.start_after({'__name__': holds.document(last)})
        page = [([RELEASED_COPIES, row.id], row) for row in released.limit(limit).stream()]
        last = ''
    room = limit - len(page)
    if not room:
        return page, True
    first, end = GO_HANDLES
    handed = (
        holds.where(filter=firestore.FieldFilter('batch_job_id', '>=', first))
        .where(filter=firestore.FieldFilter('batch_job_id', '<', end))
        .order_by('batch_job_id')
    )
    if last:
        handed = handed.start_after({'batch_job_id': last})
    rows = list(handed.limit(room).stream())
    seen = {row.id for _, row in page}
    page += [([GO_COPIES, (row.to_dict() or {})['batch_job_id']], row) for row in rows if row.id not in seen]
    return page, len(rows) == room


def claim(client: Any, snapshot: Any) -> dict[str, Any] | None:
    """Move a due row back before its work starts, so a sweep that is cut off does not start with it again.

    Until ``settle`` the row counts as pending. Returns the row as it was, with its new time.
    """

    @firestore.transactional
    def commit(tx: Any) -> dict[str, Any] | None:
        row = snapshot.reference.get(transaction=tx).to_dict() or {}
        if row.get(DUE) != (snapshot.to_dict() or {}).get(DUE):
            return None
        later = _now() + RETRY
        tx.update(snapshot.reference, {DUE: later, PENDING: row.get(PENDING) or row[ASKED]})
        return {**row, DUE: later}

    return commit(client.transaction())


def settle(
    client: Any,
    reference: Any,
    claimed: dict[str, Any],
    *,
    retry: timedelta | None = None,
    overdue: bool = False,
    after: Place | None = None,
) -> None:
    """Schedule the row's next pass, or retire it after its last one. A row owed again meanwhile keeps its new time."""

    @firestore.transactional
    def commit(tx: Any) -> None:
        if (reference.get(transaction=tx).to_dict() or {}).get(DUE) != claimed[DUE]:
            return
        now, asked = _now(), claimed[ASKED]
        # A failure on an earlier page of this pass still counts on the later ones.
        failed = overdue or bool(claimed.get(AFTER) and claimed.get(PENDING))
        update = {AFTER: after or firestore.DELETE_FIELD}
        update[PENDING] = claimed.get(PENDING) or asked if failed else firestore.DELETE_FIELD
        if after:
            tx.update(reference, {**update, DUE: now})
        elif retry or failed:
            tx.update(reference, {**update, DUE: now + (retry or (RETRY if now - asked < DAILY else DAILY))})
        elif later := [asked + delay for delay in PASSES if asked + delay > now and not claimed.get(UPLOAD)]:
            tx.update(reference, {**update, DUE: later[0]})
        else:
            tx.delete(reference)

    commit(client.transaction())


def _kept_on_purpose(row: dict[str, Any]) -> bool:
    return bool(row.get('retain_audio') or row.get('failed_reconciliation'))


def _owed(*rows: dict[str, Any]) -> Kept | None:
    """The living conversation's claim to this audio that an earlier purge wrote down, on the hold or on the upload."""
    return next((why for why in OWED_WORDS if any(row.get(KEPT) == why for row in rows)), None)


def _remember(tx: Any, intake_ref: Any, intake: dict[str, Any], why: Kept | None, lost: Iterable[str]) -> None:
    """Write on the upload what this purge found about the parts it is about to lose, in the commit that finds it.

    The claim goes there too, because between the admission of held audio and the write that names the upload on its
    hold, no hold can carry it.
    """
    update: dict[str, Any] = {}
    if why and why in OWED_WORDS and intake.get(KEPT) != why:
        update[KEPT] = why.value
    checked = set(intake.get(CHECKED) or [])
    # A copy retained on purpose is kept without asking about its parts.
    if why != Kept.RETAINED and not checked.issuperset(lost):
        update[CHECKED] = sorted(checked.union(lost))
    if update:
        tx.update(intake_ref, update)


def _write(tx: Any, holds: dict[Any, dict[str, Any]], why: Kept | None) -> list[tuple[Kept | None, Kept | None]]:
    """Release the copies, or mark why they stay. Returns the changes to count after the commit."""
    changes = []
    for hold, row in holds.items():
        if why is None:
            tx.update(hold, {**RELEASED, 'go_retain_audio': firestore.DELETE_FIELD, KEPT: firestore.DELETE_FIELD})
        elif row.get(KEPT) != why:
            tx.update(hold, {KEPT: why.value})
        else:
            continue
        changes.append((row.get(KEPT), why))
    return changes


def _count(changes: list[tuple[Kept | None, Kept | None]]) -> None:
    for before, now in changes:
        record_copy_kept(before, now)


def release(client: Any, hold: Any, job_id: str, state: str, why: Kept | None = None) -> bool:
    """Let cleanup erase a copy that nobody needs, unless the hold has moved on since the caller read it.

    With a reason the copy stays, and its row says why.
    """

    @firestore.transactional
    def commit(tx: Any) -> tuple[bool, list[tuple[Kept | None, Kept | None]]]:
        row = hold.get(transaction=tx).to_dict() or {}
        if row.get('batch_job_id') != job_id or row.get('state') != state or _kept_on_purpose(row):
            return False, []
        if why is None and state == 'batch_admitted' and _owed(row):
            return False, []  # A purge marked the copy after the caller read the row.
        return why is None, _write(tx, {hold: row}, why)

    released, changes = commit(client.transaction())
    _count(changes)
    return released


def _tombstones(client: Any, uid: str, names: Iterable[str], tx: Any = None) -> list[Any]:
    deleted = client.collection('users').document(uid).collection(TOMBSTONES)
    references = [deleted.document(name) for name in sorted(names) if '/' not in name]
    return list(client.get_all(references, transaction=tx)) if references else []


def _too_early(client: Any, uid: str, conversations: Iterable[str], tx: Any = None) -> Kept | None:
    """Whether a deletion is older than the configured limit. A deletion with no readable date counts as older."""
    since = held_copies_deleted_since()
    if since is None:
        return None
    rows = [row.to_dict() or {} for row in _tombstones(client, uid, conversations, tx)]
    dates = [date for row in rows if isinstance(date := row.get('deleted_at'), datetime)]
    if not dates or len(dates) < len(rows):
        return Kept.NO_DATE
    return Kept.BEFORE_CUTOFF if min(dates) < since else None


def go_copy_kept(client: Any, uid: str, receipt: dict[str, Any]) -> Kept | None:
    """Why a copy stays that Go kept for parts without words, or None when their owner has deleted them all."""
    if 'released' not in receipt:
        return Kept.GO_OUTDATED
    if receipt['released'] is not True:
        return Kept.SHARED
    names = set(receipt.get('released_by') or [])
    # Go erased some parts before it recorded who asked. Nothing proves that they had words, or that no living
    # conversation needs them, so the copy stays even when the date limit is lifted.
    return _why_kept(None, client, uid, names) if names else Kept.NO_DATE


def reason_gone(client: Any, namespace: str, row: dict[str, Any]) -> bool:
    """Whether the reason that a purge gave for keeping this copy no longer holds.

    An upload never completes once it has lost a part without a result, so nothing but this check sees that its other
    parts have their words by now.
    """
    why, since = row.get(KEPT), held_copies_deleted_since()
    lifted = since is None
    if since == HELD_COPIES_STOPPED:
        return False
    if why in UNDATED:
        return lifted  # Nothing else kept it.
    if why != Kept.SHARED and not (why == Kept.SHARED_BEFORE_CUTOFF and lifted):
        return False
    intake = client.collection(f'{namespace}_intakes').document(row['batch_job_id']).get().to_dict() or {}
    if _owed(intake):
        return False
    # A record that has expired proves nothing about the parts it named.
    jobs, results = _read(None, client, namespace, intake)
    return not _lost_unchecked(intake, jobs) and _have_words(jobs, results, jobs)


def _named(job: dict[str, Any], result: dict[str, Any]) -> set[str]:
    names = [
        (result.get('projection') or {}).get('conversation_id'),
        job.get('conversation_id'),
        (job.get('item') or {}).get('conversation_id'),
        (job.get('projection_binding') or {}).get('target_conversation_id'),
        job.get('source_conversation_id'),
        job.get('capture_source_conversation_id'),
        *(job.get('conversation_ids') or []),
        *(job.get('source_conversation_ids') or []),
    ]
    return {name for name in names if name}


def _fate(tx: Any, client: Any, uid: str, conversation_id: Any, *, claims: bool = True) -> tuple[Kept | None, Any]:
    """Why the audio of a deleted conversation can still owe words, and which conversation settles that.

    A deleted recording can still feed another card, or live on inside the conversation it was merged into. Its row
    is often gone by now, and its tombstone keeps both facts. A merge is not a deletion, so the last conversation in
    the chain decides.
    """
    user = client.collection('users').document(uid)
    for hop in range(MAX_MERGE_HOPS):
        if not isinstance(conversation_id, str) or not conversation_id or '/' in conversation_id:
            break  # Broken data proves nothing, and must not stop a purge.
        snapshot = (
            user.collection('conversations')
            .document(conversation_id)
            .get(field_paths=['deleted', *TAKEN_IN_FIELDS, 'claims'], transaction=tx)
        )
        row = snapshot.to_dict() or {}
        tombstone = user.collection(TOMBSTONES).document(conversation_id).get(transaction=tx)
        marker = tombstone.to_dict() or {}
        claimed = row.get('claims')
        listed: list[Any] = claimed if isinstance(claimed, list) else []
        cards: list[Any] = [claim.get('conversation_id') if isinstance(claim, dict) else None for claim in listed]
        # One card can claim many stretches of a recording. The transaction reads each card once.
        cards = list({repr(card): card for card in cards or marker.get('claimed_by') or []}.values())
        if claims and any(_fate(tx, client, uid, card, claims=False)[0] for card in cards):
            return Kept.CLAIMED, conversation_id
        # The Go merge worker names the field as the row does.
        merged_into = taken_in_by(row) or marker.get('merged_into') or marker.get('sync_merged_into')
        living = snapshot.exists and not row.get('deleted')
        if not tombstone.exists and (living or not merged_into):
            # The chain must end at something its owner deleted. A break proves nothing.
            return Kept.MERGED if hop else Kept.SHARED, conversation_id
        if not merged_into:
            # This tombstone does not say whether its row was merged.
            return None if snapshot.exists or 'merged_into' in marker else Kept.UNKNOWN, conversation_id
        conversation_id = merged_into
    return Kept.MERGED, conversation_id


def _why_kept(tx: Any, client: Any, uid: str, names: Iterable[str]) -> Kept | None:
    """Why a copy without words outlives the deletion of these conversations."""
    fates = [_fate(tx, client, uid, name) for name in sorted(names)]
    return next((why for why, _ in fates if why), None) or _too_early(client, uid, {end for _, end in fates}, tx)


def _deleted(tx: Any, client: Any, uid: str, names: set[str]) -> set[str]:
    """The conversations among these that were deleted, now or by an earlier request."""
    return {tombstone.id for tombstone in _tombstones(client, uid, names, tx) if tombstone.exists}


def _sorted(job: dict[str, Any], result: dict[str, Any]) -> bool:
    """Whether the part names every conversation of its speech. Projection names each one as it writes it, so a part
    that stopped halfway, whose words are recognised again, or that lost words to a deletion can lack a living one."""
    return (
        bool(job.get('conversation_ids'))
        and not _dropped(result)
        and (result.get('projection') or {}).get('state') in ('persisted', 'ready')
        and job.get('recovery_state') in (None, 'recovered')
    )


def _unplaced(jobs: Rows, results: Rows, parts: Iterable[str]) -> bool:
    """Whether speech without words in these parts can belong to a conversation that they do not name.

    A part can hold the speech of several recordings. Until projection has sorted all of its words, it names only some
    of them, unless the upload was made for one conversation.
    """
    return any(
        not _sorted(jobs[part], results[part])
        and not (jobs[part].get('projection_binding') or {}).get('target_conversation_id')
        and not _have_words(jobs, results, [part])
        for part in parts
    )


def _owed_words(
    tx: Any, client: Any, uid: str, jobs: Rows, results: Rows, parts: list[str], gone: AbstractSet[str]
) -> Kept | None:
    """Why the audio of deleted parts without words can still feed a living conversation."""
    named = _names(jobs, results, parts)
    if not all(named) or _unplaced(jobs, results, parts):
        return Kept.UNKNOWN  # Without names another purge has erased the job.
    names: set[str] = set().union(*named)
    if any(_fate(tx, client, uid, name)[0] for name in sorted(names - gone)):
        return Kept.CLAIMED
    return next((why for name in sorted(names & gone) if (why := _fate(tx, client, uid, name)[0])), None)


def _rows(tx: Any, client: Any, namespace: str, table: str, parts: Iterable[str]) -> Rows:
    references = [client.collection(f'{namespace}_{table}').document(part) for part in parts]
    found = client.get_all(references, transaction=tx) if references else []
    return {row.id: row.to_dict() or {} for row in found}


def _read(tx: Any, client: Any, namespace: str, intake: dict[str, Any]) -> tuple[Rows, Rows]:
    """The jobs and the results of the parts that an upload still lists."""
    parts = intake.get('segment_ids') or []
    return _rows(tx, client, namespace, 'jobs', parts), _rows(tx, client, namespace, 'results', parts)


def _names(jobs: Rows, results: Rows, parts: Iterable[str]) -> list[set[str]]:
    """The conversations that each part of an upload names. Without its job a part names none."""
    return [_named(jobs[part], results[part]) if jobs[part] else set() for part in parts]


def _lost_unchecked(intake: dict[str, Any], jobs: Rows) -> bool:
    """Whether the upload may have lost a part that no purge asked about, so a living conversation can still need it.

    A worker from before this code trims a part and leaves no mark. The binding of every other part is written once
    and names all the parts of the upload. A job without one proves nothing.
    """
    known = [*(intake.get('segment_ids') or []), *(intake.get(CHECKED) or [])]
    bound = {part: (job.get('projection_binding') or {}).get('segment_ids') for part, job in jobs.items() if job}
    return not bound or not all(
        isinstance(named, list) and part in named and all(name in known for name in named)
        for part, named in bound.items()
    )


def _have_words(jobs: Rows, results: Rows, parts: Iterable[str]) -> bool:
    """Every part is published, or silent. Speech without words, and a part under recovery, need the original, and so
    does a part whose words were dropped. ``recovered`` marks a recovery that gave the part its words."""
    return all(
        (results[part].get('projection') or {}).get('state') == 'ready'
        and not _dropped(results[part])
        and (results[part].get('result') or {}).get('outcome') != 'no_recoverable_speech'
        and jobs[part].get('recovery_state') in (None, 'recovered')
        for part in parts
    )


def _dropped(result: dict[str, Any]) -> bool:
    """Projection drops the words of a part whose conversation has a tombstone. A merge writes that record too.

    It also drops new words for a conversation that its owner has edited. Only the stretch itself says so.
    """
    projection = result.get('projection') or {}
    stretches = [projection, *(result.get('projection_parts') or {}).values()]
    return bool(projection.get('privacy_reason')) or any(row.get('disposition') == 'superseded' for row in stretches)


def _dropped_parts(results: Rows) -> list[str]:
    return [part for part, result in results.items() if _dropped(result)]


def dropped_words(client: Any, namespace: str, uid: str, intake: dict[str, Any]) -> set[Kept]:
    """Why a finished upload's copy must stay: who can still need the parts whose words were dropped."""
    results = _rows(None, client, namespace, 'results', intake.get('segment_ids') or [])
    dropped = _dropped_parts(results)
    return _dropped_fates(None, client, uid, _names(_rows(None, client, namespace, 'jobs', dropped), results, dropped))


def _dropped_fates(tx: Any, client: Any, uid: str, dropped: list[set[str]]) -> set[Kept]:
    reasons: set[Kept] = set()
    for names in dropped:
        fates = {_fate(tx, client, uid, name)[0] for name in sorted(names)}
        # Some deleted conversation is behind every drop. If the part does not name it, nothing says that it was not
        # merged.
        reasons |= {why for why in OWED_WORDS if why in fates} or (set() if None in fates else {Kept.UNKNOWN})
    return reasons


def owed_after_projection(client: Any, namespace: str, uid: str, intake_id: str) -> bool:
    """Whether the slow rotation must leave a finished upload's copy to a living conversation.

    It asks again on each round, and the copy goes once that conversation is deleted. A tombstone that proves nothing
    does not keep it here: such copies went before, and the purge marks the ones that it finds.
    """
    intake = client.collection(f'{namespace}_intakes').document(intake_id).get().to_dict() or {}
    return bool(_owed(intake) or dropped_words(client, namespace, uid, intake) & {Kept.MERGED, Kept.CLAIMED})


def _needed(
    tx: Any, client: Any, namespace: str, uid: str, intake: dict[str, Any], gone: AbstractSet[str]
) -> Kept | None:
    """Why this upload's copy must stay, or None when no living conversation can still need it. Reads only."""
    if owed := _owed(intake):
        return owed
    jobs, results = _read(tx, client, namespace, intake)
    if _lost_unchecked(intake, jobs):
        return Kept.UNKNOWN
    names = _names(jobs, results, jobs)
    named: set[str] = set().union(*names)
    content_ref = sync_content_reference(client, uid, str(intake.get('content_id') or '-'))
    ledger = content_ref.get(transaction=tx).to_dict() or {}
    result: Any = ledger.get('result') if ledger.get('status') == 'completed' else None
    if is_valid_completed_sync_content_result(result) and not result.get('no_recoverable_speech_segments'):
        # Transcribed: the words no longer depend on the copy, unless projection dropped some of them.
        dropped = _dropped_parts(results)
        fates = _dropped_fates(tx, client, uid, _names(jobs, results, dropped))
        needed = next((why for why in OWED_WORDS if why in fates), None)
        if not needed and _unplaced(jobs, results, dropped):
            needed = Kept.UNKNOWN
        return needed or _too_early(client, uid, _deleted(tx, client, uid, named) or gone, tx)
    if intake.get('coalesce_group') or intake.get('coalesce_target'):
        return Kept.COALESCED
    if not all(names):
        return Kept.SHARED
    return Kept.UNKNOWN if _unplaced(jobs, results, jobs) else _why_kept(tx, client, uid, named)


def _waiting(client: Any, uid: str, intake_id: str) -> list[Any]:
    named = _holds(client, uid).where(filter=firestore.FieldFilter('batch_job_id', '==', intake_id))
    return [snapshot.reference for snapshot in named.select(['state']).limit(5).stream()]


def _settle_holds(
    tx: Any, holds: list[Any], intake_id: str, needed: Callable[[], Kept | None]
) -> tuple[Kept | None, dict[Any, dict[str, Any]]]:
    """The reads of one release: which holds still wait on this upload, and why their copies must stay."""
    rows = {hold: hold.get(transaction=tx).to_dict() or {} for hold in holds}
    rows = {
        hold: row
        for hold, row in rows.items()
        if row.get('state') == 'batch_admitted' and row.get('batch_job_id') == intake_id
    }
    if not rows:
        return None, {}
    if any(map(_kept_on_purpose, rows.values())):
        return Kept.RETAINED, rows
    # The upload may have lost the part that this was found for.
    return _owed(*rows.values()) or needed(), rows


def erase_intake(
    client: Any,
    namespace: str,
    uid: str,
    intake_ref: Any,
    gone: Iterable[str],
    *,
    fence: Callable[[Any], None],
    in_transaction: Callable[[Callable[[Any], Any]], Any],
) -> None:
    """Erase the record of a deleted conversation's upload, and release its held copy in the same commit.

    The record is the only link between the two. A copy that a living conversation may still need stays, marked with
    the reason.
    """
    holds = _waiting(client, uid, intake_ref.id)

    def body(tx: Any) -> list[tuple[Kept | None, Kept | None]]:
        fence(tx)

        def needed() -> Kept | None:
            intake = intake_ref.get(transaction=tx).to_dict() or {}
            return _needed(tx, client, namespace, uid, intake, set(gone))

        why, rows = _settle_holds(tx, holds, intake_ref.id, needed)
        tx.delete(intake_ref)
        return _write(tx, rows, why)

    _count(in_transaction(body))


def release_transcribed(
    client: Any,
    namespace: str,
    uid: str,
    intake_ref: Any,
    purged: AbstractSet[str],
    gone: Iterable[str],
    *,
    lane: Any = HELD_LANE,
    fence: Callable[[Any], None],
    in_transaction: Callable[[Callable[[Any], Any]], Any],
) -> None:
    """Before a shared upload loses its deleted parts: release the copy if every other part has its words.

    An upload that loses a part without a result never completes, and the slow rotation would keep the copy for good.
    If another part still needs the audio, the copy is marked, and ``reason_gone`` asks again on each round. What a
    deleted part still owes to a living conversation is also written on the upload, which may have no hold yet.
    """
    holds = _waiting(client, uid, intake_ref.id)
    if not holds and lane != HELD_LANE:
        return

    def body(tx: Any) -> list[tuple[Kept | None, Kept | None]]:
        fence(tx)
        intake = intake_ref.get(transaction=tx).to_dict() or {}
        parts = intake.get('segment_ids') or []
        if not parts:
            return []  # Another purge has erased the record, and settled the copy.
        lost = [part for part in parts if part in purged]

        def needed() -> Kept | None:
            if owed := _owed(intake):
                return owed
            jobs, results = _read(tx, client, namespace, intake)
            names = _names(jobs, results, lost)
            if not _have_words(jobs, results, lost):
                if used := _owed_words(tx, client, uid, jobs, results, lost, set(gone)):
                    return used
            if _lost_unchecked(intake, jobs):
                return Kept.UNKNOWN
            if intake.get('coalesce_group') or intake.get('coalesce_target'):
                return Kept.COALESCED
            early = _too_early(client, uid, _deleted(tx, client, uid, set().union(*names)) or gone, tx)
            if not _have_words(jobs, results, [part for part in parts if part not in purged]):
                return Kept.SHARED_BEFORE_CUTOFF if early else Kept.SHARED
            return early

        why, rows = _settle_holds(tx, holds, intake_ref.id, needed)
        _remember(tx, intake_ref, intake, why if rows else needed(), lost)
        return _write(tx, rows, why)

    _count(in_transaction(body))


def keep_owed_words(client: Any, namespace: str, uid: str, part: Any, conversation_id: str) -> None:
    """Before ``purge_batch_owner`` erases one part of an upload: mark the copy if a living conversation needs the part.

    A manual merge purges its sources there and then. The upload forgets the part, and a later deletion of the other
    parts would find nothing that still needs the audio.
    """

    @firestore.transactional
    def commit(tx: Any, upload: Any, holds: list[Any]) -> list[tuple[Kept | None, Kept | None]]:
        intake = upload.get(transaction=tx).to_dict() or {}
        if not intake:
            return []  # Another purge has erased the record, and settled the copy.

        def needed() -> Kept | None:
            jobs, results = _read(tx, client, namespace, {'segment_ids': [part.id]})
            if _have_words(jobs, results, jobs):
                return None
            return _owed_words(tx, client, uid, jobs, results, list(jobs), {conversation_id})

        why, rows = _settle_holds(tx, holds, upload.id, needed)
        _remember(tx, upload, intake, why if rows else needed(), [part.id])
        return _write(tx, rows, why) if why in OWED_WORDS else []

    uploads = client.collection(f'{namespace}_intakes').where(
        filter=firestore.FieldFilter('segment_ids', 'array_contains', part.id)
    )
    for upload in uploads.select(['lane']).limit(5).stream():
        holds = _waiting(client, uid, upload.id)
        if holds or (upload.to_dict() or {}).get('lane') == HELD_LANE:
            _count(commit(client.transaction(), upload.reference, holds))
