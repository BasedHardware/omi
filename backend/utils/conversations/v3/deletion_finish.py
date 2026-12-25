"""Finish an owner's delete that arrived while its recording was still being processed.

``release_claims`` arms the audio purge only on a finished recording with no other card. A recording that was
still open, still pending or failed at that moment kept its sound for good. Every owner delete now also leaves a
wait (``database/recording_deletions.py``), and each v3 sweep looks at the waits before the audio purges: once
nothing but deleted speech is left it sets ``v3_audio_purge_pending``. ``service.purge_audio`` then erases as for
any other delete, with every gate of its own. This module erases nothing.

It judges the recording's stored state, whoever wrote it, so no writer of ``status``, ``v3_pending`` or
``claims`` has to know about it. Anything it cannot read, place or prove stays.

``CONVERSATIONS_V3_FINISH_OWNER_DELETIONS=off`` stops the step. Deletes keep leaving their waits, so turning it
on again catches up.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from functools import partial
import logging
import zlib

from prometheus_client import Counter

from config.refactor_modes import default_on
from database import legal_holds, recording_deletions
from database.go_conversation_purge import GO_SESSION_BINDING
from database.transcript_multipart import InvalidMultipartTranscript
from database.transcript_pointer import TranscriptBlobAbsent, TranscriptSegmentsDecodeError, TranscriptShredded
from utils.batch_pipeline import empty_transcription
from utils.conversations.fragment_visibility import BATCH_RECORD_OWNERS
from utils.conversations.v3 import metrics, policy
from utils.executors import db_executor, run_blocking
from utils.sync.capture_end import units_landed

logger = logging.getLogger(__name__)

PAGE = 1000
# A finished recording: time for a landing that is under way to show. An unfinished one: nobody writes to a
# live recording for a day, so whatever should have finished it is not coming.
FINISHED_QUIET = timedelta(minutes=15)
UNFINISHED_QUIET = timedelta(hours=24)
# Every sweep looks at a young wait; an older one gets one sweep an hour.
EVERY_SWEEP_FOR = timedelta(hours=1)
SWEEP_MINUTES = 5
OVERDUE = timedelta(hours=48)
# Words outside the delete, or another card, may keep a recording for good. The noted deletions stay, and a
# later delete on the recording starts a new wait.
KEPT_FOR = timedelta(days=30)
# The builder's edges move by less than this between two transcriptions of the same line.
EDGE = timedelta(seconds=1)


class Reason(StrEnum):
    FINISHED = 'finished'  # The sound is erased.
    ARMED = 'armed'  # This look owed the erasure to the audio purge.
    WAITING = 'waiting'  # Armed and not erased yet, or not quiet for long enough.
    OUTSIDE_WORDS = 'outside_words'  # Words the owner did not delete, or that arrived after the delete.
    LIVING_CLAIM = 'living_claim'  # Another card uses the recording.
    HELD = 'held'  # Legal hold.
    UNREADABLE = 'unreadable'  # The words, a time or the hold state could not be read.
    UNHEARD = 'unheard'  # Sound that has not been transcribed yet.
    NOT_OURS = 'not_ours'  # Gone, merged away, a backfill, or not a recording. Never erased from here.


# Never overdue: done, or kept on purpose.
SETTLED = frozenset(
    {Reason.FINISHED, Reason.ARMED, Reason.OUTSIDE_WORDS, Reason.LIVING_CLAIM, Reason.HELD, Reason.NOT_OURS}
)

OWNER_DELETIONS = Counter(
    'omi_conversations_v3_owner_deletions_total',
    'Owner deletes that wait for their recording to finish, one count per look: why, and whether the delete is '
    'older than 48 hours and still owed',
    ['reason', 'age'],
)
for _reason in Reason:
    OWNER_DELETIONS.labels(_reason.value, 'recent')
    if _reason not in SETTLED:
        OWNER_DELETIONS.labels(_reason.value, 'overdue')


@dataclass(frozen=True)
class Verdict:
    reason: Reason
    arm: bool = False
    drop: bool = False
    forget: bool = False


def enabled() -> bool:
    return default_on('CONVERSATIONS_V3_FINISH_OWNER_DELETIONS')


def unheard(row: Mapping) -> bool:
    """Whether stored sound may still hold words nobody has seen."""
    if policy.transcription_pending(row) or row.get('record_upload_sessions'):
        return True
    if row.get('record_lane_owner') not in BATCH_RECORD_OWNERS or row.get(GO_SESSION_BINDING):
        # Live words are stored as they are heard. Go Batch must close its own sessions before the purge may claim
        # the recording (``AudioPurgeGoWaiting``).
        return False
    if empty_transcription.terminal(row) or units_landed(row):
        return False
    # An uploaded file is never sealed; its projection completes it.
    uploaded = row.get('record_lane_owner') == 'batch_sync_v1' and not row.get('record_sealed_at')
    return not (uploaded and row.get('status') == 'completed' and row.get('record_projection_revision'))


def words_left(uid: str, row: Mapping, deletions: list[dict]) -> Reason | None:
    """None if every stored word is one the owner deleted with a card that already showed it."""
    try:
        times = recording_deletions.word_times(uid, row)
        seen = recording_deletions.merged(
            (span['start'], span['end']) for deletion in deletions for span in deletion.get('seen') or ()
        )
    except (
        TranscriptSegmentsDecodeError,
        TranscriptBlobAbsent,
        TranscriptShredded,
        InvalidMultipartTranscript,
        ArithmeticError,
        AttributeError,
        LookupError,
        TypeError,
        ValueError,
    ):
        return Reason.UNREADABLE
    if not times and not (empty_transcription.terminal(row) or units_landed(row) or row.get(GO_SESSION_BINDING)):
        return Reason.UNHEARD  # The deleted card had words. None here means that they have not landed yet.
    if all(any(low - EDGE <= start and end <= high + EDGE for low, high in seen) for start, end in times):
        return None
    return Reason.UNREADABLE if any(d.get('seen') is None for d in deletions) else Reason.OUTSIDE_WORDS


def judge(uid: str, now: datetime, row: Mapping | None, changed_at, marked_at, deletions: list[dict]) -> Verdict:
    """What one waiting recording needs now. Only the last line lets sound go."""
    if not row or not row.get('recording') or row.get('sync_merged_into') or row.get('v3_backfill_run'):
        return Verdict(Reason.NOT_OURS, drop=True)
    armed = row.get('v3_audio_purge_pending')
    if row.get('v3_audio_erased'):
        return Verdict(Reason.WAITING) if armed else Verdict(Reason.FINISHED, drop=True, forget=True)
    if not isinstance(marked_at, datetime) or not isinstance(changed_at, datetime) or not deletions:
        return Verdict(Reason.UNREADABLE)
    kept = now - marked_at > KEPT_FOR
    if row.get('claims'):
        return Verdict(Reason.LIVING_CLAIM, drop=kept)
    finished = row.get('status') == 'completed' and not row.get('v3_pending')
    if armed and finished:
        return Verdict(Reason.WAITING)
    if now - max(changed_at, marked_at) < (FINISHED_QUIET if finished else UNFINISHED_QUIET):
        return Verdict(Reason.WAITING)
    if unheard(row):
        return Verdict(Reason.UNHEARD)
    if left := words_left(uid, row, deletions):
        return Verdict(left, drop=kept and left is Reason.OUTSIDE_WORDS)
    return Verdict(Reason.ARMED, arm=True)


def _count(reason: Reason, marked_at, now: datetime) -> None:
    late = reason not in SETTLED and isinstance(marked_at, datetime) and now - marked_at > OVERDUE
    metrics.safe_metric(lambda: OWNER_DELETIONS.labels(reason.value, 'overdue' if late else 'recent').inc())


def _due(rid: str, marked_at, now: datetime) -> bool:
    if not isinstance(marked_at, datetime) or now - marked_at < EVERY_SWEEP_FOR:
        return True
    slots = 60 // SWEEP_MINUTES
    return zlib.crc32(rid.encode()) % slots == int(now.timestamp()) // (SWEEP_MINUTES * 60) % slots


def finish_one(client, uid: str, rid: str, now: datetime) -> Reason | None:
    """Look at one waiting recording. A held owner's recording is read by nobody and changes in nothing."""
    try:
        legal_holds.assert_account_deletion_permitted(uid)
    except legal_holds.LegalHoldActive:
        return Reason.HELD
    except legal_holds.LegalHoldAuthorityUnavailable:
        return Reason.UNREADABLE
    verdict = recording_deletions.settle(uid, rid, partial(judge, uid, now), firestore_client=client)
    return verdict.reason if verdict else None


async def sweep(client, now: datetime, failed: Callable[[Exception], int]) -> int:
    """Look at every due wait; returns the failures. One that failed is looked at again by a later sweep."""
    if not enabled():
        return 0
    failures, cursor = 0, None
    while True:
        page = await run_blocking(
            db_executor, partial(recording_deletions.waits_page, PAGE, cursor, firestore_client=client)
        )
        for wait in page:
            uid, marked_at = wait.reference.parent.parent.id, (wait.to_dict() or {}).get('marked_at')
            if not _due(wait.id, marked_at, now):
                continue
            try:
                reason = await run_blocking(db_executor, finish_one, client, uid, wait.id, now)
            except Exception as error:
                failures += failed(error)
                reason = Reason.UNREADABLE
            if reason:
                _count(reason, marked_at, now)
        if len(page) < PAGE:
            return failures
        cursor = page[-1]
