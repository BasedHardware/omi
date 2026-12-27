"""Whether the stored original of an upload may be erased. One file can hold words of several conversations.

This only reads. Whoever erases asks twice: for its list, and right before it erases, inside ``storage.audio_purge_gate``.
It erases exactly the version in the answer (``audio_purge.delete_generation``), so links that change meanwhile keep the
file. Nothing is remembered between two questions: a run that broke off asks again.

``MAY_GO`` needs proof of all of it. Every conversation that the file is linked to was deleted by its owner, with a whole
mark. Nothing holds the file or the account. All sound of the file has become text, and its links are complete.
``MUST_STAY`` says that something needs the file, ``UNKNOWN`` that the proof is missing or could not be read. Both leave
it. ``reason`` is one of a few words for a counter, never an ID.
"""

import json
import logging
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from itertools import chain
from typing import Any, NamedTuple

from google.api_core.exceptions import NotFound

from database import archive_links, conversation_tombstones, legal_holds
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.conversations.lifecycle_clocks import utc

logger = logging.getLogger(__name__)

MAY_GO, MUST_STAY, UNKNOWN = 'may_go', 'must_stay', 'unknown'
# storage.LATE_PIECES: sound of a late upload that went to Go. Nothing on the file says what became of it.
LATE_PIECES = 'late_rollover_pieces'
Objections = Iterator[tuple[str, str]]


class Answer(NamedTuple):
    verdict: str
    reason: str
    generation: int | None = None
    metageneration: int | None = None


def original(client: Any, uid: str, blob: Any) -> Answer:
    """The answer for one stored version of an original."""
    unknown = None
    try:
        blob.reload(timeout=10, retry=None)
        for verdict, reason in chain(
            _held(client, uid, blob), _unfinished(client, uid, blob), _still_needed(client, uid, blob)
        ):
            if verdict == MUST_STAY:
                return Answer(MUST_STAY, reason)  # Whatever else is not known.
            unknown = unknown or reason
    except NotFound:
        return Answer(UNKNOWN, 'gone')
    except Exception as error:
        logger.warning('event=sound_erasure_rule outcome=read_failed error_type=%s', type(error).__name__)
        return Answer(UNKNOWN, 'read_failed')
    if unknown:
        return Answer(UNKNOWN, unknown)
    return Answer(MAY_GO, 'all_deleted', int(blob.generation), int(blob.metageneration))


def _held(client: Any, uid: str, blob: Any) -> Objections:
    if not blob.name.startswith((f'raw-mobile-batch/{uid}/', f'raw-sync/{uid}/')):
        yield UNKNOWN, 'no_original'
    until = blob.retention_expiration_time
    if blob.temporary_hold or blob.event_based_hold or (until is not None and until > datetime.now(timezone.utc)):
        yield MUST_STAY, 'file_held'
    try:
        legal_holds.assert_account_deletion_permitted(uid, firestore_client=client)
    except legal_holds.LegalHoldActive:
        yield MUST_STAY, 'legal_hold'
    if account_deletion_blocks_user_work(uid, firestore_client=client, fresh=True):
        yield MUST_STAY, 'account_deleting'  # It goes with the account, or stays when its owner keeps the account.


def _unfinished(client: Any, uid: str, blob: Any) -> Objections:
    """Sound of the file that is not text yet, and links that may be missing.

    The final links are written when the last sound of an upload has its result (``archive_followup``). Until then, and
    for a second upload with the same file, a row waits.
    """
    metadata = blob.metadata or {}
    if archive_links.waits_for(client, blob.name):
        yield MUST_STAY, 'upload_unfinished'
    if archive_links.FINAL not in metadata:
        yield UNKNOWN, 'no_final_links'  # Stored before 25 December 2026, or by an old app.
    if metadata.get(archive_links.UNCERTAIN) in (archive_links.INCOMPLETE, archive_links.LEGACY):
        yield UNKNOWN, 'links_incomplete'
    if LATE_PIECES in metadata:
        yield UNKNOWN, 'late_pieces'


