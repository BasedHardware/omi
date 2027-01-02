"""Identify a sync GPU tail for metrics using the decoded tail's original capture clock."""

from config.batch_pipeline import FRESH_CAPTURE_LAG_SECONDS
from utils.batch_pipeline.contracts import Priority, WorkItem


def candidate_tail(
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
