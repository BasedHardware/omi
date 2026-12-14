"""Memory tool handlers for the hosted MCP server."""

import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple, cast

from fastapi import HTTPException

from database._client import db
from models.memories import MemoryDB, Memory, MemoryCategory, SubjectAttribution, compute_veracity
from testing.parity_pack_v0.live_capture import capture_memory_write
from utils.llm.memories import identify_category_for_memory
from utils.memory.memory_api_contract import MemoryApiExposure, memory_api_payload, memory_provenance_timestamps
from utils.memory.memory_service import MemoryService
from utils.memory.memory_system import MemorySystem
from utils.memory.product_authorization import (
    ProductAuthorizationContext,
    authorize_memory_external_default_memory_read,
    authorize_memory_external_default_memory_write,
)
from utils.mcp_dates import localize_timestamps, resolve_timezone
from utils.mcp_memories import (
    filter_and_sort_memories,
    parse_mcp_bool,
    parse_mcp_datetime,
    parse_mcp_int,
    parse_optional_mcp_bool,
)
from utils.mcp_server.constants import (
    MCP_MEMORY_BATCH_MAX_ITEMS,
    MCP_MEMORY_LIST_DEFAULT_LIMIT,
    MCP_MEMORY_LIST_MAX_LIMIT,
    MCP_MEMORY_LIST_MAX_SCAN,
)
from utils.mcp_server.cursors import (
    decode_cursor,
    encode_cursor,
    offset_position,
    uml_position,
)
from utils.mcp_server.errors import (
    ToolExecutionError,
    authorization_denied_error,
    raise_tool_error_from_http,
    stable_error_code,
    tool_error_from_http,
)
from utils.observability.fallback import record_fallback
from utils.other.list_budget import LIST_READ_DEFAULT_BUDGET_SECONDS, ListReadBudget
from utils.other.endpoints import check_rate_limit_context, check_rate_limit_inline

logger = logging.getLogger(__name__)


def _project_confidence(memory: Dict[str, Any]) -> Dict[str, Any]:
    """Use evidence as displayed by the read adapter without changing stored values."""
    capture = memory.get('capture_confidence')
    veracity = memory.get('veracity')
    evidence = [row for row in memory.get('evidence') or [] if isinstance(row, dict)]
    evidence_capture = next(
        (row['capture_confidence'] for row in evidence if type(row.get('capture_confidence')) in (int, float)),
        None,
    )
    if evidence_capture is not None:
        if capture is None:
            capture = evidence_capture
        if veracity is None:
            veracity = compute_veracity(evidence, memory.get('subject_attribution') or SubjectAttribution.unknown)
    return {'capture_confidence': capture, 'veracity': veracity}


def _memory_list_payload(memory: Dict[str, Any]) -> Dict[str, Any]:
    projected = {key: value for key, value in _project_confidence(memory).items() if value is not None}
    return {**memory, **memory_provenance_timestamps(memory), **projected}


def _memory_search_fields(memory: Dict[str, Any]) -> Dict[str, Any]:
    return {**memory_provenance_timestamps(memory), **_project_confidence(memory)}


def _log_grant_denial(tool: str, grant: Any) -> None:
    """Log a memory-grant denial's observability reason server-side.

    The model-visible error stays generic; the structured ``reason`` (missing
    grant, disabled key, rollout state) is what ops needs to tell "user has no
    memories" apart from "credential is not authorized". Only the reason field
    is logged — the rest of the observability payload can carry internal doc
    ids and must stay out of logs.
    """
    observability = getattr(grant, "observability", None)
    reason = (
        observability.get("reason")
        if isinstance(observability, dict)
        else observability if isinstance(observability, str) else getattr(grant, "reason", "unknown")
    )
    logger.warning("mcp memory grant denied tool=%s reason=%s", tool, reason)


_MEMORY_KEYSET_SORTS = frozenset({"scoring_desc", "updated_desc"})
_MEMORY_KEYSET_MAX_ROUNDS = 4
_MEMORY_SORTS = ("scoring_desc", "created_desc", "updated_desc", "manual_first")


