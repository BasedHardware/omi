"""What became of a day summary that names a conversation its owner deleted."""

from enum import StrEnum


class DailySummaryRebuildOutcome(StrEnum):
    """``omi_daily_summary_deletion_rebuild_total{outcome}``: one per summary, but see the last four."""

    REBUILT = 'rebuilt'
    ERASED_NOTHING_LEFT = 'erased_nothing_left'
    ERASED_FAILED = 'erased_failed'
    ERASED_NO_ENTITLEMENT = 'erased_no_entitlement'
    ERASED_OVER_LIMIT = 'erased_over_limit'
    ERASED_REPLACED = 'erased_replaced'
    CARRY_DROPPED = 'carry_dropped'
    RETRY = 'retry'
    # One per run.
    HELD = 'held'
    UNREADABLE = 'unreadable'
    # One per run that found no summary.
    NO_SUMMARY = 'no_summary'
    # One per deletion that another deletion's run settled.
    DEBOUNCED = 'debounced'
    UNKNOWN = 'unknown'
