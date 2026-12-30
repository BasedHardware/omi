"""Action-item tool handlers for the hosted MCP server."""

import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from google.api_core.exceptions import DeadlineExceeded, FailedPrecondition

from config.llm_spend import pinecone_enabled
import database.action_item_sync as action_item_sync_db
import database.action_items as action_items_db
from database.conversation_markers import ConversationMarkersUnavailable
from utils.action_item_visibility import TASK_SOURCE_FIELDS, visible_action_items
import database.conversations as conversations_db
import utils.mcp_action_items as mcp_action_items
from utils.memory.product_authorization import ProductAuthorizationContext
from utils.mcp_dates import localize_timestamps, resolve_timezone
from utils.mcp_data import clean_action_item, end_of_day_utc
from utils.mcp_memories import (
    parse_mcp_bool,
    parse_mcp_int,
    parse_optional_mcp_bool,
    parse_sync_timestamp,
)
from utils.mcp_server.cursors import (
    decode_cursor,
    encode_cursor,
    offset_page,
    resolve_offset_cursor,
    serialize_timestamp,
    timestamp_keyset_position,
)
from utils.mcp_server.constants import MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS
from utils.mcp_server.errors import ToolExecutionError, raise_action_item_index_error, raise_tool_error_from_http
from utils.mcp_server.handlers.conversations import is_safe_conversation_id
from utils.mcp_server.helpers import parse_mcp_date
from utils.mcp_server.payloads import admitted_prefix_count
from utils.memory_search_coverage import track_search_coverage
from utils.retrieval.action_item_lexical_search import CUT_SHORT_MESSAGE, NONE_IN_LOOKBACK_MESSAGE
from utils.other.list_budget import LIST_READ_DEFAULT_BUDGET_SECONDS, ListReadBudget, ListReadBudgetExhausted

# Hosted tool pages stop at the shared serialized response cap, leaving room for the envelope
# and for source_started_at, which is added only to admitted items.
_RESPONSE_MAX_CHARS = MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS - 2048
_SOURCE_STARTED_AT_RESERVE = 128


def action_items_unavailable() -> ToolExecutionError:
    return ToolExecutionError('Action items temporarily unavailable. Retry shortly.', code=-32009, http_status=503)


def _visible_items(
    uid: str, items: list[dict[str, Any]], *, budget: Optional[ListReadBudget] = None
) -> list[dict[str, Any]]:
    if budget is not None:
        budget.check()
    try:
        visible = visible_action_items(uid, items, budget=budget)
    except HTTPException as exc:
        if budget is not None and exc.status_code == 503:
            raise action_items_unavailable() from exc
        raise_tool_error_from_http(exc)
    # REST can signal a verified prefix. Hosted pages cannot advance past unchecked rows.
    if budget is not None and budget.truncated:
        raise action_items_unavailable()
    return visible


