"""The words of a recording whose conversations its owner deleted: erased with the sound, or kept and counted."""

from contextlib import contextmanager

from prometheus_client import Counter

from config.refactor_modes import default_off
from database import batch_pipeline_purge, conversation_batch_purge_jobs, conversations, frame_requests, legal_holds
from database import batch_unlabelled_originals, conversations_v3_text_erasure as text_erasure
from database.conversation_batch_purge_jobs import TEXT_ERASURE_ENV
from utils import cloud_tasks
from utils.observability.recording_text_reasons import RecordingTextOutcome as Outcome
from utils.screen_frames.store import delete_conversation_screen_frames

OUTCOMES = Counter(
    'omi_conversations_v3_recording_text_total',
    'What became of the words of recordings, and of the rows merged into them, once no conversation showed them',
    ['outcome'],
)


class RecordingFilesPending(RuntimeError):
    """The words are gone from the rows; the batch purge owed for their files has not finished."""


class RecordingTextPaused(RuntimeError):
    """The switch went off between the decision and its end. The deletion stays open until it is on again."""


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
    if not default_off(TEXT_ERASURE_ENV):
        OUTCOMES.labels(Outcome.KEPT_SWITCHED_OFF).inc()
        if text_erasure.text_owed(uid, rid):
            raise RecordingTextPaused('erasure of a deleted recording begun and switched off')
        return ()
    with _counted():
        dispatched = cloud_tasks.is_conversation_batch_purge_dispatch_configured() is True
        plan = text_erasure.plan(uid, rid, dispatched=dispatched)
        for reason in plan.kept:
            OUTCOMES.labels(reason).inc()
        for owner in plan.owners:
            text_erasure.empty_row(uid, owner, plan.deletions, dispatched=dispatched)
            legal_holds.assert_destructive_gate_still_ours(uid, legal_holds.AUDIO_GATE_KIND)
            photos = conversations.get_conversation_photos(uid, owner) or []
            pixels = [photo['storage_id'] for photo in photos if photo.get('storage_id')]
            frame_requests.persist_conversation_frame_deletion_outbox(uid, owner, pixels)
            delete_conversation_screen_frames(uid, owner)
            text_erasure.erase_children(uid, owner)
    return plan.owners


def finish_files(uid, owners) -> None:
    """Raise until the first batch purge of every emptied row is done. The delayed one writes the final state.

    Runs after the audio-deletion gate is released, because the batch purge takes the account gate of another kind.
    """
    if not owners:
        return
    dispatched = cloud_tasks.is_conversation_batch_purge_dispatch_configured()
    if dispatched:
        if text_erasure.files_owed(uid, owners):
            OUTCOMES.labels(Outcome.WAITING_FILES).inc()
            raise RecordingFilesPending('batch purge of a deleted recording still owed')
    else:
        with _counted(), legal_holds.destructive_operation_gate(uid, kind=conversation_batch_purge_jobs.GATE_KIND):
            for owner in owners:
                batch_pipeline_purge.purge_batch_owner(uid, conversation_id=owner)
    with _counted():
        batch_unlabelled_originals.retry_kept(uid)
        states, units = text_erasure.settle(uid, owners, last_pass=not dispatched)
        if dispatched:
            states += text_erasure.settle_finished(uid, owners)
    for outcome in (*states, *(f'unit_{reason}' for reason in units)):
        OUTCOMES.labels(Outcome(outcome)).inc()


def settle_delayed(uid, cids) -> None:
    """The delayed batch purge of these rows is done: write what became of them."""
    with _counted():
        for state in text_erasure.settle_finished(uid, list(cids), finishing=True):
            OUTCOMES.labels(Outcome(state)).inc()
