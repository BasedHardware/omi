"""Finish an owner's delete that arrived while its recording was still being processed.

``release_claims`` arms the audio purge only on a finished recording with no other card. A recording that was
still open, still pending or failed at that moment kept its sound for good. Every owner delete now also leaves a
wait (``database/recording_deletions.py``), and each v3 sweep looks at the waits before the audio purges. It sets
``v3_audio_purge_pending`` once all of this is proven, and ``service.purge_audio`` then erases as for any other
delete, with every gate of its own:

* no other card uses the recording, and no legal hold exists;
* the owner pressed stop, and the phone reported that it has no file of this recording left (``capture_end``).
  Silence proves nothing: a phone can be offline for days;
* no piece of the owner's sound is still held, waiting or not transcribed;
* every stored word lies in a line that a deleted card showed, and there is no more text than it showed.

When in doubt the recording stays: losing speech the owner never saw is worse than sound that stays longer. This
module erases nothing itself.

``CONVERSATIONS_V3_FINISH_OWNER_DELETIONS=off`` stops the step. Deletes keep leaving their waits, so turning it
on again catches up.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from functools import partial
import logging
import time

from prometheus_client import Counter

from config import conversations_v3 as config
from database import legal_holds, recording_deletions
from database.go_conversation_purge import GO_SESSION_BINDING
from database.mobile_late_marker import pending_matches
from database.transcript_multipart import InvalidMultipartTranscript
from database.transcript_pointer import TranscriptBlobAbsent, TranscriptSegmentsDecodeError, TranscriptShredded
from utils.batch_pipeline import empty_transcription
from utils.conversations.v3 import metrics, policy
from utils.executors import db_executor, run_blocking
from utils.sync.capture_end import FIELD as CAPTURE_END, proof, units_landed
from utils.sync.final_pass_rehome import live_legacy_jobs
from utils.sync.stage import current_stage

logger = logging.getLogger(__name__)

# One sweep looks at this many waits at most and stops after this many seconds; the next one goes on from there.
LOOKS = 100
SECONDS = 60.0
# Time for a write that is under way to show.
QUIET = timedelta(minutes=15)
OVERDUE = timedelta(hours=48)
# After this a wait is counted once more and dropped. The noted deletions stay, and a later delete on the
# recording starts a new wait.
KEPT_FOR = timedelta(days=30)
# The builder's edges move by less than this between two transcriptions of the same line.
EDGE = timedelta(seconds=1)
# A recording with any of these also has sound the server recorded itself, and its own stamp for "all of it landed".
SERVER_SOUND = ('record_audio_closed', 'record_sealed_at', 'record_upload_revision', 'server_batch_audio_start')


class Reason(StrEnum):
    FINISHED = 'finished'  # The sound is erased.
    ARMED = 'armed'  # This look owed the erasure to the audio purge.
    WAITING = 'waiting'  # Armed and not erased yet, or not quiet for long enough.
    OUTSIDE_WORDS = 'outside_words'  # Words, or more text, than the deleted cards showed.
    UNKNOWN_WORDS = 'unknown_words'  # What a deleted card showed is not known.
    LIVING_CLAIM = 'living_claim'  # Another card uses the recording.
    HELD = 'held'  # Legal hold.
    UNREADABLE = 'unreadable'  # The words, a time or the hold state could not be read.
    UNHEARD = 'unheard'  # Sound that is held, waiting or not transcribed yet.
    OPEN = 'open'  # The phone has not reported that the owner stopped and nothing is left to upload.
    UNPROVABLE = 'unprovable'  # Nothing will ever report that. The recording stays.
    NOT_OURS = 'not_ours'  # Gone, merged away, a backfill, or not a recording. Never erased from here.


# The only ones that become overdue: something fails. All others are done, or kept on purpose.
FAILING = frozenset({Reason.WAITING, Reason.UNREADABLE})
# No later look can change these.
FOR_GOOD = frozenset({Reason.UNKNOWN_WORDS, Reason.UNPROVABLE})

OWNER_DELETIONS = Counter(
    'omi_conversations_v3_owner_deletions_total',
    'Owner deletes that wait for their recording to finish, one count per look: why, and whether the delete is '
    'older than 48 hours and the step fails',
    ['reason', 'age'],
)
for _reason in Reason:
    OWNER_DELETIONS.labels(_reason.value, 'recent')
    if _reason in FAILING:
        OWNER_DELETIONS.labels(_reason.value, 'overdue')


@dataclass(frozen=True)
class Verdict:
    reason: Reason
    arm: bool = False
    drop: bool = False
    forget: bool = False


def not_closed(row: Mapping, end: Mapping | None) -> Reason | None:
    """None if the phone reported that the owner stopped this capture and that it holds no more of it.

    ``capture_end`` is the only stored fact that says so. The server's own seal (``record_audio_closed``) speaks
    for the live connection only, not for files on the phone.
    """
    if not recording_deletions.session_id(row) or row.get(GO_SESSION_BINDING) or row.get('sync_merged_from'):
        # No phone session, Go's own session, or sound of several captures: one marker does not cover it.
        return Reason.UNPROVABLE
    if not end or end.get('end_type') != 'user_initiated' or not pending_matches({CAPTURE_END: end}, pending=False):
        return Reason.OPEN
    return None if proof(row, end) == 'proven' else Reason.OPEN


def unheard(row: Mapping) -> bool:
    """Whether the recording itself says that some of its sound was not transcribed."""
    if policy.transcription_pending(row) or policy.transcription_failed(row) or row.get('record_upload_sessions'):
        return True
    if row.get('record_lane_owner') != 'batch_live_v1' and not any(row.get(field) for field in SERVER_SOUND):
        return False  # Files from the phone alone. The owner's lists say whether one of them still waits.
    return not (empty_transcription.terminal(row) or units_landed(row))


def words_left(uid: str, row: Mapping, deletions: list[dict]) -> Reason | None:
    """None if the deleted cards showed every stored word."""
    if any(deletion.get('seen') is None for deletion in deletions):
        return Reason.UNKNOWN_WORDS
    try:
        lines = recording_deletions.lines(uid, row)
        seen = [dict(entry) for deletion in deletions for entry in deletion['seen']]
        for line in lines:
            # One entry must hold the whole line and still have text left: a gap between two is not shown speech.
            entry = next(
                (
                    entry
                    for entry in seen
                    if entry['start'] - EDGE <= line.start
                    and line.end <= entry['end'] + EDGE
                    and line.size <= entry['size']
                ),
                None,
            )
            if entry is None:
                return Reason.OUTSIDE_WORDS
            entry['size'] -= line.size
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
    # The deleted card had words. None here means that they have not landed yet.
    return None if lines or empty_transcription.terminal(row) else Reason.UNHEARD


def owes_transcription(uid: str) -> bool:
    """Whether a list outside the recording still names sound of this owner. No answer counts as yes."""
    try:
        if live_legacy_jobs(uid) != 0:
            return True
        return recording_deletions.owes_transcription(uid, f'batch_pipeline_{current_stage()}')
    except Exception as error:
        logger.warning('event=owner_deletion_queues outcome=unreadable exception_type=%s', type(error).__name__)
        return True


def kept(uid: str, row: Mapping, deletions: list[dict], end: Mapping | None) -> Reason | None:
    """Why the sound must stay, or None if nothing but deleted speech is left."""
    if row.get('claims'):
        return Reason.LIVING_CLAIM
    if not deletions:
        return Reason.UNREADABLE
    if reason := not_closed(row, end):
        return reason
    if unheard(row):
        return Reason.UNHEARD
    if reason := words_left(uid, row, deletions):
        return reason
    return Reason.UNHEARD if owes_transcription(uid) else None


def judge(uid: str, now: datetime, row: Mapping | None, changed_at, marked_at, deletions, end) -> Verdict:
    """What one waiting recording needs now. Only the last line lets sound go."""
    if not row or not row.get('recording') or row.get('sync_merged_into') or row.get('v3_backfill_run'):
        return Verdict(Reason.NOT_OURS, drop=True)
    armed = row.get('v3_audio_purge_pending')
    if row.get('v3_audio_erased') and not armed:
        return Verdict(Reason.FINISHED, drop=True, forget=True)
    if not isinstance(marked_at, datetime) or not isinstance(changed_at, datetime):
        return Verdict(Reason.UNREADABLE, drop=True)
    last = now - marked_at > KEPT_FOR
    finished = row.get('status') == 'completed' and not row.get('v3_pending')
    if row.get('v3_audio_erased') or (armed and finished and not row.get('claims')):
        return Verdict(Reason.WAITING, drop=last)
    if now - max(changed_at, marked_at) < QUIET:
        return Verdict(Reason.WAITING)
    if reason := kept(uid, row, deletions, end):
        return Verdict(reason, drop=last or reason in FOR_GOOD)
    return Verdict(Reason.ARMED, arm=True)


def still_deleted(uid: str, rid: str, tx, client, row: Mapping) -> bool:
    """The same question again, in the transaction that closes the recording for its erasure."""
    deletions = recording_deletions.read(tx, client, uid, [rid])[rid]
    reason = kept(uid, row, deletions, recording_deletions.capture_end(tx, client, uid, rid, row))
    if reason:
        logger.info('event=owner_deletion_recheck outcome=kept reason=%s', reason.value)
    return reason is None


def _count(reason: Reason, marked_at, now: datetime) -> None:
    late = reason in FAILING and isinstance(marked_at, datetime) and now - marked_at > OVERDUE
    metrics.safe_metric(lambda: OWNER_DELETIONS.labels(reason.value, 'overdue' if late else 'recent').inc())


def finish_one(client, uid: str, rid: str, now: datetime) -> Reason | None:
    """Look at one waiting recording. A held owner's recording is read by nobody and changes in nothing."""
    try:
        # The hold's own store first, then again inside the transaction.
        legal_holds.assert_account_deletion_permitted(uid)
        verdict = recording_deletions.settle(uid, rid, partial(judge, uid, now), firestore_client=client)
    except legal_holds.LegalHoldActive:
        return Reason.HELD
    except legal_holds.LegalHoldAuthorityUnavailable:
        return Reason.UNREADABLE
    return verdict.reason if verdict else None


async def sweep(client, now: datetime, failed: Callable[[Exception], int]) -> int:
    """Look at the next waits; returns the failures. A failed one gets its next turn like every other."""
    if not config.finish_owner_deletions_enabled():
        return 0
    stop_at = time.monotonic() + SECONDS
    waits = await run_blocking(db_executor, partial(recording_deletions.next_waits, LOOKS, firestore_client=client))
    failures, looked = 0, 0
    for wait in waits:
        if looked and time.monotonic() >= stop_at:
            await run_blocking(db_executor, recording_deletions.save_turn, waits[looked - 1].reference.path)
            break
        looked += 1
        uid, marked_at = wait.reference.parent.parent.id, (wait.to_dict() or {}).get('marked_at')
        try:
            reason = await run_blocking(db_executor, finish_one, client, uid, wait.id, now)
        except Exception as error:
            failures += failed(error)
            reason = Reason.UNREADABLE
        if reason:
            _count(reason, marked_at, now)
    return failures