def _decode_memory_cursor(
    cursor_token: Any, *, cursor_kind: str, uid: str, filters: Dict[str, Any], sort: str
) -> Dict[str, Any]:
    """Decode a memory cursor, naming a cross-sort reuse instead of "Invalid cursor".

    Cursors are bound to the validated filter set, which includes ``sort``. A
    client that follows the bounded-window coverage hint by switching to
    ``updated_desc`` while keeping the old cursor would otherwise get an opaque
    "Invalid cursor"; name the sort the cursor belongs to so the restart is
    unambiguous. Every other validation failure (wrong tool, user, or filters)
    keeps the original error.
    """
    try:
        return decode_cursor(cursor_token, kind=cursor_kind, uid=uid, filters=filters)
    except ToolExecutionError:
        for other_sort in _MEMORY_SORTS:
            if other_sort == sort:
                continue
            try:
                decode_cursor(
                    cursor_token,
                    kind=cursor_kind,
                    uid=uid,
                    filters={**filters, "sort": other_sort},
                )
            except ToolExecutionError:
                continue
            raise ToolExecutionError(
                f"This cursor was minted for sort={other_sort}. Restart with sort={other_sort}, or drop the "
                "cursor and restart with sort=updated_desc to page older candidates.",
                code=-32602,
            )
        raise


def _read_memories_keyset_page(
    uid: str,
    *,
    limit: int,
    uml_cursor: Optional[str],
    reviewed: Optional[bool],
    manually_added: Optional[bool],
    include_activity: bool,
    include_sensitive: bool,
    updated_after: Any,
    sort: str,
    categories: Optional[List[str]],
    budget: Optional[ListReadBudget] = None,
) -> tuple[Dict[str, Any], Optional[str]]:
    """Page the mixed memory view through ``MemoryService.read_page``.

    Eligible only for the sorts that match the view's natural order
    (``scoring_desc`` preserves it; ``updated_desc`` equals it); global
    reorders like ``created_desc`` still need the bounded full-scan path.
    Each round requests only what the page still needs so no filtered row is
    ever collected past the emitted limit — the inner cursor always sits
    after every row it scanned, so collected rows must all be emitted.
    Returns ``(result, resume_uml_cursor)``.
    """
    service = MemoryService(db_client=db)
    filtered: List[Dict[str, Any]] = []
    scanned = 0
    scan_truncated = False
    rounds = 0
    while len(filtered) < limit and rounds < _MEMORY_KEYSET_MAX_ROUNDS:
        try:
            page = service.read_page(
                uid,
                limit=limit - len(filtered),
                cursor=uml_cursor,
                **({"request_budget": budget} if budget is not None else {}),
            )
        except HTTPException as exc:
            raise_tool_error_from_http(exc)
        uml_cursor = page.next_cursor
        scan_truncated = scan_truncated or page.truncated
        scanned += len(page.memories)
        filtered.extend(
            filter_and_sort_memories(
                [memory.model_dump(mode='json') for memory in page.memories],
                reviewed=reviewed,
                manually_added=manually_added,
                include_activity=include_activity,
                include_sensitive=include_sensitive,
                updated_after=updated_after,
                sort=sort,
                categories=categories,
            )
        )
        rounds += 1
        if page.next_cursor is None:
            break
    if uml_cursor is not None and len(filtered) < limit:
        scan_truncated = True
    result = {
        'memories': filtered,
        'returned_count': len(filtered),
        'has_more': uml_cursor is not None,
        'more_in_window': False,
        'more_in_window_known': uml_cursor is None,
        'offset': 0,
        'limit': limit,
        'sort': sort,
        'include_activity': include_activity,
        'include_sensitive': include_sensitive,
        'scanned_count': scanned,
        'scan_truncated': scan_truncated,
    }
    return result, uml_cursor


