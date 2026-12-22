"""Enrichment delivery for a settled v3 recording source (SCA-10339).

A v3 recording is the conversation builder's input and never owes a summary (``utils/sync/capture_deadline.py``).
``recording_short_path`` (``utils/conversations/v3/service.py``) already treats it that way inside
``process_conversation``: no model call, close the status edge, wake the builder, return an empty structure.
The consumer read that empty structure as an empty first summary and spent three deliveries and a strike
budget on every recording. This module does the short path's two effects once, and the caller settles the row
(``hold_skipped``) so no strike is taken. Shared by the callback and its frozen legacy copy.
"""

from __future__ import annotations

from config.sync_reprocess import recording_source_settle_enabled
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations.v3 import policy as v3_policy
from utils.conversations.v3 import triggers as v3_triggers


def owes_no_summary(row: dict) -> bool:
    """A settled recording source: never a derived conversation and never an open capture (that keeps its
    own handling in ``capture_deadline.wait``)."""
    return (
        v3_policy.flag(row, 'recording')
        and not v3_policy.flag(row, 'v3_derived')
        and row.get('status') != 'in_progress'
        and recording_source_settle_enabled()
    )


def settle_if_recording(uid: str, conversation_id: str, row: dict, context: dict | None) -> bool:
    """Called where ``process_conversation`` would run, after every gate the full run passes (repair fence,
    bound live finalizer, processing hold, rule discard, snapshot claim, privacy precall). Settles a recording
    source and returns True; False leaves the delivery to the full run."""
    if not owes_no_summary(row):
        return False
    _settle(uid, conversation_id, row, context)
    return True


def _settle(uid: str, conversation_id: str, row: dict, context: dict | None) -> None:
    """The short path's effects, once: close the processing/merging status edge, then wake the v3 builder."""
    persisted = True if row.get('status') == 'completed' else lifecycle_service.complete(uid, conversation_id)
    if persisted:
        v3_triggers.changed(uid, conversation_id, source='finalize', manual_end=False)
    if context is not None:
        context['hold_skipped'] = True  # Settled: no empty-output strike.
