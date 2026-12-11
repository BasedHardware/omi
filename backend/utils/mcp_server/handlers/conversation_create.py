"""Hosted MCP ``create_conversation`` handler isolated from read-only conversation imports."""

from typing import Any, Dict, Iterable, Optional

from utils.conversations import external_create
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers.conversations import conversation_card
from utils.memory.product_authorization import ProductAuthorizationContext
from utils.other.request_deadline import RequestDeadlineExceeded, reset_request_deadline, set_request_deadline

# MCP tool calls typically allow ~60 s per invocation (unlike Developer API's
# 30 s HTTP pool that sizes FROM_SEGMENTS_REQUEST_BUDGET_SECONDS=25 s). Cap
# 100k-char MCP imports at 50 s so inline summarization and memory extraction can
# complete while still returning a retryable timeout (-32000) before client/proxy cutoffs.
MCP_CREATE_CONVERSATION_BUDGET_SECONDS = 50.0


def create_conversation(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
    *,
    mcp_scopes: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Create a conversation from external text or structured transcript segments."""
    deadline_token = set_request_deadline(MCP_CREATE_CONVERSATION_BUDGET_SECONDS)
    try:
        outcome = external_create.create_external_conversation(
            uid,
            text=arguments.get("text"),
            transcript_segments=arguments.get("transcript_segments"),
            text_source=arguments.get("text_source"),
            text_source_spec=arguments.get("text_source_spec"),
            started_at=arguments.get("started_at"),
            finished_at=arguments.get("finished_at"),
            language=arguments.get("language", "en"),
            source=arguments.get("source"),
            folder_id=arguments.get("folder_id"),
            geolocation=arguments.get("geolocation"),
            external_id=arguments.get("external_id"),
            extract_memories=arguments.get("extract_memories", True),
        )
    except external_create.ExternalConversationValidationError as exc:
        raise ToolExecutionError(str(exc), code=-32602) from exc
    except RequestDeadlineExceeded as exc:
        raise ToolExecutionError(
            "Conversation creation timed out; retry with the same external_id",
            code=-32000,
        ) from exc
    finally:
        reset_request_deadline(deadline_token)

    conv_dict = outcome.pop("conversation_dict", None)
    effective_scopes = mcp_scopes if mcp_scopes is not None else (getattr(auth_context, "scopes", None) or ())
    can_read_existing = "conversations.read" in effective_scopes
    is_locked_duplicate = (
        outcome.get("outcome") == "duplicate" and isinstance(conv_dict, dict) and bool(conv_dict.get("is_locked"))
    )
    if (
        isinstance(conv_dict, dict)
        and not is_locked_duplicate
        and (outcome.get("outcome") == "created" or can_read_existing)
    ):
        outcome["conversation"] = conversation_card(dict(conv_dict))
    else:
        outcome["conversation"] = None
    return outcome
