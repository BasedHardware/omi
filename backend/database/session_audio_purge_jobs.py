"""Erasures of stored conversation audio that a write may outlive.

An upload or a copy that was allowed before a delete can land after the delete has erased its prefix. So the
delete itself owes two more erasures of every prefix it erased, about an hour and about a day later, whoever
the writer was. It writes them in the commit that authorizes the first one. A v3 delete commits twice, for the
card and later for a recording that lost its last card, and the second row replaces the first. A manual merge
owes the same for each source it removes, and for its target when it is rolled back.

A Go playable-audio save owes the same for its target before its first upload, and retires it once the target
is still live after its last one. That covers an account wipe, where the target goes without a delete of its own,
and a save that broke off before its uploads were recorded, when nobody saves that session again.

A deleted card's row also names the recordings it was cut from. Their stored audio can still hold its sound, so the
first pass that may erase makes their Go sessions owe a save, which leaves the deleted time out.

Only explicit originals rows revisit archive links. A chunk pass leaves memories and tasks alone.
These rows are separate from ``conversation_erasure_jobs``, whose
older runners would ignore the flag and cascade. Outcomes per target and mixed-version behaviour:
docs/listen_pusher_pipeline/changes/2026-12-23-go-session-audio-purge.md.
"""

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable
from uuid import uuid4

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
    UNLISTED,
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
# How long a run waits for a save that records what an unfinished one wrote. No staged copy lives longer.
UNRECORDED_FOR = timedelta(days=30)
# The recordings of a deleted card whose sessions do not owe a save for it yet.
CUT_RECORDINGS = 'cut_recordings'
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


def _owed_by_delete(transaction: Any, client: Any, uid: str, conversation_id: str) -> dict[str, Any]:
    return _delete_ref(client, uid, conversation_id).get(transaction=transaction).to_dict() or {}