def get_memories(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    raw_categories: object = arguments.get("categories", [])
    categories_list: List[Any] = cast(List[Any], raw_categories) if isinstance(raw_categories, list) else []
    try:
        limit = parse_mcp_int(
            arguments.get("limit"),
            "limit",
            default=MCP_MEMORY_LIST_DEFAULT_LIMIT,
            minimum=1,
            maximum=MCP_MEMORY_LIST_MAX_LIMIT,
        )
        offset = parse_mcp_int(arguments.get("offset"), "offset", default=0, minimum=0, maximum=100000)
        reviewed = parse_optional_mcp_bool(arguments.get("reviewed"), "reviewed")
        manually_added = parse_optional_mcp_bool(arguments.get("manually_added"), "manually_added")
        include_activity = parse_mcp_bool(arguments.get("include_activity"), "include_activity", default=False)
        include_sensitive = parse_mcp_bool(arguments.get("include_sensitive"), "include_sensitive", default=True)
        updated_after = parse_mcp_datetime(arguments.get("updated_after"), "updated_after")
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    sort = arguments.get("sort", "created_desc")
    if sort not in {"scoring_desc", "created_desc", "updated_desc", "manual_first"}:
        raise ToolExecutionError(
            "Invalid sort. Expected one of: scoring_desc, created_desc, updated_desc, manual_first.",
            code=-32602,
        )

    valid_categories: List[str] = []
    for cat in categories_list:
        try:
            valid_categories.append(MemoryCategory(cat).value)
        except ValueError:
            raise ToolExecutionError(f"Invalid memory category: '{cat}'", code=-32602)

    if auth_context is None:
        raise authorization_denied_error("Missing MCP API app/key identity for memory read authorization")
    app_key_grant = authorize_memory_external_default_memory_read(auth_context, db_client=db)
    if not app_key_grant.allowed:
        _log_grant_denial("get_memories", app_key_grant)
        raise authorization_denied_error(
            "This credential is not permitted to read memories. Check that it has the "
            "memories.read permission, or reconnect the account."
        )

    timezone_name = arguments.get("timezone")
    zone = resolve_timezone(uid, timezone_name) if timezone_name is not None else None
    result = memories_page_core(
        uid,
        limit=limit,
        offset=offset,
        cursor_token=arguments.get("cursor"),
        reviewed=reviewed,
        manually_added=manually_added,
        include_activity=include_activity,
        include_sensitive=include_sensitive,
        updated_after=updated_after,
        sort=sort,
        categories=valid_categories,
        cursor_kind="get_memories",
        budget=ListReadBudget(deadline_monotonic=time.monotonic() + LIST_READ_DEFAULT_BUDGET_SECONDS),
    )
    return localize_timestamps(result, zone) if zone is not None else result


def read_filtered_mcp_memories(
    uid: str, *, filters: dict, db_client: Any, budget: Optional[ListReadBudget] = None, max_candidates: int = 5000
) -> Tuple[List[Dict[str, Any]], int]:
    return MemoryService(db_client=db_client).read_mcp_filtered(
        uid, filters=filters, max_candidates=max_candidates, **({"budget": budget} if budget is not None else {})
    )


def memories_page_core(
    uid: str,
    *,
    limit: int,
    offset: int = 0,
    cursor_token: Optional[str] = None,
    reviewed: Optional[bool] = None,
    manually_added: Optional[bool] = None,
    include_activity: bool = False,
    include_sensitive: bool = True,
    updated_after: Any = None,
    sort: str = "created_desc",
    categories: Optional[List[str]] = None,
    max_scan: int = MCP_MEMORY_LIST_MAX_SCAN,
    cursor_kind: str,
    budget: Optional[ListReadBudget] = None,
) -> Dict[str, Any]:
    """Authorize upstream, then read complete candidates or a resumable keyset.

    Unfiltered global sorts retain an explicitly bounded source window. Native
    updated/scoring keysets keep their independent signed stream positions.
    max_scan bounds each materialized source window; REST may share a stricter
    request budget across candidate reads, lineage checks and suppression.
    """
    valid_categories = list(categories or [])
    filters = {
        "categories": sorted(valid_categories),
        "sort": sort,
        "reviewed": reviewed,
        "manually_added": manually_added,
        "updated_after": updated_after.isoformat() if updated_after else None,
        "include_activity": include_activity,
        "include_sensitive": include_sensitive,
    }
    uml_cursor = None
    if cursor_token is not None:
        if offset != 0:
            raise ToolExecutionError("cursor and offset are mutually exclusive.", code=-32602)
        position = _decode_memory_cursor(cursor_token, cursor_kind=cursor_kind, uid=uid, filters=filters, sort=sort)
        if "uml" in position:
            uml_cursor = uml_position(position)
        else:
            offset = offset_position(position)

    sparse_filters = (
        updated_after is not None or reviewed is not None or manually_added is not None or bool(valid_categories)
    )
    use_keyset = not sparse_filters and sort in _MEMORY_KEYSET_SORTS
    if not sparse_filters and not use_keyset:
        # Released default reads sort a bounded newest-updated source window.
        # One released-size first batch avoids main's growing prefix rereads;
        # it cannot prove global exhaustion, even when policy hides some rows.
        window_limit = min(max_scan, 200, max(100, limit * 3))
        source = [
            memory.model_dump(mode='json')
            for memory in MemoryService(db_client=db).read(
                uid, limit=window_limit, offset=0, **({'budget': budget} if budget is not None else {})
            )
        ]
        rows = filter_and_sort_memories(
            source, include_activity=include_activity, include_sensitive=include_sensitive, sort=sort
        )
        page = rows[offset : offset + limit]
        more = len(rows) > offset + limit
        # ``has_more``/``next_cursor`` describe pageable continuation inside
        # this window only. A short source read is not proof of exhaustion:
        # the keyset fill also stops on the request budget and the raw-row cap,
        # so global coverage stays explicitly unknown.
        result = {
            'memories': page,
            'returned_count': len(page),
            'has_more': more,
            'more_in_window': more,
            'more_in_window_known': True,
            'scan_truncated': True,
            'scanned_count': len(source),
            'matched_count': len(rows),
            'offset': offset,
            'limit': limit,
            'sort': sort,
            'include_activity': include_activity,
            'include_sensitive': include_sensitive,
            'coverage': (
                'bounded newest-updated source window; global ordering and exhaustion are unknown; '
                'has_more and next_cursor describe only this window. To page older candidates, restart with '
                'sort=updated_desc and no cursor; a cursor minted for this sort cannot be reused with another sort.'
            ),
            'source_window_limit': window_limit,
        }
        if more:
            result['next_cursor'] = encode_cursor(
                kind=cursor_kind, uid=uid, position={'offset': offset + len(page)}, filters=filters
            )
        resume_uml = None
    elif not use_keyset:
        if uml_cursor is not None:
            raise ToolExecutionError(
                'This filtered cursor predates indexed memory windows. Restart without cursor.', code=-32602
            )
        rows, scanned_count = read_filtered_mcp_memories(
            uid,
            db_client=db,
            budget=budget,
            max_candidates=max_scan,
            filters={
                'reviewed': reviewed,
                'manually_added': manually_added,
                'include_activity': include_activity,
                'include_sensitive': include_sensitive,
                'updated_after': updated_after,
                'sort': sort,
                'categories': valid_categories or None,
            },
        )
        page = rows[offset : offset + limit]
        has_more = len(rows) > offset + limit
        result: Dict[str, Any] = {
            'memories': page,
            'returned_count': len(page),
            'has_more': has_more,
            'more_in_window': has_more,
            'scan_truncated': False,
            'scanned_count': scanned_count,
            'matched_count': len(rows),
            'offset': offset,
            'limit': limit,
            'sort': sort,
            'include_activity': include_activity,
            'include_sensitive': include_sensitive,
        }
        if has_more:
            result['next_cursor'] = encode_cursor(
                kind=cursor_kind, uid=uid, position={'offset': offset + len(page)}, filters=filters
            )
        resume_uml = None
    else:
        result, resume_uml = _read_memories_keyset_page(
            uid,
            limit=offset + limit,
            uml_cursor=uml_cursor,
            reviewed=reviewed,
            manually_added=manually_added,
            include_activity=include_activity,
            include_sensitive=include_sensitive,
            updated_after=updated_after,
            sort=sort,
            categories=valid_categories or None,
            budget=budget,
        )
        result['memories'] = result['memories'][offset : offset + limit]
        result['returned_count'] = len(result['memories'])
        result['offset'] = offset
        result['limit'] = limit
    if result.get('scan_truncated') and use_keyset and not result.get('memories'):
        raise ToolExecutionError(
            'memory_scan_incomplete: no complete empty page can be established; narrow updated_after or use updated_desc and a cursor.',
            code=-32009,
            http_status=503,
        )
    if result.get('scan_truncated') and use_keyset:
        if resume_uml is not None:
            result['coverage'] = (
                'bounded_scan; continue with next_cursor; candidates beyond the scan budget may be omitted'
            )
        else:
            result['coverage'] = (
                'bounded_scan; the scan budget ended before global exhaustion could be established and this '
                'sort has no continuation; narrow updated_after or retry with a smaller limit'
            )
    # Apply locked content truncation
    for memory in result["memories"]:
        if memory.get('is_locked', False):
            content = memory.get('content') or ''
            memory['content'] = (content[:70] + '...') if len(content) > 70 else content

    if resume_uml is not None:
        result["next_cursor"] = encode_cursor(
            kind=cursor_kind,
            uid=uid,
            position={"uml": resume_uml},
            filters=filters,
        )
    result["memories"] = [_memory_list_payload(memory) for memory in result["memories"]]
    result["effective_limit"] = limit
    return result


def _require_memory_write_grant(
    tool: str,
    auth_context: Optional[ProductAuthorizationContext],
) -> None:
    """Authorize the credential's external default-memory write grant."""
    if auth_context is None:
        raise authorization_denied_error("Missing MCP API app/key identity for memory write authorization")
    write_grant = authorize_memory_external_default_memory_write(auth_context, db_client=db)
    if not write_grant.allowed:
        _log_grant_denial(tool, write_grant)
        raise authorization_denied_error(
            "This credential is not permitted to write memories. Check that it has the "
            "memories.write permission, or reconnect the account."
        )


def _resolve_memory_category(raw_category: Any, content: str) -> MemoryCategory:
    # Honor an explicit category when it names a real MemoryCategory; otherwise
    # keep the classifier fallback.
    category = None
    if raw_category:
        try:
            category = MemoryCategory(str(raw_category))
        except ValueError:
            category = None
    if category is None:
        category = identify_category_for_memory(content)
    return category


def _create_one_memory(
    uid: str,
    memory: Memory,
    *,
    operation: str,
    upsert_vector: bool = False,
) -> MemoryDB:
    """Create one memory through the same external write path as ``create_memory``."""
    memory_db = MemoryDB.from_memory(memory, uid, None, True)
    memory_db = MemoryService(db_client=db).create_external_memory(
        uid,
        memory_db,
        memory_system=MemorySystem.CANONICAL,
        consumer='mcp',
        operation=operation,
        upsert_vector=upsert_vector,
        require_canonical_promotion=True,
    )
    capture_memory_write(
        principal_id=uid,
        source=operation,
        session_id=memory_db.id,
        memories=[memory_db],
    )
    return memory_db


def _charge_memories_create(uid: str, auth_context: Optional[ProductAuthorizationContext]) -> None:
    """Charge one item against the shared ``memories:create`` write bucket.

    Mirrors the transport's per-call write charge: OAuth/API-key grants are
    limited per credential via the product context, with a per-UID fallback —
    and the same fail-closed limiter errors (429/503) as a singular write.
    """
    if auth_context is not None:
        check_rate_limit_context(auth_context, "memories:create")
    else:
        check_rate_limit_inline(uid, "memories:create")


def _batch_item_error(exc: HTTPException) -> Dict[str, str]:
    """Map a limiter/write HTTPException to a per-item error object."""
    if exc.status_code == 429:
        return {"code": "rate_limited", "message": f"{exc.detail}"}
    if exc.status_code == 403:
        return {
            "code": "authorization_denied",
            "message": "This credential is not permitted to perform this write.",
        }
    tool_error = tool_error_from_http(exc)
    return {"code": stable_error_code(tool_error), "message": tool_error.message}


def create_memory(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    content = arguments.get("content")
    if not isinstance(content, str) or not content:
        raise ToolExecutionError("Content is required and must be a string")

    _require_memory_write_grant("create_memory", auth_context)

    category = _resolve_memory_category(arguments.get("category"), content)
    try:
        memory_db = _create_one_memory(
            uid,
            Memory(content=content, category=category),
            operation="mcp_tool_memory_create",
        )
    except HTTPException as exc:
        raise_tool_error_from_http(exc)

    return {"success": True, "memory": memory_api_payload(memory_db, MemoryApiExposure.CANONICAL)}


def create_memories(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    """Create 1..25 memories in one call with per-item results.

    Every VALID item — including duplicates and items that later fail to
    store — is charged once against the ``memories:create`` bucket, so a
    batch of 25 cannot bypass the singular write limit; malformed items are
    rejected before their charge. The write bucket is charged
    inside this handler (the tool spec carries no transport-level
    ``rate_bucket``), preserving the fail-closed 429/503 limiter errors as
    per-item failures rather than aborting the whole batch. Within-batch
    exact ``(content, category)`` duplicates answer ``duplicate`` pointing at
    the first created id — dedupe is batch-local only; it never assumes a
    cross-request/cross-user cache.
    """
    raw_items = arguments.get("items")
    if not isinstance(raw_items, list):
        raise ToolExecutionError("items must be an array of memory objects", code=-32602)
    if not 1 <= len(raw_items) <= MCP_MEMORY_BATCH_MAX_ITEMS:
        raise ToolExecutionError(
            f"items must contain between 1 and {MCP_MEMORY_BATCH_MAX_ITEMS} memories",
            code=-32602,
        )

    _require_memory_write_grant("create_memories", auth_context)

    results: List[Dict[str, Any]] = []
    first_created_id_by_key: Dict[Any, str] = {}
    for index, item in enumerate(raw_items):
        if not isinstance(item, dict):
            results.append(
                {
                    "index": index,
                    "status": "error",
                    "error": {"code": "invalid_arguments", "message": "Each item must be an object."},
                }
            )
            continue
        content = item.get("content")
        if not isinstance(content, str) or not content:
            results.append(
                {
                    "index": index,
                    "status": "error",
                    "error": {
                        "code": "invalid_arguments",
                        "message": "Each item requires a non-empty content string.",
                    },
                }
            )
            continue

        try:
            _charge_memories_create(uid, auth_context)
        except HTTPException as exc:
            results.append({"index": index, "status": "error", "error": _batch_item_error(exc)})
            continue

        dedupe_key = (content, item.get("category") if isinstance(item.get("category"), str) else None)
        first_created_id = first_created_id_by_key.get(dedupe_key)
        if first_created_id is not None:
            results.append({"index": index, "status": "duplicate", "memory_id": first_created_id})
            continue

        category = _resolve_memory_category(item.get("category"), content)
        try:
            memory_db = _create_one_memory(
                uid,
                Memory(content=content, category=category),
                operation="mcp_tool_memories_create",
            )
        except HTTPException as exc:
            results.append({"index": index, "status": "error", "error": _batch_item_error(exc)})
            continue
        except Exception:
            # Unexpected store failures must not abort the rest of the batch;
            # the stack trace stays server-side like the singular tool error.
            logger.exception("mcp create_memories item failed index=%d", index)
            results.append(
                {
                    "index": index,
                    "status": "error",
                    "error": {"code": "internal", "message": "Memory could not be created. Retry shortly."},
                }
            )
            continue
        memory_id = str(memory_db.id)
        first_created_id_by_key[dedupe_key] = memory_id
        results.append({"index": index, "status": "created", "memory_id": memory_id})

    return {"results": results}


def delete_memory(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    memory_id = arguments.get("memory_id")
    if not isinstance(memory_id, str) or not memory_id:
        raise ToolExecutionError("memory_id is required and must be a string")

    if auth_context is None:
        raise authorization_denied_error("Missing MCP API app/key identity for memory write authorization")
    write_grant = authorize_memory_external_default_memory_write(auth_context, db_client=db)
    if not write_grant.allowed:
        _log_grant_denial("delete_memory", write_grant)
        raise authorization_denied_error(
            "This credential is not permitted to write memories. Check that it has the "
            "memories.write permission, or reconnect the account."
        )

    try:
        MemoryService(db_client=db).delete_external_memory(
            uid,
            memory_id,
            memory_system=MemorySystem.CANONICAL,
            consumer='mcp',
            operation="mcp_tool_memory_delete",
            delete_vector=False,
        )
    except HTTPException as exc:
        raise_tool_error_from_http(exc)
    return {"success": True}


def edit_memory(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    memory_id = arguments.get("memory_id")
    content = arguments.get("content")
    if not isinstance(memory_id, str) or not isinstance(content, str) or not memory_id or not content:
        raise ToolExecutionError("memory_id and content are required and must be strings")

    if auth_context is None:
        raise authorization_denied_error("Missing MCP API app/key identity for memory write authorization")
    write_grant = authorize_memory_external_default_memory_write(auth_context, db_client=db)
    if not write_grant.allowed:
        _log_grant_denial("edit_memory", write_grant)
        raise authorization_denied_error(
            "This credential is not permitted to write memories. Check that it has the "
            "memories.write permission, or reconnect the account."
        )

    if not content.strip():
        raise ToolExecutionError("content must not be empty", code=-32602)
    try:
        MemoryService(db_client=db).update_external_memory_content(
            uid,
            memory_id,
            content,
            memory_system=MemorySystem.CANONICAL,
            consumer='mcp',
            operation="mcp_tool_memory_edit",
            upsert_vector=False,
        )
    except HTTPException as exc:
        raise_tool_error_from_http(exc)
    return {"success": True}


_MEMORY_SEARCH_MIN_TOKEN_LENGTH = 3
_MEMORY_SEARCH_TOKEN_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
_MEMORY_LEXICAL_PAGE_SIZE = 100
_MEMORY_LEXICAL_NO_HIT_MAX_ROUNDS = 1
# Bounded read budget per lexical fallback call:
# - Healthy-index no-hit: at most 1 merged read_page round (limit=100, <= 200 docs, <= 5s)
# - Index outage: at most _MEMORY_KEYSET_MAX_ROUNDS (4) rounds (limit=100 each, <= 800 docs, <= 5s)
_MEMORY_LEXICAL_BUDGET_SECONDS = min(LIST_READ_DEFAULT_BUDGET_SECONDS, 5.0)
_MEMORY_LEXICAL_NO_HIT_MAX_DOCUMENTS = _MEMORY_LEXICAL_NO_HIT_MAX_ROUNDS * _MEMORY_LEXICAL_PAGE_SIZE * 2
_MEMORY_LEXICAL_OUTAGE_MAX_DOCUMENTS = _MEMORY_KEYSET_MAX_ROUNDS * _MEMORY_LEXICAL_PAGE_SIZE * 2
_PROGRAMMING_ERRORS = (TypeError, KeyError, AttributeError, ValueError)


def _tokenize_lexical_terms(text: str) -> tuple[str, ...]:
    """Extract unique Unicode whole tokens of length >= _MEMORY_SEARCH_MIN_TOKEN_LENGTH."""
    folded = str(text or "").casefold()
    return tuple(
        dict.fromkeys(
            token for token in _MEMORY_SEARCH_TOKEN_RE.findall(folded) if len(token) >= _MEMORY_SEARCH_MIN_TOKEN_LENGTH
        )
    )


def _lexical_search_memories(
    uid: str,
    query: str,
    *,
    limit: int,
    max_rounds: int = _MEMORY_KEYSET_MAX_ROUNDS,
    budget: Optional[ListReadBudget] = None,
) -> List[Dict[str, Any]]:
    """Bounded lexical fallback over ``MemoryService.read_page`` when vector/canonical search misses.

    Enforces a request-scoped ``ListReadBudget`` (at most 1 page / 200 docs on healthy no-hit,
    at most 4 pages / 800 docs on index outage, and 5s wall clock) and matches Unicode whole tokens
    of length >= 3 against the same eligibility set and projected fields as ``search_mcp``.
    """
    tokens = _tokenize_lexical_terms(query)
    if not tokens:
        return []
    service = MemoryService(db_client=db)
    uml_cursor: Optional[str] = None
    rounds = 0
    bounded_rounds = max(1, min(max_rounds, _MEMORY_KEYSET_MAX_ROUNDS))
    max_documents = (
        _MEMORY_LEXICAL_NO_HIT_MAX_DOCUMENTS
        if bounded_rounds <= _MEMORY_LEXICAL_NO_HIT_MAX_ROUNDS
        else _MEMORY_LEXICAL_OUTAGE_MAX_DOCUMENTS
    )
    request_budget = budget or ListReadBudget.for_request(
        None,
        route="mcp_memory_search_lexical_fallback",
        seconds=_MEMORY_LEXICAL_BUDGET_SECONDS,
        max_documents=max_documents,
    )
    scored: List[tuple[float, int, Dict[str, Any]]] = []
    seen_ids: set[str] = set()
    ordinal = 0

    while rounds < bounded_rounds and not request_budget.truncated:
        page = service.read_page(
            uid,
            limit=_MEMORY_LEXICAL_PAGE_SIZE,
            cursor=uml_cursor,
            request_budget=request_budget,
        )
        uml_cursor = page.next_cursor
        rounds += 1
        filtered = filter_and_sort_memories(
            [memory.model_dump(mode="json") for memory in page.memories],
            include_activity=False,
            include_sensitive=True,
            sort="scoring_desc",
        )
        for memory in filtered:
            if (
                memory.get("is_locked", False)
                or memory.get("user_review") is False
                or memory.get("invalid_at") is not None
            ):
                continue
            memory_id = str(memory.get("id") or "")
            if not memory_id or memory_id in seen_ids:
                continue
            content = str(memory.get("content") or "").strip()
            if not content:
                continue
            content_tokens = set(_MEMORY_SEARCH_TOKEN_RE.findall(content.casefold()))
            matched = sum(1 for term in tokens if term in content_tokens)
            if not matched:
                continue
            score = round(matched / len(tokens), 4)
            seen_ids.add(memory_id)
            raw_cat = memory.get("category")
            category_val = getattr(raw_cat, "value", raw_cat) or "other"
            scored.append(
                (
                    score,
                    ordinal,
                    {
                        "id": memory_id,
                        "content": content,
                        "category": str(category_val),
                        "relevance_score": score,
                        **_memory_search_fields(memory),
                    },
                )
            )
            ordinal += 1
        if uml_cursor is None or page.truncated or request_budget.truncated:
            break

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in scored[:limit]]


def search_memories(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    query = arguments.get("query")
    if not isinstance(query, str) or not query:
        raise ToolExecutionError("query is required")
    if not query.strip():
        raise ToolExecutionError("query must not be blank", code=-32602)

    try:
        limit = parse_mcp_int(arguments.get("limit"), "limit", default=10, minimum=1, maximum=20)
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)

    if auth_context is None:
        raise authorization_denied_error("Missing MCP API app/key identity for memory read authorization")
    app_key_grant = authorize_memory_external_default_memory_read(auth_context, db_client=db)
    if not app_key_grant.allowed:
        _log_grant_denial("search_memories", app_key_grant)
        raise authorization_denied_error(
            "This credential is not permitted to read memories. Check that it has the "
            "memories.read permission, or reconnect the account."
        )

    timezone_name = arguments.get("timezone")
    zone = resolve_timezone(uid, timezone_name) if timezone_name is not None else None
    result = search_memories_core(uid, query, limit=limit)
    return localize_timestamps(result, zone) if zone is not None else result


def search_memories_core(
    uid: str,
    query: str,
    *,
    limit: int,
    budget: Optional[ListReadBudget] = None,
) -> Dict[str, Any]:
    """Shared authorized-by-caller search; eligibility remains in MemoryService."""
    capped_limit = max(1, min(limit, 20))
    index_unavailable = False
    fallback_reason = "unavailable"
    try:
        rows = MemoryService(db_client=db).search_mcp(
            uid,
            query,
            limit=limit,
            project_fields=_memory_search_fields,
        )
    except HTTPException as exc:
        if exc.status_code < 500:
            raise_tool_error_from_http(exc)
        index_unavailable = True
        fallback_reason = "http_error"
        logger.warning("MCP memory index search unavailable status_code=%s", exc.status_code)
        rows = []
    except _PROGRAMMING_ERRORS:
        raise
    except Exception as exc:
        index_unavailable = True
        fallback_reason = "unavailable"
        logger.warning("MCP memory index search unavailable error_type=%s", type(exc).__name__)
        rows = []

    coverage = "eligible_indexed_memories"
    if not rows:
        max_rounds = _MEMORY_KEYSET_MAX_ROUNDS if index_unavailable else _MEMORY_LEXICAL_NO_HIT_MAX_ROUNDS
        try:
            rows = _lexical_search_memories(
                uid,
                query,
                limit=capped_limit,
                max_rounds=max_rounds,
                budget=budget,
            )
        except HTTPException as exc:
            if index_unavailable:
                record_fallback(
                    component="agent_tools",
                    from_mode="indexed_memories",
                    to_mode="lexical_scan",
                    reason=fallback_reason,
                    outcome="exhausted",
                    log=logger,
                )
            raise_tool_error_from_http(exc)
        except _PROGRAMMING_ERRORS:
            raise
        except Exception as exc:
            if index_unavailable:
                record_fallback(
                    component="agent_tools",
                    from_mode="indexed_memories",
                    to_mode="lexical_scan",
                    reason=fallback_reason,
                    outcome="exhausted",
                    log=logger,
                )
            raise ToolExecutionError(
                "Memory index search is unavailable and lexical memory search failed. "
                "Use get_memories to browse recent memories; this does not establish that the topic is absent.",
                code=-32009,
                http_status=503,
            ) from exc
        if index_unavailable:
            if not rows:
                record_fallback(
                    component="agent_tools",
                    from_mode="indexed_memories",
                    to_mode="lexical_scan",
                    reason=fallback_reason,
                    outcome="exhausted",
                    log=logger,
                )
                raise ToolExecutionError(
                    "Memory index search is unavailable and bounded lexical scan found no matches. "
                    "Use get_memories to browse recent memories; this does not establish that the topic is absent.",
                    code=-32009,
                    http_status=503,
                )
            record_fallback(
                component="agent_tools",
                from_mode="indexed_memories",
                to_mode="lexical_scan",
                reason=fallback_reason,
                outcome="degraded",
                log=logger,
            )
            coverage = "lexical_fallback_only"
        elif rows:
            coverage = "eligible_indexed_memories_with_lexical_recovery"

    result = {"memories": rows[:capped_limit], "effective_limit": capped_limit, "search_coverage": coverage}
    if not rows:
        result["message"] = "No eligible indexed matches. This does not establish absence; use the memory list."
    return result
