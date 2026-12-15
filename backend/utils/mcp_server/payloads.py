"""Tool-result payload shaping shared by the MCP transport and handlers.

Leaf module: imports only ``versions`` constants so tool handlers can measure
the exact serialized size of what the transport will emit without importing
the transport itself.
"""

import json
from datetime import datetime
from typing import Any, Callable, Dict, List

from utils.mcp_server.versions import JSONRPC_VERSION, META_SERVER_INFO, PROTOCOL_VERSION_2026, SERVER_INFO


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=_json_default))


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def tool_result_payload(result: Dict[str, Any]) -> Dict[str, Any]:
    structured = json_safe(result)
    return {
        "content": [{"type": "text", "text": compact_json(structured)}],
        "structuredContent": structured,
    }


def tool_error_payload(code: str, message: str) -> Dict[str, Any]:
    structured = {"error": {"code": code, "message": message}}
    return {
        "isError": True,
        "content": [{"type": "text", "text": compact_json(structured)}],
        "structuredContent": structured,
    }


def complete_result(result: Dict[str, Any], effective_version: str) -> Dict[str, Any]:
    """2026-07-28 results carry resultType and serverInfo ``_meta``."""
    if effective_version != PROTOCOL_VERSION_2026:
        return result
    decorated = dict(result)
    decorated["resultType"] = "complete"
    meta = dict(decorated.get("_meta") or {})
    meta[META_SERVER_INFO] = dict(SERVER_INFO)
    decorated["_meta"] = meta
    return decorated


def tool_response_serialized_chars(result: Dict[str, Any]) -> int:
    """Largest serialized size a tool response can take on the wire.

    Measures the SSE frame variant — ``json.dumps`` defaults (``ensure_ascii``
    escaping and spaced separators) plus ``data:`` framing — with the
    2026-07-28 ``complete_result`` decoration and a small ``id``. The plain
    ``JSONResponse`` body is strictly smaller for the same result, so this is
    an upper bound for both transports. A client echoing an oversized ``id``
    inflates only its own envelope.
    """
    response = {
        "jsonrpc": JSONRPC_VERSION,
        "id": 0,
        "result": complete_result(tool_result_payload(result), PROTOCOL_VERSION_2026),
    }
    return len(f"event: message\ndata: {json.dumps(response, default=str)}\n\n")


def admitted_row_count(count: int, build: Callable[[int], Dict[str, Any]], max_chars: int) -> int:
    """How many leading rows fit in one tool response of at most ``max_chars``.

    ``build(n)`` returns the complete result the handler would emit for its
    first ``n`` rows — including the continuation fields (``has_more``,
    ``next_cursor``, ``truncated_by``) it adds when ``n < count`` — so the
    measurement is exactly what the transport sends. The size grows with
    ``n``, so a binary search needs O(log count) builds. A first row too large
    on its own is still admitted: dropping it would page forever on the same
    row, and the caller always resumes after the rows it emitted.
    """
    if count <= 0 or tool_response_serialized_chars(build(count)) <= max_chars:
        return count
    low, high = 1, count - 1
    while low < high:
        middle = (low + high + 1) // 2
        if tool_response_serialized_chars(build(middle)) <= max_chars:
            low = middle
        else:
            high = middle - 1
    return low


def admitted_prefix_count(items: List[Any], list_key: str, max_chars: int, *, per_item_reserve: int = 0) -> int:
    """How many leading ``items`` fit in ``max_chars`` serialized as ``{list_key: items}``.

    Measures one item at a time instead of the whole list. Always admits the first item, so a
    caller that pages from the admitted count makes progress.
    """
    empty = tool_response_serialized_chars({list_key: []})
    remaining = max_chars - empty
    for index, item in enumerate(items):
        # Each extra item adds a comma in text and a comma plus space in structuredContent.
        remaining -= tool_response_serialized_chars({list_key: [item]}) - empty + (3 if index else 0)
        remaining -= per_item_reserve
        if remaining < 0:
            return max(1, index)
    return len(items)
