"""Memory tool handlers for the hosted MCP server."""

import logging
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, cast

from fastapi import HTTPException
from google.api_core.exceptions import DeadlineExceeded

from database._client import db
from database.conversation_markers import ConversationMarkersUnavailable
from models.memories import MemoryDB, Memory, MemoryCategory, SubjectAttribution, compute_veracity
from testing.parity_pack_v0.live_capture import capture_memory_write
from utils.llm.memories import identify_category_for_memory
from utils.memory.memory_api_contract import MemoryApiExposure, memory_api_payload, memory_provenance_timestamps
from utils.memory.memory_service import MemoryService
from utils.memory.memory_system import MemorySystem
from utils.memory.read_resilience import MemoryBackingStoreUnavailable
from utils.memory.product_authorization import (
    ProductAuthorizationContext,
    authorize_memory_external_default_memory_read,
    authorize_memory_external_default_memory_write,
)
from utils.memory_search_coverage import INCOMPLETE_RESULTS_NOTE, incomplete_empty_message, track_search_coverage
from utils.mcp_dates import localize_timestamps, resolve_timezone
from utils.mcp_memories import (
    filter_and_sort_memories,
    is_activity_memory,
    parse_mcp_bool,
    parse_mcp_datetime,
    parse_mcp_int,
    parse_optional_mcp_bool,
)
from utils.mcp_server.constants import (
    MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS,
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
from utils.mcp_server.helpers import is_backfill, list_fields
from utils.mcp_server.payloads import admitted_row_count
from utils.observability.fallback import record_fallback
from utils.other.list_budget import LIST_READ_DEFAULT_BUDGET_SECONDS, ListReadBudget, ListReadBudgetExhausted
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


MEMORY_FIELDS = tuple(
    (
        "id content category created_at updated_at source_at extracted_at conversation_id source_type source_id "
        "memory_tier manually_added reviewed visibility tags subject_attribution capture_confidence veracity is_backfill evidence"
    ).split()
)


def _visible_provenance(row: Dict[str, Any]) -> Dict[str, Any]:
    evidence = row.get("evidence") or []
    visible = [
        e
        for e in evidence
        if isinstance(e, dict)
        and e.get("redaction_status", "active") == "active"
        and e.get("source_state", "active") == "active"
        and e.get("encryption_or_redaction_status", "active") == "active"
        and e.get("provenance_visibility", "visible") == "visible"
    ]
    if len(visible) == len(evidence):
        return row
    # The compatibility adapter can also derive the conversation id from evidence.
    conversation = next((e.get("source_id") for e in reversed(visible) if e.get("source_type") == "conversation"), None)
    return {**row, "evidence": visible, "conversation_id": conversation, "capture_confidence": None, "veracity": None}


def _compact_memory(row: Dict[str, Any], fields: Optional[list[str]], include_evidence: bool) -> Dict[str, Any]:
    evidence = row.get("evidence") or []
    first = evidence[0] if evidence else {}
    conversation = row.get("conversation_id") or first.get("conversation_id")
    kind = first.get("source_type") or ""
    if kind == "conversation":
        conversation = conversation or first.get("source_id")
    elif kind not in ("chat", "manual") and not (
        isinstance(kind, str) and kind.startswith("integration:") and kind.removeprefix("integration:")
    ):
        kind = "conversation" if conversation else "manual" if row.get("manually_added") else "unknown"
    projected = {
        **row,
        "source_type": kind,
        "source_id": first.get("source_id") or conversation,
        "conversation_id": conversation,
        "is_backfill": is_backfill(row.get("created_at"), row.get("source_at")),
    }
    result = {
        key: projected[key]
        for key in MEMORY_FIELDS
        if key != "evidence" and key in projected and (fields is None or key == "id" or key in fields)
    }
    if result.get("memory_tier") is None:
        result.pop("memory_tier", None)
    if not result.get("tags"):
        result.pop("tags", None)
    if include_evidence and (fields is None or "evidence" in fields):
        result["evidence"] = evidence
    return result


def _without_backfill(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        row
        for row in rows
        if not is_backfill(row.get("created_at"), memory_provenance_timestamps(_visible_provenance(row))["source_at"])
    ]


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
# ``MemoryReadResilience`` admits two ``read_page`` calls per request budget
# (``MemoryReadAttempts``); a third round on the same budget is always denied.
_MEMORY_KEYSET_BUDGETED_ROUNDS = 2
_MEMORY_SORTS = ("scoring_desc", "created_desc", "updated_desc", "manual_first")
# Released default sorts read at most this many newest-updated rows per window.
_MEMORY_SOURCE_WINDOW_MAX = 200
_MEMORY_WINDOW_COVERAGE = (
    'bounded newest-updated source window; rows are ordered within this window only, so global ordering and '
    'exhaustion are unknown. has_more and next_cursor continue through this window and then into the next '
    'older window, up to the compatibility ceiling. For one global newest-updated order, restart with '
    'sort=updated_desc and no cursor; a cursor minted for this sort cannot be reused with another sort.'
)
_MEMORY_ACTIVITY_NOTE = (
    'include_activity=true matched no activity memories on this page. Screen and app activity '
    '(focus sessions, apps, window titles) is served by get_screen_activity.'
)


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
    exclude_backfill: bool = False,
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

    A backing-store failure after rows were collected returns those rows with
    the cursor the failed round started from, so the client resumes exactly
    there. A failure before any row is collected propagates as
    ``MemoryBackingStoreUnavailable`` for the caller to degrade.
    Returns ``(result, resume_uml_cursor)``.
    """
    service = MemoryService(db_client=db)
    filtered: List[Dict[str, Any]] = []
    scanned = 0
    scan_truncated = False
    rounds = 0
    max_rounds = _MEMORY_KEYSET_BUDGETED_ROUNDS if budget is not None else _MEMORY_KEYSET_MAX_ROUNDS
    while len(filtered) < limit and rounds < max_rounds:
        try:
            page = service.read_page(
                uid,
                limit=limit - len(filtered),
                cursor=uml_cursor,
                **({"request_budget": budget} if budget is not None else {}),
            )
        except MemoryBackingStoreUnavailable as exc:
            # The resilience log keeps only the class; name the branch here.
            logger.warning(
                "mcp memory keyset page unavailable round=%d rows=%d stream=%s detail=%s cause=%s",
                rounds,
                len(filtered),
                exc.stream,
                exc.detail,
                type(exc.__cause__).__name__ if exc.__cause__ is not None else 'none',
            )
            if not filtered:
                raise
            scan_truncated = True
            break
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
        if exclude_backfill:
            filtered = _without_backfill(filtered)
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
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + LIST_READ_DEFAULT_BUDGET_SECONDS)
    fields = list_fields(arguments.get("fields"), MEMORY_FIELDS)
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
        include_evidence = parse_mcp_bool(arguments.get("include_evidence"), "include_evidence", default=False)
        exclude_backfill = parse_mcp_bool(arguments.get("exclude_backfill"), "exclude_backfill", default=False)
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

    def present(result: Dict[str, Any]) -> Dict[str, Any]:
        if include_activity and not any(is_activity_memory(memory) for memory in result["memories"]):
            result = {**result, "note": _MEMORY_ACTIVITY_NOTE}
        result = {**result, "memories": [_compact_memory(row, fields, include_evidence) for row in result["memories"]]}
        return localize_timestamps(result, zone) if zone is not None else result

    try:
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
            budget=budget,
            present=present,
            fields=fields,
            include_evidence=include_evidence,
            exclude_backfill=exclude_backfill,
            max_response_chars=MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS,
        )
        if not result['scanned_count']:
            budget.check()
            # At exactly zero documents check() passes, but the first linked
            # row can still require a marker read and leave the window partial.
            if budget.truncated:
                raise ListReadBudgetExhausted('documents')
        return result
    except (ConversationMarkersUnavailable, ListReadBudgetExhausted, DeadlineExceeded) as exc:
        raise ToolExecutionError(
            'Memory list temporarily unavailable. Retry shortly.', code=-32009, http_status=503
        ) from exc


def read_filtered_mcp_memories(
    uid: str, *, filters: dict, db_client: Any, budget: Optional[ListReadBudget] = None, max_candidates: int = 5000
) -> Tuple[List[Dict[str, Any]], int]:
    return MemoryService(db_client=db_client).read_mcp_filtered(
        uid, filters=filters, max_candidates=max_candidates, **({"budget": budget} if budget is not None else {})
    )


def _window_position(position: Dict[str, Any], max_scan: int) -> Tuple[int, int]:
    """Validate an older-window position ``{"window": start, "window_limit": size}``."""
    start = position.get("window")
    size = position.get("window_limit")
    for value, upper in ((start, max_scan - 1), (size, _MEMORY_SOURCE_WINDOW_MAX)):
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= upper:
            raise ToolExecutionError("Invalid cursor", code=-32602)
    return cast(int, start), cast(int, size)


def _read_source_window(
    uid: str,
    *,
    limit: int,
    offset: int,
    window_start: int,
    window_limit: int,
    exclude_backfill: bool = False,
    include_activity: bool,
    include_sensitive: bool,
    sort: str,
    max_scan: int,
    budget: Optional[ListReadBudget],
) -> Tuple[Dict[str, Any], bool, Optional[Dict[str, Any]]]:
    """Read one bounded newest-updated source window and sort it by ``sort``.

    Returns ``(result, more_in_window, older_window_position)``. A full source
    read can have older rows behind it, so it names the next window until the
    ``max_scan`` compatibility ceiling; a short read cannot prove exhaustion
    (the request budget may have stopped it), so it names none. Each older
    window rereads its prefix inside ``MemoryService.read``; ``max_scan`` and
    the request budget bound that per call.
    """
    read_limit = min(window_limit, max_scan - window_start)
    source = [
        memory.model_dump(mode='json')
        for memory in MemoryService(db_client=db).read(
            uid, limit=read_limit, offset=window_start, **({'budget': budget} if budget is not None else {})
        )
    ]
    rows = filter_and_sort_memories(
        source, include_activity=include_activity, include_sensitive=include_sensitive, sort=sort
    )
    if exclude_backfill:
        rows = _without_backfill(rows)
    page = rows[offset : offset + limit]
    more = len(rows) > offset + limit
    next_window = window_start + len(source)
    older = None
    if not more and len(source) >= read_limit and next_window < max_scan:
        older = {'window': next_window, 'window_limit': window_limit, 'offset': 0}
    result = {
        'memories': page,
        'returned_count': len(page),
        'has_more': more or older is not None,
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
        'coverage': _MEMORY_WINDOW_COVERAGE,
        'source_window_limit': window_limit,
        'source_window_start': window_start,
    }
    return result, more, older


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
    fields: Optional[list[str]] = None,
    include_evidence: bool = False,
    exclude_backfill: bool = False,
    present: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    max_response_chars: Optional[int] = None,
) -> Dict[str, Any]:
    """Authorize upstream, then read complete candidates or a resumable keyset.

    Unfiltered global sorts read bounded newest-updated source windows and
    continue into older windows. Native updated/scoring keysets keep their
    independent signed stream positions. max_scan bounds each materialized
    source window; REST may share a stricter request budget across candidate
    reads, lineage checks and suppression. ``present`` shapes the emitted
    result (timezone, notes); ``max_response_chars`` caps its serialized size,
    emitting a leading prefix with a cursor that resumes after it.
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
    if fields is not None:
        filters["fields"] = fields
    if include_evidence:
        filters["include_evidence"] = True
    if exclude_backfill:
        filters["exclude_backfill"] = True
    uml_cursor = None
    window_start = 0
    window_limit = min(max_scan, _MEMORY_SOURCE_WINDOW_MAX, max(100, limit * 3))
    if cursor_token is not None:
        if offset != 0:
            raise ToolExecutionError("cursor and offset are mutually exclusive.", code=-32602)
        position = _decode_memory_cursor(cursor_token, cursor_kind=cursor_kind, uid=uid, filters=filters, sort=sort)
        if "uml" in position:
            uml_cursor = uml_position(position)
            offset = offset_position(position) if "offset" in position else 0
        else:
            offset = offset_position(position)
            if "window" in position:
                window_start, window_limit = _window_position(position, max_scan)

    sparse_filters = (
        updated_after is not None or reviewed is not None or manually_added is not None or bool(valid_categories)
    )
    use_keyset = not sparse_filters and sort in _MEMORY_KEYSET_SORTS

    def read_window() -> Tuple[Dict[str, Any], bool, Optional[Dict[str, Any]]]:
        return _read_source_window(
            uid,
            limit=limit,
            offset=offset,
            window_start=window_start,
            window_limit=window_limit,
            exclude_backfill=exclude_backfill,
            include_activity=include_activity,
            include_sensitive=include_sensitive,
            sort=sort,
            max_scan=max_scan,
            budget=budget,
        )

    # Every emitted row sits at ``offset + i`` in the position space named by
    # ``position_base``; ``continuation`` is the cursor position after the page.
    position_base: Dict[str, Any] = {}
    continuation: Optional[Dict[str, Any]] = None
    resume_uml = None
    if not sparse_filters and not use_keyset:
        result, more, older = read_window()
        if window_start:
            position_base = {'window': window_start, 'window_limit': window_limit}
        if more:
            continuation = {**position_base, 'offset': offset + len(result['memories'])}
        else:
            continuation = older
    elif not use_keyset:
        if uml_cursor is not None:
            raise ToolExecutionError(
                'This filtered cursor predates indexed memory windows. Restart without cursor.',
                code=-32602,
                analytics_stale_cursor=True,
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
        if exclude_backfill:
            rows = _without_backfill(rows)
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
            continuation = {'offset': offset + len(page)}
    else:
        try:
            result, resume_uml = _read_memories_keyset_page(
                uid,
                limit=offset + limit,
                uml_cursor=uml_cursor,
                exclude_backfill=exclude_backfill,
                reviewed=reviewed,
                manually_added=manually_added,
                include_activity=include_activity,
                include_sensitive=include_sensitive,
                updated_after=updated_after,
                sort=sort,
                categories=valid_categories or None,
                budget=budget,
            )
        except MemoryBackingStoreUnavailable:
            if uml_cursor is not None:
                raise ToolExecutionError(
                    'memory_store_unavailable: this page could not be read right now. Retry the same call '
                    'with the same cursor shortly.',
                    code=-32009,
                    http_status=503,
                )
            # No keyset stream position (first page, or an offset-only cursor from a
            # degraded or capped page): the windowed reader merges canonical and
            # historical rows independently of the keyset streams and shares this
            # sort's order, so serve the window at this offset instead of failing.
            # Its offset cursor resumes in keyset space once the keyset reader is back.
            record_fallback(
                component='firestore_read',
                from_mode='keyset_page',
                to_mode='source_window',
                reason='other',
                outcome='degraded',
                log=logger,
            )
            result, more, _ = read_window()
            result['has_more'] = more
            result['coverage'] = (
                'degraded: the keyset reader was unavailable, so this page comes from the bounded newest-updated '
                'source window. next_cursor continues within it; retry without cursor for full paging.'
            )
            if more:
                continuation = {'offset': offset + len(result['memories'])}
        else:
            if uml_cursor is not None:
                position_base = {'uml': uml_cursor}
            result['memories'] = result['memories'][offset : offset + limit]
            result['returned_count'] = len(result['memories'])
            result['offset'] = offset
            result['limit'] = limit
            if resume_uml is not None:
                continuation = {'uml': resume_uml}
    # A fully filtered keyset page is still useful when the source cursor advanced.
    resumable_backfill = exclude_backfill and resume_uml is not None and resume_uml != uml_cursor
    if (
        result.get('scan_truncated')
        and use_keyset
        and 'coverage' not in result
        and not result.get('memories')
        and not resumable_backfill
    ):
        raise ToolExecutionError(
            'memory_scan_incomplete: no complete empty page can be established; narrow updated_after or use updated_desc and a cursor.',
            code=-32009,
            http_status=503,
        )
    if result.get('scan_truncated') and use_keyset and 'coverage' not in result:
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

    if continuation is not None:
        result["next_cursor"] = encode_cursor(kind=cursor_kind, uid=uid, position=continuation, filters=filters)
    result["memories"] = [
        _memory_list_payload(_visible_provenance(memory) if cursor_kind == "get_memories" else memory)
        for memory in result["memories"]
    ]
    result["effective_limit"] = limit
    shape = present or (lambda value: value)
    if max_response_chars is None:
        return shape(result)

    rows = result["memories"]

    def build(count: int) -> Dict[str, Any]:
        if count == len(rows):
            return shape(result)
        return shape(
            {
                **result,
                "memories": rows[:count],
                "returned_count": count,
                "has_more": True,
                "truncated_by": "response_size",
                "next_cursor": encode_cursor(
                    kind=cursor_kind,
                    uid=uid,
                    position={**position_base, 'offset': offset + count},
                    filters=filters,
                ),
            }
        )

    return build(admitted_row_count(len(rows), build, max_response_chars))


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


# Wall-clock budget for starting create_memories items: unclassified items pay
# one LLM category call plus a canonical write each, serially (p95 was >120 s).
_CREATE_MEMORIES_BUDGET_SECONDS = 45.0
_BATCH_TIME_BUDGET_ERROR = {
    "code": "unavailable",
    "message": "Not attempted: this batch reached its time budget. Retry this item in a new call.",
}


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
    cross-request/cross-user cache. Items not started within
    ``_CREATE_MEMORIES_BUDGET_SECONDS`` answer a retryable ``unavailable``
    error without being charged.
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
    deadline = time.monotonic() + _CREATE_MEMORIES_BUDGET_SECONDS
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
        if time.monotonic() >= deadline:
            # Each item classifies and writes serially; stop starting new ones
            # rather than stall the call past client timeouts. Not charged.
            results.append({"index": index, "status": "error", "error": dict(_BATCH_TIME_BUDGET_ERROR)})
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


def search_memories(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    query = arguments.get("query")
    if not query:
        raise ToolExecutionError("query is required")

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


def search_memories_core(uid: str, query: str, *, limit: int) -> Dict[str, Any]:
    """Shared authorized-by-caller search; eligibility remains in MemoryService."""
    with track_search_coverage() as coverage:
        rows = MemoryService(db_client=db).search_mcp(uid, query, limit=limit, project_fields=_memory_search_fields)
    result = {"memories": rows, "effective_limit": min(limit, 20), "search_coverage": "eligible_indexed_memories"}
    if not coverage.complete:
        result["message"] = INCOMPLETE_RESULTS_NOTE.strip() if rows else incomplete_empty_message(query)
    elif not rows:
        result["message"] = "No eligible indexed matches. This does not establish absence; use the memory list."
    return result
