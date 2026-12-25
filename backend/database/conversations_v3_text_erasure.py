"""Erase the words of a recording once its owner has deleted every conversation on it.

``claim_audio_purge`` keeps the recording row, because the row stops a late upload from publishing again.
This empties the row of its words and owes the erasure of its batch rows and files. It decides from evidence
and keeps the words whenever the evidence is missing: words that reached a deleted conversation through our
own error may exist nowhere else.

The caller has claimed the purge, so no more speech lands on the row, and holds the account's audio-deletion
gate, so no legal hold can begin.
"""

from __future__ import annotations

from dataclasses import dataclass
import functools
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from google.cloud import firestore

from config.conversations_v3 import SPEECH_LANDED_FIELD
from config.record_wal_duplicate import AUDIO_PURGE_CUSTODY_FIELDS, MERGE_TARGET_FIELD
from database import conversations, legal_holds, transcript_multipart
from database._client import delete_collection_recursive
from database.batch_kept_files import ERASED, FILES_KEPT, KEPT_FIELD, OWED, STATE_FIELD, file_of
from database import conversations_v3 as store
from database.conversations_v3 import _merged_ids  # pyright: ignore[reportPrivateUsage]
from database.conversation_batch_purge_jobs import arm_fields, job_ref, post_window_job
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.conversation_tombstones import OWNER_DELETED_FIELD, deletion_metadata
from database.go_conversation_purge import merge_end
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from utils.observability.recording_text_reasons import RecordingTextOutcome as Outcome

# Claims are built from the times of the lines they show. This only absorbs how those times are rounded.
EDGE = timedelta(seconds=1)
# Rows one transaction marks. Each takes at most four writes and two transforms.
MARK_BATCH = 50

# Text, bytes, arrays and maps survive only if they are named here. Anything else that is not a flag, a number or
# a time is erased, so a field added later goes too unless someone decides that it holds no words.
KEPT_FIELDS = frozenset(
    {
        *AUDIO_PURGE_CUSTODY_FIELDS,
        STATE_FIELD,
        KEPT_FIELD,
        store.AUDIO_PURGE_INTAKES_FIELD,
        'id',
        'uid',
        'owner_uid',
        'status',
        'source',
        'language',
        'visibility',
        'data_protection_level',
        'client_platform',
        'device_key',
        'capture_device_key',
        'home_hidden_reason',
        'processing_tier',
        'v3_receipt_file',
        'v3_receipt_run',
        'clock',
        'capture_time_trust',
        'record_lane_owner',
        'claims',
        'deleted_spans',
        'recording_pieces',
        'audio_files',
        'sync_live_target',
        'sync_merged_into',
        'sync_merged_from',
        'record_upload_sessions',
        'transcript_corrections_moved_to',
        'v3_claims_transferred_to',
        'v3_backfill_deleted_copies',
        'dream_duplicate_of',
    }
)
KEPT_SUFFIXES = ('_id', '_ids')
KEPT_EXTERNAL = (
    'recording_session_id',
    'recording_origin_id',
    'client_session_id',
    'from_segments_client_session_id',
    'conversation_role',
    'server_batch_only',
)
# Flags that say the erased text is still there.
ERASED_FLAGS = frozenset({'transcript_segments_compressed', 'transcript_parts_present', 'has_photos'})
# Upload receipts: revisions and times that make a repeated upload a no-op.
KEPT_CHILDREN = frozenset({'record_custody_recoveries'})


# Where pictures are stored under a conversation, and the field that says when each was taken.
PICTURES = {'photos': 'created_at', 'screen_frames': 'captured_at'}


class WordsLanded(RuntimeError):
    """Speech reached a recording already marked for erasure: it stays, and the purge stays open."""


class WordsUnreadable(RuntimeError):
    """The stored words cannot be compared with what the owner deleted: they stay, and the purge stays open."""


