"""The words of a recording whose conversations its owner deleted: erased with the sound, or kept and counted."""

from contextlib import contextmanager

from prometheus_client import Counter

from config.refactor_modes import default_on
from database import batch_pipeline_purge, conversation_batch_purge_jobs, conversations, frame_requests, legal_holds
from database import batch_unlabelled_originals, conversations_v3_text_erasure as text_erasure
from utils import cloud_tasks
from utils.observability.recording_text_reasons import RecordingTextOutcome as Outcome
from utils.screen_frames.store import delete_conversation_screen_frames

TEXT_ERASURE_ENV = 'DELETED_RECORDING_TEXT_ERASURE_ENABLED'
OUTCOMES = Counter(
    'omi_conversations_v3_recording_text_total',
    'What became of the words of recordings, and of the rows merged into them, once no conversation showed them',
    ['outcome'],
)


class RecordingFilesPending(RuntimeError):
    """The words are gone from the rows; the batch purge owed for their files has not finished."""


@contextmanager
def _counted():
    try:
        yield
    except legal_holds.LegalHoldActive:
        OUTCOMES.labels(Outcome.HELD).inc()
        raise
    except text_erasure.WordsUnreadable:
        OUTCOMES.labels(Outcome.KEPT_UNREADABLE).inc()
        raise
    except text_erasure.WordsLanded:
        OUTCOMES.labels(Outcome.KEPT_LANDED_AFTER_DELETE).inc()
        raise
    except Exception:
        OUTCOMES.labels(Outcome.FAILED).inc()
        raise


def erase(uid, rid) -> tuple[str, ...]:
    """Empty the rows the owner's deletion covers and return them. Runs under the audio-deletion gate."""
    if not default_on(TEXT_ERASURE_ENV):
        OUTCOMES.labels(Outcome.KEPT_SWITCHED_OFF).inc()
        return ()
    with _counted():
        plan = text_erasure.plan(
            uid, rid, dispatched=cloud_tasks.is_conversation_batch_purge_dispatch_configured() is True
        )
        for reason in plan.kept:
            OUTCOMES.labels(reason).inc()
        for owner in plan.owners:
            text_erasure.empty_row(uid, owner, plan.deletions)
            legal_holds.assert_destructive_gate_still_ours(uid, legal_holds.AUDIO_GATE_KIND)
            photos = conversations.get_conversation_photos(uid, owner) or []
            pixels = [photo['storage_id'] for photo in photos if photo.get('storage_id')]
            frame_requests.persist_conversation_frame_deletion_outbox(uid, owner, pixels)
            delete_conversation_screen_frames(uid, owner)
            text_erasure.erase_children(uid, owner)
    return plan.owners


def finish_files(uid, owners) -> None:
    """Raise until the batch rows and files of every emptied row are gone; then settle the state of those rows.

    Runs after the audio-deletion gate is released, because the batch purge takes the account gate of another kind.
    """
    if not owners:
        return
    if cloud_tasks.is_conversation_batch_purge_dispatch_configured():
        if text_erasure.files_owed(uid, owners):
            OUTCOMES.labels(Outcome.WAITING_FILES).inc()
            raise RecordingFilesPending('batch purge of a deleted recording still owed')
    else:
        with _counted(), legal_holds.destructive_operation_gate(uid, kind=conversation_batch_purge_jobs.GATE_KIND):
            for owner in owners:
                batch_pipeline_purge.purge_batch_owner(uid, conversation_id=owner)
    with _counted():
        batch_unlabelled_originals.retry_kept(uid)
        states, units = text_erasure.settle(uid, owners)
    for outcome in (*states, *(f'unit_{reason}' for reason in units)):
        OUTCOMES.labels(Outcome(outcome)).inc()