def action_items_list_page_core(
    uid: str,
    *,
    completed: Optional[bool],
    due_start: Optional[Any],
    due_end: Optional[Any],
    limit: int,
    offset: int = 0,
    cursor_token: Optional[str] = None,
    cursor_kind: str,
    max_response_chars: Optional[int] = None,
    budget: Optional[ListReadBudget] = None,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Shared product-ordered action-item page for the MCP tool and REST list.

    With ``max_response_chars`` the page stops at the items that fit and the cursor resumes at
    the first item left out.
    """
    filters = {
        "completed": completed,
        "due_start": due_start.isoformat() if due_start else None,
        "due_end": due_end.isoformat() if due_end else None,
    }
    arguments = {"cursor": cursor_token}
    offset = resolve_offset_cursor(arguments, kind=cursor_kind, uid=uid, filters=filters, offset=offset)
    # The backend slices its live (non-deleted) list by offset, so a limit+1
    # lookahead answers has_more exactly — a short page is the end.
    try:
        fetched = action_items_db.get_action_items(
            uid,
            completed=completed,
            due_start_date=due_start,
            due_end_date=due_end,
            preserve_missing_owner=True,
            limit=limit + 1,
            offset=offset,
            budget=budget,
            extra_fields=TASK_SOURCE_FIELDS,
        )
        page, consumed, has_more = offset_page([i for i in fetched if not i.get("deleted", False)], limit)
        visible = _visible_items(uid, page, budget=budget)
    except FailedPrecondition as e:
        raise_action_item_index_error(e)
    except (ConversationMarkersUnavailable, ListReadBudgetExhausted, DeadlineExceeded) as exc:
        # A bare MCP list cannot flag a partial page or safely advance past unchecked rows.
        raise action_items_unavailable() from exc
    items = [clean_action_item(i) for i in visible]
    admitted = _admitted(items, max_response_chars)
    if admitted < len(items):
        # The storage offset also counts rows hidden by a conversation marker.
        consumed = next(i for i, row in enumerate(page) if row is visible[admitted])
        items, has_more = items[:admitted], True
    next_cursor = None
    if has_more:
        next_cursor = encode_cursor(
            kind=cursor_kind,
            uid=uid,
            position={"offset": offset + consumed},
            filters=filters,
        )
    return items, next_cursor


def _admitted(items: List[Dict[str, Any]], max_response_chars: Optional[int]) -> int:
    if max_response_chars is None:
        return len(items)
    return admitted_prefix_count(items, "action_items", max_response_chars, per_item_reserve=_SOURCE_STARTED_AT_RESERVE)


def action_items_sync_page_core(
    uid: str,
    *,
    updated_since: Any,
    limit: int,
    cursor_token: Optional[str] = None,
    cursor_kind: str,
    max_response_chars: Optional[int] = None,
    budget: Optional[ListReadBudget] = None,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Shared ``(updated_at ASC, __name__ ASC)`` incremental feed for REST sync.

    Emits the persisted ``updated_at`` watermark on every item and includes
    soft tombstones only where a row with ``deleted: true`` actually exists;
    hard deletes leave no row and are not reported.
    """
    filters = {"updated_since": updated_since.isoformat()}
    after = None
    if cursor_token is not None:
        after = timestamp_keyset_position(decode_cursor(cursor_token, kind=cursor_kind, uid=uid, filters=filters))
    try:
        rows, resume = action_item_sync_db.get_action_items_sync_page(
            uid,
            updated_since=updated_since,
            after=after,
            limit=limit,
            budget=budget,
        )
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    except FailedPrecondition as e:
        raise_action_item_index_error(e)
    items: List[Dict[str, Any]] = []
    for row in _visible_items(uid, rows, budget=budget):
        cleaned = clean_action_item(row)
        cleaned["updated_at"] = row.get("updated_at")
        if row.get("deleted", False):
            cleaned["deleted"] = True
        items.append(cleaned)
    admitted = _admitted(items, max_response_chars)
    if admitted < len(items):
        # The feed resumes after the last emitted row, so resume at the last admitted one.
        items = items[:admitted]
        resume = (items[-1]["updated_at"], items[-1]["id"])
    next_cursor = None
    if resume is not None:
        next_cursor = encode_cursor(
            kind=cursor_kind,
            uid=uid,
            position={"ts": serialize_timestamp(resume[0]), "id": resume[1]},
            filters=filters,
        )
    return items, next_cursor


def get_action_items(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + LIST_READ_DEFAULT_BUDGET_SECONDS)
    try:
        return _get_action_items(uid, arguments, budget)
    except (ConversationMarkersUnavailable, ListReadBudgetExhausted, DeadlineExceeded) as exc:
        raise action_items_unavailable() from exc


def _get_action_items(uid: str, arguments: Dict[str, Any], budget: ListReadBudget) -> Dict[str, Any]:
    timezone_name = arguments.get("timezone")
    zone = resolve_timezone(uid, timezone_name) if timezone_name is not None else None
    try:
        limit = parse_mcp_int(arguments.get("limit"), "limit", default=100, minimum=1, maximum=500)
        offset = parse_mcp_int(arguments.get("offset"), "offset", default=0, minimum=0, maximum=100000)
        completed = parse_optional_mcp_bool(arguments.get("completed"), "completed")
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    due_start = parse_mcp_date(arguments.get("due_start_date"), "due_start_date")
    due_end = parse_mcp_date(arguments.get("due_end_date"), "due_end_date")
    if due_end is not None:
        # Include the entire end day, matching the integration-router convention.
        due_end = end_of_day_utc(due_end)

    raw_updated_since = arguments.get("updated_since")
    if raw_updated_since is not None:
        try:
            updated_since = parse_sync_timestamp(raw_updated_since, "updated_since")
        except ValueError as e:
            raise ToolExecutionError(str(e), code=-32602)
        if completed is not None or due_start is not None or due_end is not None:
            raise ToolExecutionError("completed/due-date filters are not supported with updated_since.", code=-32602)
        if offset != 0:
            raise ToolExecutionError("offset is not supported with updated_since; use cursor.", code=-32602)
        items, next_cursor = action_items_sync_page_core(
            uid,
            updated_since=updated_since,
            limit=limit,
            cursor_token=arguments.get("cursor"),
            cursor_kind="get_action_items",
            max_response_chars=_RESPONSE_MAX_CHARS,
            budget=budget,
        )
    else:
        items, next_cursor = action_items_list_page_core(
            uid,
            completed=completed,
            due_start=due_start,
            due_end=due_end,
            limit=limit,
            offset=offset,
            cursor_token=arguments.get("cursor"),
            cursor_kind="get_action_items",
            max_response_chars=_RESPONSE_MAX_CHARS,
            budget=budget,
        )
    _attach_source_started_at(uid, items, budget=budget)
    result: Dict[str, Any] = {"action_items": items}
    if next_cursor is not None:
        result["next_cursor"] = next_cursor
    return localize_timestamps(result, zone) if zone is not None else result


def _attach_source_started_at(uid: str, items: List[Dict[str, Any]], *, budget: ListReadBudget) -> None:
    """Add when each item's source conversation was captured.

    ``created_at`` is when the item was extracted, which can be days after the conversation when
    audio synced late. One batch read covers the page's distinct conversation ids; a missing or
    deleted source leaves ``source_started_at`` null.
    """
    ids = list(dict.fromkeys(i["conversation_id"] for i in items if is_safe_conversation_id(i.get("conversation_id"))))
    rows = (
        conversations_db.get_mcp_conversations_by_id(
            uid, ids, include_transcript=False, include_discarded=True, budget=budget
        )
        if ids
        else []
    )
    budget.check()
    if budget.truncated:
        raise action_items_unavailable()
    started = {row.get("id"): row.get("started_at") or row.get("created_at") for row in rows}
    for item in items:
        item["source_started_at"] = started.get(item.get("conversation_id"))


def search_action_items(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    timezone_name = arguments.get("timezone")
    zone = resolve_timezone(uid, timezone_name) if timezone_name is not None else None
    try:
        with track_search_coverage() as coverage:
            items = mcp_action_items.search_action_items(uid, arguments.get("query"), limit=arguments.get("limit", 10))
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    except HTTPException as exc:
        raise_tool_error_from_http(exc)
    result: Dict[str, Any] = {"action_items": _visible_items(uid, items)}
    if not coverage.complete:
        result["message"] = CUT_SHORT_MESSAGE
    elif not items and not pinecone_enabled():
        result["message"] = NONE_IN_LOOKBACK_MESSAGE
    return localize_timestamps(result, zone) if zone is not None else result


def create_action_item(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    try:
        completed = parse_mcp_bool(arguments.get("completed"), "completed", default=False)
        item = mcp_action_items.create_action_item(
            uid,
            arguments.get("description"),
            due_at=arguments.get("due_at"),
            completed=completed,
        )
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    return {"success": True, "action_item": item}


def complete_action_item(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    action_item_id = arguments.get("action_item_id")
    if not isinstance(action_item_id, str) or not action_item_id:
        raise ToolExecutionError("action_item_id is required and must be a string", code=-32602)
    try:
        completed = parse_mcp_bool(arguments.get("completed"), "completed", default=True)
        item = mcp_action_items.set_completed(uid, action_item_id, completed=completed)
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    except mcp_action_items.ActionItemNotFound:
        raise ToolExecutionError("Action item not found", code=-32001)
    except mcp_action_items.ActionItemLocked:
        raise ToolExecutionError("A paid plan is required to modify this action item.", code=-32002)
    return {"success": True, "action_item": item}


def update_action_item(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    action_item_id = arguments.get("action_item_id")
    if not isinstance(action_item_id, str) or not action_item_id:
        raise ToolExecutionError("action_item_id is required and must be a string", code=-32602)
    try:
        item = mcp_action_items.update_action_item(
            uid,
            action_item_id,
            description=arguments.get("description"),
            due_at=arguments.get("due_at"),
        )
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    except mcp_action_items.ActionItemNotFound:
        raise ToolExecutionError("Action item not found", code=-32001)
    except mcp_action_items.ActionItemLocked:
        raise ToolExecutionError("A paid plan is required to modify this action item.", code=-32002)
    return {"success": True, "action_item": item}


def delete_action_item(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    action_item_id = arguments.get("action_item_id")
    if not isinstance(action_item_id, str) or not action_item_id:
        raise ToolExecutionError("action_item_id is required and must be a string", code=-32602)
    try:
        mcp_action_items.delete_action_item(uid, action_item_id)
    except mcp_action_items.ActionItemNotFound:
        raise ToolExecutionError("Action item not found", code=-32001)
    except mcp_action_items.ActionItemLocked:
        raise ToolExecutionError("A paid plan is required to modify this action item.", code=-32002)
    return {"success": True}
