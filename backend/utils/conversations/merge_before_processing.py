"""The pre-notes absorption boundary, shared by live, sync and recovery.

Relevance and paid-budget admission run before this boundary. Loading the merge
worker here avoids a process_conversation <-> smart_merge import cycle.
"""

import importlib
from typing import Any

from database.conversation_effect_fence import ConversationEffectSourceChanged
from config.merge_before_processing import enabled, v3_excluded, v3_owned
from config.conversation_smart_merge import MIN_WORDS
from utils.enrichment.admission import ConversationAbsorbed
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.summary_delivery import PROCESS_CONTEXT
from utils.sync import processing_hold


def before_notes(
    uid: str,
    conversation: Any,
    trigger: ProcessingTrigger,
    *,
    finalization_fence: tuple[str, int, int] | None = None,
) -> bool | None:
    """False means the decision read revoked the caller's individual notes."""
    if not enabled() or trigger not in {
        ProcessingTrigger.CAPTURE_END,
        ProcessingTrigger.SYNC_UPDATE,
        ProcessingTrigger.SERVER_RECOVERY,
    }:
        return
    if getattr(conversation, 'source', None) != 'omi' or not getattr(conversation, 'id', None):
        return
    if getattr(conversation, 'record_lane_owner', None) in {'batch_live_v1', 'batch_sync_v1'}:
        return
    # v3 owns its rows' boundaries and claims; a legacy redirect would strand them (see v3_excluded).
    if v3_excluded() and v3_owned(conversation):
        return
    if sum(len(str(s.text or '').split()) for s in conversation.transcript_segments or []) < MIN_WORDS:
        return
    worker = importlib.import_module('utils.conversations.smart_merge')
    context = PROCESS_CONTEXT.get()
    owner = finalization_fence[0] if finalization_fence else (context or {}).get('owner', 'merge-before-notes')
    try:
        canonical = worker.absorb_before_notes(
            uid,
            conversation.id,
            trigger=trigger,
            owner=owner,
            finalization_fence=finalization_fence,
            donor_digest=processing_hold.content_snapshot(conversation.model_dump())['digest'],
        )
    except ConversationEffectSourceChanged:
        return False
    if canonical:
        raise ConversationAbsorbed(canonical)