@dataclass(frozen=True)
class Plan:
    """``owners``: the rows to empty, the recording last. ``kept``: why a row keeps its words.

    ``deletions``: the deleted intervals and the first deletion, which every word is compared with.
    """

    owners: tuple[str, ...] = ()
    kept: tuple[Outcome, ...] = ()
    deletions: tuple[list[tuple[datetime, datetime]], datetime] | None = None


def _assert_gate(uid):
    legal_holds.assert_destructive_gate_still_ours(uid, legal_holds.AUDIO_GATE_KIND)


def _deletions(user, row):
    """The deleted intervals and the first deletion, or None unless the owner made every one of them."""
    spans = row.get('deleted_spans') or []
    deleted_at = []
    for cid in {span.get('conversation_id') for span in spans}:
        tombstone = (user.collection(TOMBSTONES).document(cid).get().to_dict() or {}) if cid else {}
        if tombstone.get(OWNER_DELETED_FIELD) is not True or not isinstance(tombstone.get('deleted_at'), datetime):
            return None
        deleted_at.append(tombstone['deleted_at'])
    if not spans or not all(isinstance(span.get(edge), datetime) for span in spans for edge in ('start', 'end')):
        return None
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted((span['start'], span['end']) for span in spans):
        if merged and start <= merged[-1][1]:
            start, end = merged[-1][0], max(merged.pop()[1], end)
        merged.append((start, end))
    return merged, min(deleted_at)


def _deleted(spans, start, end) -> bool:
    return any(left - EDGE <= start and end <= right + EDGE for left, right in spans)


def _spoken(uid, row):
    """When each stored word group was spoken. Raises ValueError for a transcript that cannot be read here."""
    raw = row.get('transcript_segments') or []
    if isinstance(raw, dict) and not transcript_multipart.is_multipart(raw):
        raise ValueError('transcript stored outside Firestore, which a private recording never is')
    compressed = bool(row.get('transcript_segments_compressed'))
    origin = row.get('started_at') or row.get('recorded_start')
    for segment in conversations.decode_transcript_segments_verified(uid, raw, compressed):
        if not isinstance(segment, dict) or not isinstance(origin, datetime):
            raise ValueError('transcript line without a time')
        if str(segment.get('text') or '').strip():
            start = float(segment.get('start') or 0)
            end = max(float(segment.get('end') or 0), start)
            yield origin + timedelta(seconds=start), origin + timedelta(seconds=end)


def _taken(ref):
    """When each picture under a conversation was taken; None for one that does not say."""
    for child, field in PICTURES.items():
        for picture in ref.collection(child).select([field]).stream():
            at = (picture.to_dict() or {}).get(field)
            yield at if isinstance(at, datetime) else None


def _reason_to_keep(uid, row, spans, first_deletion, taken=()) -> Outcome | None:
    """Every word and picture must lie in what the owner deleted, and the words must have been there by then."""
    landed = row.get(SPEECH_LANDED_FIELD)
    if isinstance(landed, datetime) and landed > first_deletion:
        return Outcome.KEPT_LANDED_AFTER_DELETE
    try:
        for start, end in _spoken(uid, row):
            if not _deleted(spans, start, end):
                return Outcome.KEPT_OTHER_WORDS
    except transcript_multipart.MultipartReadExpired:
        raise  # A slow read, not a broken transcript: the purge is tried again.
    except ValueError as error:
        raise WordsUnreadable('stored transcript of a deleted recording') from error
    if not all(at and _deleted(spans, at, at) for at in taken):
        return Outcome.KEPT_OTHER_PICTURES
    return None


def _merged_sources(rid, row, read):
    """The merged rows that lead here and that nothing else shows. Each still holds its own copy of its words."""
    for source in _merged_ids(row, rid):
        merged = read(source).to_dict() or {}
        if merged.get('claims') or merged.get('v3_backfill_run') or merged.get(MERGE_TARGET_FIELD) not in (None, rid):
            continue
        if merge_end(source, merged, lambda cid: read(cid).to_dict() or {}, stop=rid) == rid:
            yield source


