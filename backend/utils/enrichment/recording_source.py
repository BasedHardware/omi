"""Enrichment delivery for a settled v3 recording source (SCA-10339).

A v3 recording is the conversation builder's input and never owes a summary (``utils/sync/capture_deadline.py``).
``recording_short_path`` (``utils/conversations/v3/service.py``) already treats it that way inside
``process_conversation``: no model call, close the status edge, wake the builder, return an empty structure.
The consumer read that empty structure as an empty first summary and spent three deliveries and a strike
budget on every recording. The short path still runs, unchanged, with all its outcomes; after it returns, this
module settles the row (``hold_skipped``) so no strike is taken. Shared by the callback and its frozen legacy copy.
"""

from __future__ import annotations

from config.sync_reprocess import recording_source_settle_enabled
from utils.conversations.v3 import policy as v3_policy


def owes_no_summary(row: dict) -> bool:
    """A settled recording source: never a derived conversation and never an open capture (that keeps its
    own handling in ``capture_deadline.wait``)."""
    return (
        v3_policy.flag(row, 'recording')
        and not v3_policy.flag(row, 'v3_derived')
        and row.get('status') != 'in_progress'
        and recording_source_settle_enabled()
    )


def settled_by_short_path(row: dict, context: dict | None) -> bool:
    """Called right after ``process_conversation`` returned for ``row``. For a recording source that return is
    the recording short path's own success (``recording_short_path``): it re-read ownership, deferred to a new
    finalizer, closed the status edge and woke the builder, and it raised every other outcome (a lost status
    transition or a merge redirect raises the persistence fence; an owner handoff raises
    FinalizationOwnedElsewhere). Reaching here means none of those happened, so the row is settled: mark it so
    the consumer takes no empty-output strike. Returns True when the caller should answer ``no_op``."""
    if not owes_no_summary(row):
        return False
    if context is not None:
        context['hold_skipped'] = True
    return True
