"""What became of a recording's words when its last conversation was deleted."""

from enum import StrEnum


class RecordingTextOutcome(StrEnum):
    ERASED = 'erased'
    # The row is empty; its batch rows and files are still being erased, so the deletion is not finished.
    WAITING_FILES = 'waiting_files'
    HELD = 'held'
    FAILED = 'failed'
    KEPT_SWITCHED_OFF = 'kept_switched_off'
    KEPT_NO_OWNER_EVIDENCE = 'kept_no_owner_evidence'
    KEPT_LANDED_AFTER_DELETE = 'kept_landed_after_delete'
    KEPT_OTHER_WORDS = 'kept_other_words'
    KEPT_MERGED = 'kept_merged'
    # Not finished: tried again until someone looks at the row.
    KEPT_UNREADABLE = 'kept_unreadable'
    UNKNOWN = 'unknown'