def plan(uid, rid, *, dispatched, firestore_client=None) -> Plan:
    """Decide whose words go, and record it with the batch purge each of those rows owes.

    The purge is the same first and delayed pass that a deleted conversation owes. The recording is marked last,
    so a recording marked OWED proves that its sources are marked too. Where purges are not ``dispatched`` the
    caller runs them itself.
    """
    client = firestore_client or store.get_firestore_client()
    user = client.collection('users').document(uid)
    rows = user.collection('conversations')

    @functools.cache
    def read(cid):
        return rows.document(cid).get()

    row = read(rid).to_dict() or {}
    if row.get(STATE_FIELD) in (ERASED, FILES_KEPT):
        return Plan()  # Settled before; only the pending bit was left.
    if row.get(STATE_FIELD) == OWED:
        # An earlier attempt decided this. ``empty_row`` compares the words once more before they go.
        sources = [cid for cid in _merged_ids(row, rid) if (read(cid).to_dict() or {}).get(STATE_FIELD) == OWED]
        return Plan(owners=(*sources, rid), deletions=_deletions(user, row))
    if row.get('sync_merged_into'):
        return Plan(kept=(Outcome.KEPT_MERGED,))  # They go with the recording this one leads to.
    deletions = _deletions(user, row)
    if deletions is None:
        return Plan(kept=(Outcome.KEPT_NO_OWNER_EVIDENCE,))
    reason = _reason_to_keep(uid, row, *deletions, taken=_taken(rows.document(rid)))
    if reason:
        return Plan(kept=(reason,))
    reasons = {
        source: _reason_to_keep(uid, read(source).to_dict() or {}, *deletions, taken=_taken(rows.document(source)))
        for source in _merged_sources(rid, row, read)
    }
    owners = [*(source for source, why in reasons.items() if why is None), rid]

    @track_queue_transaction(firestore.transactional)
    def mark(tx, batch):
        snapshots = {cid: rows.document(cid).get(transaction=tx) for cid in batch}
        if any(snapshot.update_time != read(cid).update_time for cid, snapshot in snapshots.items()):
            raise store.Conflict('recording_changed')
        intents = {cid: user.collection(TOMBSTONES).document(cid).get(transaction=tx).exists for cid in batch}
        owed = {cid: job_ref(client, uid, cid).get(transaction=tx).exists for cid in batch} if dispatched else {}
        for cid, snapshot in snapshots.items():
            if not intents[cid]:
                # The batch purge requires the conversation's deletion intent.
                intent = deletion_metadata(cid, snapshot.to_dict() or {}, datetime.now(timezone.utc))
                tx.set(user.collection(TOMBSTONES).document(cid), intent)
            if dispatched:
                if not owed[cid]:
                    stage_queue_rows(tx, 'conversation_batch_purge', 'in')
                for ref, fields in (
                    (job_ref(client, uid, cid), arm_fields(uid, cid)),
                    post_window_job(client, uid, cid),
                ):
                    tx.set(ref, fields, merge=True)
            tx.update(rows.document(cid), {STATE_FIELD: OWED})

    _assert_gate(uid)
    for start in range(0, len(owners), MARK_BATCH):
        mark(client.transaction(), owners[start : start + MARK_BATCH])
    return Plan(owners=tuple(owners), kept=tuple(why for why in reasons.values() if why), deletions=deletions)


def _keeps(field, value) -> bool:
    if field in ERASED_FLAGS:
        return False
    if value is None or isinstance(value, (bool, int, float, datetime)):
        return True
    return field in KEPT_FIELDS or field.endswith(KEPT_SUFFIXES)


