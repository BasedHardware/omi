"""Visibility and provenance checks for conversation detail and its refreshed snapshots."""

from fastapi import HTTPException

from database import conversations as conversations_db
from utils.sync.bridge_pending import hidden_from_default_detail


def assert_detail_visible(conversation: dict, include_discarded: bool | None) -> None:
    # Omitted keeps the historical detail default (show a stored discard).
    # Noise and pending live bridges require explicit archive opt-in.
    show_discarded = True if include_discarded is None else include_discarded
    if hidden_from_default_detail(conversation) and include_discarded is not True:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not conversations_db.is_visible_conversation(conversation, include_discarded=show_discarded, presentation=True):
        raise HTTPException(status_code=404, detail="Conversation not found")


def validate_detail_source(conversation, source):
    if source is None:
        return
    if source != 'omi':
        raise HTTPException(
            status_code=400, detail="Only source=omi is supported for provenance-constrained detail reads"
        )
    if conversation.get('source') != source:
        raise HTTPException(status_code=404, detail="Conversation not found")
