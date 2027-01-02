"""Authorized developer conversation detail reads, including bounded 404 reuse.

The router resolves auth, scope and query validation before this helper.
Transcript grant checks still precede cache reads. Source behavior and audit
outcomes stay shared by origin and cache paths.
"""

import logging
from database.conversation_markers import ConversationMarkersUnavailable
from utils.conversations.retry_unreadable import retry_if_unreadable
from utils.conversations.list_rows import decoded_transcript
from utils.conversations.layer import read_product as read_product_conversation
from fastapi import HTTPException
from typing import Any, Callable
from utils import external_polling_cache as polling_cache
from utils.conversations import history_gate, media_disclosure, search_disclosure, home_titles
from utils.conversations.structured_defaults import project_structured_defaults
from utils.daily_summary_read_contract import redact_daily_summary_memories_dict

logger = logging.getLogger(__name__)


def redact_developer_summaries(summaries: list, auth: Any, authorize_read: Any) -> list:
    """Withhold memory-derived fields from Developer API daily summaries unless memory read is authorized."""
    if not summaries:
        return summaries
    from database._client import db
    from dependencies import build_developer_default_memory_read_context
    from models.daily_summary import DailySummaryResponse

    auth_context = build_developer_default_memory_read_context(auth)
    allowed = False
    if auth_context is not None:
        try:
            allowed = bool(authorize_read(auth_context, db_client=db).allowed)
        except Exception as exc:
            logger.warning(f"Developer daily summary memory grant check failed closed: {type(exc).__name__}")
    if allowed:
        return summaries
    return [
        DailySummaryResponse.model_validate(redact_daily_summary_memories_dict(item.model_dump(), keep_empty_list=True))
        for item in summaries
    ]


def read_conversation_item(
    conversation_id: str,
    include_transcript: bool,
    auth: Any,
    request: Any,
    *,
    conversations_db: Any,
    cache_client: Callable[[], Any],
    check_transcript: Callable[..., Any],
    populate_speaker_names: Callable[..., Any],
    populate_folder_names: Callable[..., Any],
    audit: Callable[..., Any],
) -> dict[str, Any]:
    uid = auth.uid
    status = 500
    returned_count = None
    try:
        if include_transcript:
            check_transcript(auth, request=request)

        negative_key = polling_cache.negative_key(request, uid, auth, conversation_id)
        if negative_key and polling_cache.missing(cache_client(), negative_key):
            raise HTTPException(
                404,
                detail='Conversation ID not found or unknown conversation sub-route',
                headers={'X-Omi-List-Cache': 'negative; max-age=10'},
            )
        with retry_if_unreadable('conversation'):
            conversation = read_product_conversation(
                conversations_db.get_conversation, uid, conversation_id, include_transcript_decode_status=True
            )
        if conversation is None and negative_key:
            polling_cache.remember_missing(cache_client(), negative_key)
        with retry_if_unreadable('card_sources'):
            cards = (
                media_disclosure.visible_cards(
                    uid, [conversation], owner=True, allow_claimed_sources=True, keep_cut_notes=False
                )
                if conversation
                else []
            )
            if cards:
                if cards[0].pop('_recovery_transcript_decoded', None) is False:
                    raise media_disclosure.CardUnreadable
                search_disclosure.evidence(cards[0])
        if not cards:
            status = 404
            returned_count = 0
            raise HTTPException(status_code=404, detail="Conversation ID not found or unknown conversation sub-route")

        conversation = cards[0]

        # Filter out locked conversations
        if conversation.get('is_locked', False) or history_gate.hides(uid, conversation):
            status = 404
            returned_count = 0
            raise HTTPException(status_code=404, detail="Conversation ID not found or unknown conversation sub-route")

        from utils.mcp_server.helpers import conversation_participants

        conversation.update(conversation_participants(conversation, include_display=False))
        conversation['transcript_included'] = include_transcript

        conversation = home_titles.placeholder_title_wire(conversation)
        conversation = project_structured_defaults(conversation)

        # Remove transcript_segments if not requested
        if not include_transcript:
            conversation.pop('transcript_segments', None)
        else:
            if not decoded_transcript(conversation):
                raise HTTPException(503, detail='Transcript temporarily unavailable')
            populate_speaker_names(uid, [conversation], preserve_api_values=True)

        populate_folder_names(uid, [conversation])

        status = 200
        returned_count = 1
        return conversation
    except ConversationMarkersUnavailable as exc:
        status = 503
        raise HTTPException(status, detail='Conversation temporarily unavailable') from exc
    except HTTPException as e:
        status = e.status_code
        returned_count = 0 if returned_count is None else returned_count
        raise
    finally:
        audit(
            request=request,
            auth=auth,
            operation='get_conversation',
            status=status,
            include_transcript=include_transcript,
            returned_count=returned_count,
            resource_id=conversation_id,
        )