def without_words(row: Mapping[str, Any]) -> dict[str, Any]:
    """The update that leaves only what makes the deletion stick: ids, times, flags, claims and lineage."""
    patch: dict[str, Any] = {
        firestore.Client.field_path(field): firestore.DELETE_FIELD
        for field, value in row.items()
        if not _keeps(field, value)
    }
    external = row.get('external_data')
    empty = {'structured': {}, 'transcript_segments': []}
    if isinstance(external, dict):
        empty['external_data'] = {key: external[key] for key in KEPT_EXTERNAL if key in external}
    for field, value in empty.items():
        patch.pop(field, None)
        if field in row and row[field] != value:
            patch[field] = value
    return patch


def holds_words(patch: Mapping[str, Any]) -> bool:
    """Whether a write would leave on an emptied row what its erasure took off."""
    return bool(without_words(patch))


def empty_row(uid, cid, deletions, *, firestore_client=None) -> None:
    """Take the words off one row marked OWED. Safe to repeat.

    The transaction reads the hold and the gate, and compares the words with ``deletions`` again: an earlier attempt
    may have marked the row long ago.
    """
    client = firestore_client or store.get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(cid)
    kind = legal_holds.AUDIO_GATE_KIND

    @firestore.transactional
    def empty(tx):
        token = legal_holds.current_destructive_operation_token(uid, kind=kind)
        legal_holds.assert_destructive_operation_transaction(tx, client, uid=uid, kind=kind, token=token)
        row = ref.get(transaction=tx).to_dict() or {}
        if row.get(STATE_FIELD) != OWED or not row.get('deleted') or row.get('claims'):
            raise store.Conflict('recording_changed')
        patch = without_words(row)
        if patch and (deletions is None or _reason_to_keep(uid, row, *deletions)):
            raise WordsLanded('a deleted recording got words before it was emptied')
        if patch:
            tx.update(ref, patch)

    _assert_gate(uid)
    empty(client.transaction())


def erase_children(uid, cid, *, firestore_client=None) -> None:
    """Erase the children and the corrections of an emptied row. Safe to repeat."""
    client = firestore_client or store.get_firestore_client()
    user = client.collection('users').document(uid)
    for child in user.collection('conversations').document(cid).collections():
        if child.id not in KEPT_CHILDREN:
            _assert_gate(uid)
            delete_collection_recursive(child, client=client)
    _assert_gate(uid)
    user.collection('transcript_corrections').document(cid).delete()


def files_owed(uid, owners, *, firestore_client=None) -> bool:
    """Whether the first batch purge of any of these rows has yet to finish. A finished one is gone."""
    client = firestore_client or store.get_firestore_client()
    return any(snapshot.exists for snapshot in client.get_all([job_ref(client, uid, cid) for cid in owners]))


def settle(uid, owners, *, firestore_client=None) -> tuple[list[str], list[str]]:
    """Write the last state of every emptied row, the recording last. Return the states, and why batch units stay.

    ERASED says that nothing is left anywhere. A recording never says so while a file of its own, or of a row merged
    into it, is still kept.
    """
    client = firestore_client or store.get_firestore_client()
    rows = store.user_conversations(client, uid)

    @firestore.transactional
    def write(tx):
        found = {cid: rows.document(cid).get(transaction=tx).to_dict() or {} for cid in owners}
        left = {cid: without_words(row) for cid, row in found.items()}
        if any('transcript_segments' in patch for patch in left.values()):
            raise store.Conflict('recording_changed')  # Some writer put words on the row again.
        kept = {cid: row.get(KEPT_FIELD) or [] for cid, row in found.items()}
        own = {file_of(link) for link in kept[owners[-1]]}
        merged = {file_of(link): link for cid in owners for link in kept[cid] if file_of(link) not in own}
        kept[owners[-1]] = [*kept[owners[-1]], *merged.values()]
        for cid, links in kept.items():
            state = {STATE_FIELD: FILES_KEPT, KEPT_FIELD: links} if links else {STATE_FIELD: ERASED}
            tx.update(rows.document(cid), {**left[cid], **state})
        units = [entry['reason'] for entry in kept[owners[-1]] if entry.get('unit')]
        return [FILES_KEPT if links else ERASED for links in kept.values()], units

    return write(client.transaction())