def covered_by_delete(transaction: Any, client: Any, uid: str, conversation_id: str) -> list[str]:
    """The ids the row of this conversation's delete still covers."""
    return _owed_by_delete(transaction, client, uid, conversation_id).get('conversation_ids') or []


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
    source names the conversation it merged into. So does one cut from another recording too, which still owes a save.
    """

    def replaceable(card: str) -> bool:
        row = _owed_by_delete(transaction, client, uid, card)
        return row.get('conversation_ids') == [card] and set(row.get(CUT_RECORDINGS) or []) <= {recording_id}

    ids = [card for card in dict.fromkeys(cards) if isinstance(card, str) and card and card != recording_id]
    return [card for card in ids[-MAX_CARDS:] if replaceable(card)]


def schedule(
    writer: Any,
    client: Any,
    uid: str,
    sources: Iterable[Any],
    conversation_id: str,
    covered: list[str],
    cards: Iterable[str] = (),
    recordings: Iterable[str] = (),
) -> None:
    """Owe the later erasures of a deleted conversation and its merged sources, in the delete's own commit.

    The conversation comes last, because merges copy from the sources into it. ``covered`` is what
    ``covered_by_delete`` read in this same transaction. A repeated delete can find the conversation gone, and its
    sources with it, so a row that is already owed only gains ids and keeps its clocks. ``cards`` are the
    ``replaceable_cards`` of a recording without such a row: the new row covers them, so theirs go. ``recordings`` are
    what a deleted card was cut from. A merge removes a source without them: nothing was deleted from its sound.
    """
    cards, recordings = list(cards), list(recordings)
    named = [cid for cid in [*sources, *cards] if isinstance(cid, str) and cid and '/' not in cid]
    ids = [*(cid for cid in dict.fromkeys([*covered, *named]) if cid != conversation_id), conversation_id]
    ref = _delete_ref(client, uid, conversation_id)
    if not covered:
        writer.set(ref, {**_row(uid, ids, PASSES[0]), **({CUT_RECORDINGS: recordings} if recordings else {})})
    elif ids != covered or recordings:
        cut = {CUT_RECORDINGS: firestore.ArrayUnion(recordings)} if recordings else {}
        writer.update(ref, {'conversation_ids': ids, **cut})
    for card in cards:
        writer.delete(_delete_ref(client, uid, card))


def owe(
    uid: str,
    conversation_id: str,
    *,
    due_in_seconds: float = PASSES[0].total_seconds(),
    save: dict[str, str] | None = None,
) -> str:
    """Owe the erasure of what the caller is about to upload; returns the id only the caller can retire.

    ``save`` names its session, so that a run can ask whether anybody recorded the upload.
    """
    job = uuid4().hex
    row = _row(uid, [conversation_id], timedelta(seconds=due_in_seconds))
    _ref(get_firestore_client(), job).create({**row, **({'save': save} if save else {})})
    return job


class UploadBeingErased(Exception):
    """A run has begun to erase this upload, so nothing may be recorded with the help of it."""


def note(job: str, *, kept: Iterable[str] = (), leans: Iterable[dict[str, Any]] = ()) -> bool:
    """Tell the runs of a save's row what else its uploads are needed for. False when that row is gone: from then on
    nobody erases them (``claim``), but its last run can have erased some.

    ``kept``: files that no run may erase while their conversation is there. ``leans``: pieces, each with its
    ``session`` and ``origin``, that are about to be recorded with sound of a ``file``. A run then asks about them too.
    """
    client = get_firestore_client()
    ref = _ref(client, job)

    @firestore.transactional
    def write(transaction: firestore.Transaction) -> bool:
        save = (ref.get(transaction=transaction).to_dict() or {}).get('save')
        if not save:
            return False
        new = [lean for lean in leans if lean not in (save.get('leans') or [])]
        if {lean['file'] for lean in leans} & (set(save.get('erased') or []) - set(save.get('kept') or [])):
            raise UploadBeingErased
        changes: dict[str, Any] = {}
        if new:
            changes['save.leans'] = [*(save.get('leans') or []), *new]
        if more := set(kept) - set(save.get('kept') or []):
            changes['save.kept'] = sorted({*(save.get('kept') or []), *more})
        if changes:
            transaction.update(ref, changes)
        return True

    return run_transactional(client, write, transient=True)


def claim(job: str, files: Iterable[str], known: Iterable[dict[str, Any]] = ()) -> set[str]:
    """Which of these uploads the caller may erase now. From here on no save records anything with the help of them.

    A file that somebody needs, by a note that is not among the ``known`` ones, stays. So does each one once the row is
    gone: whoever needs it could not say so any more.
    """
    client = get_firestore_client()
    ref = _ref(client, job)

    @firestore.transactional
    def take(transaction: firestore.Transaction) -> set[str]:
        save = (ref.get(transaction=transaction).to_dict() or {}).get('save')
        if not save:
            return set()
        new = {lean['file'] for lean in save.get('leans') or [] if lean not in known}
        free = set(files) - new - set(save.get('kept') or [])
        if free:
            transaction.update(ref, {'save.erased': sorted({*(save.get('erased') or []), *free})})
        return free

    return run_transactional(client, take, transient=True)


def retire(job: str) -> None:
    client = get_firestore_client()
    ref = _ref(client, job)
    run_transactional(client, firestore.transactional(lambda transaction: transaction.delete(ref)), transient=True)


def _erasable(client: Any, uid: str, conversation_id: str, deleted_id: str) -> bool:
    """Whether nobody can own audio stored under this conversation any more. ``deleted_id``: what the row is for.

    A merge can remove a row without a tombstone, so an absent row counts. One with a card, a backfill, speech
    still to be placed or another recording's custody does not. Neither does a redirect, even with a tombstone:
    its survivor may still play the source's audio. It counts once the survivor's own purge has marked it,
    unless it leads to a live conversation. A source that no living conversation listed when its erasure was decided
    does not count once one does.
    """
    user = client.collection('users').document(uid)

    def read(cid: str) -> dict[str, Any]:
        fields = ['deleted', 'sync_merged_into', 'v3_audio_erased', 'claims', 'v3_pending', 'v3_backfill_run']
        snapshot = user.collection('conversations').document(cid).get(field_paths=[*fields, MERGE_TARGET_FIELD])
        # A live row can lack them all, and must not read as a missing one.
        return {'deleted': False, **(snapshot.to_dict() or {})} if snapshot.exists else {}

    row, mark = read(conversation_id), user.collection(TOMBSTONES).document(conversation_id).get()
    if row.get('claims') or row.get('v3_pending') or row.get('v3_backfill_run'):
        return False
    if row.get(MERGE_TARGET_FIELD) not in (None, deleted_id):
        return False
    if row.get('sync_merged_into') and row.get('v3_audio_erased') is not True:
        return False
    redirect = row if row else moved_by_its_mark(mark)
    if redirect.get('sync_merged_into'):
        if merge_end(conversation_id, redirect, read) is not None:
            return False
    elif row and not mark.exists:
        return False
    decided = mark.to_dict() or {}
    if not decided.get(UNLISTED):
        return True
    from database.merged_sources import listed_by_a_living

    return not listed_by_a_living(client, uid, conversation_id, str(decided.get(ERASED_WITH)))


def _recorded_under(client: Any, uid: str, recordings: list[str]) -> list[str]:
    """These recordings and every one merged into them: a Go session keeps the conversation it recorded into."""
    rows = client.collection('users').document(uid).collection('conversations')
    merged = [rows.document(rid).get(field_paths=['sync_merged_from']).to_dict() or {} for rid in recordings]
    return list(dict.fromkeys([*recordings, *(cid for row in merged for cid in row.get('sync_merged_from') or [])]))


def _original_schedule(at):
    return {'original_due': at, 'original_overdue_at': at + OVERDUE_AFTER}


def owe_originals(uid, cid, outcome):
    client = get_firestore_client()
    job = hashlib.sha256(f'originals\x00{uid}\x00{cid}'.encode()).hexdigest()[:40]
    ref = _ref(client, job)
    now = _now()

    def arm(tx):
        previous = ref.get(transaction=tx, timeout=5).to_dict() or {}
        if previous.get('original_due'):
            # A runner may have released the gate and still be committing its decision.
            tx.update(ref, {'rechecked_at': now})
            return False
        if previous and outcome == 'shared':
            return False
        # Distinct payload and clocks: chunk-only consumers cannot retire this row.
        fields = dict(originals=True, original_owner=uid, original_id=cid, armed_at=now, last_outcome=outcome)
        if outcome == 'open':
            fields.update(_original_schedule(now + timedelta(minutes=10)), original_open=now)
        tx.set(ref, fields)
        return True

    if run_in_transaction(client, arm):
        ORIGINAL_DECISIONS.labels('opened').inc()
        if outcome == 'shared':
            ORIGINAL_DECISIONS.labels('shared').inc()


def _run_originals(client, snapshot, row, sweep):
    uid, cid = row['original_owner'], row['original_id']
    if not row.get('dispatched_at') or not row.get('original_due'):
        return 'superseded'
    now = _now()
    delay = min(86400, 600 * 2 ** min(row.get('round', 0) + 1, 8))
    try:

        def allowed():
            return snapshot.reference.get().update_time == snapshot.update_time and _erasable(client, uid, cid, cid)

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
                'dispatched_at': firestore.DELETE_FIELD,
                'last_outcome': outcome,
                'attempts': 0,
                'round': row.get('round', 0) + int(outcome == 'open'),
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
    owe_saves: Callable[[str, list[str]], None],
    erase_unrecorded: Callable[[str, str, str, dict[str, Any]], bool | None] | None = None,
    firestore_client: Any = None,
    sweep_originals: Any = None,
) -> str:
    """Run one dispatched obligation. Raises on a retryable failure, which leaves it owed.

    ``erase`` takes the account gate, which refuses under a legal hold or an account wipe. It is idempotent,
    so a duplicate run is harmless and needs no lease. It cannot use up a later pass either: the age of the
    row, and not the number of runs, decides what is still owed. ``erase_unrecorded`` gets the uploads of an unfinished
    save whose conversation is still there, and answers whether that is settled, or None while nobody can tell.
    ``owe_saves`` gets the conversations whose Go sessions recorded what a deleted card was cut from. Until it returns,
    the row keeps them.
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
    uid, conversation_ids, armed_at = str(row['uid']), list(row['conversation_ids']), row['armed_at']
    cut = row.get(CUT_RECORDINGS)
    started = _now()

    def finish(outcome: str, fields: dict[str, Any] | None = None) -> str:
        @firestore.transactional
        def commit(transaction):
            current = ref.get(transaction=transaction).to_dict() or {}
            # A repeated delete added ids or recordings that this pass did not see. The redrive of its dispatch does.
            seen = {'conversation_ids': conversation_ids, CUT_RECORDINGS: cut}
            if int(current.get('generation') or 0) != generation or any(current.get(k) != v for k, v in seen.items()):
                return 'superseded'
            if fields is None:
                transaction.delete(ref)
            else:
                transaction.update(ref, {**fields, 'attempts': 0, 'last_outcome': outcome})
            return outcome

        return run_transactional(client, commit, transient=True)

    from database.conversation_tombstones import MergeDepthExceeded

    erasable = []
    for cid in conversation_ids:
        try:
            if _erasable(client, uid, cid, conversation_ids[-1]):
                erasable.append(cid)
        except MergeDepthExceeded:
            from database.merged_sources import SOURCES

            SOURCES.labels('kept', 'hop_limit').inc()
    settled = True
    try:
        if erasable:
            erase(uid, erasable)
        elif row.get('save') and erase_unrecorded is not None:
            settled = erase_unrecorded(uid, conversation_ids[-1], job, row['save'])
    except LegalHoldActive:
        return finish('held', _due(_now() + timedelta(seconds=HOLD_RECHECK_SECONDS)))
    except Exception as error:
        if not lost_gate_to_peer(error, uid):
            raise
        return finish('busy', {'due_at': _now() + timedelta(seconds=BUSY_RETRY_SECONDS)})
    if settled is None or not settled and started < armed_at + UNRECORDED_FOR:
        # Soon when nobody could tell: an erasure that broke off holds the session's saves back until a run has ended it.
        return finish('unrecorded', _due(_now() + PASSES[0 if settled is None else 1]))
    told: dict[str, Any] = {}
    if cut:
        owe_saves(uid, _recorded_under(client, uid, cut))
        told = {CUT_RECORDINGS: firestore.DELETE_FIELD}
    later = [armed_at + after for after in PASSES if armed_at + after > started]
    return finish('erased' if erasable else 'kept', {**_due(later[0]), **told} if later else None)
