"""Pure persisted-receipt admission policy shared by manual merge owners."""

from collections.abc import Mapping
from typing import Any


class UploadPending(RuntimeError):
    """The destructive merge cannot yet prove that all writers are settled."""


# On a merged row: the job that created it. A row someone else created, or created again, doesn't carry it.
TARGET_JOB = 'merge_target_job_id'


class MergeTargetTaken(RuntimeError):
    """Another writer already has a recording under this merge's new ID, so the merge must not write over it."""


def source_has_merge_receipt(row: Mapping[str, Any]) -> bool:
    """A retained source already incorporated into a target is not fresh input."""
    # Dream may mark semantic duplicates without transferring their content.
    # Only the atomic correction-transfer receipt proves incorporation.
    return bool(row.get('transcript_corrections_moved_to'))
