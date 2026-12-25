"""What became of a recording's words when its last conversation was deleted."""

from enum import StrEnum


class RecordingTextOutcome(StrEnum):
    ERASED = 'erased'
    # All is gone but a file that holds other speech too, or may. Such a recording is not finished.
    FILES_KEPT = 'files_kept'
    # The row is empty; its batch rows and files are still being erased, so the deletion is not finished.
    WAITING_FILES = 'waiting_files'
    HELD = 'held'
    FAILED = 'failed'
    KEPT_SWITCHED_OFF = 'kept_switched_off'
    KEPT_NO_OWNER_EVIDENCE = 'kept_no_owner_evidence'
    KEPT_LANDED_AFTER_DELETE = 'kept_landed_after_delete'
    KEPT_OTHER_WORDS = 'kept_other_words'
    KEPT_OTHER_PICTURES = 'kept_other_pictures'
    KEPT_MERGED = 'kept_merged'
    # Not finished: tried again until someone looks at the row.
    KEPT_UNREADABLE = 'kept_unreadable'
    # A batch unit that outlives the recording: another conversation needs it, or nobody can tell.
    UNIT_KEPT_OTHER_CONVERSATION = 'unit_kept_other_conversation'
    UNIT_KEPT_UNPROVEN = 'unit_kept_unproven'
    UNKNOWN = 'unknown'


class OriginalOutcome(StrEnum):
    """What became of an original upload without a label when the last recording it fed was deleted."""

    ERASED = 'erased'
    ALREADY_GONE = 'already_gone'
    # Its label names its conversations, so their purge decides.
    LABELLED = 'labelled'
    KEPT_OTHER_CONVERSATION = 'kept_other_conversation'
    KEPT_UNPROVEN = 'kept_unproven'
    # An older original could not be judged this time. It stays and is looked at again.
    FAILED = 'failed'
    UNKNOWN = 'unknown'
