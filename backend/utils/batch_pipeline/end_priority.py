"""Bounded sync GPU promotion using the decoded tail's original capture clock."""

from config.batch_pipeline import FRESH_CAPTURE_LAG_SECONDS
from config.refactor_modes import mode
from utils import omi_flags
from utils.batch_pipeline.contracts import Priority, TAIL_PRIORITY_CONTROL, TAIL_PRIORITY_SERVED, WorkItem

TAIL_PRIORITY_MODE_ENV = 'BATCH_PIPELINE_TAIL_PRIORITY_MODE'
TAIL_PRIORITY_FLAG_KEY = 'sync_upload_tail_gpu_priority'


def tail_arm(uid: str) -> str:
    """Assign the arm on the existing intake thread, outside the admission transaction."""
    if mode(TAIL_PRIORITY_MODE_ENV, default='serve') != 'serve':
        return TAIL_PRIORITY_CONTROL
    rule = omi_flags.resolve(TAIL_PRIORITY_FLAG_KEY, uid)
    return TAIL_PRIORITY_SERVED if rule is not None and rule.enabled else TAIL_PRIORITY_CONTROL


def tail_to_promote(
    items: list[WorkItem], *, received_at: float, now: float, source_aliases: dict | None = None
) -> str | None:
    """Choose at most one unit, even when several pieces end in the fresh window."""
    tail = max(items, key=lambda item: item.capture_at + item.duration_seconds, default=None)
    if (
        tail is None
        or tail.priority != Priority.RECENT
        or tail.capture_time_trust == 'untrusted'
        or tail.segment_id in (source_aliases or {})
        or not tail.requires_compute_admission
    ):
        return None
    end_at = tail.capture_at + tail.duration_seconds
    if end_at <= received_at <= now and now - end_at <= FRESH_CAPTURE_LAG_SECONDS:
        return tail.segment_id
    return None