def _links(metadata: dict[str, Any]) -> set[str]:
    listed = json.loads(metadata.get('conversation_ids') or '[]')
    if not isinstance(listed, list) or not all(isinstance(link, str) and link and '/' not in link for link in listed):
        raise ValueError('invalid archive linkage')
    sent_to = metadata.get('conversation_id')
    return {
        *listed,
        *archive_links.final_ids(metadata),
        *([] if sent_to in (None, '', 'multiple', 'unknown') else [sent_to]),
    }


def _still_needed(client: Any, uid: str, blob: Any) -> Objections:
    try:
        links = _links(blob.metadata or {})
    except (TypeError, ValueError):
        yield UNKNOWN, 'links_unreadable'
        return
    if not links:
        yield UNKNOWN, 'no_links'
    for link in sorted(links):
        yield from _about_a_conversation(client, uid, link)


def _about_a_conversation(client: Any, uid: str, link: str) -> Objections:
    try:
        end, state = archive_links.end_of(client, uid, link)
    except archive_links.UnresolvedRedirect:
        yield UNKNOWN, 'merge_unresolved'
        return
    snapshot = client.collection('users').document(uid).collection('conversations').document(end).get()
    if (snapshot.to_dict() or {}).get('recording'):
        yield from _about_a_recording(client, uid, snapshot)
    elif state == 'live':
        yield MUST_STAY, 'conversation_lives'
    else:
        yield from _about_a_mark(client, uid, end)


def _about_a_mark(client: Any, uid: str, conversation_id: Any) -> Objections:
    """Whether the owner deleted this conversation. A merge leaves a mark too, and so does a delete by a service."""
    known = isinstance(conversation_id, str) and conversation_id and '/' not in conversation_id
    mark = conversation_tombstones.deletion_of(client, uid, conversation_id) if known else None
    if mark is None:
        yield UNKNOWN, 'no_mark'
    elif mark.get('legal_hold_deferred') is True:
        yield MUST_STAY, 'legal_hold'
    elif mark.get(conversation_tombstones.ERASES_VOICE_SAMPLES) is not True or utc(mark.get('deleted_at')) is None:
        yield UNKNOWN, 'mark_incomplete'


def _about_a_recording(client: Any, uid: str, snapshot: Any) -> Objections:
    """A v3 recording has no mark of its own. Its owner deletes the conversations that were made of it."""
    from database.conversations_v3_row_codec import decode_row

    row = decode_row(uid, snapshot) or {}
    if row.get('claims'):
        yield MUST_STAY, 'conversation_lives'
    if row.get('v3_pending') or row.get('v3_backfill_run') or row.get('status') != 'completed':
        yield MUST_STAY, 'recording_unfinished'
    cuts = row.get('deleted_spans') or []
    if not cuts:
        yield UNKNOWN, 'no_mark'
    for conversation_id in sorted({str(cut.get('conversation_id') or '') for cut in cuts}):
        yield from _about_a_mark(client, uid, conversation_id)
    if not _all_cut(row, cuts):
        yield MUST_STAY, 'words_left'


def _all_cut(row: dict[str, Any], cuts: list[dict[str, Any]]) -> bool:
    """Whether each line of the recording lies in deleted time. A line outside belongs to nobody, and nobody deleted it."""
    lines = [line for line in row.get('transcript_segments') or [] if str(line.get('text') or '').strip()]
    origin = utc(row.get('started_at')) or utc(row.get('recorded_start'))
    if lines and origin is None:
        return False
    parts = sorted((utc(cut['start']), utc(cut['end'])) for cut in cuts)
    joined: list[tuple[Any, Any]] = []
    for start, end in parts:
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(end, joined[-1][1]))
        else:
            joined.append((start, end))
    for line in lines:
        start = float(line.get('start') or 0)
        first, last = (origin + timedelta(seconds=at) for at in (start, max(start, float(line.get('end') or 0))))
        if not any(begin <= first and last <= end for begin, end in joined):
            return False
    return True
